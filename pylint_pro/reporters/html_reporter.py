"""HTML reporter with proper escaping and a code-health dashboard.

Produces a single-file HTML report with:

* Overall code-health score (0-100, weighted by severity).
* Summary counts by severity and category.
* Per-file issue listings with escaped filenames and messages.
* Severity/category filter controls (client-side).
* Source-code snippets with line numbers (escaped).
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import List, Dict, Any, Optional

from ..core.diagnostics import Diagnostic, DiagnosticCollection, Severity, escape_html


# Severity weights for the health score (0-100, deducted per issue).
_SEVERITY_WEIGHTS = {
    Severity.CRITICAL: 10,
    Severity.ERROR: 7,
    Severity.HIGH: 5,
    Severity.WARNING: 3,
    Severity.INFO: 1,
}


def _score_issues(issues: List[Diagnostic]) -> int:
    """Compute a code-health score: 100 minus weighted issue penalties."""
    penalty = sum(_SEVERITY_WEIGHTS.get(i.severity, 1) for i in issues)
    return max(0, 100 - penalty)


def _style_block() -> str:
    return """
<style>
    body { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; margin: 0; padding: 24px; background: #f8f9fa; color: #212529; }
    .container { max-width: 1400px; margin: 0 auto; }
    header { background: #ffffff; border-bottom: 1px solid #dee2e6; padding: 20px 0; margin-bottom: 24px; }
    h1 { margin: 0; font-size: 24px; font-weight: 600; color: #1a1a1a; }
    .subtitle { color: #6c757d; font-size: 14px; margin-top: 4px; }
    .score-card { background: #ffffff; border: 1px solid #dee2e6; border-radius: 8px; padding: 24px; margin-bottom: 24px; box-shadow: 0 1px 3px rgba(0,0,0,0.05); }
    .score { font-size: 48px; font-weight: 700; }
    .score.good { color: #198754; }
    .score.warn { color: #ffc107; }
    .score.bad { color: #dc3545; }
    .score-label { color: #6c757d; font-size: 14px; }
    .stats-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(140px, 1fr)); gap: 12px; margin-top: 12px; }
    .stat { background: #f8f9fa; border: 1px solid #dee2e6; border-radius: 6px; padding: 12px; text-align: center; }
    .stat-value { font-size: 20px; font-weight: 600; display: block; }
    .stat-label { font-size: 12px; color: #6c757d; display: block; margin-top: 2px; }
    .filters { background: #ffffff; border: 1px solid #dee2e6; border-radius: 8px; padding: 16px; margin-bottom: 20px; box-shadow: 0 1px 3px rgba(0,0,0,0.05); }
    .filter-group { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }
    .filter-btn { background: #f8f9fa; border: 1px solid #dee2e6; border-radius: 4px; padding: 6px 12px; font-size: 13px; cursor: pointer; }
    .filter-btn.active { background: #0d6efd; color: #ffffff; border-color: #0d6efd; }
    .filter-btn:hover { background: #e9ecef; }
    .filter-btn.active:hover { background: #0b5ed7; }
    .file-section { background: #ffffff; border: 1px solid #dee2e6; border-radius: 8px; margin-bottom: 16px; box-shadow: 0 1px 3px rgba(0,0,0,0.05); overflow: hidden; }
    .file-header { background: #f8f9fa; border-bottom: 1px solid #dee2e6; padding: 12px 16px; font-weight: 600; font-size: 14px; }
    .file-header .filename { color: #0d6efd; }
    .issue-list { padding: 0; margin: 0; list-style: none; }
    .issue { border-bottom: 1px solid #f1f3f5; padding: 12px 16px; display: flex; gap: 12px; align-items: flex-start; }
    .issue:last-child { border-bottom: none; }
    .severity-badge { display: inline-block; padding: 2px 8px; border-radius: 10px; font-size: 11px; font-weight: 600; text-transform: uppercase; flex-shrink: 0; }
    .sev-critical { background: #dc3545; color: #fff; }
    .sev-error { background: #dc3545; color: #fff; }
    .sev-high { background: #fd7e14; color: #fff; }
    .sev-warning { background: #ffc107; color: #000; }
    .sev-info { background: #0dcaf0; color: #000; }
    .issue-content { flex: 1; }
    .rule-id { font-family: ui-monospace, SFMono-Regular, monospace; font-size: 12px; color: #6c757d; margin-bottom: 2px; }
    .issue-message { font-size: 14px; font-weight: 500; }
    .issue-meta { font-size: 12px; color: #6c757d; margin-top: 4px; }
    .snippet { background: #f8f9fa; border: 1px solid #dee2e6; border-radius: 6px; margin-top: 8px; padding: 12px; font-family: ui-monospace, SFMono-Regular, monospace; font-size: 12px; overflow-x: auto; }
    .snippet-line { color: #6c757d; user-select: none; }
    .snippet-code { color: #212529; }
    .empty-state { text-align: center; padding: 48px 24px; color: #6c757d; }
    .empty-state h3 { margin: 0 0 8px 0; color: #1a1a1a; }
    .category-tag { display: inline-block; background: #e9ecef; color: #495057; border-radius: 4px; padding: 2px 8px; font-size: 11px; margin-left: 6px; }
</style>
<script>
function filterBy(severity) {
    document.querySelectorAll('.filter-btn').forEach(b => b.classList.remove('active'));
    event.target.classList.add('active');
    document.querySelectorAll('.issue').forEach(issue => {
        const sev = issue.dataset.severity;
        if (severity === 'all' || sev === severity) {
            issue.style.display = '';
        } else {
            issue.style.display = 'none';
        }
    });
}
function filterByCategory(cat) {
    document.querySelectorAll('.issue').forEach(issue => {
        const c = issue.dataset.category;
        if (cat === 'all' || c === cat) {
            issue.style.display = '';
        } else {
            issue.style.display = 'none';
        }
    });
}
</script>
"""


def _severity_badge(severity: str) -> str:
    css = f"sev-{severity}"
    return f'<span class="severity-badge {css}">{escape_html(severity.upper())}</span>'


def _category_tag(category: str) -> str:
    return f'<span class="category-tag">{escape_html(category)}</span>'


def _snippet(lines: List[str], focus_line: int) -> str:
    """Build an escaped source snippet centered on focus_line (1-based)."""
    if not lines:
        return ""
    start = max(0, focus_line - 3)
    end = min(len(lines), focus_line + 2)
    html = '<div class="snippet">'
    for i in range(start, end):
        ln = i + 1
        marker = '▸' if ln == focus_line else ' '
        code = escape_html(lines[i].rstrip('\n'))
        html += (
            f'<div style="display:flex;"><span class="snippet-line">{marker} {ln}</span>'
            f'<span class="snippet-code">{code}</span></div>'
        )
    html += "</div>"
    return html


class HTMLReporter:
    """Generates a single-file HTML dashboard report."""

    def __init__(self, collections_by_file: Dict[str, DiagnosticCollection]):
        self.collections = collections_by_file
        self.all_diagnostics: List[Diagnostic] = []
        for coll in collections_by_file.values():
            self.all_diagnostics.extend(coll)

    def report(self, output_file: str = 'report.html') -> str:
        html = self.generate_html()
        with open(output_file, 'w', encoding='utf-8') as f:
            f.write(html)
        return output_file

    def generate_html(self) -> str:
        score = _score_issues(self.all_diagnostics)
        score_css = "good" if score >= 80 else ("warn" if score >= 50 else "bad")

        by_severity: Dict[str, int] = {}
        for d in self.all_diagnostics:
            by_severity[d.severity] = by_severity.get(d.severity, 0) + 1

        by_category: Dict[str, int] = {}
        for d in self.all_diagnostics:
            by_category[d.category] = by_category.get(d.category, 0) + 1

        total_files = len(self.collections)
        total_issues = len(self.all_diagnostics)

        # Read source files for snippets.
        source_cache: Dict[str, List[str]] = {}
        for filepath in self.collections:
            try:
                with open(filepath, 'r', encoding='utf-8', errors='replace') as f:
                    source_cache[filepath] = f.readlines()
            except OSError:
                source_cache[filepath] = []

        # Build per-file sections.
        file_sections = []
        for filepath in sorted(self.collections.keys()):
            coll = self.collections[filepath]
            if not coll:
                continue
            issues_html = []
            for d in sorted(coll, key=lambda x: (x.location.line if x.location else 0, Severity.sort_key(x.severity))):
                line = d.location.line if d.location else 0
                snippet = _snippet(source_cache.get(filepath, []), line) if d.location else ""
                issues_html.append(f"""
                <li class="issue" data-severity="{escape_html(d.severity)}" data-category="{escape_html(d.category)}">
                    {_severity_badge(d.severity)}
                    <div class="issue-content">
                        <div class="rule-id">{escape_html(d.rule_id)} {_category_tag(d.category)}</div>
                        <div class="issue-message">{escape_html(d.message)}</div>
                        <div class="issue-meta">
                            Line {escape_html(str(line))} &middot;
                            Confidence {int((d.confidence or 1) * 100)}%
                            {f' &middot; Tags: {", ".join(escape_html(t) for t in sorted(d.tags))}' if d.tags else ''}
                        </div>
                    </div>
                    {snippet}
                </li>
                """)
            file_sections.append(f"""
            <div class="file-section">
                <div class="file-header">
                    <span class="filename">{escape_html(filepath)}</span>
                    ({len(coll)} issue(s))
                </div>
                <ul class="issue-list">{''.join(issues_html)}</ul>
            </div>
            """)

        severity_stats = ""
        for sev in [Severity.CRITICAL, Severity.ERROR, Severity.HIGH, Severity.WARNING, Severity.INFO]:
            count = by_severity.get(sev, 0)
            if count:
                severity_stats += f'''
                <div class="stat">
                    <span class="stat-value">{count}</span>
                    <span class="stat-label">{sev.capitalize()}</span>
                </div>
                '''

        category_stats = ""
        for cat in sorted(by_category):
            category_stats += f'''
            <div class="stat">
                <span class="stat-value">{by_category[cat]}</span>
                <span class="stat-label">{escape_html(cat)}</span>
            </div>
            '''

        return f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>PyCodeR Analysis Report</title>
    {_style_block()}
</head>
<body>
    <div class="container">
        <header>
            <h1>PyCodeR Analysis Report</h1>
            <div class="subtitle">Generated {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')}</div>
        </header>

        <div class="score-card">
            <div style="display:flex; align-items:center; gap:20px;">
                <div>
                    <div class="score {score_css}">{score}/100</div>
                    <div class="score-label">Code Health Score</div>
                </div>
                <div class="stats-grid">
                    <div class="stat">
                        <span class="stat-value">{total_files}</span>
                        <span class="stat-label">Files Analyzed</span>
                    </div>
                    <div class="stat">
                        <span class="stat-value">{total_issues}</span>
                        <span class="stat-label">Total Issues</span>
                    </div>
                    {severity_stats}
                </div>
            </div>
            <div style="margin-top:16px;">
                <strong>Issues by Category:</strong>
                <div style="margin-top:6px;">{category_stats}</div>
            </div>
        </div>

        <div class="filters">
            <div class="filter-group">
                <strong>Filter by severity:</strong>
                <button class="filter-btn active" onclick="filterBy('all')">All</button>
                <button class="filter-btn" onclick="filterBy('critical')">Critical</button>
                <button class="filter-btn" onclick="filterBy('error')">Error</button>
                <button class="filter-btn" onclick="filterBy('high')">High</button>
                <button class="filter-btn" onclick="filterBy('warning')">Warning</button>
                <button class="filter-btn" onclick="filterBy('info')">Info</button>
            </div>
        </div>

        {"".join(file_sections) if file_sections else '''
        <div class="empty-state">
            <h3>No issues found</h3>
            <p>Great job — no issues were detected in the analyzed files.</p>
        </div>
        '''}
    </div>
</body>
</html>"""


def report_html(
    collections_by_file: Dict[str, DiagnosticCollection],
    output_file: str = 'report.html',
) -> str:
    """Convenience function: generate and write an HTML dashboard report."""
    reporter = HTMLReporter(collections_by_file)
    return reporter.report(output_file)
