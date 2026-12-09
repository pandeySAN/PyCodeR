"""Type checker for PyCodeR.

Uses the CFG-aware, branch-sensitive type inference engine in
``src/analysis/type_inference.py`` to detect:

* Possible ``None`` dereferences (TYPE001)
* Type mismatches in operations (TYPE002)
* Missing return type annotations (TYPE003)
* Argument count mismatches (PY006)

Returns legacy dict-format issues for backward compatibility with the CLI.
"""

from __future__ import annotations

import ast
from typing import List, Dict, Any

from ..parser.ast_parser import ASTParser
from ..cfg.cfg_builder import build_cfg
from ..analysis.type_inference import (
    infer_types,
    NoneType,
    UnknownType,
    UnionType,
    infer_expression_type,
    TypeEnvironment,
)
from ..core.diagnostics import Severity


def check_types(tree: ast.Module) -> List[Dict[str, Any]]:
    """Run type checking on an AST module.

    Builds a CFG, runs branch-sensitive type inference, and returns a list of
    issue dicts (legacy format).
    """
    issues: List[Dict[str, Any]] = []

    try:
        cfg = build_cfg(tree)
    except Exception:
        # If CFG construction fails, fall back to the legacy simple checker.
        return _legacy_check(tree)

    result = infer_types(tree, cfg)

    # Possible None dereferences.
    for error in result.type_errors:
        issues.append({
            "rule_id": error.get("rule_id", "TYPE001"),
            "type": error.get("type", "possible_none_dereference"),
            "message": error.get("message", ""),
            "severity": error.get("severity", Severity.ERROR),
            "category": error.get("category", "type"),
            "lineno": error.get("lineno", -1),
            "confidence": error.get("confidence", 0.8),
        })

    # Type mismatches (from variable type tracking).
    issues.extend(_check_type_mismatches(tree, result))

    # Missing return type annotations.
    for name, sig in result.function_signatures.items():
        if sig.return_type == UnknownType() and not _has_return_annotation(tree, name):
            issues.append({
                "rule_id": "TYPE003",
                "type": "missing_return_type",
                "message": f"Function '{name}' is missing a return type annotation",
                "severity": Severity.INFO,
                "category": "type",
                "lineno": sig.lineno,
            })

    # Argument count mismatches.
    issues.extend(_check_arg_counts(tree, result))

    return issues


def _legacy_check(tree: ast.Module) -> List[Dict[str, Any]]:
    """Fallback simple type checker when CFG is unavailable."""
    issues: List[Dict[str, Any]] = []
    type_map: Dict[str, str] = {}

    class SimpleVisitor(ast.NodeVisitor):
        def visit_Assign(self, node):
            value_type = _infer_simple_type(node.value)
            for target in node.targets:
                if isinstance(target, ast.Name):
                    type_map[target.id] = value_type
            self.generic_visit(node)

        def visit_Call(self, node):
            if isinstance(node.func, ast.Attribute):
                obj_name = _get_name(node.func.value)
                method = node.func.attr
                if obj_name in type_map and type_map[obj_name] == "NoneType":
                    if method in {"upper", "lower", "strip"}:
                        issues.append({
                            "rule_id": "TYPE001",
                            "type": "none_type_error",
                            "message": (
                                f"Calling '{method}' on potentially None object '{obj_name}'"
                            ),
                            "severity": Severity.ERROR,
                            "category": "type",
                            "lineno": node.lineno,
                        })
            self.generic_visit(node)

    SimpleVisitor().visit(tree)
    return issues


def _infer_simple_type(node: ast.AST) -> str:
    if isinstance(node, ast.Constant):
        if isinstance(node.value, str):
            return "str"
        if isinstance(node.value, int):
            return "int"
        if isinstance(node.value, float):
            return "float"
        if isinstance(node.value, bool):
            return "bool"
        if node.value is None:
            return "NoneType"
    if isinstance(node, ast.List):
        return "list"
    if isinstance(node, ast.Dict):
        return "dict"
    if isinstance(node, ast.Set):
        return "set"
    if isinstance(node, ast.Tuple):
        return "tuple"
    if isinstance(node, ast.Name):
        return type_map.get(node.id, "unknown")
    if isinstance(node, ast.Call):
        if isinstance(node.func, ast.Name):
            name = node.func.id
            if name == "str":
                return "str"
            if name == "int":
                return "int"
            if name == "list":
                return "list"
            if name == "dict":
                return "dict"
    return "unknown"


def _get_name(node: ast.AST) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    return None


type_map: Dict[str, str] = {}


def _check_type_mismatches(tree: ast.Module, result: Any) -> List[Dict[str, Any]]:
    """Check for obvious type mismatches (e.g. adding str to int)."""
    issues: List[Dict[str, Any]] = []

    class MismatchVisitor(ast.NodeVisitor):
        def visit_BinOp(self, node):
            if isinstance(node.op, ast.Add):
                left = infer_expression_type(node.left, TypeEnvironment())
                right = infer_expression_type(node.right, TypeEnvironment())
                if _types_incompatible_for_add(left, right):
                    issues.append({
                        "rule_id": "TYPE002",
                        "type": "type_mismatch",
                        "message": (
                            f"Type mismatch: cannot add {left} and {right}"
                        ),
                        "severity": Severity.WARNING,
                        "category": "type",
                        "lineno": node.lineno,
                    })
            self.generic_visit(node)

    MismatchVisitor().visit(tree)
    return issues


def _types_incompatible_for_add(left: Any, right: Any) -> bool:
    """Return True if adding left and right is likely a type error."""
    from ..analysis.type_inference import (
        IntType, FloatType, StrType, ListType, UnknownType,
    )
    if isinstance(left, UnknownType) or isinstance(right, UnknownType):
        return False
    if isinstance(left, StrType) or isinstance(right, StrType):
        return not (isinstance(left, StrType) and isinstance(right, StrType))
    if isinstance(left, ListType) and isinstance(right, ListType):
        return False
    if isinstance(left, (IntType, FloatType)) and isinstance(right, (IntType, FloatType)):
        return False
    return True


def _has_return_annotation(tree: ast.Module, func_name: str) -> bool:
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == func_name:
            return node.returns is not None
    return False


def _check_arg_counts(tree: ast.Module, result: Any) -> List[Dict[str, Any]]:
    """Check function call argument counts against definitions."""
    issues: List[Dict[str, Any]] = []

    # Build a map of function -> expected arg count.
    expected: Dict[str, int] = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            expected[node.name] = len(node.args.args)

    class CallVisitor(ast.NodeVisitor):
        def visit_Call(self, node):
            if isinstance(node.func, ast.Name):
                name = node.func.id
                if name in expected:
                    exp = expected[name]
                    act = len(node.args)
                    if exp != act:
                        issues.append({
                            "rule_id": "PY006",
                            "type": "arg_count_mismatch",
                            "message": (
                                f"Function '{name}' expects {exp} args, got {act}"
                            ),
                            "severity": Severity.ERROR,
                            "category": "correctness",
                            "lineno": node.lineno,
                        })
            self.generic_visit(node)

    CallVisitor().visit(tree)
    return issues
