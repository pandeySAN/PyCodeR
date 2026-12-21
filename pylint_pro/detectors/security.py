"""Security analysis for PyCodeR.

Combines:

* **Interprocedural taint tracking** (``pylint_pro.analysis.taint``): follows
  untrusted data from sources (``input()``, ``request.args.get()``, file /
  socket reads, ...) to sinks (``os.system``, ``cursor.execute``, ``eval``,
  ``pickle.load``, ...) and reports findings with source-to-sink traces.
* **Pattern-based checks**: hardcoded credentials, dangerous functions, weak
  cryptography, unsafe deserialization, improper TLS verification, insecure
  temporary-file handling, sensitive-data exposure.

Every finding is a :class:`~pylint_pro.core.diagnostics.Diagnostic` with a
stable rule ID, severity, confidence, location, evidence and (for taint
findings) a full source-to-sink trace.

Supported patterns and limitations are documented in the README and
``docs/evaluation.md``.  This engine does *not* claim complete security
coverage; it detects the patterns listed below.
"""

from __future__ import annotations

import ast
import re
from typing import List, Optional, Set

from ..analysis.taint import analyze_taint
from ..core.diagnostics import (
    DataFlowStep,
    Diagnostic,
    Location,
    Severity,
)
from ..cfg.cfg_builder import build_cfg


# ---------------------------------------------------------------------------
# Rule ID -> check gating.  A check only runs if its rule is enabled (or if no
# gating set is provided, which means "run everything").
# ---------------------------------------------------------------------------

ALL_SECURITY_RULES = {
    "SEC001", "SEC002", "SEC003", "SEC004", "SEC005", "SEC006", "SEC007",
    "SEC008", "SEC009", "SEC010", "SEC011", "SEC012",
}

# Rules implemented via the interprocedural taint engine.
TAINT_RULES = {
    "SEC001",  # sql_injection
    "SEC002",  # command_injection
    "SEC005",  # path_traversal
    "SEC006",  # ssrf
    "SEC012",  # unsafe_subprocess
}


def _enabled(enabled_rules: Optional[Set[str]], rule_id: str) -> bool:
    if enabled_rules is None:
        return True
    return rule_id in enabled_rules


# ---------------------------------------------------------------------------
# Pattern-based checks
# ---------------------------------------------------------------------------

# Weak hash / cipher names.  A call is flagged when the function being invoked
# is one of these (e.g. ``hashlib.md5(...)``, ``Crypto.Cipher.DES.new(...)``).
WEAK_CRYPTO_NAMES = {
    "md5", "sha1", "sha224",
    "des", "rc4", "rc2", "blowfish",
    "md4", "md2",
}

# TLS/SSL calls that disable verification.
TLS_DISABLE_CALLS = {
    ("ssl", "create_default_context"): {"check_hostname", "verify_mode"},
    ("urllib3", "disable_warnings"): set(),
}

# Insecure temporary-file creation.
INSECURE_TEMP_CALLS = {
    "tempfile.mktemp",
    "tempfile.mkstemp",
    "os.tmpfile",
}

# Sensitive variable names whose value should not be logged/printed/returned.
SENSITIVE_NAMES = {
    "password", "passwd", "pwd", "secret", "api_key", "apikey",
    "access_token", "accesstoken", "refresh_token", "refreshtoken",
    "private_key", "privatekey", "session_id", "sessionid",
    "auth_token", "authtoken", "credit_card", "creditcard",
    "ssn", "social_security",
}


def _is_weak_crypto_call(node: ast.Call) -> bool:
    name = _call_full_name(node)
    if name is None:
        return False
    parts = name.split(".")
    leaf = parts[-1].lower()
    # hashlib.md5(...), hashlib.sha1(...), Crypto.Cipher.DES.new(...)
    if leaf in WEAK_CRYPTO_NAMES:
        return True
    # module.function where the attribute is a weak algorithm constructor
    if len(parts) >= 2 and parts[-2].lower() == "hashlib" and leaf in ("md5", "sha1", "sha224", "md4", "md2"):
        return True
    return False


