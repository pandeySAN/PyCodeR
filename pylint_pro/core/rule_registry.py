"""Centralized rule registry for PyCodeR.

Each analyzer check is represented by a :class:`Rule` with a stable id, name,
description, category, severity and an enabled/disabled flag.  The
:class:`RuleRegistry` is the single source of truth for which rules exist and
whether they are active.  Detectors register their rules with the registry and
the engine looks up rules by id when deciding what to run.

This replaces the ad-hoc rule-name strings used throughout the legacy CLI and
makes it possible to add new detectors without touching the CLI.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Callable, Any


@dataclass
class Rule:
    """A single analysis rule.

    Attributes:
        rule_id: Stable identifier (e.g. ``PY001``, ``SEC001``).
        name: Short human-readable name.
        description: Description of what the rule detects.
        category: Rule category (``type``, ``security``, ``performance``,
            ``correctness``, ``maintainability``).
        severity: Default severity level.
        enabled: Whether the rule is enabled by default.
        tags: Free-form tags for filtering (e.g. ``{"taint", "sql"}``).
        config: Free-form configuration options for the rule.
        precision: Measured precision (0.0-1.0) from the evaluation corpus,
            or ``None`` if not yet measured.
        recall: Measured recall (0.0-1.0) from the evaluation corpus, or
            ``None`` if not yet measured.
        detector: Callable that performs the detection (set by the engine).
    """

    rule_id: str
    name: str
    description: str
    category: str = "general"
    severity: str = "warning"
    enabled: bool = True
    tags: Set[str] = field(default_factory=set)
    config: Dict[str, Any] = field(default_factory=dict)
    precision: Optional[float] = None
    recall: Optional[float] = None
    detector: Optional[Callable[..., Any]] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "rule_id": self.rule_id,
            "name": self.name,
            "description": self.description,
            "category": self.category,
            "severity": self.severity,
            "enabled": self.enabled,
            "tags": sorted(self.tags),
            "config": self.config,
            "precision": self.precision,
            "recall": self.recall,
        }

    @property
    def f1(self) -> Optional[float]:
        """F1 score computed from measured precision and recall."""
        if self.precision is None or self.recall is None:
            return None
        if self.precision + self.recall == 0:
            return 0.0
        return 2 * self.precision * self.recall / (self.precision + self.recall)

    def copy(self) -> "Rule":
        """Return an independent copy of this rule.

        Registries must own their own :class:`Rule` instances so that
        enabling/disabling or reconfiguring one registry does not leak into
        another (e.g. during isolated evaluation runs).
        """
        return Rule(
            rule_id=self.rule_id,
            name=self.name,
            description=self.description,
            category=self.category,
            severity=self.severity,
            enabled=self.enabled,
            tags=set(self.tags),
            config=dict(self.config),
            precision=self.precision,
            recall=self.recall,
            detector=self.detector,
        )


class RuleRegistry:
    """Central registry of all analysis rules."""

    def __init__(self) -> None:
        self._rules: Dict[str, Rule] = {}
        self._categories: Dict[str, Set[str]] = {}

    def register(self, rule: Rule) -> None:
        """Register a rule.  Re-registering the same id replaces the old rule."""
        self._rules[rule.rule_id] = rule
        self._categories.setdefault(rule.category, set()).add(rule.rule_id)

    def get(self, rule_id: str) -> Optional[Rule]:
        return self._rules.get(rule_id)

    def all(self) -> List[Rule]:
        return list(self._rules.values())

    def enabled(self) -> List[Rule]:
        return [r for r in self._rules.values() if r.enabled]

    def disabled(self) -> List[Rule]:
        return [r for r in self._rules.values() if not r.enabled]

    def by_category(self, category: str) -> List[Rule]:
        return [self._rules[rid] for rid in self._categories.get(category, set())]

    def categories(self) -> List[str]:
        return sorted(self._categories.keys())

    def is_enabled(self, rule_id: str) -> bool:
        rule = self._rules.get(rule_id)
        return rule.enabled if rule else False

    def set_enabled(self, rule_id: str, enabled: bool) -> bool:
        rule = self._rules.get(rule_id)
        if rule is None:
            return False
        rule.enabled = enabled
        return True

    def configure(self, rule_id: str, config: Dict[str, Any]) -> bool:
        rule = self._rules.get(rule_id)
        if rule is None:
            return False
        rule.config.update(config)
        return True

    def remove(self, rule_id: str) -> bool:
        rule = self._rules.pop(rule_id, None)
        if rule is None:
            return False
        self._categories.get(rule.category, set()).discard(rule_id)
        return True

    def clear(self) -> None:
        self._rules.clear()
        self._categories.clear()


# ---------------------------------------------------------------------------
# Default rule set
# ---------------------------------------------------------------------------

# Correctness rules
PY001 = Rule(
    rule_id="PY001",
    name="undefined_variable",
    description="Variable used before definition on some execution path",
    category="correctness",
    severity="error",
    enabled=True,
    tags={"undefined", "dataflow"},
)

PY002 = Rule(
    rule_id="PY002",
    name="unused_variable",
    description="Variable assigned but never used",
    category="maintainability",
    severity="warning",
    enabled=True,
    tags={"unused", "maintainability"},
)

PY003 = Rule(
    rule_id="PY003",
    name="unreachable_code",
    description="Code that can never be executed",
    category="correctness",
    severity="warning",
    enabled=True,
    tags={"unreachable", "cfg"},
)

PY004 = Rule(
    rule_id="PY004",
    name="unused_import",
    description="Imported name never used in the file",
    category="maintainability",
    severity="warning",
    enabled=True,
    tags={"unused", "import"},
)

PY005 = Rule(
    rule_id="PY005",
    name="unused_function",
    description="Function defined but never called",
    category="maintainability",
    severity="info",
    enabled=True,
    tags={"unused", "dead_code"},
)

PY006 = Rule(
    rule_id="PY006",
    name="arg_count_mismatch",
    description="Function called with wrong number of arguments",
    category="correctness",
    severity="error",
    enabled=True,
    tags={"arguments", "call"},
)

PY007 = Rule(
    rule_id="PY007",
    name="infinite_loop",
    description="Loop that may never terminate",
    category="correctness",
    severity="error",
    enabled=True,
    tags={"loop", "termination"},
)

# Type rules
TYPE001 = Rule(
    rule_id="TYPE001",
    name="possible_none_dereference",
    description="Possible None dereference: method call or attribute access on a value that may be None",
    category="type",
    severity="error",
    enabled=True,
    tags={"none", "type", "dereference"},
)

TYPE002 = Rule(
    rule_id="TYPE002",
    name="type_mismatch",
    description="Operation on incompatible types",
    category="type",
    severity="warning",
    enabled=True,
    tags={"type", "mismatch"},
)

TYPE003 = Rule(
    rule_id="TYPE003",
    name="missing_return_type",
    description="Function without a return type annotation",
    category="type",
    severity="info",
    enabled=True,
    tags={"annotation", "type"},
)

# Security rules
SEC001 = Rule(
    rule_id="SEC001",
    name="sql_injection",
    description="SQL query built from untrusted input (string concatenation / formatting)",
    category="security",
    severity="critical",
    enabled=True,
    tags={"taint", "sql", "injection"},
)

SEC002 = Rule(
    rule_id="SEC002",
    name="command_injection",
    description="OS command built from untrusted input",
    category="security",
    severity="critical",
    enabled=True,
    tags={"taint", "command", "injection"},
)

SEC003 = Rule(
    rule_id="SEC003",
    name="hardcoded_credentials",
    description="Hardcoded password, API key, secret or token",
    category="security",
    severity="high",
    enabled=True,
    tags={"secrets", "credentials", "hardcoded"},
)

SEC004 = Rule(
    rule_id="SEC004",
    name="dangerous_function",
    description="Use of dangerous function (eval, exec, pickle.loads, ...)",
    category="security",
    severity="high",
    enabled=True,
    tags={"code_injection", "dangerous"},
)

SEC005 = Rule(
    rule_id="SEC005",
    name="path_traversal",
    description="File path built from untrusted input (path traversal / arbitrary file read/write)",
    category="security",
    severity="high",
    enabled=True,
    tags={"taint", "path_traversal", "file"},
)

SEC006 = Rule(
    rule_id="SEC006",
    name="ssrf",
    description="Network request to a URL built from untrusted input (server-side request forgery)",
    category="security",
    severity="high",
    enabled=True,
    tags={"taint", "ssrf", "network"},
)

SEC007 = Rule(
    rule_id="SEC007",
    name="unsafe_deserialization",
    description="Unsafe deserialization (pickle, yaml.load without a safe Loader)",
    category="security",
    severity="high",
    enabled=True,
    tags={"deserialization", "code_injection"},
)

SEC008 = Rule(
    rule_id="SEC008",
    name="weak_cryptography",
    description="Use of weak cryptographic algorithm (md5, sha1, des, rc4, ...)",
    category="security",
    severity="warning",
    enabled=True,
    tags={"crypto", "weak"},
)

SEC009 = Rule(
    rule_id="SEC009",
    name="insecure_temp_file",
    description="Insecure temporary file handling (predictable path, unsafe permissions)",
    category="security",
    severity="warning",
    enabled=True,
    tags={"temp_file", "filesystem"},
)

SEC010 = Rule(
    rule_id="SEC010",
    name="improper_tls_verification",
    description="TLS/SSL certificate verification disabled or improperly configured",
    category="security",
    severity="high",
    enabled=True,
    tags={"tls", "ssl", "network"},
)

SEC011 = Rule(
    rule_id="SEC011",
    name="sensitive_data_exposure",
    description="Potential exposure of sensitive data (logging, printing, or returning secrets/PII)",
    category="security",
    severity="warning",
    enabled=True,
    tags={"sensitive_data", "pii"},
)

SEC012 = Rule(
    rule_id="SEC012",
    name="unsafe_subprocess",
    description="Unsafe subprocess usage (shell=True with unsanitized input)",
    category="security",
    severity="high",
    enabled=True,
    tags={"taint", "subprocess", "command"},
)

# Performance rules
PERF001 = Rule(
    rule_id="PERF001",
    name="n_plus_one_query",
    description="Possible database/API call inside a loop (N+1 query pattern)",
    category="performance",
    severity="warning",
    enabled=True,
    tags={"performance", "n_plus_one"},
)

PERF002 = Rule(
    rule_id="PERF002",
    name="inefficient_string_concat",
    description="String concatenation in a loop",
    category="performance",
    severity="info",
    enabled=True,
    tags={"performance", "string"},
)

PERF003 = Rule(
    rule_id="PERF003",
    name="nested_loop",
    description="Nested loops with potentially high complexity",
    category="performance",
    severity="info",
    enabled=True,
    tags={"performance", "loop"},
)


def build_default_registry() -> RuleRegistry:
    """Build a registry populated with the default rule set.

    Each rule is copied so that the returned registry owns independent rule
    instances; enabling/disabling or reconfiguring them does not affect other
    registries (or the module-level rule constants).
    """
    registry = RuleRegistry()
    for rule in (
        PY001, PY002, PY003, PY004, PY005, PY006, PY007,
        TYPE001, TYPE002, TYPE003,
        SEC001, SEC002, SEC003, SEC004, SEC005, SEC006, SEC007, SEC008, SEC009,
        PERF001, PERF002, PERF003,
    ):
        registry.register(rule.copy())
    return registry
