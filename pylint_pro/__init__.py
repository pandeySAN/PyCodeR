"""PyCodeR (a.k.a. PyLint Pro) — production-grade Python static analysis.

Version 3.0.0.

Public API:
    from pylint_pro import __version__
    from pylint_pro.core.engine import AnalysisEngine
    from pylint_pro.core.diagnostics import Diagnostic, DiagnosticCollection, Location, Severity
    from pylint_pro.core.rule_registry import Rule, RuleRegistry, build_default_registry
"""

__version__ = "3.0.0"

__all__ = ["__version__"]
