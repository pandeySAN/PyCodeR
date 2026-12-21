"""Interprocedural taint analysis for PyCodeR.

Tracks untrusted data from *sources* (e.g. ``input()``, ``request.args.get()``)
through assignments, expressions and function calls to *sinks* (e.g.
``os.system()``, ``cursor.execute()``), emitting findings with source-to-sink
data-flow traces.

Design
------
This is a *flow-sensitive, context-insensitive may-analysis*:

* **Flow-sensitive** within a function: taint is propagated block by block over
  the control-flow graph, merging with a union at control-flow join points.
  Over-approximating taint is sound for security (we would rather report a
  possible flow than miss a real one).
* **Context-insensitive** across functions: each function is summarised once
  (tainted parameters, tainted returns, sink hits) and summaries are reused at
  call sites.  Summaries are recomputed to a fixpoint over the call graph so
  taint flows across chains such as ``input() -> get_input() -> os.system()``.

Sanitisers (``str``, ``int``, parameterised queries, ...) remove taint so a
properly sanitised value is not reported.

Only *possible* flows are reported; every finding carries a confidence score
and a full source-to-sink trace so reviewers can judge whether the flow is real.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple
import ast

from ..core.diagnostics import (
    Diagnostic,
    Location,
    Severity,
    DataFlowStep,
)
from ..analysis.call_graph import build_call_graph

# ---------------------------------------------------------------------------
# Taint trace steps
# ---------------------------------------------------------------------------

TaintTrace = List[DataFlowStep]


def _step(kind: str, description: str, node: Optional[ast.AST] = None,
          variable: Optional[str] = None) -> DataFlowStep:
    loc = None
    if node is not None:
        loc = Location(
            path="",
            line=getattr(node, "lineno", -1),
            column=getattr(node, "col_offset", 0),
        )
    return DataFlowStep(kind=kind, description=description,
                        location=loc, variable=variable)


# ---------------------------------------------------------------------------
# Source / sink / sanitiser definitions
# ---------------------------------------------------------------------------

# Functions whose return value is untrusted (taint sources).
TAINT_SOURCES: Set[str] = {
    "input",
    "raw_input",  # Python 2, kept for completeness
    "getpass",
}

# Attribute-based sources: object.attribute where object is in
# TAINT_SOURCE_OBJECTS and attribute in TAINT_SOURCE_ATTRIBUTES.
TAINT_SOURCE_ATTRIBUTES: Set[str] = {
    "get", "read", "recv", "readline",
}
TAINT_SOURCE_OBJECTS: Set[str] = {
    "request", "form", "args", "json", "files", "cookies",
    "sys.stdin", "socket",
}

# Security sinks: fully-qualified call name -> (rule_id, vulnerability type).
TAINT_SINKS: Dict[str, Tuple[str, str]] = {
    "os.system": ("SEC002", "command_injection"),
    "os.popen": ("SEC002", "command_injection"),
    "subprocess.call": ("SEC002", "command_injection"),
    "subprocess.run": ("SEC002", "command_injection"),
    "subprocess.Popen": ("SEC002", "command_injection"),
    "subprocess.check_output": ("SEC002", "command_injection"),
    "subprocess.check_call": ("SEC002", "command_injection"),
    "eval": ("SEC004", "code_injection"),
    "exec": ("SEC004", "code_injection"),
    "compile": ("SEC004", "code_injection"),
    "__import__": ("SEC004", "code_injection"),
    "pickle.loads": ("SEC007", "unsafe_deserialization"),
    "pickle.load": ("SEC007", "unsafe_deserialization"),
    "yaml.load": ("SEC007", "unsafe_deserialization"),
    "cursor.execute": ("SEC001", "sql_injection"),
    "cursor.executemany": ("SEC001", "sql_injection"),
    "connection.execute": ("SEC001", "sql_injection"),
    "connection.executemany": ("SEC001", "sql_injection"),
}

# Sinks detected by keyword arguments rather than the call target.
# E.g. subprocess.run(cmd, shell=True) where cmd is tainted.
SHELL_LIKE_SINKS: Set[str] = {
    "subprocess.run", "subprocess.Popen", "subprocess.call",
    "subprocess.check_output", "subprocess.check_call",
}

# Sanitiser functions: their result is not tainted even if an argument is.
SANITIZERS: Set[str] = {
    "str", "int", "float", "bool", "repr", "ascii",
}

# Parameterised-query markers: when a sink call passes a separate parameters
# argument the query itself is considered safe (the parameter binding is the
# sanitiser).
SQL_PARAMETERISED_POSITIONS = {1}  # second positional arg to execute is params


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _call_full_name(node: ast.Call) -> Optional[str]:
    """Resolve a call expression to a dotted name like ``cursor.execute`` or ``eval``."""
    func = node.func
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        parts: List[str] = []
        cur: ast.AST = func
        while isinstance(cur, ast.Attribute):
            parts.append(cur.attr)
            cur = cur.value
        if isinstance(cur, ast.Name):
            parts.append(cur.id)
            return ".".join(reversed(parts))
        return func.attr
    return None


def _attr_full_name(node: ast.Attribute) -> str:
    parts: List[str] = []
    cur: ast.AST = node
    while isinstance(cur, ast.Attribute):
        parts.append(cur.attr)
        cur = cur.value
    if isinstance(cur, ast.Name):
        parts.append(cur.id)
        return ".".join(reversed(parts))
    return node.attr


def _is_source_call(node: ast.Call) -> bool:
    name = _call_full_name(node)
    if name is None:
        return False
    if name in TAINT_SOURCES:
        return True
    parts = name.split(".")
    if len(parts) >= 2:
        obj, method = parts[-2], parts[-1]
        if obj in TAINT_SOURCE_OBJECTS and method in TAINT_SOURCE_ATTRIBUTES:
            return True
    return False


def _is_sanitizer_call(node: ast.Call) -> bool:
    name = _call_full_name(node)
    if name is None:
        return False
    if name in SANITIZERS:
        return True
    return False


def _is_sink_call(node: ast.Call) -> Optional[Tuple[str, str]]:
    """Return (rule_id, vuln_type) if ``node`` is a security sink, else None."""
    name = _call_full_name(node)
    if name is None:
        return None
    if name in TAINT_SINKS:
        return TAINT_SINKS[name]
    return None


def _is_shell_sink(node: ast.Call) -> bool:
    """True for subprocess-like calls that invoke a shell when shell=True."""
    name = _call_full_name(node)
    if name is None:
        return False
    if name not in SHELL_LIKE_SINKS:
        return False
    for kw in node.keywords:
        if kw.arg == "shell" and isinstance(kw.value, ast.Constant) and kw.value is True:
            return True
    return False


def _is_parameterised_sql(node: ast.Call) -> bool:
    """True if a SQL execute call passes parameters separately (safe binding)."""
    name = _call_full_name(node)
    if name in ("cursor.execute", "cursor.executemany",
                "connection.execute", "connection.executemany"):
        if len(node.args) >= 2:
            return True
    return False


def _source_trace(node: ast.Call) -> TaintTrace:
    name = _call_full_name(node) or "<source>"
    return [_step("source", f"Tainted source: {name}()", node)]


# ---------------------------------------------------------------------------
# Per-function summary
# ---------------------------------------------------------------------------

@dataclass
class TaintSummary:
    """Summary of a function's taint behaviour."""
    name: str
    # Parameter name -> taint trace (what we believe may be tainted when called).
    tainted_params: Dict[str, TaintTrace] = field(default_factory=dict)
    # Traces of tainted values the function may return.
    return_traces: List[TaintTrace] = field(default_factory=list)
    # Whether the function calls a taint source (its return is tainted).
    calls_source: bool = False
    # Sink hits found inside the function (with full traces).
    sink_hits: List[Diagnostic] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Interprocedural taint analyzer
