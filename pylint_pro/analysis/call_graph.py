"""Call graph generation for PyCodeR.

Builds a directed graph of function call relationships from the AST.  Each
node is a function (identified by its qualified name), and each edge
``caller -> callee`` represents a possible call.  The call graph is the
foundation for interprocedural dataflow analysis, taint tracking, and
unused-function detection.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Set, Optional
import ast


@dataclass
class CallEdge:
    """A call edge from caller to callee."""

    caller: str          # qualified name of the calling function
    callee: str          # qualified name of the called function
    lineno: int          # line of the call site
    column: int = 0
    is_direct: bool = True   # True for `foo()`, False for `obj.method()` or `getattr()`


@dataclass
class CallGraph:
    """A directed call graph.

    Attributes:
        nodes: set of function qualified names.
        edges: list of :class:`CallEdge`.
        callers: callee -> set of callers.
        callees: caller -> set of callees.
    """

    nodes: Set[str] = field(default_factory=set)
    edges: List[CallEdge] = field(default_factory=list)
    callers: Dict[str, Set[str]] = field(default_factory=dict)
    callees: Dict[str, Set[str]] = field(default_factory=dict)

    def add_edge(self, caller: str, callee: str, lineno: int,
                 column: int = 0, is_direct: bool = True) -> None:
        self.nodes.add(caller)
        self.nodes.add(callee)
        edge = CallEdge(caller, callee, lineno, column, is_direct)
        self.edges.append(edge)
        self.callees.setdefault(caller, set()).add(callee)
        self.callers.setdefault(callee, set()).add(caller)

    def get_callees(self, caller: str) -> Set[str]:
        return self.callees.get(caller, set())

    def get_callers(self, callee: str) -> Set[str]:
        return self.callers.get(callee, set())

    def has_cycle(self) -> bool:
        """Detect whether the call graph contains a cycle (recursion)."""
        WHITE, GRAY, BLACK = 0, 1, 2
        color: Dict[str, int] = {n: WHITE for n in self.nodes}

        def dfs(node: str) -> bool:
            color[node] = GRAY
            for succ in self.get_callees(node):
                if color.get(succ, WHITE) == GRAY:
                    return True
                if color.get(succ, WHITE) == WHITE and dfs(succ):
                    return True
            color[node] = BLACK
            return False

        for node in self.nodes:
            if color[node] == WHITE:
                if dfs(node):
                    return True
        return False

    def reachable_from(self, start: str) -> Set[str]:
        """Return all functions reachable from ``start`` (transitively)."""
        seen: Set[str] = set()
        stack = [start]
        while stack:
            node = stack.pop()
            if node in seen:
                continue
            seen.add(node)
            stack.extend(self.get_callees(node) - seen)
        return seen

    def to_dict(self) -> Dict:
        return {
            "nodes": sorted(self.nodes),
            "edges": [
                {
                    "caller": e.caller,
                    "callee": e.callee,
                    "lineno": e.lineno,
                    "column": e.column,
                    "is_direct": e.is_direct,
                }
                for e in self.edges
            ],
        }


def _qualify(name: str, prefix: Optional[str]) -> str:
    """Build a qualified name: ``prefix.name`` or just ``name`` at module level."""
    if prefix:
        return f"{prefix}.{name}"
    return name


class CallGraphBuilder(ast.NodeVisitor):
    """Walks the AST and builds a :class:`CallGraph`."""

    def __init__(self) -> None:
        self.graph = CallGraph()
        self._stack: List[str] = []  # enclosing function qualified names
        self._function_defs: Set[str] = set()

    @property
    def defined_functions(self) -> Set[str]:
        return set(self._function_defs)

    # -- traversal --------------------------------------------------------

    def visit_Module(self, node: ast.Module) -> None:
        for stmt in node.body:
            self.visit(stmt)

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._visit_function(node, None)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._visit_function(node, None)

    def _visit_function(self, node, parent_prefix: Optional[str]) -> None:
        qname = _qualify(node.name, parent_prefix)
        self.graph.nodes.add(qname)
        self._function_defs.add(qname)

        old_stack = list(self._stack)
        self._stack.append(qname)

        # Visit the body with this function as the enclosing context.
        for stmt in node.body:
            self.visit(stmt)

        self._stack = old_stack

        # Recurse into nested functions/classes.
        for stmt in node.body:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                self._visit_function(stmt, qname)
            elif isinstance(stmt, ast.ClassDef):
                self._visit_class(stmt, qname)

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self._visit_class(node, None)

    def _visit_class(self, node: ast.ClassDef, parent_prefix: Optional[str]) -> None:
        qname = _qualify(node.name, parent_prefix)
        self.graph.nodes.add(qname)

        old_stack = list(self._stack)
        self._stack.append(qname)

        for stmt in node.body:
            self.visit(stmt)

        self._stack = old_stack

        for stmt in node.body:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                self._visit_function(stmt, qname)
            elif isinstance(stmt, ast.ClassDef):
                self._visit_class(stmt, qname)

    def visit_Call(self, node: ast.Call) -> None:
        callee = self._resolve_callee(node.func)
        if callee:
            current = self._stack[-1] if self._stack else None
            is_direct = isinstance(node.func, ast.Name)
            self.graph.add_edge(
                current or "<module>",
                callee,
                getattr(node, "lineno", -1),
                getattr(node, "col_offset", 0),
                is_direct,
            )
        self.generic_visit(node)

    # -- callee resolution -------------------------------------------------

    def _resolve_callee(self, func: ast.AST) -> Optional[str]:
        """Resolve the callee of a call expression to a qualified name.

        The callee is the *target* function name, not qualified by the caller.
        For ``foo()`` this is just ``foo``.  For ``obj.method()`` this is
        ``obj.method`` (an indirect call we cannot statically resolve).
        """
        if isinstance(func, ast.Name):
            return func.id
        if isinstance(func, ast.Attribute):
            # obj.method() - we can't statically resolve the object's type,
            # so record it as an indirect call with the attribute chain.
            obj_name = self._attr_chain(func.value)
            if obj_name:
                return f"{obj_name}.{func.attr}"
            return f"<unknown>.{func.attr}"
        return None

    def _attr_chain(self, node: ast.AST) -> Optional[str]:
        """Resolve a dotted attribute chain like ``a.b.c`` to a name."""
        parts: List[str] = []
        cur: ast.AST = node
        while isinstance(cur, ast.Attribute):
            parts.append(cur.attr)
            cur = cur.value
        if isinstance(cur, ast.Name):
            parts.append(cur.id)
            return ".".join(reversed(parts))
        return None


def build_call_graph(tree: ast.Module) -> CallGraph:
    """Build a call graph from an AST module."""
    builder = CallGraphBuilder()
    builder.visit(tree)
    return builder.graph


def find_unreachable_functions(call_graph: CallGraph,
                                entry_points: Optional[Set[str]] = None,
                                defined_functions: Optional[Set[str]] = None) -> Set[str]:
    """Return functions that are not reachable from any entry point.

    If ``entry_points`` is None, module-level functions (those with no prefix)
    are treated as entry points.

    ``defined_functions`` is the set of function names defined in the source
    (as opposed to external/built-in calls).  Only defined functions are
    reported as unreachable.
    """
    if defined_functions is None:
        defined_functions = set(call_graph.nodes)
    if entry_points is None:
        entry_points = {
            n for n in defined_functions if "." not in n
        }
    reachable: Set[str] = set()
    for ep in entry_points:
        reachable.update(call_graph.reachable_from(ep))
    unreachable = defined_functions - reachable - set(entry_points)
    return unreachable


__all__ = [
    "CallEdge",
    "CallGraph",
    "CallGraphBuilder",
    "build_call_graph",
    "find_unreachable_functions",
]
