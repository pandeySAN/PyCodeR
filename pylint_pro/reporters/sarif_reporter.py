"""SARIF (Static Analysis Results Interchange Format) reporter.

SARIF v2.1.0 is the standard format for static analysis tool output,
supported by GitHub Code Scanning, Azure DevOps, Visual Studio, and many
other platforms.

See: https://docs.oasis-open.org/sarif/sarif/v2.1.0/sarif-v2.1.0.html
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import List, Dict, Any, Optional
from pathlib import Path

from ..core.diagnostics import (
    Diagnostic,
    DiagnosticCollection,
    DataFlowStep,
    Location,
    Severity,
    escape_html,
)


# Map PyCodeR severity to SARIF level.
_SEVERITY_TO_SARIF_LEVEL = {
    "critical": "error",
    "error": "error",
    "high": "warning",
    "warning": "warning",
    "info": "note",
}

# Tool identity.
TOOL_NAME = "PyCodeR"
TOOL_VERSION = "2.0.0"
TOOL_RULES_URI = "https://pycoder.example/rules"


def _sarif_level(severity: str) -> str:
    return _SEVERITY_TO_SARIF_LEVEL.get(severity, "note")


def _sarif_rule(rule_id: str, category: str, description: str) -> Dict[str, Any]:
    return {
        "id": rule_id,
        "name": rule_id,
        "shortDescription": {"text": description},
        "fullDescription": {"text": description},
        "help": {
            "text": f"{description} (PyCodeR rule {rule_id})",
            "markdown": f"`{rule_id}`: {description}",
        },
        "defaultConfiguration": {"level": "warning"},
        "properties": {
            "category": category,
            "tags": [category],
            "precision": "medium",
        },
    }


def _sarif_result(
    rule_id: str,
    message: str,
    level: str,
    filepath: str,
    line: int,
    column: int = 0,
    end_line: Optional[int] = None,
    end_column: Optional[int] = None,
    rule_index: int = 0,
    tags: Optional[set] = None,
    trace: Optional[List[DataFlowStep]] = None,
) -> Dict[str, Any]:
    region: Dict[str, Any] = {
        "startLine": max(line, 1),
        "startColumn": max(column, 1),
    }
    if end_line is not None:
        region["endLine"] = end_line
    if end_column is not None:
        region["endColumn"] = end_column

    result: Dict[str, Any] = {
        "ruleId": rule_id,
        "ruleIndex": rule_index,
        "level": level,
        "message": {"text": message},
        "locations": [
            {
                "physicalLocation": {
                    "artifactLocation": {"uri": filepath},
                    "region": region,
                }
            }
        ],
        "properties": {},
    }
    if tags:
        result["properties"]["tags"] = sorted(tags)

    # Source-to-sink data-flow trace (e.g. taint findings).  Expressed as
    # SARIF related locations plus a code flow so GitHub Code Scanning and
    # other viewers can render the path from source to sink.
    if trace:
        related: List[Dict[str, Any]] = []
        flow_steps: List[Dict[str, Any]] = []
        for i, step in enumerate(trace):
            step_loc = step.location
            if step_loc is None:
                continue
            step_region: Dict[str, Any] = {"startLine": max(step_loc.line, 1)}
            if step_loc.column:
                step_region["startColumn"] = step_loc.column
            loc_entry = {
                "id": i,
                "physicalLocation": {
                    "artifactLocation": {"uri": step_loc.path or filepath},
                    "region": step_region,
                },
                "message": {"text": step.description},
            }
            related.append(loc_entry)
            flow_steps.append(
                {
                    "location": loc_entry["physicalLocation"],
                    "description": {"text": step.description},
                }
            )
        if related:
            result["relatedLocations"] = related
        if flow_steps:
            result["codeFlows"] = [
                {
                    "threadFlows": [
                        {
                            "steps": flow_steps,
                        }
                    ]
                }
            ]
        result["properties"]["trace"] = [
            {
                "kind": step.kind,
                "description": step.description,
                "variable": step.variable,
                "location": (
                    {
                        "path": step.location.path,
                        "line": step.location.line,
                        "column": step.location.column,
                    }
                    if step.location
                    else None
                ),
            }
            for step in trace
        ]

    return result


def generate_sarif(
    results_by_file: Dict[str, List[Dict[str, Any]]],
    rules: Optional[List[Dict[str, Any]]] = None,
    tool_name: str = TOOL_NAME,
    tool_version: str = TOOL_VERSION,
) -> Dict[str, Any]:
    """Generate a SARIF v2.1.0 report from analysis results.

    Args:
        results_by_file: Mapping of file path -> list of issue dicts
            (in the format produced by ``Diagnostic.to_dict()``).
        rules: Optional list of rule dicts. If not provided, rules are
            inferred from the results.
        tool_name: Name of the analysis tool.
        tool_version: Version of the analysis tool.

    Returns:
        A SARIF v2.1.0 dict (ready for ``json.dump``).
    """
    # Collect unique rules.
    rule_map: Dict[str, Dict[str, Any]] = {}
    if rules:
        for r in rules:
            rule_map[r["rule_id"]] = r

    results: List[Dict[str, Any]] = []
    rule_index_map: Dict[str, int] = {}

    # Sort rules deterministically.
    sorted_rule_ids = sorted(rule_map.keys())
    for i, rid in enumerate(sorted_rule_ids):
        rule_index_map[rid] = i

    # Process each file.
    for filepath in sorted(results_by_file.keys()):
        issues = results_by_file[filepath]
        # Sort issues by line number.
        ordered = sorted(issues, key=lambda i: (i.get("lineno", 0), i.get("rule_id", "")))
        for issue in ordered:
            rule_id = issue.get("rule_id", issue.get("type", "unknown"))
            if rule_id not in rule_index_map:
                rule_index_map[rule_id] = len(rule_index_map)
                sorted_rule_ids.append(rule_id)
                rule_map[rule_id] = {
                    "rule_id": rule_id,
                    "category": issue.get("category", "general"),
                    "description": issue.get("message", ""),
                }

            level = _sarif_level(issue.get("severity", "warning"))
            line = issue.get("lineno", 0)
            col = issue.get("column", 0)
            end_line = issue.get("end_lineno")
            end_col = issue.get("end_column")

            trace_raw = issue.get("trace")
            trace_steps: Optional[List[DataFlowStep]] = None
            if trace_raw:
                converted = []
                for s in trace_raw:
                    if isinstance(s, DataFlowStep):
                        converted.append(s)
                    else:
                        d = dict(s)
                        loc = d.get("location")
                        if isinstance(loc, dict):
                            d["location"] = Location(**loc)
                        converted.append(DataFlowStep(**d))
                trace_steps = converted

            results.append(
                _sarif_result(
                    rule_id=rule_id,
                    message=issue.get("message", ""),
                    level=level,
                    filepath=filepath,
                    line=line,
                    column=col,
                    end_line=end_line,
                    end_column=end_col,
                    rule_index=rule_index_map[rule_id],
                    tags=set(issue.get("tags", [])),
                    trace=trace_steps,
                )
            )

    # Build rules list.
    sarif_rules = [_sarif_rule(rid, rule_map[rid].get("category", "general"),
                               rule_map[rid].get("description", ""))
                   for rid in sorted_rule_ids]

    sarif: Dict[str, Any] = {
        "$schema": "https://docs.oasis-open.org/ns/sarif/sarif-2.1.0",
        "version": "2.1.0",
        "runs": [
            {
                "tool": {
                    "driver": {
                        "name": tool_name,
                        "version": tool_version,
                        "rules": sarif_rules,
                        "informationUri": TOOL_RULES_URI,
                    }
                },
                "results": results,
                "invocations": [
                    {
                        "executionSuccessful": True,
                        "startTimeUtc": datetime.now(timezone.utc).isoformat(),
                        "tool": {
                            "driver": {
                                "name": tool_name,
                                "version": tool_version,
                            }
                        },
                    }
                ],
            }
        ],
    }
    return sarif


def write_sarif(
    results_by_file: Dict[str, List[Dict[str, Any]]],
    output_file: str,
    rules: Optional[List[Dict[str, Any]]] = None,
) -> str:
    """Generate SARIF and write to a file."""
    import json

    sarif = generate_sarif(results_by_file, rules)
    with open(output_file, "w") as f:
        json.dump(sarif, f, indent=2)
    return output_file


def report_from_collections(
    collections_by_file: Dict[str, "DiagnosticCollection"],
    output_file: str,
) -> str:
    """Generate SARIF from :class:`DiagnosticCollection` objects."""
    import json

    results_by_file: Dict[str, List[Dict[str, Any]]] = {}
    all_rules: Dict[str, Dict[str, Any]] = {}

    for filepath, collection in collections_by_file.items():
        results_by_file[filepath] = collection.to_dicts()
        for d in collection:
            rid = d.rule_id
            if rid not in all_rules:
                all_rules[rid] = {
                    "rule_id": rid,
                    "category": d.category,
                    "description": d.message,
                }

    sarif = generate_sarif(
        results_by_file,
        rules=list(all_rules.values()),
    )
    with open(output_file, "w") as f:
        json.dump(sarif, f, indent=2)
    return output_file
