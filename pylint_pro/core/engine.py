"""Analysis engine that bridges the rule registry with detectors.

The engine is the single entry point for running analysis.  It:

1. Parses source files into AST + CFG + symbol table.
2. Looks up enabled rules from the :class:`RuleRegistry`.
3. Dispatches each enabled rule to the appropriate detector.
4. Collects results into a :class:`DiagnosticCollection`.

Detectors are free to return either legacy dicts or :class:`Diagnostic`
objects; the engine normalizes them.  This keeps the engine independent of any
particular detector implementation and makes it easy to add new rules without
touching the CLI.
"""

from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Optional, Callable, Any
import fnmatch

from ..parser.ast_parser import ASTParser
from ..parser.symbol_table import build_symbol_table
from ..cfg.cfg_builder import build_cfg
from ..analysis.dataflow import analyze_dataflow
from ..analysis.liveness import analyze_liveness
from ..analysis.reaching_defs import ReachingDefinitions
from ..analysis.cross_file import analyze_cross_file
from ..analysis.call_graph import build_call_graph
from ..analysis.interprocedural import analyze_interprocedural

from ..detectors.unused_vars import detect_unused_vars
from ..detectors.dead_code import detect_dead_code, InfiniteLoopDetector
from ..detectors.type_checker import check_types
from ..detectors.security import scan_security
from ..detectors.complexity import analyze_complexity

from ..core.diagnostics import Diagnostic, DiagnosticCollection, Location, Severity
from ..core.rule_registry import RuleRegistry, build_default_registry


# Directory names that are never analyzed.  Matching is done on exact
# directory names relative to the analysis root (see should_skip_path), not
# on the absolute path, so e.g. ``environment_tools/a.py`` or a project living
# under ``/home/me/build/`` is not skipped just because it contains "env" or
# "build".
SKIP_DIRS = {
    "__pycache__", ".git", ".venv", "venv", "env", ".tox",
    "build", "dist", ".eggs", "node_modules",
}


def should_skip_path(filepath: Path, root: Path) -> bool:
    """Return True if ``filepath`` lives under a skipped directory of ``root``.

    Matches exact directory names of ``filepath`` relative to ``root``,
    plus the glob pattern ``*.egg-info``.  The analysis root itself is never
    skipped, even if its own name is in the skip list.
    """
    try:
        rel = filepath.relative_to(root)
    except ValueError:
        rel = filepath
    # Directory components only; the last part is the file name itself.
    parts = rel.parts[:-1] if len(rel.parts) > 1 else ()
    for part in parts:
        if part in SKIP_DIRS or fnmatch.fnmatch(part, "*.egg-info"):
            return True
    return False


def _dict_to_diagnostic(d: Dict[str, Any], default_file: str = "") -> Diagnostic:
    """Normalize a legacy dict issue into a :class:`Diagnostic`."""
    return Diagnostic(
        rule_id=d.get("rule_id", d.get("type", "unknown")),
        message=d.get("message", ""),
        severity=d.get("severity", Severity.WARNING),
        category=d.get("category", "general"),
        location=Location(
            path=d.get("file", default_file),
            line=d.get("lineno", -1),
            column=d.get("column", 0),
        ),
        evidence=d.get("evidence"),
        fix=d.get("fix"),
        tags=set(d.get("tags", [])),
        confidence=d.get("confidence", 1.0),
    )


