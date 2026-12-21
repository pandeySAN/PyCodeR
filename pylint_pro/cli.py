"""Command-line interface for PyCodeR (a.k.a. PyLint Pro).

Provides both:

* the legacy ``pylint-pro`` flag-based interface (backwards compatible), and
* the new ``pycoder`` subcommand interface::

    pycoder scan [PATHS] [--format json|console|html|sarif] [--output FILE]
    pycoder check [PATHS]                      (scan; non-zero exit on errors)
    pycoder fix [PATHS] [--dry-run]            (preview/apply auto-fixes)
    pycoder report [PATHS] --format json|html|sarif
    pycoder rules                              (list available rules)
    pycoder cache stats|clear                  (cache statistics / clearing)
    pycoder benchmark                          (performance benchmarks)

Configuration is read from ``.pylintpro.toml`` (or ``pycoder.toml``) in the
current directory and can be overridden with CLI flags.
"""

from __future__ import annotations

import argparse
import io
import json
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional, Any

from . import __version__
from .config import Config, load_config
from .core.engine import AnalysisEngine, should_skip_path
from .core.diagnostics import Diagnostic, Severity, escape_html
from .core.rule_registry import build_default_registry
from .fixes.auto_fixer import apply_auto_fixes
from .fixes.suggestions import generate_suggestions
from .reporters.console import report_console
from .reporters.json_reporter import report_json
from .reporters.html_reporter import report_html
from .reporters.sarif_reporter import report_from_collections
from .cache import AnalysisCache, cache_stats


# ---------------------------------------------------------------------------
# Backward-compatible wrappers (legacy PyLintPro / ProjectAnalyzer API)
# ---------------------------------------------------------------------------

class PyLintPro:
    """Wrapper around AnalysisEngine preserving the legacy CLI interface."""

    def __init__(self, filepath, use_cache=True, enabled_rules=None,
                 disabled_rules=None, cache_dir: str = ".pycoder-cache",
                 config: Optional[Config] = None):
        self.filepath = filepath
        self.use_cache = use_cache
        self.cache_dir = cache_dir
        self.all_issues: List[Dict[str, Any]] = []
        self.engine = AnalysisEngine(use_cache=use_cache, cache_dir=cache_dir)

        cfg = config or Config()
        enabled_ids = self.engine.parse_rule_spec(
            ",".join(enabled_rules) if enabled_rules else
            ",".join(cfg.enable) if cfg.enable else None)
        disabled_ids = self.engine.parse_rule_spec(
            ",".join(disabled_rules) if disabled_rules else
            ",".join(cfg.disable) if cfg.disable else None)

        for rule_id in enabled_ids:
            self.engine.enable(rule_id)
        for rule_id in disabled_ids:
            self.engine.disable(rule_id)
        # Apply per-rule config from the config file.
        for rule_id, rcfg in (cfg.rules or {}).items():
            if rcfg.enabled is not None:
                self.engine.enable(rule_id) if rcfg.enabled else self.engine.disable(rule_id)
            if rcfg.severity:
                rule = self.engine.registry.get(rule_id)
                if rule is not None:
                    rule.severity = rcfg.severity
            self.engine.registry.configure(rule_id, rcfg.config)

    def analyze(self):
        collection = self.engine.analyze_file(self.filepath)
        self.all_issues = collection.to_dicts()
        return self.all_issues

    @property
    def cfg(self):
        return None


