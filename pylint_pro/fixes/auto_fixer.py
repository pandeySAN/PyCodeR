"""Safe auto-fixing for PyCodeR.

Provides AST-based code transformations that can be previewed before
application.  All fixes are:

* **Previewable** -- generate a unified diff before applying.
* **Reversible** -- the original source is preserved until the user confirms.
* **Conservative** -- only unambiguous fixes are applied automatically;
  anything requiring developer judgment is reported as a suggestion only.

Supported fix types:
* Remove unused imports.
* Remove unused local variables (when safe).
* Add None checks before potential None dereferences (suggestion only).
* Replace string concatenation in SQL queries with parameterized queries (suggestion only).
"""

from __future__ import annotations

import ast
import difflib
from dataclasses import dataclass, field
from typing import List, Optional, Dict, Any, Set, Tuple

try:
    import astor  # type: ignore
    _HAS_ASTOR = True
except ImportError:  # pragma: no cover
    _HAS_ASTOR = False


@dataclass
class Fix:
    """A proposed code fix."""

    fix_id: str
    type: str  # e.g. 'remove_import', 'remove_variable', 'add_none_check'
    message: str
    original: Optional[str] = None      # original source snippet
    replacement: Optional[str] = None   # replacement source snippet
    lineno: int = -1
    confidence: float = 1.0
    safe: bool = True                   # False = requires developer judgment
    applied: bool = False
    skipped: bool = False               # True if the fix was not applied
    skip_reason: Optional[str] = None   # Why the fix was skipped, if any


@dataclass
class FixResult:
    """Result of an auto-fix run."""

    fixes: List[Fix] = field(default_factory=list)
    original_source: str = ""
    fixed_source: str = ""
    applied: bool = False

    @property
    def applied_fixes(self) -> List[Fix]:
        return [f for f in self.fixes if f.applied and not f.skipped]

    @property
    def skipped_fixes(self) -> List[Fix]:
        return [f for f in self.fixes if f.skipped]

    @property
    def applied_count(self) -> int:
        return len(self.applied_fixes)

    @property
    def skipped_count(self) -> int:
        return len(self.skipped_fixes)

    def unified_diff(self, filename: str = "<source>") -> str:
        """Return a unified diff of original -> fixed source."""
        orig_lines = self.original_source.splitlines(keepends=True)
        fixed_lines = self.fixed_source.splitlines(keepends=True)
        diff = difflib.unified_diff(
            orig_lines, fixed_lines,
            fromfile=filename,
            tofile=filename + ".fixed",
        )
        return "".join(diff)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "fixes": [
                {
                    "fix_id": f.fix_id,
                    "type": f.type,
                    "message": f.message,
                    "lineno": f.lineno,
                    "confidence": f.confidence,
                    "safe": f.safe,
                    "applied": f.applied,
                    "skipped": f.skipped,
                    "skip_reason": f.skip_reason,
                }
                for f in self.fixes
            ],
            "applied": self.applied,
            "applied_count": self.applied_count,
            "skipped_count": self.skipped_count,
            "diff": self.unified_diff(),
        }