class AnalysisEngine:
    """Core analysis engine backed by a rule registry."""

    # Map legacy rule-name strings (used by the CLI --enable/--disable flags)
    # to the canonical rule ids in the registry.
    LEGACY_RULE_NAMES = {
        "unused_vars": "PY002",
        "dead_code": "PY003",
        "infinite_loop": "PY007",
        "type_check": "TYPE001",
        "security": "SEC001",
        "complexity": "PERF001",
        "undefined_vars": "PY001",
        "cross_file": "PY004",
    }

    # Reverse mapping: rule id -> detector function name.
    RULE_DETECTORS: Dict[str, str] = {
        "PY001": "undefined_vars",
        "PY002": "unused_vars",
        "PY003": "dead_code",
        "PY004": "cross_file",
        "PY005": "unused_vars",
        "PY006": "type_check",
        "PY007": "infinite_loop",
        "TYPE001": "type_check",
        "TYPE002": "type_check",
        "TYPE003": "type_check",
        "SEC001": "security",
        "SEC002": "security",
        "SEC003": "security",
        "SEC004": "security",
        "SEC005": "security",
        "SEC006": "security",
        "SEC007": "security",
        "SEC008": "security",
        "SEC009": "security",
        "PERF001": "complexity",
        "PERF002": "complexity",
        "PERF003": "complexity",
    }

    def __init__(
        self,
        registry: Optional[RuleRegistry] = None,
        use_cache: bool = True,
        cache_dir: str = ".pycoder-cache",
    ) -> None:
        self.registry = registry or build_default_registry()
        self.use_cache = use_cache
        self.cache_dir = cache_dir
        self._detector_cache: Dict[str, Any] = {}

    # ------------------------------------------------------------------
    # Rule management
    # ------------------------------------------------------------------

    def enabled_rule_ids(self) -> List[str]:
        """Return the ids of all enabled rules."""
        return [r.rule_id for r in self.registry.enabled()]

    def is_enabled(self, rule_id: str) -> bool:
        return self.registry.is_enabled(rule_id)

    def enable(self, rule_id: str) -> bool:
        return self.registry.set_enabled(rule_id, True)

    def disable(self, rule_id: str) -> bool:
        return self.registry.set_enabled(rule_id, False)

    def parse_rule_spec(self, spec: Optional[str]) -> List[str]:
        """Parse a comma-separated rule spec into a list of rule ids.

        Accepts both legacy names (e.g. ``security``) and canonical ids
        (e.g. ``SEC001``).
        """
        if not spec:
            return []
        ids: List[str] = []
        for token in spec.split(","):
            token = token.strip()
            if not token:
                continue
            # Resolve legacy name to canonical id if needed.
            canonical = self.LEGACY_RULE_NAMES.get(token, token)
            ids.append(canonical)
        return ids

    # ------------------------------------------------------------------
    # Per-file analysis
    # ------------------------------------------------------------------

    def analyze_file(self, filepath: str) -> DiagnosticCollection:
        """Analyze a single file and return its diagnostics."""
        from ..cache import AnalysisCache

        collection = DiagnosticCollection()

        cache = AnalysisCache(cache_dir=self.cache_dir) if self.use_cache else None

        # Try cache first.
        if cache and cache.is_cached(filepath):
            cached = cache.get(filepath)
            if cached is not None:
                for item in cached:
                    if isinstance(item, Diagnostic):
                        collection.add(item)
                    elif isinstance(item, dict):
                        collection.add(_dict_to_diagnostic(item, default_file=filepath))
                return collection

        # Parse.
        parser = None
        tree = None
        try:
            with open(filepath, "r", encoding="utf-8") as f:
                source = f.read()
        except UnicodeDecodeError:
            with open(filepath, "r", encoding="latin-1") as f:
                source = f.read()
        except IOError as e:
            collection.add(Diagnostic(
                rule_id="PY999",
                message=f"Error reading file {filepath}: {e}",
                severity=Severity.ERROR,
                category="correctness",
                location=Location(path=filepath, line=1),
            ))
            return collection

        parser = ASTParser(source)
        tree = parser.parse()
        if tree is None:
            collection.add(Diagnostic(
                rule_id="PY999",
                message=f"Failed to parse {filepath}",
                severity=Severity.ERROR,
                category="correctness",
                location=Location(path=filepath, line=1),
            ))
            return collection

        # Build auxiliary analyses.
        symbol_table = build_symbol_table(tree)
        cfg = build_cfg(tree)
        dataflow = analyze_dataflow(cfg)
        reaching = ReachingDefinitions(cfg, tree)
        reaching.analyze()

        # Run interprocedural analysis if any security rule is enabled.
        # This provides taint tracking for SEC001/SEC002 etc.
        interprocedural_diagnostics = []
        security_enabled = any(
            r.rule_id.startswith("SEC") for r in self.registry.enabled()
        )
        if security_enabled:
            try:
                interprocedural_diagnostics = analyze_interprocedural(
                    tree, cfg, symbol_table
                )
            except Exception:  # pragma: no cover
                interprocedural_diagnostics = []

        context = {
            "filepath": filepath,
            "source": source,
            "tree": tree,
            "symbol_table": symbol_table,
            "cfg": cfg,
            "dataflow": dataflow,
            "reaching": reaching,
            "interprocedural": interprocedural_diagnostics,
        }

        # Group enabled rules by detector function so each detector runs once.
        detector_rules: Dict[str, List[Any]] = {}
        for rule in self.registry.enabled():
            detector_name = self.RULE_DETECTORS.get(rule.rule_id)
            if detector_name is None:
                continue
            detector_rules.setdefault(detector_name, []).append(rule)

        # Run each detector once, then assign results to the matching rules.
        detector_results: Dict[str, List[Any]] = {}
        for detector_name, rules_for_detector in detector_rules.items():
            try:
                detector_results[detector_name] = self._run_detector(
                    detector_name, context, rules_for_detector[0]
                )
            except Exception as exc:  # pragma: no cover
                detector_results[detector_name] = []
                for rule in rules_for_detector:
                    collection.add(Diagnostic(
                        rule_id=rule.rule_id,
                        message=f"Detector error: {exc}",
                        severity=Severity.ERROR,
                        category=rule.category,
                        location=Location(path=filepath, line=1),
                    ))

        # Assign detector results to rules.  Each result keeps its own
        # rule_id (set by the detector); if it lacks one, we fall back to the
        # first enabled rule for that detector.  Results are de-duplicated so
        # the same underlying issue reported by two detectors is reported
        # once.  Unused imports are de-duplicated by lineno alone (the message
        # wording differs between the ``unused_vars`` and ``cross_file``
        # detectors), keeping PY004 (cross_file) which is the more accurate,
        # project-wide check.
        seen_result_keys: Dict[tuple, Dict[str, Any]] = {}
        for detector_name, results in detector_results.items():
            rules_for_detector = detector_rules[detector_name]
            fallback_rule = rules_for_detector[0]
            for result in results:
                # Determine the rule id for this result.
                if isinstance(result, Diagnostic):
                    rule_id = result.rule_id or fallback_rule.rule_id
                    lineno = result.location.line if result.location else -1
                    message = result.message
                    result_type = None
                elif isinstance(result, dict):
                    rule_id = result.get("rule_id") or result.get("type") or fallback_rule.rule_id
                    lineno = result.get("lineno", -1)
                    message = result.get("message", "")
                    result_type = result.get("type")
                else:
                    continue

                # Unused imports: dedup by lineno only since the two detectors
                # word the message differently.  All other issues: dedup by
                # (lineno, message).
                if result_type == "unused_import" or rule_id == "unused_import":
                    dedup_key = (lineno, "__unused_import__")
                else:
                    dedup_key = (lineno, message)

                effective_rule_id = (
                    result.get("rule_id") if isinstance(result, dict)
                    else (result.rule_id or fallback_rule.rule_id)
                ) or fallback_rule.rule_id

                existing = seen_result_keys.get(dedup_key)
                if existing is not None:
                    # Keep PY004 (cross_file) over other rule_ids for the same
                    # issue; otherwise keep the first occurrence.
                    if effective_rule_id == "PY004" and existing["effective_rule_id"] != "PY004":
                        seen_result_keys[dedup_key] = {
                            "rule_id": rule_id,
                            "effective_rule_id": effective_rule_id,
                            "result": result,
                            "fallback_rule": fallback_rule,
                        }
                    continue
                seen_result_keys[dedup_key] = {
                    "rule_id": rule_id,
                    "effective_rule_id": effective_rule_id,
                    "result": result,
                    "fallback_rule": fallback_rule,
                }

        for key, entry in seen_result_keys.items():
            rule_id = entry["rule_id"]
            result = entry["result"]
            fallback_rule = entry["fallback_rule"]
            if isinstance(result, Diagnostic):
                if not result.rule_id:
                    result.rule_id = fallback_rule.rule_id
                    result.category = fallback_rule.category
                    result.severity = fallback_rule.severity
                collection.add(result)
            elif isinstance(result, dict):
                if not result.get("rule_id"):
                    result["rule_id"] = fallback_rule.rule_id
                    result["category"] = fallback_rule.category
                    result["severity"] = fallback_rule.severity
                collection.add(_dict_to_diagnostic(result, default_file=filepath))

        # Cache results.
        if cache:
            cache.set(filepath, collection.to_dicts())

        return collection

    def _run_detector(
        self,
        name: str,
        context: Dict[str, Any],
        rule: Any,
    ) -> List[Any]:
        """Run a single detector by name and return its raw results."""
        tree = context["tree"]
        source = context["source"]
        cfg = context["cfg"]
        symbol_table = context["symbol_table"]
        reaching = context["reaching"]

        if name == "unused_vars":
            return detect_unused_vars(symbol_table, cfg, tree)
        if name == "dead_code":
            return detect_dead_code(cfg, tree)
        if name == "infinite_loop":
            return InfiniteLoopDetector(tree).detect()
        if name == "type_check":
            return check_types(tree)
        if name == "security":
            # Pattern-based security results.
            results = list(scan_security(tree, source))
            # Append interprocedural taint results (they carry their own
            # SEC rule IDs from the interprocedural analyzer).
            for d in context.get("interprocedural", []):
                if d.category == "security":
                    results.append(d.to_dict())
            return results
        if name == "complexity":
            return analyze_complexity(tree)
        if name == "undefined_vars":
            results = []
            undefined = reaching.find_undefined_uses()
            possibly_undefined = reaching.find_possibly_undefined_uses()
            seen = set()
            for undef in undefined + possibly_undefined:
                key = (undef["var"], undef.get("lineno", -1))
                if key in seen:
                    continue
                seen.add(key)
                results.append(undef)
            return results
        if name == "cross_file":
            files = context.get("_cross_file_files", [context["filepath"]])
            return analyze_cross_file(files)
        return []

    # ------------------------------------------------------------------
    # Project analysis
    # ------------------------------------------------------------------

    def analyze_project(self, path: str) -> Dict[str, DiagnosticCollection]:
        """Analyze all Python files under ``path`` (file or directory)."""
        root = Path(path)
        if root.is_file():
            files = [str(root)]
        else:
            files = [
                str(f) for f in root.rglob("*.py")
                if not self._should_skip(f, root)
            ]

        if not files:
            return {}

        # Run cross-file analysis once over the whole project.
        cross_results = analyze_cross_file(files)
        cross_by_file: Dict[str, List[Any]] = {}
        for issue in cross_results:
            file_path = issue.pop("file", None) if isinstance(issue, dict) else None
            if file_path:
                cross_by_file.setdefault(file_path, []).append(issue)

        results: Dict[str, DiagnosticCollection] = {}
        for filepath in files:
            collection = self.analyze_file(filepath)
            # Inject cross-file issues for this file.
            for issue in cross_by_file.get(filepath, []):
                if isinstance(issue, Diagnostic):
                    collection.add(issue)
                elif isinstance(issue, dict):
                    collection.add(_dict_to_diagnostic(issue, default_file=filepath))
            results[filepath] = collection

        return results

    def _should_skip(self, filepath: Path, root: Path) -> bool:
        """Check if file should be skipped (exact directory names vs root)."""
        return should_skip_path(filepath, root)
