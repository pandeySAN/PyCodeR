import sys
import argparse
import json
import ast
import fnmatch
from pathlib import Path
from typing import List, Dict, Any
import time

from .core.engine import AnalysisEngine, should_skip_path
from .core.diagnostics import Diagnostic, Severity, escape_html
from .core.rule_registry import build_default_registry
from .fixes.auto_fixer import apply_auto_fixes
from .fixes.suggestions import generate_suggestions
from .reporters.console import report_console
from .reporters.json_reporter import report_json
from .reporters.html_reporter import report_html
from .reporters.sarif_reporter import report_from_collections, write_sarif, generate_sarif
from .cache import AnalysisCache


class PyLintPro:
    """Wrapper around AnalysisEngine preserving the legacy CLI interface."""

    def __init__(self, filepath, use_cache=True, enabled_rules=None, disabled_rules=None,
                 cache_dir: str = ".pycoder-cache"):
        self.filepath = filepath
        self.use_cache = use_cache
        self.cache_dir = cache_dir
        self.all_issues: List[Dict[str, Any]] = []
        self.engine = AnalysisEngine(use_cache=use_cache, cache_dir=cache_dir)

        # Parse legacy rule specs into canonical rule ids.
        enabled_ids = self.engine.parse_rule_spec(",".join(enabled_rules) if enabled_rules else None)
        disabled_ids = self.engine.parse_rule_spec(",".join(disabled_rules) if disabled_rules else None)

        # Apply enables/disables to the registry.
        for rule_id in enabled_ids:
            self.engine.enable(rule_id)
        for rule_id in disabled_ids:
            self.engine.disable(rule_id)

    def analyze(self):
        collection = self.engine.analyze_file(self.filepath)
        self.all_issues = collection.to_dicts()
        return self.all_issues

    @property
    def cfg(self):
        # Backward-compatible attribute; the engine builds CFG internally.
        return None


class ProjectAnalyzer:
    """Analyzer for entire projects/directories, backed by AnalysisEngine."""

    def __init__(self, path: str, use_cache=True, enabled_rules=None, disabled_rules=None,
                 cache_dir: str = ".pycoder-cache"):
        self.path = Path(path)
        self.use_cache = use_cache
        self.cache_dir = cache_dir
        self.engine = AnalysisEngine(use_cache=use_cache, cache_dir=cache_dir)

        enabled_ids = self.engine.parse_rule_spec(",".join(enabled_rules) if enabled_rules else None)
        disabled_ids = self.engine.parse_rule_spec(",".join(disabled_rules) if disabled_rules else None)

        for rule_id in enabled_ids:
            self.engine.enable(rule_id)
        for rule_id in disabled_ids:
            self.engine.disable(rule_id)

    def find_python_files(self) -> List[str]:
        """Recursively find all Python files"""
        if self.path.is_file():
            return [str(self.path)]

        files = []
        for pattern in ['**/*.py']:
            files.extend([str(f) for f in self.path.glob(pattern)
                          if not self._should_skip(f, self.path)])
        return files

    def _should_skip(self, filepath: Path, root: Path) -> bool:
        """Check if file should be skipped (exact directory names vs root)."""
        return should_skip_path(filepath, root)

    def analyze_all(self) -> Dict[str, List]:
        """Analyze all files in the project"""
        files = self.find_python_files()

        if not files:
            print(f"No Python files found in {self.path}")
            return {}

        print(f"Analyzing {len(files)} files...")

        results = self.engine.analyze_project(str(self.path))

        # Convert DiagnosticCollections to legacy dict lists.
        converted: Dict[str, List] = {}
        for filepath, collection in results.items():
            converted[filepath] = collection.to_dicts()

        return converted