class AutoFixer:
    """AST-based auto-fixer that produces previewable unified diffs."""

    def __init__(self, tree: ast.Module, source_code: str, issues: List[Dict[str, Any]]):
        self.tree = tree
        self.source = source_code
        self.issues = issues
        self.fixes: List[Fix] = []
        self._removed_lines: Set[int] = set()
        self._removed_vars: Set[str] = set()

    # ------------------------------------------------------------------
    # Entry point
    # ------------------------------------------------------------------

    def apply_fixes(self, dry_run: bool = True) -> FixResult:
        """Analyze issues and propose fixes.

        If ``dry_run`` is True (default), no source is modified; the result
        contains a unified diff that can be previewed.  If False, the fixes
        are applied to the AST and source is regenerated.
        """
        self.fixes = []
        self._removed_lines = set()
        self._removed_vars = set()

        self._fix_unused_imports()
        self._fix_unused_variables()
        self._suggest_none_checks()
        self._suggest_parameterized_queries()

        # Resolve conflicts between fixes (e.g. two fixes touching the same
        # line).  Keep the highest-confidence fix and skip the rest so that
        # destructive or overlapping transformations are never applied.
        self._resolve_conflicts()

        # Mark non-skipped fixes as applied (only when not a dry run).
        if not dry_run:
            for fix in self.fixes:
                if not fix.skipped:
                    fix.applied = True

        # Rebuild the set of lines to remove from only the non-skipped fixes.
        # (Applies to both dry-run previews and real applications.)
        self._removed_lines = {
            f.lineno for f in self.fixes if not f.skipped and f.lineno >= 0
        }

        # Always compute what the fixed source would look like (needed for
        # the diff preview), but only mark as applied when not dry_run.
        would_be_source = self._apply_to_source() if self.fixes else self.source

        result = FixResult(
            fixes=self.fixes,
            original_source=self.source,
            fixed_source=would_be_source,
            applied=(not dry_run)
            and sum(1 for f in self.fixes if f.applied and not f.skipped) > 0,
        )

        return result

    def _resolve_conflicts(self) -> None:
        """Mark lower-confidence fixes that overlap with a higher-confidence
        fix on the same line as skipped."""
        # Group fixes by line.
        by_line: Dict[int, List[Fix]] = {}
        for fix in self.fixes:
            if fix.lineno < 0:
                continue
            by_line.setdefault(fix.lineno, []).append(fix)

        for lineno, fixes in by_line.items():
            if len(fixes) <= 1:
                continue
            # Keep the highest-confidence fix; skip the rest.
            best = max(fixes, key=lambda f: f.confidence)
            for fix in fixes:
                if fix is best:
                    continue
                fix.skipped = True
                fix.skip_reason = (
                    f"conflicts with higher-confidence fix '{best.fix_id}' "
                    f"at line {best.lineno}"
                )

    # ------------------------------------------------------------------
    # Individual fixes
    # ------------------------------------------------------------------

    def _fix_unused_imports(self) -> None:
        """Remove unused imports (safe, unambiguous)."""
        unused = [i for i in self.issues if i.get("type") in ("unused_import",) or i.get("rule_id") == "PY004"]
        seen: Set[int] = set()
        for issue in unused:
            lineno = issue.get("lineno", -1)
            if lineno in seen:
                continue
            seen.add(lineno)
            # Find the import node at this line.
            node = self._find_node_at_line(ast.Import, lineno) or self._find_node_at_line(ast.ImportFrom, lineno)
            if node is None:
                continue
            original = ast.get_source_segment(self.source, node) or ""
            self.fixes.append(Fix(
                fix_id=f"remove_import_{lineno}",
                type="remove_import",
                message=f"Remove unused import at line {lineno}",
                original=original,
                replacement="",
                lineno=lineno,
                confidence=0.95,
                safe=True,
            ))
            self._removed_lines.add(lineno)

    def _fix_unused_variables(self) -> None:
        """Remove unused local variable assignments (safe when the variable
        is never read and the assignment has no side effects)."""
        unused = [i for i in self.issues if i.get("type") in ("unused_variable",) or i.get("rule_id") == "PY002"]
        for issue in unused:
            name = issue.get("name", "")
            lineno = issue.get("lineno", -1)
            if not name or lineno < 0:
                continue
            node = self._find_unused_assign(name, lineno)
            if node is None:
                continue
            # Only remove if the assignment target is solely this variable
            # and it has no side effects (no function calls in the value).
            if isinstance(node, ast.Assign):
                if len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                    if not self._has_side_effects(node.value):
                        original = ast.get_source_segment(self.source, node) or ""
                        self.fixes.append(Fix(
                            fix_id=f"remove_var_{lineno}",
                            type="remove_variable",
                            message=f"Remove unused variable '{name}' at line {lineno}",
                            original=original,
                            replacement="",
                            lineno=lineno,
                            confidence=0.85,
                            safe=True,
                        ))
                        self._removed_vars.add(name)
                        self._removed_lines.add(lineno)

    def _suggest_none_checks(self) -> None:
        """Suggest adding None checks before potential None dereferences
        (not auto-applied; requires developer judgment)."""
        for issue in self.issues:
            if issue.get("type") in ("possible_none_dereference", "none_type_error") or issue.get("rule_id") == "TYPE001":
                var_name = self._extract_var_name(issue.get("message", ""))
                self.fixes.append(Fix(
                    fix_id=f"none_check_{issue.get('lineno', -1)}",
                    type="add_none_check",
                    message=(
                        f"Add a None check before using '{var_name}': "
                        f"if {var_name} is not None: ..."
                    ),
                    lineno=issue.get("lineno", -1),
                    confidence=issue.get("confidence", 0.8),
                    safe=False,  # requires developer judgment
                ))

    @staticmethod
    def _extract_var_name(message: str) -> str:
        """Extract variable name from a None-dereference message."""
        import re
        m = re.search(r"on '(\w+)'", message)
        if m:
            return m.group(1)
        m = re.search(r"'(\w+)' which may be None", message)
        if m:
            return m.group(1)
        return "variable"

    def _suggest_parameterized_queries(self) -> None:
        """Suggest replacing SQL string concatenation with parameterized
        queries (not auto-applied; requires developer judgment)."""
        for issue in self.issues:
            if issue.get("type") == "sql_injection" or issue.get("rule_id") in ("SEC001",):
                self.fixes.append(Fix(
                    fix_id=f"param_query_{issue.get('lineno', -1)}",
                    type="parameterized_query",
                    message=(
                        "Use parameterized query instead of string concatenation: "
                        "cursor.execute('SELECT ... WHERE name = %s', (user_input,))"
                    ),
                    lineno=issue.get("lineno", -1),
                    confidence=0.9,
                    safe=False,  # requires developer judgment
                ))

    # ------------------------------------------------------------------
    # Source transformation
    # ------------------------------------------------------------------

    def _apply_to_source(self) -> str:
        """Apply all safe fixes to the source and return the new source."""
        # Remove lines marked for removal.
        lines = self.source.splitlines(keepends=True)
        kept = [
            line for i, line in enumerate(lines, start=1)
            if i not in self._removed_lines
        ]
        source = "".join(kept)

        # Re-parse and use AST transformer for deeper fixes if needed.
        try:
            tree = ast.parse(source)
        except SyntaxError:
            return source

        transformer = _FixTransformer(self._removed_vars)
        new_tree = transformer.visit(tree)
        ast.fix_missing_locations(new_tree)

        if _HAS_ASTOR:
            return astor.to_source(new_tree)
        if hasattr(ast, "unparse"):
            return ast.unparse(new_tree)
        return source

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _find_node_at_line(self, nodetype: type, lineno: int) -> Optional[ast.AST]:
        for node in ast.walk(self.tree):
            if isinstance(node, nodetype) and getattr(node, "lineno", -1) == lineno:
                return node
        return None

    def _find_unused_assign(self, name: str, lineno: int) -> Optional[ast.Assign]:
        for node in ast.walk(self.tree):
            if isinstance(node, ast.Assign) and getattr(node, "lineno", -1) == lineno:
                for target in node.targets:
                    if isinstance(target, ast.Name) and target.id == name:
                        return node
        return None

    def _has_side_effects(self, expr: ast.AST) -> bool:
        """Return True if an expression may have side effects."""
        if isinstance(expr, ast.Call):
            return True
        if isinstance(expr, ast.Await):
            return True
        return False


class _FixTransformer(ast.NodeTransformer):
    """Removes unused variable assignments from the AST."""

    def __init__(self, removed_vars: Set[str]):
        self.removed_vars = removed_vars

    def visit_Assign(self, node: ast.Assign):
        # Remove assignments where all targets are unused variables.
        new_targets = []
        keep = False
        for target in node.targets:
            if isinstance(target, ast.Name) and target.id in self.removed_vars:
                continue  # drop this target
            new_targets.append(target)
            keep = True
        if not new_targets:
            return None
        node.targets = new_targets
        return self.generic_visit(node)


def apply_auto_fixes(tree, source_code, issues, dry_run=True):
    """Convenience function: run auto-fixer and return FixResult."""
    fixer = AutoFixer(tree, source_code, issues)
    return fixer.apply_fixes(dry_run=dry_run)