def _is_tls_disable(node: ast.Call) -> bool:
    name = _call_full_name(node)
    if name is None:
        return False
    parts = name.split(".")
    if len(parts) >= 2:
        mod, func = parts[-2], parts[-1]
        if (mod, func) in TLS_DISABLE_CALLS:
            return True
    # requests.get(..., verify=False)
    if name.endswith(("get", "post", "put", "patch", "delete", "head", "request")):
        for kw in node.keywords:
            if kw.arg == "verify" and isinstance(kw.value, ast.Constant) and kw.value is False:
                return True
    return False


def _is_insecure_temp_call(node: ast.Call) -> bool:
    name = _call_full_name(node)
    return name in INSECURE_TEMP_CALLS


def _call_full_name(node: ast.Call) -> Optional[str]:
    func = node.func
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        parts: List[str] = []
        cur: ast.AST = func
        while isinstance(cur, ast.Attribute):
            parts.append(cur.attr)
            cur = cur.value
        if isinstance(cur, ast.Name):
            parts.append(cur.id)
            return ".".join(reversed(parts))
        return func.attr
    return None


def _is_log_or_print_call(node: ast.Call) -> bool:
    name = _call_full_name(node)
    if name is None:
        return False
    parts = name.split(".")
    leaf = parts[-1].lower()
    if leaf in {"debug", "info", "warning", "error", "critical", "exception", "log"}:
        return True
    if name in {"print", "pprint"}:
        return True
    return False


def _expr_mentions_sensitive(node: ast.AST) -> bool:
    """Heuristic: does this expression reference a sensitive value?"""
    if isinstance(node, ast.Name):
        return node.id.lower() in SENSITIVE_NAMES
    if isinstance(expr_is_literal := node, ast.Constant):
        if isinstance(node.value, str):
            low = node.value.lower()
            return any(s in low for s in ("password", "secret", "token", "api_key", "credential"))
        return False
    if isinstance(node, ast.Call):
        return any(_expr_mentions_sensitive(a) for a in node.args) or any(
            _expr_mentions_sensitive(kw.value) for kw in node.keywords if kw.arg is not None)
    if isinstance(node, ast.BinOp):
        return _expr_mentions_sensitive(node.left) or _expr_mentions_sensitive(node.right)
    if isinstance(node, ast.JoinedStr):
        return any(_expr_mentions_sensitive(v) for v in node.values if isinstance(v, ast.AST))
    if isinstance(node, ast.Attribute):
        return _expr_mentions_sensitive(node.value)
    return False


# ---------------------------------------------------------------------------
# Security scanner
# ---------------------------------------------------------------------------