# ---------------------------------------------------------------------------

class TaintAnalyzer:
    """Runs interprocedural taint analysis over a module."""

    def __init__(self, tree: ast.Module, cfg, symbol_table=None,
                 filepath: str = ""):
        self.tree = tree
        self.cfg = cfg
        self.symbol_table = symbol_table
        self.filepath = filepath
        self.call_graph = build_call_graph(tree)

        # Maps function name -> TaintSummary.  Recomputed to a fixpoint.
        self.summaries: Dict[str, TaintSummary] = {}
        # Maps function name -> param name -> taint trace (current knowledge).
        self.param_taint: Dict[str, Dict[str, TaintTrace]] = {}
        # All diagnostics collected across fixpoint iterations.
        self.diagnostics: List[Diagnostic] = []

    # -- public API --------------------------------------------------------

    def analyze(self) -> List[Diagnostic]:
        """Run the full interprocedural taint analysis."""
        # Collect function definitions.
        func_nodes: Dict[str, ast.FunctionDef] = {}
        for node in ast.walk(self.tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                func_nodes.setdefault(node.name, node)

        # Initialise summaries and param taint for every function.
        for name in func_nodes:
            self.summaries[name] = TaintSummary(name=name)
            self.param_taint[name] = {}

        # Module-level code is treated as a synthetic function "<module>".
        self.summaries["<module>"] = TaintSummary(name="<module>")
        self.param_taint["<module>"] = {}

        # Fixpoint iteration over the call graph.
        changed = True
        iterations = 0
        max_iterations = 20  # bounds convergence; call graphs are usually shallow
        while changed and iterations < max_iterations:
            changed = False
            iterations += 1
            for name, func_node in func_nodes.items():
                old_params = dict(self.param_taint[name])
                old_return_count = len(self.summaries[name].return_traces)
                self._analyze_function(name, func_node)
                if self.param_taint[name] != old_params:
                    changed = True
                if len(self.summaries[name].return_traces) != old_return_count:
                    changed = True
            # Always re-analyse module level last.
            old = dict(self.param_taint["<module>"])
            self._analyze_function("<module>", self.tree)
            if self.param_taint["<module>"] != old:
                changed = True

        # Collect sink hits from every summary.
        for summary in self.summaries.values():
            self.diagnostics.extend(summary.sink_hits)

        # De-duplicate by (rule_id, line, sink name).
        seen = set()
        deduped = []
        for d in self.diagnostics:
            key = (d.rule_id, d.location.line if d.location else -1,
                   d.message)
            if key in seen:
                continue
            seen.add(key)
            deduped.append(d)
        return deduped

    # -- expression taint --------------------------------------------------

    def _expr_taint(self, expr: ast.AST,
                    taint: Dict[str, TaintTrace]) -> Optional[TaintTrace]:
        """Return the taint trace of an expression, or None if it is not tainted.

        An expression is tainted if any part of it derives from a tainted value.
        A call to a function whose summary says it returns tainted data is
        itself tainted (interprocedural propagation).
        """
        if isinstance(expr, ast.Name):
            return taint.get(expr.id)
        if isinstance(expr, ast.Constant):
            return None
        if isinstance(expr, ast.Call):
            if _is_source_call(expr):
                return _source_trace(expr)
            if _is_sanitizer_call(expr):
                return None
            name = _call_full_name(expr)
            if name and _is_parameterised_sql(expr):
                # The query string is the first arg; params are separate and safe.
                return self._expr_taint(expr.args[0], taint) if expr.args else None
            # A call to a known function that may return tainted data.
            if name and name in self.summaries:
                if self.summaries[name].return_traces:
                    # Use the first recorded return trace (may-analysis).
                    return (self.summaries[name].return_traces[0]
                            + [_step("call_argument",
                                     f"Call to '{name}' may return tainted data", expr)])
            # A call whose result is tainted if any argument is tainted (unless
            # it is a sanitiser or a known-safe constructor).
            for arg in expr.args:
                tr = self._expr_taint(arg, taint)
                if tr is not None:
                    return tr + [_step("call_argument", "Tainted argument flows into call result", expr)]
            for kw in expr.keywords:
                if kw.arg is None:
                    continue
                tr = self._expr_taint(kw.value, taint)
                if tr is not None:
                    return tr + [_step("call_argument", "Tainted keyword argument flows into call result", expr)]
            return None
        if isinstance(expr, ast.BinOp):
            left = self._expr_taint(expr.left, taint)
            right = self._expr_taint(expr.right, taint)
            if left is not None:
                return left + [_step("transformation", "Tainted value used in expression", expr)]
            if right is not None:
                return right + [_step("transformation", "Tainted value used in expression", expr)]
            return None
        if isinstance(expr, ast.JoinedStr):  # f-string
            for value in expr.values:
                if isinstance(value, ast.AST):
                    tr = self._expr_taint(value, taint)
                    if tr is not None:
                        return tr + [_step("transformation", "Tainted value interpolated into f-string", expr)]
            return None
        if isinstance(expr, ast.Attribute):
            # obj.attr is tainted only if obj is tainted (rare; attribute itself
            # is not data).  We conservatively treat it as untainted unless obj
            # is.
            return self._expr_taint(expr.value, taint)
        if isinstance(expr, ast.Subscript):
            return self._expr_taint(expr.value, taint)
        if isinstance(expr, ast.IfExp):
            for part in (expr.test, expr.body, expr.orelse):
                tr = self._expr_taint(part, taint)
                if tr is not None:
                    return tr
            return None
        if isinstance(expr, ast.BoolOp):
            for value in expr.values:
                tr = self._expr_taint(value, taint)
                if tr is not None:
                    return tr
            return None
        if isinstance(expr, ast.UnaryOp):
            return self._expr_taint(expr.operand, taint)
        if isinstance(expr, ast.Compare):
            tr = self._expr_taint(expr.left, taint)
            if tr is not None:
                return tr
            for comp in expr.comparators:
                tr = self._expr_taint(comp, taint)
                if tr is not None:
                    return tr
            return None
        if isinstance(expr, ast.List):
            for elt in expr.elts:
                tr = self._expr_taint(elt, taint)
                if tr is not None:
                    return tr
            return None
        if isinstance(expr, ast.Tuple):
            for elt in expr.elts:
                tr = self._expr_taint(elt, taint)
                if tr is not None:
                    return tr
            return None
        if isinstance(expr, ast.Dict):
            for k, v in zip(expr.keys, expr.values):
                if k is not None:
                    tr = self._expr_taint(k, taint)
                    if tr is not None:
                        return tr
                tr = self._expr_taint(v, taint)
                if tr is not None:
                    return tr
            return None
        return None

    # -- function analysis -------------------------------------------------

    def _analyze_function(self, name: str, func_node) -> None:
        """Analyse one function (or module level) given current param taint."""
        summary = self.summaries[name]
        summary.sink_hits = []
        summary.return_traces = []
        summary.calls_source = False

        # Starting taint: function parameters.
        taint: Dict[str, TaintTrace] = {}
        for param, trace in self.param_taint.get(name, {}).items():
            taint[param] = trace
        if name == "<module>":
            # Module-level names: imports are not tainted; start empty.
            taint = {}

        # Locate the CFG blocks belonging to this function.
        entry_block = self._find_function_entry(name)
        if entry_block is None and name != "<module>":
            return

        if name == "<module>":
            # Module-level statements live in blocks with no enclosing function.
            blocks = [b for b in self.cfg.blocks if b.function is None]
            entry_block = self.cfg.entry
        else:
            blocks = self._function_blocks(name)

        # Worklist forward data-flow over blocks.  Iterate to a fixpoint
        # (bounded) because loops create back-edges.
        taint_in: Dict[object, Dict[str, TaintTrace]] = {b: {} for b in blocks}
        taint_out: Dict[object, Dict[str, TaintTrace]] = {b: {} for b in blocks}

        if entry_block is not None:
            taint_in[entry_block] = dict(taint)

        max_block_iterations = 50
        block_iteration = 0
        changed = True
        while changed and block_iteration < max_block_iterations:
            changed = False
            block_iteration += 1
            for block in blocks:
                # Merge taint from predecessors (may-analysis: union).
                merged: Dict[str, TaintTrace] = {}
                for pred in block.predecessors:
                    if pred not in taint_out:
                        continue
                    for var, trace in taint_out[pred].items():
                        if var not in merged:
                            merged[var] = trace
                if block is entry_block:
                    # Entry keeps its seeded param taint plus any merge.
                    merged.update(taint)
                taint_in[block] = merged

                # Propagate through statements in order.
                running = dict(merged)
                for stmt in block.statements:
                    running = self._process_stmt(stmt, running, name, summary)

                previous_out = taint_out[block]
                taint_out[block] = running

                # Fixpoint detection: if any block's output changed, iterate
                # again so the change propagates along edges.
                if running != previous_out:
                    changed = True

        # After fixpoint, check return statements for tainted returns.
        # (Return traces are recorded during _process_stmt for Return nodes.)
        # Summarise tainted params: any parameter that ended up tainted.
        for param in self._function_params(func_node):
            if param in taint:
                summary.tainted_params[param] = taint[param]

    def _process_stmt(self, stmt, taint: Dict[str, TaintTrace], name: str,
                      summary: TaintSummary) -> Dict[str, TaintTrace]:
        """Process one statement, returning the updated taint map."""
        taint = dict(taint)  # copy-on-write

        if isinstance(stmt, ast.Expr):
            # Expression statement, e.g. ``os.system(cmd)`` not bound to a var.
            if isinstance(stmt.value, ast.Call):
                self._process_call(stmt.value, taint, name, summary)
            return taint

        if isinstance(stmt, ast.Assign):
            trace = self._expr_taint(stmt.value, taint)
            for target in stmt.targets:
                for var in self._assigned_names(target):
                    if trace is not None:
                        taint[var] = trace + [
                            _step("assignment", f"Tainted value assigned to '{var}'", stmt, var)]
                    else:
                        taint.pop(var, None)

        elif isinstance(stmt, ast.AnnAssign):
            if stmt.target is not None:
                for var in self._assigned_names(stmt.target):
                    trace = self._expr_taint(stmt.value, taint) if stmt.value else None
                    if trace is not None:
                        taint[var] = trace + [
                            _step("assignment", f"Tainted value assigned to '{var}'", stmt, var)]
                    else:
                        taint.pop(var, None)

        elif isinstance(stmt, ast.AugAssign):
            if isinstance(stmt.target, ast.Name):
                var = stmt.target.id
                base = taint.get(var)
                step_trace = self._expr_taint(stmt.value, taint)
                trace = base if step_trace is None else step_trace
                if trace is not None:
                    taint[var] = trace + [
                        _step("transformation", f"Tainted value used in augmented assignment to '{var}'", stmt)]

        elif isinstance(stmt, ast.Call):
            self._process_call(stmt, taint, name, summary)

        elif isinstance(stmt, ast.Return):
            if stmt.value is not None:
                trace = self._expr_taint(stmt.value, taint)
                if trace is not None:
                    summary.return_traces.append(
                        trace + [_step("return_value", "Function returns tainted value", stmt)])
                    summary.calls_source = True

        elif isinstance(stmt, ast.With):
            for item in stmt.items:
                if item.optional_vars is not None:
                    # Context manager result (e.g. ``f = open(...)``).
                    trace = self._expr_taint(item.context_expr, taint)
                    for var in self._assigned_names(item.optional_vars):
                        if trace is not None:
                            taint[var] = trace

        elif isinstance(stmt, (ast.For, ast.AsyncFor)):
            # Loop target is assigned from the iterator each iteration.
            trace = self._expr_taint(stmt.iter, taint)
            if trace is not None:
                for var in self._assigned_names(stmt.target):
                    taint[var] = trace

        elif isinstance(stmt, ast.Try):
            # Taint flows through handlers and finally; handled by CFG blocks.
            pass

        elif isinstance(stmt, ast.If):
            pass  # branching handled by CFG edges

        elif isinstance(stmt, (ast.While, ast.For)):
            pass

        # Function / class definitions create nested scopes; handled separately.
        return taint

    def _process_call(self, call: ast.Call, taint: Dict[str, TaintTrace],
                      name: str, summary: TaintSummary) -> None:
        """Process a call statement: sources, sanitisers, sinks, interprocedural."""
        sink = _is_sink_call(call)
        shell_sink = _is_shell_sink(call)

        # Determine which arguments are tainted and their traces.
        arg_traces: List[Tuple[ast.AST, TaintTrace]] = []
        for arg in call.args:
            tr = self._expr_taint(arg, taint)
            if tr is not None:
                arg_traces.append((arg, tr))
        for kw in call.keywords:
            if kw.arg is None:
                continue
            tr = self._expr_taint(kw.value, taint)
            if tr is not None:
                arg_traces.append((kw.value, tr))

        # Source call: its result is tainted (handled via Assign when bound;
        # here we just record that the function calls a source).
        if _is_source_call(call):
            summary.calls_source = True

        # Sanitiser call: result not tainted (nothing to propagate).
        if _is_sanitizer_call(call):
            return

        # Sink call with a tainted argument => vulnerability.
        if sink or shell_sink:
            if shell_sink:
                # ``shell=True`` subprocess is its own rule (SEC012).
                rule_id, vuln_type = ("SEC012", "command_injection")
            else:
                rule_id, vuln_type = sink
            sink_name = _call_full_name(call) or "<call>"
            for arg_node, trace in arg_traces:
                # SQL with separate parameter binding is safe.
                if rule_id == "SEC001" and _is_parameterised_sql(call):
                    # Only flag if the *query* (first arg) is tainted, not params.
                    if call.args and arg_node is not call.args[0]:
                        continue
                full_trace = trace + [
                    _step("sink", f"Tainted data reaches security sink '{sink_name}' ({vuln_type})", call)
                ]
                diagnostic = Diagnostic(
                    rule_id=rule_id,
                    message=(
                        f"Tainted data flows into security sink '{sink_name}' "
                        f"({vuln_type})"
                    ),
                    severity=Severity.CRITICAL if rule_id in ("SEC001", "SEC002") else Severity.HIGH,
                    category="security",
                    location=Location(
                        path=self.filepath,
                        line=getattr(call, "lineno", -1),
                        column=getattr(call, "col_offset", 0),
                    ),
                    confidence=0.8,
                    tags={"taint", vuln_type},
                    trace=full_trace,
                )
                summary.sink_hits.append(diagnostic)
            return

        # Interprocedural: call to a known function. Propagate tainted args
        # to the callee's parameters, and propagate a tainted return back.
        callee_name = None
        if isinstance(call.func, ast.Name):
            callee_name = call.func.id
        if callee_name and callee_name in self.summaries:
            callee = self.summaries[callee_name]
            params = self._function_params(self._find_func_node(callee_name))
            # Map positional arguments to parameters.
            for i, (arg_node, trace) in enumerate(arg_traces):
                if i < len(params):
                    pname = params[i]
                    new_trace = trace + [_step(
                        "parameter", f"Tainted argument flows into parameter '{pname}'", call, pname)]
                    existing = self.param_taint[callee_name].get(pname)
                    if existing is None or new_trace not in existing:
                        self.param_taint[callee_name][pname] = new_trace
            # If the callee may return tainted data, the call result is tainted.
            if callee.return_traces:
                # Record as a pseudo-assignment to no target: we propagate the
                # knowledge that this call site yields taint.  The result is
                # only tainted if bound to a variable, which Assign handles via
                # _expr_taint; here we mark the call's result as tainted by
                # adding a synthetic trace to a hidden key so an enclosing
                # assignment can pick it up.  We handle this below in Assign by
                # re-checking calls, so nothing further is needed here.
                pass

    # -- helpers -----------------------------------------------------------

    def _function_params(self, func_node) -> List[str]:
        if func_node is None or not hasattr(func_node, "args"):
            return []
        args = func_node.args
        params = [a.arg for a in args.posonlyargs + args.args + args.kwonlyargs]
        if args.vararg:
            params.append(args.vararg.arg)
        if args.kwarg:
            params.append(args.kwarg.arg)
        return params

    def _find_func_node(self, name: str):
        if name == "<module>":
            return self.tree
        for node in ast.walk(self.tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
                return node
        return None

    def _find_function_entry(self, name: str):
        for block in self.cfg.blocks:
            if block.name == f"{name}_entry":
                return block
        return None

    def _function_blocks(self, name: str):
        return [b for b in self.cfg.blocks if b.function == name]

    @staticmethod
    def _assigned_names(target) -> List[str]:
        names = []
        if isinstance(target, ast.Name):
            names.append(target.id)
        elif isinstance(target, (ast.Tuple, ast.List)):
            for elt in target.elts:
                names.extend(TaintAnalyzer._assigned_names(elt))
        return names


def analyze_taint(tree, cfg, symbol_table=None, filepath: str = ""):
    """Entry point: run interprocedural taint analysis."""
    analyzer = TaintAnalyzer(tree, cfg, symbol_table, filepath=filepath)
    return analyzer.analyze()