class ProjectAnalyzer:
    """Analyzer for entire projects/directories, backed by AnalysisEngine."""

    def __init__(self, path, use_cache=True, enabled_rules=None,
                 disabled_rules=None, cache_dir: str = ".pycoder-cache",
                 config: Optional[Config] = None, exclude: Optional[List[str]] = None):
        self.path = Path(path)
        self.use_cache = use_cache
        self.cache_dir = cache_dir
        self.engine = AnalysisEngine(use_cache=use_cache, cache_dir=cache_dir)
        self.exclude = list(exclude or [])

        cfg = config or Config()
        enabled_ids = self.engine.parse_rule_spec(
            ",".join(enabled_rules) if enabled_rules else
            ",".join(cfg.enable) if cfg.enable else None)
        disabled_ids = self.engine.parse_rule_spec(
            ",".join(disabled_rules) if disabled_rules else
            ",".join(cfg.disable) if cfg.disable else None)

        for rule_id in enabled_ids:
            self.engine.enable(rule_id)
        for rule_id in disabled_ids:
            self.engine.disable(rule_id)
        for rule_id, rcfg in (cfg.rules or {}).items():
            if rcfg.enabled is not None:
                self.engine.enable(rule_id) if rcfg.enabled else self.engine.disable(rule_id)
            if rcfg.severity:
                rule = self.engine.registry.get(rule_id)
                if rule is not None:
                    rule.severity = rcfg.severity
            self.engine.registry.configure(rule_id, rcfg.config)

    def find_python_files(self) -> List[str]:
        """Recursively find all Python files, honouring exclusions."""
        if self.path.is_file():
            return [str(self.path)]

        files = []
        exclude = self.exclude
        for pattern in ['**/*.py']:
            for f in self.path.glob(pattern):
                if self._should_skip(f, self.path):
                    continue
                if any(self._matches_exclude(f, pat) for pat in exclude):
                    continue
                files.append(str(f))
        return files

    def _matches_exclude(self, filepath: Path, pattern: str) -> bool:
        import fnmatch
        try:
            rel = filepath.relative_to(self.path)
        except ValueError:
            rel = filepath
        # Match against the full relative path and against each component.
        if fnmatch.fnmatch(str(rel), pattern):
            return True
        if fnmatch.fnmatch(filepath.name, pattern):
            return True
        for part in rel.parts:
            if fnmatch.fnmatch(part, pattern):
                return True
        return False

    def _should_skip(self, filepath: Path, root: Path) -> bool:
        return should_skip_path(filepath, root)

    def analyze_all(self) -> Dict[str, List]:
        """Analyze all files in the project."""
        files = self.find_python_files()
        if not files:
            print(f"No Python files found in {self.path}")
            return {}
        print(f"Analyzing {len(files)} files...")
        results = self.engine.analyze_project(str(self.path))
        converted: Dict[str, List] = {}
        for filepath, collection in results.items():
            converted[filepath] = collection.to_dicts()
        return converted


# ---------------------------------------------------------------------------
# Core analysis helpers
# ---------------------------------------------------------------------------

def _build_engine(config: Config, use_cache: bool,
                  enabled: Optional[List[str]],
                  disabled: Optional[List[str]]) -> AnalysisEngine:
    engine = AnalysisEngine(use_cache=use_cache, cache_dir=config.cache_dir)
    # Start from config enable/disable.
    for rule_id in config.enable:
        engine.enable(rule_id)
    for rule_id in config.disable:
        engine.disable(rule_id)
    # CLI overrides.
    for rule_id in (enabled or []):
        engine.enable(rule_id)
    for rule_id in (disabled or []):
        engine.disable(rule_id)
    # Per-rule config / severity.
    for rule_id, rcfg in (config.rules or {}).items():
        if rcfg.enabled is not None:
            engine.enable(rule_id) if rcfg.enabled else engine.disable(rule_id)
        if rcfg.severity:
            rule = engine.registry.get(rule_id)
            if rule is not None:
                rule.severity = rcfg.severity
        engine.registry.configure(rule_id, rcfg.config)
    return engine


def _run_analysis(paths: List[str], engine: AnalysisEngine,
                  config: Config) -> Dict[str, Any]:
    """Analyze the given paths (files or directories). Returns file->issues."""
    all_results: Dict[str, List] = {}
    for p in paths:
        path = Path(p)
        if not path.exists():
            print(f"Error: Path {p} not found")
            sys.exit(1)
        if path.is_file():
            analyzer = PyLintPro(str(path), engine.use_cache,
                                 config=config, cache_dir=engine.cache_dir)
            issues = analyzer.analyze()
            all_results[str(path)] = issues
        else:
            project_analyzer = ProjectAnalyzer(str(path), engine.use_cache,
                                               config=config,
                                               cache_dir=engine.cache_dir,
                                               exclude=config.exclude)
            all_results.update(project_analyzer.analyze_all(workers=config.jobs))
    return all_results


