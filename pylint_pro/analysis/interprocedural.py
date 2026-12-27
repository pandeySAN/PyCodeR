"""Interprocedural dataflow analysis for PyCodeR.

Builds on the intraprocedural type inference and call graph to track
values across function boundaries:

* Function summaries: parameter types, return types, side effects.
* Cross-function undefined variable detection: a variable used in a
  function that is neither a parameter, nor defined locally, nor imported,
  nor a global, is flagged.
* Return-value propagation: the return type of a call site is inferred from
  the callee's summary.
* Taint source/sink tracking: marks data originating from untrusted sources
  (e.g. ``input()``) and propagates it through assignments and function calls
  to security sinks (e.g. ``os.system()``, ``cursor.execute()``).

This is a *flow-sensitive, context-insensitive* analysis: each function is
analyzed once with a summary, and call sites use the summary.  It is not
context-sensitive (no call-string or call-site sensitivity), which keeps it
scalable while still catching cross-function bugs.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Set, Optional, Tuple, Any
import ast

from ..analysis.call_graph import CallGraph, build_call_graph
from ..analysis.type_inference import (
    TypeEnvironment, UnknownType, NoneType, infer_expression_type,
    union,
)
from ..core.diagnostics import Diagnostic, Severity, Location


# ---------------------------------------------------------------------------
# Security sources and sinks
# ---------------------------------------------------------------------------

# Functions whose return value is considered untrusted (taint sources).
TAINT_SOURCES: Set[str] = {
    "input",
    "raw_input",  # Python 2, kept for completeness
}

# Attribute-based sources (e.g. request.args.get("name")).
TAINT_SOURCE_ATTRIBUTES: Set[str] = {
    "get",            # request.args.get(...), request.form.get(...)
    "read",           # file.read(), sys.stdin.read()
    "recv",           # socket.recv(...)
}

TAINT_SOURCE_OBJECTS: Set[str] = {
    "request",        # Flask/Django request object
    "form",
    "args",
    "json",
}

# Functions that are security sinks (dangerous if called with tainted data).
TAINT_SINKS: Dict[str, str] = {
    "os.system": "command_injection",
    "os.popen": "command_injection",
    "subprocess.call": "command_injection",
    "subprocess.run": "command_injection",
    "subprocess.Popen": "command_injection",
    "subprocess.check_output": "command_injection",
    "eval": "code_injection",
    "exec": "code_injection",
    "compile": "code_injection",
    "pickle.loads": "unsafe_deserialization",
    "pickle.load": "unsafe_deserialization",
    "yaml.load": "unsafe_deserialization",
    "cursor.execute": "sql_injection",
    "cursor.executemany": "sql_injection",
    "connection.execute": "sql_injection",
}

# Sanitizer functions that remove taint.
SANITIZERS: Set[str] = {
    "str",
    "int",
    "float",
    "bool",
    "repr",
    "ascii",
}

# SQL sink methods (for parameterized query detection).
SQL_SINK_METHODS: Set[str] = {"execute", "executemany"}


# ---------------------------------------------------------------------------
# Function summary
# ---------------------------------------------------------------------------


@dataclass
class FunctionSummary:
    """Summary of a function's behavior, computed once and reused at call sites."""

    name: str
    # Parameter name -> type (from annotations or inference).
    param_types: Dict[str, Any] = field(default_factory=dict)
    # Return type (union of all return statement types).
    return_type: Any = None
    # Variables that may be tainted when they exit the function.
    tainted_returns: Set[str] = field(default_factory=set)
    # Whether the function calls a taint source (its return is tainted).
    calls_taint_source: bool = False
    # Whether the function calls a security sink with potentially tainted data.
    calls_sink: bool = False
    # Variables defined but never used (for unused parameter detection).
    unused_params: Set[str] = field(default_factory=set)
    lineno: int = 0


# ---------------------------------------------------------------------------
# Interprocedural analyzer
# ---------------------------------------------------------------------------


