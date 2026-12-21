"""Centralized diagnostics data model for PyCodeR.

Every finding produced by the analyzer is a :class:`Diagnostic` with a stable
rule id, severity, category, location and optional fix information.  This
replaces the ad-hoc dict-based issue records used by the legacy detectors and
makes it possible to build a rule engine, SARIF output, suppression comments
and baseline tracking on top of a single, well-defined data model.
"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Optional, Dict, Any, List
import html


# ---------------------------------------------------------------------------
# Severity levels
# ---------------------------------------------------------------------------

class Severity:
    """Severity levels, ordered from most to least severe."""

    CRITICAL = "critical"
    ERROR = "error"
    HIGH = "high"
    WARNING = "warning"
    INFO = "info"

    # Used for sorting/display; lower number = more severe.
    ORDER = {
        CRITICAL: 0,
        ERROR: 1,
        HIGH: 2,
        WARNING: 3,
        INFO: 4,
    }

    ALL = (CRITICAL, ERROR, HIGH, WARNING, INFO)

    @classmethod
    def sort_key(cls, value: str) -> int:
        return cls.ORDER.get(value, 99)


# ---------------------------------------------------------------------------
# Diagnostic
# ---------------------------------------------------------------------------

@dataclass
class Location:
    """A source-code location (file + line + optional column)."""

    path: str
    line: int
    column: int = 0
    end_line: Optional[int] = None
    end_column: Optional[int] = None


@dataclass
class DataFlowStep:
    """A single step in a source-to-sink data-flow trace.

    Attributes:
        kind: What happened at this step (``source``, ``assignment``,
            ``call_argument``, ``return_value``, ``parameter``, ``sink``).
        description: Human-readable description of the step.
        location: Source location where the step occurs.
        variable: Variable name involved, if any.
    """

    kind: str
    description: str
    location: Optional[Location] = None
    variable: Optional[str] = None


@dataclass
class Diagnostic:
    """A single analysis finding.

    Attributes:
        rule_id: Stable rule identifier (e.g. ``TYPE001``).
        message: Human-readable description of the issue.
        severity: One of the :class:`Severity` constants.
        category: Rule category (e.g. ``type``, ``security``, ``performance``).
        location: :class:`Location` where the issue was found.
        evidence: Optional snippet of the offending source line.
        fix: Optional dict describing an available auto-fix.
        tags: Free-form tags for filtering (e.g. ``{"taint", "sql"}``).
        confidence: Confidence score 0.0-1.0 (higher = more confident).
        trace: Ordered list of :class:`DataFlowStep` describing how data
            flowed from a source to this finding (used for security
            source-to-sink traces). Empty for non-taint findings.
    """

    rule_id: str
    message: str
    severity: str = Severity.WARNING
    category: str = "general"
    location: Optional[Location] = None
    evidence: Optional[str] = None
    fix: Optional[Dict[str, Any]] = None
    tags: set = field(default_factory=set)
    confidence: float = 1.0
    trace: List[DataFlowStep] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        """Serialize to a plain dict (backwards-compatible with legacy output)."""

        loc = self.location
        return {
            "rule_id": self.rule_id,
            "type": self.rule_id,  # legacy alias
            "message": self.message,
            "severity": self.severity,
            "category": self.category,
            "lineno": loc.line if loc else -1,
            "column": loc.column if loc else 0,
            "file": loc.path if loc else "",
            "end_lineno": loc.end_line if loc else None,
            "end_column": loc.end_column if loc else None,
            "evidence": self.evidence,
            "fix": self.fix,
            "tags": sorted(self.tags),
            "confidence": self.confidence,
            "trace": [
                {
                    "kind": step.kind,
                    "description": step.description,
                    "variable": step.variable,
                    "location": (
                        {
                            "path": step.location.path,
                            "line": step.location.line,
                            "column": step.location.column,
                            "end_line": step.location.end_line,
                            "end_column": step.location.end_column,
                        }
                        if step.location
                        else None
                    ),
                }
                for step in self.trace
            ],
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Diagnostic":
        loc = None
        if data.get("file") or data.get("lineno", -1) >= 0:
            loc = Location(
                path=data.get("file", ""),
                line=data.get("lineno", -1),
                column=data.get("column", 0),
                end_line=data.get("end_lineno"),
                end_column=data.get("end_column"),
            )
        trace = []
        for step in data.get("trace", []):
            step_loc = None
            if step.get("location"):
                sl = step["location"]
                step_loc = Location(
                    path=sl.get("path", ""),
                    line=sl.get("line", -1),
                    column=sl.get("column", 0),
                    end_line=sl.get("end_line"),
                    end_column=sl.get("end_column"),
                )
            trace.append(
                DataFlowStep(
                    kind=step.get("kind", ""),
                    description=step.get("description", ""),
                    variable=step.get("variable"),
                    location=step_loc,
                )
            )
        return cls(
            rule_id=data.get("rule_id", data.get("type", "unknown")),
            message=data.get("message", ""),
            severity=data.get("severity", Severity.INFO),
            category=data.get("category", "general"),
            location=loc,
            evidence=data.get("evidence"),
            fix=data.get("fix"),
            tags=set(data.get("tags", [])),
            confidence=data.get("confidence", 1.0),
            trace=trace,
        )


def escape_html(text: Optional[str]) -> str:
    """Escape untrusted text for safe insertion into HTML."""
    if text is None:
        return ""
    return html.escape(str(text), quote=True)


# ---------------------------------------------------------------------------
# DiagnosticCollection
# ---------------------------------------------------------------------------

@dataclass
class DiagnosticCollection:
    """A collection of diagnostics with convenience aggregation helpers."""

    diagnostics: List[Diagnostic] = field(default_factory=list)

    def add(self, diagnostic: Diagnostic) -> None:
        self.diagnostics.append(diagnostic)

    def extend(self, diagnostics: List[Diagnostic]) -> None:
        self.diagnostics.extend(diagnostics)

    def by_severity(self) -> Dict[str, List[Diagnostic]]:
        grouped: Dict[str, List[Diagnostic]] = {}
        for d in self.diagnostics:
            grouped.setdefault(d.severity, []).append(d)
        return grouped

    def by_category(self) -> Dict[str, List[Diagnostic]]:
        grouped: Dict[str, List[Diagnostic]] = {}
        for d in self.diagnostics:
            grouped.setdefault(d.category, []).append(d)
        return grouped

    def by_rule(self) -> Dict[str, List[Diagnostic]]:
        grouped: Dict[str, List[Diagnostic]] = {}
        for d in self.diagnostics:
            grouped.setdefault(d.rule_id, []).append(d)
        return grouped

    def by_file(self) -> Dict[str, List[Diagnostic]]:
        grouped: Dict[str, List[Diagnostic]] = {}
        for d in self.diagnostics:
            path = d.location.path if d.location else ""
            grouped.setdefault(path, []).append(d)
        return grouped

    def count_by_severity(self) -> Dict[str, int]:
        return {sev: len(digs) for sev, digs in self.by_severity().items()}

    def sorted(self) -> List[Diagnostic]:
        """Return diagnostics sorted by file, then line, then severity."""
        return sorted(
            self.diagnostics,
            key=lambda d: (
                d.location.path if d.location else "",
                d.location.line if d.location else 0,
                Severity.sort_key(d.severity),
            ),
        )

    def to_dicts(self) -> List[Dict[str, Any]]:
        return [d.to_dict() for d in self.diagnostics]

    def __len__(self) -> int:
        return len(self.diagnostics)

    def __iter__(self):
        return iter(self.diagnostics)
