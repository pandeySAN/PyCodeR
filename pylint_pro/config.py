"""Configuration loading for PyCodeR.

PyCodeR reads an optional ``.pylintpro.toml`` (or ``pycoder.toml``) file from
the current working directory (or a path passed with ``--config``).

Example ``.pylintpro.toml``::

    [tool.pycoder]
    enable = ["SEC001", "PY001", "SEC005"]
    disable = ["PERF003"]
    exclude = ["tests/", "build/", "*.egg-info"]
    cache_dir = ".pycoder-cache"

    [tool.pycoder.rules.SEC001]
    severity = "critical"
    enabled = true
    # rule-specific free-form config
    max_complexity = 10

    [tool.pycoder.rules.TYPE001]
    confidence_threshold = 0.7

Only the ``[tool.pycoder]`` table is required; all keys are optional.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Any
from pathlib import Path


DEFAULT_CONFIG_FILES = (".pylintpro.toml", "pycoder.toml")


def _parse_toml(text: str) -> Dict[str, Any]:
    """Parse a TOML file, using the best available parser.

    Python 3.11+ provides :mod:`tomllib`.  Fall back to the ``tomli`` package
    if installed, otherwise to a small built-in parser that handles the subset
    of TOML used by PyCodeR config files (sections, scalars, lists).
    """
    try:
        import tomllib  # Python 3.11+

        def _loads(s: str) -> Dict[str, Any]:
            return tomllib.loads(s)

        return _loads(text)
    except ModuleNotFoundError:
        pass
    try:
        import tomli  # type: ignore

        def _loads(s: str) -> Dict[str, Any]:
            return tomli.loads(s)

        return _loads(text)
    except ModuleNotFoundError:
        pass
    return _minimal_toml(text)


def _minimal_toml(text: str) -> Dict[str, Any]:
    """Minimal TOML subset parser (sections, str/int/bool, lists of strings)."""

    result: Dict[str, Any] = {}
    current: Dict[str, Any] = result
    current_path: List[str] = []

    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip()
            parts = [p.strip() for p in section.split(".")]
            # Navigate/create nested tables.
            cur = result
            current_path = parts
            for p in parts:
                cur = cur.setdefault(p, {})
            current = cur
            continue
        if "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip()
        current[key] = _parse_value(value)

    return result


def _parse_value(value: str) -> Any:
    if value.startswith("{") and value.endswith("}"):
        return _parse_inline_table(value)
    if value.startswith("[") and value.endswith("]"):
        return _parse_list(value)
    if value.lower() == "true":
        return True
    if value.lower() == "false":
        return False
    if value.lower() == "null" or value.lower() == "none":
        return None
    try:
        return int(value)
    except ValueError:
        pass
    try:
        return float(value)
    except ValueError:
        pass
    if (value.startswith('"') and value.endswith('"')) or (
        value.startswith("'") and value.endswith("'")
    ):
        return value[1:-1]
    return value


def _parse_list(value: str) -> List[Any]:
    inner = value[1:-1].strip()
    if not inner:
        return []
    items: List[Any] = []
    for part in _split_toml_list(inner):
        part = part.strip()
        items.append(_parse_value(part))
    return items


def _split_toml_list(inner: str) -> List[str]:
    items: List[str] = []
    buf = ""
    in_string = False
    quote_char = ""
    depth = 0
    for ch in inner:
        if in_string:
            buf += ch
            if ch == quote_char:
                in_string = False
            continue
        if ch in "\"'":
            in_string = True
            quote_char = ch
            buf += ch
            continue
        if ch in "[{":
            depth += 1
            buf += ch
            continue
        if ch in "]}":
            depth -= 1
            buf += ch
            continue
        if ch == "," and depth == 0:
            items.append(buf)
            buf = ""
            continue
        buf += ch
    if buf.strip():
        items.append(buf)
    return items


def _parse_inline_table(value: str) -> Dict[str, Any]:
    inner = value[1:-1].strip()
    if not inner:
        return {}
    result: Dict[str, Any] = {}
    # Very simple: "key = value, key2 = value2" (no nested tables/lists).
    for part in _split_toml_list(inner):
        if "=" not in part:
            continue
        key, _, val = part.partition("=")
        result[key.strip()] = _parse_value(val.strip())
    return result


@dataclass
class RuleConfig:
    enabled: Optional[bool] = None
    severity: Optional[str] = None
    config: Dict[str, Any] = field(default_factory=dict)


@dataclass
class Config:
    enable: List[str] = field(default_factory=list)
    disable: List[str] = field(default_factory=list)
    exclude: List[str] = field(default_factory=list)
    cache_dir: str = ".pycoder-cache"
    jobs: int = 1
    rules: Dict[str, RuleConfig] = field(default_factory=dict)
    source_file: Optional[str] = None


def _find_config_file(start: Path, explicit: Optional[str] = None) -> Optional[Path]:
    if explicit:
        p = Path(explicit)
        return p if p.exists() else None
    # Search from start directory upward (but stop at filesystem root).
    current = start.resolve()
    for _ in range(50):
        for name in DEFAULT_CONFIG_FILES:
            candidate = current / name
            if candidate.is_file():
                return candidate
        if current.parent == current:
            break
        current = current.parent
    return None


def load_config(config_path: Optional[str] = None,
                start_dir: str = ".") -> Config:
    """Load configuration from a config file, returning defaults if none found."""
    start = Path(start_dir)
    config_file = _find_config_file(start, config_path)
    cfg = Config()

    if config_file is not None:
        cfg.source_file = str(config_file)
        try:
            text = config_file.read_text(encoding="utf-8")
            data = _parse_toml(text)
        except (OSError, ValueError):
            # Unreadable/invalid config: use defaults, do not crash.
            return cfg

        tool = data.get("tool", {})
        if not isinstance(tool, dict):
            return cfg
        pycoder = tool.get("pycoder", {})
        if not isinstance(pycoder, dict):
            return cfg

        cfg.enable = list(pycoder.get("enable", []) or [])
        cfg.disable = list(pycoder.get("disable", []) or [])
        cfg.exclude = list(pycoder.get("exclude", []) or [])
        if isinstance(pycoder.get("cache_dir"), str):
            cfg.cache_dir = pycoder["cache_dir"]

        rules_table = pycoder.get("rules", {})
        if isinstance(rules_table, dict):
            for rule_id, rule_data in rules_table.items():
                if not isinstance(rule_data, dict):
                    continue
                rc = RuleConfig()
                if "enabled" in rule_data:
                    rc.enabled = bool(rule_data["enabled"])
                if "severity" in rule_data:
                    rc.severity = str(rule_data["severity"])
                rc.config = {k: v for k, v in rule_data.items()
                             if k not in ("enabled", "severity")}
                cfg.rules[rule_id] = rc

    return cfg