class InterproceduralAnalyzer:
    """Runs interprocedural dataflow analysis over a module."""

    def __init__(self, tree: ast.Module, cfg: Any, symbol_table: Any = None):
        self.tree = tree
        self.cfg = cfg
        self.symbol_table = symbol_table
        self.call_graph = build_call_graph(tree)

        # Function name -> summary.
        self.summaries: Dict[str, FunctionSummary] = {}
        # Tainted variables per function: var name -> set of blocks where tainted.
        self.tainted_vars: Dict[str, Set[str]] = {}
        # Diagnostics collected during analysis.
        self.diagnostics: List[Diagnostic] = []

    def run(self) -> List[Diagnostic]:
        """Run the full interprocedural analysis."""
        self._build_summaries()
        self._propagate_taint()
        self._check_cross_function_undefined()
        self._check_unused_parameters()
        self._check_taint_sinks()
        # De-duplicate diagnostics by (rule_id, line, message).
        seen = set()
        deduped = []
        for d in self.diagnostics:
            key = (d.rule_id, d.location.line if d.location else -1, d.message)
            if key in seen:
                continue
            seen.add(key)
            deduped.append(d)
        self.diagnostics = deduped
        return self.diagnostics

    # -- summaries ---------------------------------------------------------

    def _build_summaries(self) -> None:
        """Build a summary for each function in the call graph."""
        # Collect function definitions from the AST.
        func_nodes: Dict[str, ast.FunctionDef] = {}
        for node in ast.walk(self.tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                func_nodes[node.name] = node

        # First pass: collect signatures from annotations.
        for name, node in func_nodes.items():
            summary = FunctionSummary(name=name, lineno=node.lineno)
            for arg in node.args.args:
                if arg.annotation:
                    summary.param_types[arg.arg] = self._annotation_type(arg.annotation)
                else:
                    summary.param_types[arg.arg] = UnknownType()
            if node.returns:
                summary.return_type = self._annotation_type(node.returns)
            self.summaries[name] = summary

        # Second pass: infer return types from return statements (intraprocedural).
        # Use a simple environment per function.
        for name, node in func_nodes.items():
            summary = self.summaries[name]
            env = TypeEnvironment()
            for param, typ in summary.param_types.items():
                env.set(param, typ)

            return_types: List[Any] = []
            for stmt in node.body:
                return_types.extend(self._collect_return_types(stmt, env))
            if return_types:
                summary.return_type = union(*return_types)

            # Detect if this function calls a taint source.
            summary.calls_taint_source = self._calls_taint_source(node)

    def _collect_return_types(self, stmt: ast.AST, env: TypeEnvironment) -> List[Any]:
        """Recursively collect return statement types from a statement."""
        result: List[Any] = []
        if isinstance(stmt, ast.Return):
            if stmt.value is not None:
                result.append(infer_expression_type(stmt.value, env))
        elif isinstance(stmt, ast.If):
            result.extend(self._collect_return_types(stmt.body, env) if isinstance(stmt.body, list) else [])
            for sub in stmt.body:
                result.extend(self._collect_return_types(sub, env))
            for sub in stmt.orelse:
                result.extend(self._collect_return_types(sub, env))
        elif isinstance(stmt, (ast.While, ast.For)):
            for sub in stmt.body:
                result.extend(self._collect_return_types(sub, env))
        elif isinstance(stmt, ast.Try):
            for sub in stmt.body:
                result.extend(self._collect_return_types(sub, env))
            for handler in stmt.handlers:
                for sub in handler.body:
                    result.extend(self._collect_return_types(sub, env))
        return result

    def _calls_taint_source(self, node: ast.FunctionDef) -> bool:
        """Check if a function body directly calls a taint source."""
        class SourceVisitor(ast.NodeVisitor):
            def __init__(self, analyzer):
                self.analyzer = analyzer
                self.found = False

            def visit_Call(self, call_node):
                if self.analyzer._call_is_taint_source(call_node):
                    self.found = True
                self.generic_visit(call_node)

        v = SourceVisitor(self)
        v.visit(node)
        return v.found

    def _annotation_type(self, ann: ast.AST) -> Any:
        from ..analysis.type_inference import NoneType as _None, IntType, StrType, BoolType, FloatType, ListType, DictType, SetType, UnionType
        if isinstance(ann, ast.Name):
            if ann.id == "None":
                return _None()
            if ann.id == "int":
                return IntType()
            if ann.id == "float":
                return FloatType()
            if ann.id == "str":
                return StrType()
            if ann.id == "bool":
                return BoolType()
            return UnknownType()
        if isinstance(ann, ast.Subscript):
            if isinstance(ann.value, ast.Name) and ann.value.id == "Optional":
                inner = self._annotation_type(ann.slice)
                return union(inner, _None())
        return UnknownType()

    # -- taint propagation -------------------------------------------------

    def _propagate_taint(self) -> None:
        """Propagate taint through assignments and function calls.

        A variable is tainted if:
        * It is assigned the result of a taint source call (input(), etc.).
        * It is assigned from another tainted variable.
        * It is a parameter of a function that is called with tainted arguments.
        """
        # Worklist over functions: a function's summary may change as we
        # learn more about its callers' taint state.
        changed = True
        while changed:
            changed = False
            for name, summary in self.summaries.items():
                old_tainted = set(summary.tainted_returns)
                self._analyze_function_taint(name, summary)
                if summary.tainted_returns != old_tainted:
                    changed = True

    def _analyze_function_taint(self, name: str, summary: FunctionSummary) -> None:
        """Analyze taint within a single function body."""
        func_node = self._find_function_node(name)
        if func_node is None:
            return

        # Track tainted variables within this function.
        tainted: Set[str] = set()

        class TaintVisitor(ast.NodeVisitor):
            def __init__(self, analyzer, summary, tainted):
                self.analyzer = analyzer
                self.summary = summary
                self.tainted = tainted

            def visit_Assign(self, node):
                # Check if the value is tainted.
                value_tainted = self._value_is_tainted(node.value)
                if value_tainted:
                    for target in node.targets:
                        if isinstance(target, ast.Name):
                            self.tainted.add(target.id)
                self.generic_visit(node)

            def visit_Call(self, node):
                # If the call is a taint source, its result is tainted.
                is_source = self.analyzer._call_is_taint_source(node)
                # If the call is to a function whose return is tainted.
                if not is_source and isinstance(node.func, ast.Name):
                    callee = node.func.id
                    if callee in self.analyzer.summaries:
                        if self.analyzer.summaries[callee].calls_taint_source:
                            is_source = True
                # Check arguments: if any argument is tainted and the call
                # is a sink, record it.
                if self._is_sink(node):
                    for arg in node.args:
                        if isinstance(arg, ast.Name) and arg.id in self.tainted:
                            self.summary.calls_sink = True
                            self.analyzer._report_taint_sink(node, arg.id)
                        # Also check attribute arguments (e.g. obj.attr).
                        if isinstance(arg, ast.Attribute):
                            full = self.analyzer._attr_full_name(arg)
                            if full in self.tainted:
                                self.summary.calls_sink = True
                                self.analyzer._report_taint_sink(node, full)
                # If the call result is tainted and assigned, handle in visit_Assign.
                if is_source:
                    self.summary.calls_taint_source = True
                self.generic_visit(node)

            def _value_is_tainted(self, node: ast.AST) -> bool:
                """Return True if any part of the expression is tainted."""
                if isinstance(node, ast.Name):
                    return node.id in self.tainted
                if isinstance(node, ast.Attribute):
                    full = self.analyzer._attr_full_name(node)
                    return full in self.tainted
                if isinstance(node, ast.Call):
                    if self.analyzer._call_is_taint_source(node):
                        return True
                    # Call to a function whose return is tainted.
                    if isinstance(node.func, ast.Name):
                        callee = node.func.id
                        if callee in self.analyzer.summaries:
                            if self.analyzer.summaries[callee].calls_taint_source:
                                return True
                    return False
                if isinstance(node, ast.BinOp):
                    return self._value_is_tainted(node.left) or self._value_is_tainted(node.right)
                if isinstance(node, ast.JoinedStr):  # f-strings
                    return any(
                        self._value_is_tainted(v) for v in node.values
                        if isinstance(v, ast.AST)
                    )
                if isinstance(node, ast.UnaryOp):
                    return self._value_is_tainted(node.operand)
                if isinstance(node, ast.Compare):
                    return (self._value_is_tainted(node.left)
                            or any(self._value_is_tainted(c) for c in node.comparators))
                if isinstance(node, ast.BoolOp):
                    return any(self._value_is_tainted(v) for v in node.values)
                if isinstance(node, ast.IfExp):
                    return (self._value_is_tainted(node.test)
                            or self._value_is_tainted(node.body)
                            or self._value_is_tainted(node.orelse))
                return False

            def _is_sink(self, node: ast.Call) -> bool:
                if isinstance(node.func, ast.Attribute):
                    full = self.analyzer._attr_full_name(node.func)
                    return full in TAINT_SINKS
                if isinstance(node.func, ast.Name):
                    return node.func.id in TAINT_SINKS
                return False

        visitor = TaintVisitor(self, summary, tainted)
        visitor.visit(func_node)

        summary.tainted_returns = tainted

    def _find_function_node(self, name: str) -> Optional[ast.FunctionDef]:
        for node in ast.walk(self.tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
                return node
        return None

    def _call_is_taint_source(self, node: ast.Call) -> bool:
        """Check if a call is a taint source (input(), request.args.get(), etc.)."""
        if isinstance(node.func, ast.Name):
            return node.func.id in TAINT_SOURCES
        if isinstance(node.func, ast.Attribute):
            full = self._attr_full_name(node.func)
            parts = full.split(".")
            if len(parts) >= 2:
                obj = parts[-2]
                method = parts[-1]
                if obj in TAINT_SOURCE_OBJECTS and method in TAINT_SOURCE_ATTRIBUTES:
                    return True
                if full in TAINT_SOURCES:
                    return True
        return False

    def _attr_full_name(self, attr_node: ast.Attribute) -> str:
        """Resolve ``obj.attr`` to a dotted name like ``cursor.execute``."""
        parts: List[str] = []
        cur: ast.AST = attr_node
        while isinstance(cur, ast.Attribute):
            parts.append(cur.attr)
            cur = cur.value
        if isinstance(cur, ast.Name):
            parts.append(cur.id)
            return ".".join(reversed(parts))
        return attr_node.attr

    def _report_taint_sink(self, call_node: ast.Call, arg_name: str) -> None:
        sink_type = TAINT_SINKS.get(self._call_sink_name(call_node), "injection")
        self.diagnostics.append(Diagnostic(
            rule_id="SEC001" if sink_type == "sql_injection" else "SEC002",
            message=(
                f"Tainted data from '{arg_name}' flows into security sink "
                f"'{self._call_sink_name(call_node)}' ({sink_type})"
            ),
            severity=Severity.CRITICAL,
            category="security",
            location=Location(
                path="",
                line=getattr(call_node, "lineno", -1),
            ),
            confidence=0.75,
            tags={"taint", sink_type},
        ))

    def _call_sink_name(self, call_node: ast.Call) -> str:
        if isinstance(call_node.func, ast.Attribute):
            return self._attr_full_name(call_node.func)
        if isinstance(call_node.func, ast.Name):
            return call_node.func.id
        return "<unknown>"

    # -- cross-function undefined variables --------------------------------

    def _check_cross_function_undefined(self) -> None:
        """Detect variables used in a function that are not parameters,
        locally defined, imported, or defined at module level.

        Module-level function and class names are visible inside any
        function body, so they are treated as defined.
        """
        # Collect module-level names (functions, classes, imports, top-level assigns).
        module_level: Set[str] = set()
        import builtins
        builtin_names = set(dir(builtins))
        builtin_names.update({"__file__", "__name__"})

        for node in ast.walk(self.tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                module_level.add(node.name)
            elif isinstance(node, ast.ClassDef):
                module_level.add(node.name)
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        module_level.add(alias.asname if alias.asname else alias.name.split(".")[0])
                else:
                    for alias in node.names:
                        module_level.add(alias.asname if alias.asname else alias.name)
            elif isinstance(node, ast.Assign):
                # Only top-level assignments count.
                # ast.walk visits nested assigns too; skip those inside functions.
                # We approximate by checking if the assign is directly in the module body.
                pass
        # Top-level assigns from module body.
        for stmt in self.tree.body:
            if isinstance(stmt, ast.Assign):
                for target in stmt.targets:
                    if isinstance(target, ast.Name):
                        module_level.add(target.id)

        for func_node in ast.walk(self.tree):
            if not isinstance(func_node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue

            # Collect locally defined names (parameters + assignments in body).
            defined: Set[str] = set()
            for arg in func_node.args.args:
                defined.add(arg.arg)
            if func_node.args.vararg:
                defined.add(func_node.args.vararg.arg)
            if func_node.args.kwarg:
                defined.add(func_node.args.kwarg.arg)

            # Collect names assigned in the function body (approximation).
            class AssignCollector(ast.NodeVisitor):
                def __init__(self):
                    self.assigned = set()

                def visit_Assign(self, node):
                    for target in node.targets:
                        if isinstance(target, ast.Name):
                            self.assigned.add(target.id)
                    # Don't descend into nested functions/classes.
                def visit_FunctionDef(self, node):
                    pass
                def visit_AsyncFunctionDef(self, node):
                    pass
                def visit_ClassDef(self, node):
                    pass

            collector = AssignCollector()
            collector.visit(func_node)
            defined.update(collector.assigned)

            # Add module-level names, imports, and builtins.
            all_known = defined | module_level | builtin_names

            # Walk the body for uses of undefined names.
            class UndefVisitor(ast.NodeVisitor):
                def __init__(self, analyzer, known, func_name):
                    self.analyzer = analyzer
                    self.known = known
                    self.func_name = func_name

                def visit_Name(self, node):
                    if isinstance(node.ctx, ast.Load):
                        name = node.id
                        if name not in self.known and not name.startswith("__"):
                            self.analyzer.diagnostics.append(Diagnostic(
                                rule_id="PY001",
                                message=(
                                    f"Possibly undefined variable: '{name}' used in "
                                    f"'{self.func_name}' but not defined as a "
                                    f"parameter, local variable, import, or "
                                    f"module-level definition"
                                ),
                                severity=Severity.ERROR,
                                category="correctness",
                                location=Location(
                                    path="",
                                    line=node.lineno,
                                ),
                                confidence=0.7,
                                tags={"undefined", "cross_function"},
                            ))
                    self.generic_visit(node)

                # Don't descend into nested functions/classes.
                def visit_FunctionDef(self, node):
                    pass
                def visit_AsyncFunctionDef(self, node):
                    pass
                def visit_ClassDef(self, node):
                    pass

            visitor = UndefVisitor(self, all_known, func_node.name)
            visitor.visit(func_node)

    # -- unused parameters -------------------------------------------------

    def _check_unused_parameters(self) -> None:
        """Detect function parameters that are never used in the body."""
        for node in ast.walk(self.tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue

            param_names = {arg.arg for arg in node.args.args}
            if node.args.vararg:
                param_names.add(node.args.vararg.arg)
            if node.args.kwarg:
                param_names.add(node.args.kwarg.arg)

            used: Set[str] = set()

            class UseVisitor(ast.NodeVisitor):
                def __init__(self, param_names):
                    self.param_names = param_names
                    self.used = set()

                def visit_Name(self, n):
                    if isinstance(n.ctx, ast.Load) and n.id in self.param_names:
                        self.used.add(n.id)
                    self.generic_visit(n)

                def visit_FunctionDef(self, n):
                    for stmt in n.body:
                        self.visit(stmt)

                def visit_AsyncFunctionDef(self, n):
                    for stmt in n.body:
                        self.visit(stmt)

            visitor = UseVisitor(param_names)
            for stmt in node.body:
                visitor.visit(stmt)

            unused = param_names - visitor.used
            # Don't flag `self` or `cls` as unused.
            unused -= {"self", "cls"}
            if unused:
                self.summaries[node.name].unused_params = unused
                self.diagnostics.append(Diagnostic(
                    rule_id="PY002",
                    message=(
                        f"Unused parameter(s) in '{node.name}': "
                        + ", ".join(sorted(unused))
                    ),
                    severity=Severity.INFO,
                    category="maintainability",
                    location=Location(path="", line=node.lineno),
                    confidence=0.9,
                    tags={"unused_parameter"},
                ))

    # -- taint sink check --------------------------------------------------

    def _check_taint_sinks(self) -> None:
        """Check all sink calls for tainted arguments (second pass for
        sinks detected via function summaries)."""
        # This is already handled in _analyze_function_taint via the visitor.
        pass


def analyze_interprocedural(tree: ast.Module, cfg: Any,
                             symbol_table: Any = None) -> List[Diagnostic]:
    """Entry point for interprocedural dataflow analysis."""
    analyzer = InterproceduralAnalyzer(tree, cfg, symbol_table)
    return analyzer.run()