def _exit_code(results: Dict[str, List], fail_on: str = "error") -> int:
    """Machine-readable exit code.

    ``fail_on`` is the minimum severity that triggers a non-zero exit:
    one of critical/error/high/warning/info.
    """
    order = {"critical": 0, "error": 1, "high": 2, "warning": 3, "info": 4}
    threshold = order.get(fail_on, 1)
    for issues in results.values():
        for issue in issues:
            if order.get(issue.get("severity", "info"), 99) <= threshold:
                return 1
    return 0


# ---------------------------------------------------------------------------
# Reporting helpers
# ---------------------------------------------------------------------------

def _emit(results: Dict[str, List], fmt: str, output: Optional[str],
          benchmark: bool, elapsed: float) -> None:
    if fmt == "console":
        _report_console_multi(results, benchmark, elapsed)
    elif fmt == "json":
        output_file = output or "pycoder-report.json"
        _report_json_multi(results, output_file)
        print(f"JSON report saved to {output_file}")
    elif fmt == "html":
        output_file = output or "pycoder-report.html"
        _report_html_multi(results, output_file)
        print(f"HTML report saved to {output_file}")
    elif fmt == "sarif":
        output_file = output or "pycoder-report.sarif"
        write_sarif_from_results(results, output_file)
        print(f"SARIF report saved to {output_file}")


def write_sarif_from_results(results: Dict[str, List], output_file: str) -> str:
    from .reporters.sarif_reporter import generate_sarif
    import json
    sarif = generate_sarif(results)
    with open(output_file, "w") as f:
        json.dump(sarif, f, indent=2)
    return output_file


def _report_console_multi(results: Dict[str, List], show_benchmark: bool,
                          elapsed: float):
    total_issues = sum(len(issues) for issues in results.values())
    if not total_issues:
        print("\nOK No issues found")
        if show_benchmark:
            print(f"\nAnalysis completed in {elapsed:.2f}s")
        return

    by_severity = {"critical": 0, "error": 0, "high": 0,
                   "warning": 0, "info": 0}

    for filepath, issues in results.items():
        if issues:
            print(f"\n{'='*70}")
            print(f"File: {filepath}")
            print('='*70)
            report_console(issues, filepath)
            for issue in issues:
                severity = issue.get("severity", "info")
                by_severity[severity] = by_severity.get(severity, 0) + 1

    print(f"\n{'='*70}")
    print("SUMMARY")
    print('='*70)
    print(f"Total files analyzed: {len(results)}")
    print(f"Total issues: {total_issues}")
    print(f"  Critical: {by_severity.get('critical', 0)}")
    print(f"  Errors:   {by_severity.get('error', 0)}")
    print(f"  High:     {by_severity.get('high', 0)}")
    print(f"  Warnings: {by_severity.get('warning', 0)}")
    print(f"  Info:     {by_severity.get('info', 0)}")
    if show_benchmark:
        print(f"\nAnalysis completed in {elapsed:.2f}s")


def _report_json_multi(results: Dict[str, List], output_file: str):
    total_issues = sum(len(issues) for issues in results.values())
    by_severity = {"critical": 0, "error": 0, "high": 0,
                   "warning": 0, "info": 0}
    by_rule: Dict[str, int] = {}
    by_category: Dict[str, int] = {}
    for issues in results.values():
        for issue in issues:
            by_severity[issue.get("severity", "info")] = (
                by_severity.get(issue.get("severity", "info"), 0) + 1)
            by_rule[issue.get("rule_id", "unknown")] = (
                by_rule.get(issue.get("rule_id", "unknown"), 0) + 1)
            by_category[issue.get("category", "general")] = (
                by_category.get(issue.get("category", "general"), 0) + 1)

    # Confidence distribution.
    conf_bins = {"high (>=0.9)": 0, "medium (0.6-0.9)": 0, "low (<0.6)": 0}
    for issues in results.values():
        for issue in issues:
            c = issue.get("confidence", 1.0) or 1.0
            if c >= 0.9:
                conf_bins["high (>=0.9)"] += 1
            elif c >= 0.6:
                conf_bins["medium (0.6-0.9)"] += 1
            else:
                conf_bins["low (<0.6)"] += 1

    report = {
        "summary": {
            "total_files": len(results),
            "total_issues": total_issues,
            "by_severity": by_severity,
            "by_rule": by_rule,
            "by_category": by_category,
            "confidence_distribution": conf_bins,
        },
        "files": results,
    }
    with open(output_file, "w") as f:
        json.dump(report, f, indent=2)