class SecurityScanner:
    def __init__(self, tree, source_code=None, filepath="", enabled_rules=None):
        self.tree = tree
        self.source_code = source_code
        self.filepath = filepath
        self.enabled_rules = set(enabled_rules) if enabled_rules else None
        self.results: List[Diagnostic] = []

    def scan(self) -> List[Diagnostic]:
        # Taint-driven checks (interprocedural, with source-to-sink traces).
        if any(_enabled(self.enabled_rules, r) for r in TAINT_RULES):
            try:
                cfg = build_cfg(self.tree)
                taint_results = analyze_taint(self.tree, cfg,
                                              filepath=self.filepath)
                for d in taint_results:
                    if _enabled(self.enabled_rules, d.rule_id):
                        self.results.append(d)
            except Exception:
                # Taint analysis must never crash the whole scan.
                pass

        # Pattern-based checks.
        self._check_hardcoded_credentials()
        self._check_dangerous_functions()
        self._check_weak_cryptography()
        self._check_unsafe_deserialization()
        self._check_improper_tls()
        self._check_insecure_temp_file()
        self._check_sensitive_data_exposure()

        return self.results

    # -- pattern checks ---------------------------------------------------

    def _add(self, rule_id: str, message: str, lineno: int,
             severity=Severity.HIGH, category="security",
             confidence=0.85, evidence=None, tags=None,
             node: Optional[ast.AST] = None) -> None:
        if not _enabled(self.enabled_rules, rule_id):
            return
        loc = None
        if node is not None:
            loc = Location(
                path=self.filepath,
                line=getattr(node, "lineno", lineno),
                column=getattr(node, "col_offset", 0),
            )
        elif lineno >= 0:
            loc = Location(path=self.filepath, line=lineno)
        self.results.append(Diagnostic(
            rule_id=rule_id,
            message=message,
            severity=severity,
            category=category,
            location=loc,
            evidence=evidence,
            confidence=confidence,
            tags=set(tags or []),
        ))

    def _check_hardcoded_credentials(self):
        if not _enabled(self.enabled_rules, "SEC003"):
            return
        patterns = [
            (r'(?i)password\s*=\s*["\'][^"\']{3,}["\']', "hardcoded_password"),
            (r'(?i)api[_-]?key\s*=\s*["\'][^"\']{3,}["\']', "hardcoded_api_key"),
            (r'(?i)secret\s*=\s*["\'][^"\']{3,}["\']', "hardcoded_secret"),
            (r'(?i)token\s*=\s*["\'][^"\']{3,}["\']', "hardcoded_token"),
        ]
        if self.source_code is None:
            return
        lines = self.source_code.split("\n")
        for i, line in enumerate(lines):
            for pattern, _kind in patterns:
                if re.search(pattern, line):
                    self._add(
                        "SEC003",
                        "Hardcoded credential detected (password / API key / secret / token)",
                        i + 1,
                        severity=Severity.HIGH,
                        evidence=line.strip(),
                        tags={"secrets", "hardcoded"},
                    )
                    break

    def _check_dangerous_functions(self):
        if not _enabled(self.enabled_rules, "SEC004"):
            return
        dangerous = {
            "eval": ("SEC004", Severity.CRITICAL,
                     "Use of eval() can execute arbitrary code"),
            "exec": ("SEC004", Severity.CRITICAL,
                     "Use of exec() can execute arbitrary code"),
            "compile": ("SEC004", Severity.HIGH,
                        "Use of compile() with untrusted input can execute code"),
            "__import__": ("SEC004", Severity.HIGH,
                           "Use of __import__() for dynamic imports can be dangerous"),
        }
        class Visitor(ast.NodeVisitor):
            def __init__(self, scanner):
                self.scanner = scanner
            def visit_Call(self, node):
                name = _call_full_name(node)
                if name in dangerous:
                    rule_id, sev, msg = dangerous[name]
                    self.scanner._add(rule_id, msg, node.lineno,
                                      severity=sev,
                                      evidence=_src_line(self.scanner, node),
                                      tags={"code_injection", "dangerous"},
                                      node=node)
                # pickle.load / pickle.loads
                if isinstance(node.func, ast.Attribute) and node.func.attr in {"load", "loads"}:
                    obj = _call_full_name(node)  # may be pickle.loads
                    if obj and obj.startswith("pickle"):
                        self.scanner._add("SEC007", "Unsafe deserialization with pickle.load/pickle.loads",
                                          node.lineno, severity=Severity.HIGH,
                                          evidence=_src_line(scanner, node),
                                          tags={"deserialization", "code_injection"}, node=node)
                # yaml.load without safe loader
                if (isinstance(node.func, ast.Attribute) and node.func.attr == "load"
                        and _call_full_name(node) and _call_full_name(node).startswith("yaml")):
                    safe = any(kw.arg == "Loader" for kw in node.keywords)
                    if not safe:
                        self.scanner._add("SEC007", "Unsafe deserialization with yaml.load (no safe Loader)",
                                          node.lineno, severity=Severity.HIGH,
                                          evidence=_src_line(scanner, node),
                                          tags={"deserialization", "code_injection"}, node=node)
                self.generic_visit(node)
        Visitor(self).visit(self.tree)

    def _check_weak_cryptography(self):
        if not _enabled(self.enabled_rules, "SEC008"):
            return
        class Visitor(ast.NodeVisitor):
            def __init__(self, scanner):
                self.scanner = scanner
            def visit_Call(self, node):
                if _is_weak_crypto_call(node):
                    name = _call_full_name(node) or "<crypto>"
                    self.scanner._add("SEC008",
                                      f"Weak cryptographic algorithm '{name}'",
                                      node.lineno, severity=Severity.WARNING,
                                      evidence=_src_line(self.scanner, node),
                                      tags={"crypto", "weak"}, node=node)
                self.generic_visit(node)
        Visitor(self).visit(self.tree)

    def _check_unsafe_deserialization(self):
        # Covered largely by _check_dangerous_functions (pickle, yaml).
        # Additional: marshal.loads, dill.load.
        if not _enabled(self.enabled_rules, "SEC007"):
            return
        class Visitor(ast.NodeVisitor):
            def __init__(self, scanner):
                self.scanner = scanner
            def visit_Call(self, node):
                name = _call_full_name(node)
                if name in {"marshal.loads", "dill.load", "dill.loads"}:
                    self.scanner._add("SEC007",
                                      f"Unsafe deserialization with '{name}'",
                                      node.lineno, severity=Severity.HIGH,
                                      evidence=_src_line(self.scanner, node),
                                      tags={"deserialization", "code_injection"}, node=node)
                self.generic_visit(node)
        Visitor(self).visit(self.tree)

    def _check_improper_tls(self):
        if not _enabled(self.enabled_rules, "SEC010"):
            return
        class Visitor(ast.NodeVisitor):
            def __init__(self, scanner):
                self.scanner = scanner
            def visit_Call(self, node):
                if _is_tls_disable(node):
                    name = _call_full_name(node) or "<tls>"
                    self.scanner._add("SEC010",
                                      f"TLS/SSL verification disabled or improperly configured ({name})",
                                      node.lineno, severity=Severity.HIGH,
                                      evidence=_src_line(self.scanner, node),
                                      tags={"tls", "ssl"}, node=node)
                self.generic_visit(node)
        Visitor(self).visit(self.tree)

    def _check_insecure_temp_file(self):
        if not _enabled(self.enabled_rules, "SEC009"):
            return
        class Visitor(ast.NodeVisitor):
            def __init__(self, scanner):
                self.scanner = scanner
            def visit_Call(self, node):
                if _is_insecure_temp_call(node):
                    name = _call_full_name(node) or "<tempfile>"
                    self.scanner._add("SEC009",
                                      f"Insecure temporary file handling ({name})",
                                      node.lineno, severity=Severity.WARNING,
                                      evidence=_src_line(self.scanner, node),
                                      tags={"temp_file", "filesystem"}, node=node)
                self.generic_visit(node)
        Visitor(self).visit(self.tree)

    def _check_sensitive_data_exposure(self):
        if not _enabled(self.enabled_rules, "SEC011"):
            return
        class Visitor(ast.NodeVisitor):
            def __init__(self, scanner):
                self.scanner = scanner
            def visit_Call(self, node):
                if _is_log_or_print_call(node):
                    if any(_expr_mentions_sensitive(a) for a in node.args) or any(
                            _expr_mentions_sensitive(kw.value) for kw in node.keywords if kw.arg is not None):
                        name = _call_full_name(node) or "<call>"
                        self.scanner._add("SEC011",
                                          f"Sensitive data may be exposed via {name}()",
                                          node.lineno, severity=Severity.WARNING,
                                          evidence=_src_line(self.scanner, node),
                                          tags={"sensitive_data", "pii"}, node=node)
                self.generic_visit(node)
        Visitor(self).visit(self.tree)


def _src_line(scanner: SecurityScanner, node: ast.AST) -> Optional[str]:
    if scanner.source_code is None:
        return None
    lines = scanner.source_code.split("\n")
    idx = getattr(node, "lineno", 1) - 1
    if 0 <= idx < len(lines):
        return lines[idx].strip()
    return None


def scan_security(tree, source_code=None, filepath="", enabled_rules=None):
    """Entry point for security scanning.

    Returns a list of :class:`Diagnostic` (backwards-compatible: the engine
    also accepts plain dicts).
    """
    scanner = SecurityScanner(tree, source_code=source_code, filepath=filepath,
                              enabled_rules=enabled_rules)
    return scanner.scan()