def main():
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
        """
    )
    
    parser.add_argument('path', nargs='*', help='Python file(s) or directory(ies) to analyze')
    parser.add_argument('--format', '-f', 
                       choices=['console', 'json', 'html', 'sarif'],
                       default='console',
                       help='Output format (default: console)')
    parser.add_argument('--output', '-o', 
                       help='Output file for json/html reports')
    parser.add_argument('--cfg-dot', 
                       action='store_true',
                       help='Generate CFG in DOT format')
    parser.add_argument('--no-cache',
                       action='store_true',
                       help='Disable caching (re-analyze all files)')
    parser.add_argument('--enable',
                       help='Comma-separated list of rules to enable')
    parser.add_argument('--disable',
                       help='Comma-separated list of rules to disable')
    parser.add_argument('--fix',
                       action='store_true',
                       help='Attempt to auto-fix issues')
    parser.add_argument('--dry-run',
                       action='store_true',
                       help='Preview fixes without applying them (use with --fix)')
    parser.add_argument('--benchmark',
                       action='store_true',
                       help='Show performance metrics')
    parser.add_argument('--clear-cache',
                       action='store_true',
                       help='Clear analysis cache and exit')
    parser.add_argument('--cache-stats',
                       action='store_true',
                       help='Show cache statistics and exit')
    parser.add_argument('--cache-dir',
                       default='.pycoder-cache',
                       help='Cache directory (default: .pycoder-cache)')
    
    args = parser.parse_args()
    
    # Handle cache stats
    if args.cache_stats:
        from .cache import cache_stats
        stats = cache_stats(args.cache_dir)
        print(json.dumps(stats, indent=2))
        sys.exit(0)

    # Handle cache clearing
    if args.clear_cache:
        cache = AnalysisCache(cache_dir=args.cache_dir)
        cache.clear()
        print("Cache cleared successfully")
        sys.exit(0)
    
    # Require path for analysis operations
    if not args.path:
        parser.error("the following arguments are required: path")
    
    # Parse enabled/disabled rules
    enabled_rules = args.enable.split(',') if args.enable else None
    disabled_rules = args.disable.split(',') if args.disable else None
    
    paths = [Path(p) for p in args.path]
    for p in paths:
        if not p.exists():
            print(f"Error: Path {p} not found")
            sys.exit(1)
    
    start_time = time.time()
    use_cache = not args.no_cache
    
    all_results: Dict[str, List] = {}
    
    # --cfg-dot only makes sense for a single file.
    if args.cfg_dot and len(paths) == 1 and paths[0].is_file():
        path = paths[0]
        try:
            from ..cfg.cfg_builder import build_cfg
            from ..parser.ast_parser import ASTParser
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
    
    for path in paths:
        if path.is_file():
            analyzer = PyLintPro(str(path), use_cache, enabled_rules, disabled_rules,
                                 cache_dir=args.cache_dir)
            issues = analyzer.analyze()
            all_results[str(path)] = issues
        else:
            # Directory analysis
            project_analyzer = ProjectAnalyzer(str(path), use_cache,
                                              enabled_rules, disabled_rules,
                                              cache_dir=args.cache_dir)
            all_results.update(project_analyzer.analyze_all())
    
    elapsed_time = time.time() - start_time
    
    # Generate reports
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
        # Re-run analysis through the engine to get DiagnosticCollections.
        engine = AnalysisEngine(use_cache=use_cache)
        collections_by_file: Dict[str, Any] = {}
        for path in paths:
            if path.is_file():
                collections_by_file[str(path)] = engine.analyze_file(str(path))
            else:
                collections_by_file.update(engine.analyze_project(str(path)))
        output_file = args.output or 'pylint-pro-report.sarif'
        report_from_collections(collections_by_file, output_file)
        print(f"SARIF report saved to {output_file}")
    
    # Handle --fix / --dry-run
    if args.fix:
        for filepath, issues in all_results.items():
            try:
                with open(filepath, 'r') as f:
                    source = f.read()
                tree = ast.parse(source)
                result = apply_auto_fixes(tree, source, issues, dry_run=args.dry_run)
                if args.dry_run:
                    print(f"\n=== Dry-run fixes for {filepath} ===")
                    print(result.unified_diff(filename=filepath))
                else:
                    with open(filepath, 'w') as f:
                        f.write(result.fixed_source)
                    print(f"\nFixed {filepath}: {len(result.fixes)} fix(es) applied")
            except Exception as e:
                print(f"Error fixing {filepath}: {e}")
        sys.exit(0)

    # Calculate exit code
    has_errors = any(
        any(i.get('severity') in ['critical', 'error'] for i in issues)
        for issues in all_results.values()
    )

    exit_code = 1 if has_errors else 0
    sys.exit(exit_code)


def _report_console_multi(results: Dict[str, List], show_benchmark: bool, elapsed: float):
    """Report results for multiple files to console"""
    total_issues = sum(len(issues) for issues in results.values())
    
    if not total_issues:
        print("\nOK No issues found")
        if show_benchmark:
            print(f"\nAnalysis completed in {elapsed:.2f}s")
        return
    
    # Group by severity
    by_severity = {'critical': 0, 'error': 0, 'high': 0, 'warning': 0, 'info': 0}
    
    for filepath, issues in results.items():
        if issues:
            print(f"\n{'='*70}")
            print(f"File: {filepath}")
            print('='*70)
            report_console(issues, filepath)
            
            for issue in issues:
                severity = issue.get('severity', 'info')
                by_severity[severity] = by_severity.get(severity, 0) + 1
    
    # Summary
    print(f"\n{'='*70}")
    print("SUMMARY")
    print('='*70)
    print(f"Total files analyzed: {len(results)}")
    print(f"Total issues: {total_issues}")
    print(f"  Critical: {by_severity.get('critical', 0)}")
    print(f"  Errors: {by_severity.get('error', 0)}")
    print(f"  High: {by_severity.get('high', 0)}")
    print(f"  Warnings: {by_severity.get('warning', 0)}")
    print(f"  Info: {by_severity.get('info', 0)}")
    
    if show_benchmark:
        print(f"\nAnalysis completed in {elapsed:.2f}s")


def _report_json_multi(results: Dict[str, List], output_file: str):
    """Report results for multiple files to JSON"""
    import json
    
    # Aggregate statistics
    total_issues = sum(len(issues) for issues in results.values())
    by_severity = {'critical': 0, 'error': 0, 'high': 0, 'warning': 0, 'info': 0}
    
    for issues in results.values():
        for issue in issues:
            severity = issue.get('severity', 'info')
            by_severity[severity] = by_severity.get(severity, 0) + 1
    
    report = {
        'summary': {
            'total_files': len(results),
            'total_issues': total_issues,
            'by_severity': by_severity
        },
        'files': results
    }
    
    with open(output_file, 'w') as f:
        json.dump(report, f, indent=2)


def _report_html_multi(results: Dict[str, List], output_file: str):
    """Report results for multiple files to HTML (with XSS-safe escaping)."""
    from ..core.diagnostics import escape_html

    total_issues = sum(len(issues) for issues in results.values())
    by_severity = {'critical': 0, 'error': 0, 'high': 0, 'warning': 0, 'info': 0}

    for issues in results.values():
        for issue in issues:
            severity = issue.get('severity', 'info')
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
            severity_class = esc(issue.get('severity', 'info'))
            lineno = esc(str(issue.get('lineno', '?')))
            message = esc(issue.get('message', 'No message'))
            issue_type = esc(issue.get('type', 'unknown'))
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

    with open(output_file, 'w', encoding='utf-8') as f:
        f.write(html)


if __name__ == '__main__':
    main()