def _report_html_multi(results: Dict[str, List], output_file: str):
    from ..core.diagnostics import escape_html
    total_issues = sum(len(issues) for issues in results.values())
    by_severity = {"critical": 0, "error": 0, "high": 0,
                   "warning": 0, "info": 0}
    for issues in results.values():
        for issue in issues:
            severity = issue.get("severity", "info")
            by_severity[severity] = by_severity.get(severity, 0) + 1

    def esc(text: str) -> str:
        return escape_html(text)

    html = f"""<!DOCTYPE html>
<html>
<head>
    <title>PyCodeR Analysis Report</title>
    <style>
        body {{ font-family: Arial, sans-serif; margin: 20px; background: #f5f5f5; }}
        .summary {{ background: white; padding: 20px; border-radius: 8px; margin-bottom: 20px; }}
        .file-section {{ background: white; padding: 20px; border-radius: 8px; margin-bottom: 15px; }}
        .critical {{ color: #d32f2f; font-weight: bold; }}
        .error {{ color: #f57c00; font-weight: bold; }}
        .high {{ color: #ffa726; }}
        .warning {{ color: #fbc02d; }}
        .info {{ color: #0288d1; }}
        .stats {{ display: flex; gap: 20px; margin-top: 15px; }}
        .stat-box {{ padding: 10px; border-radius: 4px; background: #f0f0f0; }}
        h1 {{ color: #333; }}
        h2 {{ color: #555; border-bottom: 2px solid #ddd; padding-bottom: 5px; }}
        .issue {{ margin: 10px 0; padding: 10px; background: #fafafa; border-left: 3px solid #ddd; }}
    </style>
</head>
<body>
    <h1>PyCodeR Analysis Report</h1>
    <div class="summary">
        <h2>Summary</h2>
        <div class="stats">
            <div class="stat-box"><strong>Files Analyzed:</strong> {esc(str(len(results)))}</div>
            <div class="stat-box"><strong>Total Issues:</strong> {esc(str(total_issues))}</div>
            <div class="stat-box"><strong>Critical:</strong> <span class="critical">{esc(str(by_severity.get('critical', 0)))}</span></div>
            <div class="stat-box"><strong>Errors:</strong> <span class="error">{esc(str(by_severity.get('error', 0)))}</span></div>
            <div class="stat-box"><strong>Warnings:</strong> <span class="warning">{esc(str(by_severity.get('warning', 0)))}</span></div>
        </div>
    </div>
"""
    for filepath, issues in results.items():
        if not issues:
            continue
        html += f"""
    <div class="file-section">
        <h2>{esc(filepath)}</h2>
"""
        for issue in issues:
            severity_class = esc(issue.get("severity", "info"))
            lineno = esc(str(issue.get("lineno", "?")))
            message = esc(issue.get("message", "No message"))
            issue_type = esc(issue.get("rule_id", "unknown"))
            html += f"""
        <div class="issue">
            <span class="{severity_class}">[{severity_class.upper()}]</span>
            Line {lineno}: {message}
            <br><small>Type: {issue_type}</small>
        </div>
"""
        html += "    </div>\n"

    html += """
</body>
</html>
"""
    with open(output_file, "w", encoding="utf-8") as f:
        f.write(html)


# ---------------------------------------------------------------------------
# Auto-fix
# ---------------------------------------------------------------------------

