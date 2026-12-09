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
        config: Free-form configuration options for the rule.
        detector: Callable that performs the detection (set by the engine).
    """

    rule_id: str
    name: str
    description: str
    category: str = "general"
    severity: str = "warning"
    enabled: bool = True
    config: Dict[str, Any] = field(default_factory=dict)
    detector: Optional[Callable[..., Any]] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "rule_id": self.rule_id,
            "name": self.name,
            "description": self.description,
            "category": self.category,
            "severity": self.severity,
            "enabled": self.enabled,
            "config": self.config,
        }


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
)

PY002 = Rule(
    rule_id="PY002",
    name="unused_variable",
    description="Variable assigned but never used",
    category="maintainability",
    severity="warning",
    enabled=True,
)

PY003 = Rule(
    rule_id="PY003",
    name="unreachable_code",
    description="Code that can never be executed",
    category="correctness",
    severity="warning",
    enabled=True,
)

PY004 = Rule(
    rule_id="PY004",
    name="unused_import",
    description="Imported name never used in the file",
    category="maintainability",
    severity="warning",
    enabled=True,
)

PY005 = Rule(
    rule_id="PY005",
    name="unused_function",
    description="Function defined but never called",
    category="maintainability",
    severity="info",
    enabled=True,
)

PY006 = Rule(
    rule_id="PY006",
    name="arg_count_mismatch",
    description="Function called with wrong number of arguments",
    category="correctness",
    severity="error",
    enabled=True,
)

PY007 = Rule(
    rule_id="PY007",
    name="infinite_loop",
    description="Loop that may never terminate",
    category="correctness",
    severity="error",
    enabled=True,
)

# Type rules
TYPE001 = Rule(
    rule_id="TYPE001",
    name="possible_none_dereference",
    description="Possible None dereference: method call or attribute access on a value that may be None",
    category="type",
    severity="error",
    enabled=True,
)

TYPE002 = Rule(
    rule_id="TYPE002",
    name="type_mismatch",
    description="Operation on incompatible types",
    category="type",
    severity="warning",
    enabled=True,
)

TYPE003 = Rule(
    rule_id="TYPE003",
    name="missing_return_type",
    description="Function without a return type annotation",
    category="type",
    severity="info",
    enabled=True,
)

# Security rules
SEC001 = Rule(
    rule_id="SEC001",
    name="sql_injection",
    description="SQL query built from untrusted input (string concatenation / formatting)",
    category="security",
    severity="critical",
    enabled=True,
)

SEC002 = Rule(
    rule_id="SEC002",
    name="command_injection",
    description="OS command built from untrusted input",
    category="security",
    severity="critical",
    enabled=True,
)

SEC003 = Rule(
    rule_id="SEC003",
    name="hardcoded_credentials",
    description="Hardcoded password, API key, secret or token",
    category="security",
    severity="high",
    enabled=True,
)

SEC004 = Rule(
    rule_id="SEC004",
    name="dangerous_function",
    description="Use of dangerous function (eval, exec, pickle.loads, ...)",
    category="security",
    severity="high",
    enabled=True,
)

SEC005 = Rule(
    rule_id="SEC005",
    name="path_traversal",
    description="File path built from untrusted input (path traversal)",
    category="security",
    severity="high",
    enabled=True,
)

SEC006 = Rule(
    rule_id="SEC006",
    name="ssrf",
    description="Network request to a URL built from untrusted input (SSRF)",
    category="security",
    severity="high",
    enabled=True,
)

SEC007 = Rule(
    rule_id="SEC007",
    name="unsafe_deserialization",
    description="Unsafe deserialization (pickle, yaml.load without Loader)",
    category="security",
    severity="high",
    enabled=True,
)

SEC008 = Rule(
    rule_id="SEC008",
    name="weak_cryptography",
    description="Use of weak cryptographic algorithm (md5, sha1, des, ...)",
    category="security",
    severity="warning",
    enabled=True,
)

SEC009 = Rule(
    rule_id="SEC009",
    name="insecure_temp_file",
    description="Insecure temporary file handling",
    category="security",
    severity="warning",
    enabled=True,
)

# Performance rules
PERF001 = Rule(
    rule_id="PERF001",
    name="n_plus_one_query",
    description="Possible database/API call inside a loop (N+1 query pattern)",
    category="performance",
    severity="warning",
    enabled=True,
)

PERF002 = Rule(
    rule_id="PERF002",
    name="inefficient_string_concat",
    description="String concatenation in a loop",
    category="performance",
    severity="info",
    enabled=True,
)

PERF003 = Rule(
    rule_id="PERF003",
    name="nested_loop",
    description="Nested loops with potentially high complexity",
    category="performance",
    severity="info",
    enabled=True,
)


def build_default_registry() -> RuleRegistry:
    """Build a registry populated with the default rule set."""
    registry = RuleRegistry()
    for rule in (
        PY001, PY002, PY003, PY004, PY005, PY006, PY007,
        TYPE001, TYPE002, TYPE003,
        SEC001, SEC002, SEC003, SEC004, SEC005, SEC006, SEC007, SEC008, SEC009,
        PERF001, PERF002, PERF003,
    ):
        registry.register(rule)
    return registry
