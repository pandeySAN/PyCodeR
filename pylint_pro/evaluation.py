"""Evaluation framework for PyCodeR.

Computes precision, recall and F1 for each rule category against a curated
corpus with ground-truth labels.  This is used to measure accuracy
*empirically* -- no metrics are fabricated.

A corpus entry is a mapping::

    {
        "id": "sql-injection-taint",
        "code": "...",
        # Findings expected to be reported: list of (rule_id, lineno).
        "expected": [("SEC001", 4), ("SEC004", 7)],
        # Findings that must NOT be reported (negative ground truth).
        "unexpected": [("SEC001", 2)],
        "category": "security",
    }

Matching is done on (rule_id, lineno) so a finding counts as a true positive
only when both the rule and the line match.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple
import ast

from .cli import PyLintPro


@dataclass
class CaseResult:
    """Result for a single corpus case."""
    case_id: str
    category: str
    true_positives: int = 0
    false_positives: int = 0
    false_negatives: int = 0
    reported: List[Tuple[str, int]] = field(default_factory=list)
    expected: List[Tuple[str, int]] = field(default_factory=list)

    @property
    def precision(self) -> Optional[float]:
        denom = self.true_positives + self.false_positives
        if denom == 0:
            return None
        return self.true_positives / denom

    @property
    def recall(self) -> Optional[float]:
        denom = self.true_positives + self.false_negatives
        if denom == 0:
            return None
        return self.true_positives / denom

    @property
    def f1(self) -> Optional[float]:
        p = self.precision
        r = self.recall
        if p is None or r is None or (p + r) == 0:
            return None
        return 2 * p * r / (p + r)

    @property
    def fp_rate(self) -> Optional[float]:
        """False-positive rate among reported findings."""
        denom = self.true_positives + self.false_positives
        if denom == 0:
            return None
        return self.false_positives / denom

    @property
    def fn_rate(self) -> Optional[float]:
        """False-negative rate among expected findings."""
        denom = self.true_positives + self.false_negatives
        if denom == 0:
            return None
        return self.false_negatives / denom


@dataclass
class CategoryMetrics:
    """Aggregated metrics for one rule category."""
    category: str
    cases: int = 0
    true_positives: int = 0
    false_positives: int = 0
    false_negatives: int = 0

    @property
    def precision(self) -> Optional[float]:
        denom = self.true_positives + self.false_positives
        if denom == 0:
            return None
        return self.true_positives / denom

    @property
    def recall(self) -> Optional[float]:
        denom = self.true_positives + self.false_negatives
        if denom == 0:
            return None
        return self.true_positives / denom

    @property
    def f1(self) -> Optional[float]:
        p = self.precision
        r = self.recall
        if p is None or r is None or (p + r) == 0:
            return None
        return 2 * p * r / (p + r)

    @property
    def fp_rate(self) -> Optional[float]:
        denom = self.true_positives + self.false_positives
        if denom == 0:
            return None
        return self.false_positives / denom

    @property
    def fn_rate(self) -> Optional[float]:
        denom = self.true_positives + self.false_negatives
        if denom == 0:
            return None
        return self.false_negatives / denom


def _analyze_code(code: str,
                  enable_rules: Optional[List[str]] = None
                  ) -> List[Tuple[str, int]]:
    """Run the analyzer on ``code`` and return (rule_id, lineno) findings.

    When ``enable_rules`` is given, only those rules are enabled, which lets
    each corpus case measure the accuracy of a specific rule in isolation.
    """
    import tempfile, os
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False,
                                     encoding="utf-8") as f:
        f.write(code)
        path = f.name
    try:
        analyzer = PyLintPro(path, use_cache=False, enabled_rules=enable_rules)
        # Isolate the requested rule(s): disable every other rule so that
        # findings from unrelated detectors don't pollute the measurement.
        if enable_rules is not None:
            wanted = set(enable_rules)
            for rule in analyzer.engine.registry.all():
                if rule.rule_id not in wanted:
                    analyzer.engine.disable(rule.rule_id)
        issues = analyzer.analyze()
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass
    findings = []
    for issue in issues:
        rule_id = issue.get("rule_id") or issue.get("type")
        lineno = issue.get("lineno", -1)
        findings.append((rule_id, lineno))
    return findings


def evaluate_case(code: str, expected: List[Tuple[str, int]],
                  case_id: str = "case", category: str = "general",
                  unexpected: Optional[List[Tuple[str, int]]] = None,
                  enable_rules: Optional[List[str]] = None
                  ) -> CaseResult:
    """Evaluate a single corpus case against ground truth.
    ...
    """
    reported = set(_analyze_code(code, enable_rules=enable_rules))
    expected_set = set(expected)
    unexpected_set = set(unexpected or [])

    true_positives = reported & expected_set
    # Reported findings not in expected ground truth are false positives,
    # except those explicitly listed as expected-but-not-reported is an FN.
    false_positives = (reported - expected_set) - unexpected_set
    # Also count reported findings that match "unexpected" as FP.
    false_positives |= (reported & unexpected_set)
    false_negatives = expected_set - reported

    return CaseResult(
        case_id=case_id,
        category=category,
        true_positives=len(true_positives),
        false_positives=len(false_positives),
        false_negatives=len(false_negatives),
        reported=sorted(reported),
        expected=sorted(expected),
    )


def evaluate_corpus(cases: List[Dict]) -> Dict[str, CategoryMetrics]:
    """Evaluate a list of corpus cases and aggregate metrics per category."""
    aggregated: Dict[str, CategoryMetrics] = {}
    for case in cases:
        cat = case.get("category", "general")
        result = evaluate_case(
            code=case["code"],
            expected=case.get("expected", []),
            case_id=case.get("id", "case"),
            category=cat,
            unexpected=case.get("unexpected"),
            enable_rules=case.get("enable_rules"),
        )
        m = aggregated.setdefault(cat, CategoryMetrics(category=cat))
        m.cases += 1
        m.true_positives += result.true_positives
        m.false_positives += result.false_positives
        m.false_negatives += result.false_negatives
    return aggregated


def format_metrics(metrics: Dict[str, CategoryMetrics]) -> str:
    """Human-readable summary of per-category metrics."""
    lines = [
        f"{'Category':<18} {'Cases':<6} {'TP':<5} {'FP':<5} {'FN':<5} "
        f"{'Prec':<7} {'Rec':<7} {'F1':<7}",
        "-" * 70,
    ]
    total_tp = total_fp = total_fn = 0
    for cat in sorted(metrics):
        m = metrics[cat]
        total_tp += m.true_positives
        total_fp += m.false_positives
        total_fn += m.false_negatives
        p = f"{m.precision:.3f}" if m.precision is not None else "n/a"
        r = f"{m.recall:.3f}" if m.recall is not None else "n/a"
        f1 = f"{m.f1:.3f}" if m.f1 is not None else "n/a"
        lines.append(
            f"{cat:<18} {m.cases:<6} {m.true_positives:<5} {m.false_positives:<5} "
            f"{m.false_negatives:<5} {p:<7} {r:<7} {f1:<7}"
        )
    denom_p = total_tp + total_fp
    denom_r = total_tp + total_fn
    tp_all = total_tp
    p_all = (tp_all / denom_p) if denom_p else 0.0
    r_all = (tp_all / denom_r) if denom_r else 0.0
    f1_all = (2 * p_all * r_all / (p_all + r_all)) if (p_all + r_all) else 0.0
    lines.append("-" * 70)
    lines.append(
        f"{'OVERALL':<18} {sum(m.cases for m in metrics.values()):<6} "
        f"{tp_all:<5} {total_fp:<5} {total_fn:<5} {p_all:.3f}   {r_all:.3f}   {f1_all:.3f}"
    )
    return "\n".join(lines)