def _fix_files(paths: List[str], dry_run: bool) -> int:
    import ast
    any_applied = False
    for filepath in paths:
        path = Path(filepath)
        if not path.is_file():
            print(f"Error: {filepath} is not a file")
            continue
        try:
            with open(filepath, "r", encoding="utf-8") as f:
                source = f.read()
        except OSError as e:
            print(f"Error reading {filepath}: {e}")
            continue
        try:
            tree = ast.parse(source)
        except SyntaxError as e:
            print(f"Error parsing {filepath}: {e}")
            continue

        # Run analysis to get issues for this file.
        engine = AnalysisEngine()
        collection = engine.analyze_file(filepath)
        issues = collection.to_dicts()

        result = apply_auto_fixes(tree, source, issues, dry_run=dry_run)
        if dry_run:
            print(f"\n=== Dry-run fixes for {filepath} ===")
            print(result.unified_diff(filename=filepath))
        else:
            # Validate syntax after applying.
            fixed = result.fixed_source
            try:
                ast.parse(fixed)
            except SyntaxError as e:
                print(f"Fix validation failed for {filepath} (syntax error): {e}")
                print(f"  Rollback: changes for {filepath} NOT applied.")
                continue
            with open(filepath, "w", encoding="utf-8") as f:
                f.write(fixed)
            print(f"\nFixed {filepath}: {len(result.fixes)} fix(es) applied")
            any_applied = True
    if dry_run:
        print("\n(Use --fix without --dry-run to apply these changes.)")
    return 0 if any_applied or dry_run else 1


# ---------------------------------------------------------------------------
# Rules listing
# ---------------------------------------------------------------------------

def _list_rules() -> int:
    registry = build_default_registry()
    print("PyCodeR rules:\n")
    for rule in registry.all():
        mark = "X" if rule.enabled else " "
        print(f"[{mark}] {rule.rule_id:<10} {rule.name:<30} {rule.category:<14} {rule.severity}")
        print(f"         {rule.description}")
        if rule.tags:
            print(f"         tags: {', '.join(sorted(rule.tags))}")
    return 0


# ---------------------------------------------------------------------------
# Cache
# ---------------------------------------------------------------------------

def _cache_cmd(action: str, cache_dir: str) -> int:
    if action == "stats":
        stats = cache_stats(cache_dir)
        print(json.dumps(stats, indent=2))
        return 0
    if action == "clear":
        cache = AnalysisCache(cache_dir=cache_dir)
        cache.clear()
        print("Cache cleared successfully")
        return 0
    print(f"Unknown cache action: {action}")
    return 1


# ---------------------------------------------------------------------------
# Benchmark
# ---------------------------------------------------------------------------

def _benchmark() -> int:
    from .benchmarks.run_benchmarks import main as bench_main
    # The benchmark module has its own main(); invoke it directly.
    bench_main()
    return 0


# ---------------------------------------------------------------------------
# Argument parsing
# ---------------------------------------------------------------------------

def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pycoder",
        description="PyCodeR - Production-grade Python static analysis.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  pycoder scan src/                        # analyze a directory
  pycoder check myfile.py --format json    # analyze; exit non-zero on errors
  pycoder fix src/ --dry-run               # preview auto-fixes
  pycoder fix src/                         # apply auto-fixes
  pycoder report src/ --format sarif       # SARIF report for GitHub Code Scanning
  pycoder rules                            # list all available rules
  pycoder cache stats                      # cache statistics
  pycoder cache clear                      # clear the cache
  pycoder benchmark                        # run performance benchmarks
        """,
    )
    parser.add_argument('--version', action='version',
                        version=f"PyCodeR {__version__}")

    sub = parser.add_subparsers(dest="command", help="Command to run")

    # Common analysis arguments.
    analysis_args = argparse.ArgumentParser(add_help=False)
    analysis_args.add_argument('paths', nargs='*', help='Python file(s) or directory(ies) to analyze')
    analysis_args.add_argument('--format', '-f', choices=['console', 'json', 'html', 'sarif'],
                               default='console', help='Output format (default: console)')
    analysis_args.add_argument('--output', '-o', help='Output file for json/html/sarif reports')
    analysis_args.add_argument('--enable', help='Comma-separated list of rules to enable')
    analysis_args.add_argument('--disable', help='Comma-separated list of rules to disable')
    analysis_args.add_argument('--no-cache', action='store_true',
                               help='Disable caching (re-analyze all files)')
    analysis_args.add_argument('--cache-dir', default='.pycoder-cache',
                               help='Cache directory (default: .pycoder-cache)')
    analysis_args.add_argument('--config', help='Path to configuration file (.pylintpro.toml)')
    analysis_args.add_argument('--fail-on', default='error',
                               choices=['critical', 'error', 'high', 'warning', 'info'],
                               help='Minimum severity that triggers non-zero exit (default: error)')
    analysis_args.add_argument('--benchmark', action='store_true',
                               help='Show performance metrics')
    analysis_args.add_argument('--jobs', '-j', type=int, default=1,
                               help='Number of parallel workers for file analysis (default: 1)')

    p_scan = sub.add_parser('scan', parents=[analysis_args], help='Analyze files/directories')
    p_scan.set_defaults(func=_cmd_scan)
    p_check = sub.add_parser('check', parents=[analysis_args],
                             help='Analyze; exit non-zero on errors')
    p_check.set_defaults(func=_cmd_check)
    p_fix = sub.add_parser('fix', parents=[analysis_args], help='Preview/apply auto-fixes')
    p_fix.add_argument('--dry-run', action='store_true',
                       help='Preview fixes without applying them')
    p_fix.set_defaults(func=_cmd_fix)
    p_report = sub.add_parser('report', parents=[analysis_args],
                              help='Generate a report')
    p_report.set_defaults(func=_cmd_report)
    sub.add_parser('rules', help='List available rules').set_defaults(func=lambda args: _list_rules())
    p_cache = sub.add_parser('cache', help='Cache statistics / clearing')
    p_cache.add_argument('action', choices=['stats', 'clear'])
    p_cache.set_defaults(func=_cmd_cache)
    sub.add_parser('benchmark', help='Run performance benchmarks').set_defaults(
        func=lambda args: _benchmark())

    return parser


def _cmd_scan(args) -> int:
    config = load_config(args.config)
    config.jobs = max(1, getattr(args, 'jobs', 1))
    cache_dir = getattr(args, 'cache_dir', None) or config.cache_dir
    engine = _build_engine(config, use_cache=not args.no_cache,
                           enabled=args.enable, disabled=args.disable)
    engine.cache_dir = cache_dir
    start = time.time()
    results = _run_analysis(args.paths, engine, config)
    elapsed = time.time() - start
    _emit(results, args.format, args.output, args.benchmark, elapsed)
    return _exit_code(results, args.fail_on)


def _cmd_check(args) -> int:
    args.fail_on = args.fail_on or 'error'
    return _cmd_scan(args)


def _cmd_fix(args) -> int:
    if not args.paths:
        print("Error: --fix requires at least one file path")
        return 1
    return _fix_files(args.paths, dry_run=args.dry_run)


def _cmd_report(args) -> int:
    # Report mode: analyse then emit; same as scan but defaults to json/html.
    return _cmd_scan(args)


def _cmd_cache(args) -> int:
    config = load_config(args.config)
    return _cache_cmd(args.action, config.cache_dir)


# ---------------------------------------------------------------------------
# Legacy entry point (flag-based, backwards compatible)
# ---------------------------------------------------------------------------

def _legacy_main(argv: Optional[List[str]] = None) -> int:
    """Legacy flag-based interface (pylint-pro <path> [--format ...])."""
    parser = argparse.ArgumentParser(
        description='PyLint Pro - Advanced Static Code Analyzer',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Analyze single file
  pylint-pro myfile.py
  
  # Analyze entire directory
  pylint-pro src/ --format json
  
  # Disable specific rules
  pylint-pro myfile.py --disable complexity,security
  
  # Only run specific rules
  pylint-pro myfile.py --enable unused_vars,dead_code
  
  # Clear cache and re-analyze
  pylint-pro myfile.py --no-cache
        """,
    )
    parser.add_argument('path', nargs='*', help='Python file(s) or directory(ies) to analyze')
    parser.add_argument('--format', '-f', choices=['console', 'json', 'html', 'sarif'],
                        default='console', help='Output format (default: console)')
    parser.add_argument('--output', '-o', help='Output file for json/html reports')
    parser.add_argument('--cfg-dot', action='store_true',
                        help='Generate CFG in DOT format')
    parser.add_argument('--no-cache', action='store_true',
                        help='Disable caching (re-analyze all files)')
    parser.add_argument('--enable', help='Comma-separated list of rules to enable')
    parser.add_argument('--disable', help='Comma-separated list of rules to disable')
    parser.add_argument('--fix', action='store_true',
                        help='Attempt to auto-fix issues')
    parser.add_argument('--dry-run', action='store_true',
                        help='Preview fixes without applying them (use with --fix)')
    parser.add_argument('--benchmark', action='store_true',
                        help='Show performance metrics')
    parser.add_argument('--clear-cache', action='store_true',
                        help='Clear analysis cache and exit')
    parser.add_argument('--cache-stats', action='store_true',
                        help='Show cache statistics and exit')
    parser.add_argument('--cache-dir', default='.pycoder-cache',
                        help='Cache directory (default: .pycoder-cache)')
    parser.add_argument('--config', help='Path to configuration file')

    args = parser.parse_args(argv)

    config = load_config(args.config)
    cache_dir = args.cache_dir

    if args.cache_stats:
        stats = cache_stats(cache_dir)
        print(json.dumps(stats, indent=2))
        return 0
    if args.clear_cache:
        cache = AnalysisCache(cache_dir=cache_dir)
        cache.clear()
        print("Cache cleared successfully")
        return 0
    if not args.path:
        parser.error("the following arguments are required: path")

    paths = [Path(p) for p in args.path]
    for p in paths:
        if not p.exists():
            print(f"Error: Path {p} not found")
            return 1

    start_time = time.time()
    use_cache = not args.no_cache

    if args.cfg_dot and len(paths) == 1 and paths[0].is_file():
        try:
            from ..cfg.cfg_builder import build_cfg
            from ..parser.ast_parser import ASTParser
            path = paths[0]
            with open(path, 'r') as f:
                source = f.read()
            tree = ASTParser(source).parse()
            if tree:
                cfg = build_cfg(tree)
                dot_file = str(path).replace('.py', '.dot')
                with open(dot_file, 'w') as f:
                    f.write(cfg.to_dot())
                print(f"CFG saved to {dot_file}")
        except Exception as e:
            print(f"Could not generate CFG: {e}")

    engine = _build_engine(config, use_cache=use_cache,
                           enabled=args.enable, disabled=args.disable)
    engine.cache_dir = cache_dir
    all_results = _run_analysis([str(p) for p in paths], engine, config)
    elapsed_time = time.time() - start_time

    if args.format == 'console':
        _report_console_multi(all_results, args.benchmark, elapsed_time)
    elif args.format == 'json':
        output_file = args.output or 'pylint-pro-report.json'
        _report_json_multi(all_results, output_file)
        print(f"JSON report saved to {output_file}")
    elif args.format == 'html':
        output_file = args.output or 'pylint-pro-report.html'
        _report_html_multi(all_results, output_file)
        print(f"HTML report saved to {output_file}")
    elif args.format == 'sarif':
        output_file = args.output or 'pylint-pro-report.sarif'
        write_sarif_from_results(all_results, output_file)
        print(f"SARIF report saved to {output_file}")

    if args.fix:
        return _fix_files([str(p) for p in paths], dry_run=args.dry_run)

    return _exit_code(all_results, fail_on='error')


def main(argv: Optional[List[str]] = None) -> int:
    """Main entry point for both ``pycoder`` and ``pylint-pro``.

    Detects whether a subcommand was given.  If the first argument looks like
    a path or a legacy flag (no subcommand), the legacy flag-based interface
    is used for full backwards compatibility.
    """
    if argv is None:
        argv = sys.argv[1:]

    # Detect subcommands.  If the first token is a known subcommand, dispatch
    # to the new interface.  Otherwise use the legacy interface so existing
    # ``pylint-pro <path> [flags]`` invocations keep working.
    subcommands = {"scan", "check", "fix", "report", "rules", "cache", "benchmark"}
    # Strip a leading "pycoder" token when invoked via ``python -m pylint_pro.cli pycoder ...``.
    if argv and argv[0] == "pycoder":
        argv = argv[1:]
    if argv and argv[0] in subcommands:
        parser = _build_parser()
        args = parser.parse_args(argv)
        code = int(args.func(args) or 0)
    else:
        code = _legacy_main(argv)
    sys.exit(code)


# Legacy console script entry points call main() with sys.argv.
if __name__ == '__main__':
    sys.exit(main())
