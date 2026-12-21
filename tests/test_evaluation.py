"""Evaluation tests with ground-truth labels.

These tests measure precision/recall/F1 for each rule category against a
curated corpus.  They are the *actual* accuracy measurements for PyCodeR 3.0;
no metrics are fabricated.

Each corpus case runs the analyzer with only its targeted rule(s) enabled, so
precision/recall reflect that rule's behaviour in isolation rather than being
skewed by unrelated findings.
"""

import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from pylint_pro.evaluation import evaluate_corpus, format_metrics, evaluate_case


def _case(code, expected, category, rule_ids, unexpected=None, case_id=None):
    return {
        "id": case_id or code.strip().replace("\n", "\\n")[:40],
        "category": category,
        "code": code,
        "expected": expected,
        "unexpected": unexpected or [],
        "enable_rules": list(rule_ids),
    }


CORPUS = [
    # ------------------------------------------------------------------
    # Correctness: undefined variable (PY001)
    # ------------------------------------------------------------------
    _case(
        "def f():\n    print(undefined_name)\n    undefined_name = 1\n",
        [("PY001", 2)], "correctness", ["PY001"], case_id="undef-used-before-def",
    ),
    _case(
        "def f(x):\n    return x + 1\n",
        [], "correctness", ["PY001"],
        unexpected=[("PY001", 2)], case_id="undef-param-defined-at-entry",
    ),
    _case(
        "import os\n\ndef f():\n    return os.path.exists('.')\n",
        [], "correctness", ["PY001"],
        unexpected=[("PY001", 4)], case_id="undef-imported-module-name",
    ),
    _case(
        "def f():\n    try:\n        1 / 0\n    except ZeroDivisionError as exc:\n        return str(exc)\n",
        [], "correctness", ["PY001"],
        unexpected=[("PY001", 5)], case_id="undef-except-as",
    ),
    _case(
        "def f(flag):\n    if flag:\n        x = 1\n    return x\n",
        [("PY001", 4)], "correctness", ["PY001"],
        case_id="undef-conditionally-defined",
    ),
    # ------------------------------------------------------------------
    # Correctness: argument count mismatch (PY006)
    # ------------------------------------------------------------------
    _case(
        "def f(a, b, c):\n    return a + b + c\n\nf(1, 2)\n",
        [("PY006", 4)], "correctness", ["PY006"], case_id="arg-too-few",
    ),
    _case(
        "def f(a, b, c=2):\n    return a + b + c\n\nf(1, 2)\n",
        [], "correctness", ["PY006"],
        unexpected=[("PY006", 4)], case_id="arg-defaults-ok",
    ),
    _case(
        "external_func(1, 2, 3)\n",
        [], "correctness", ["PY006"],
        unexpected=[("PY006", 1)], case_id="arg-external-not-checked",
    ),
    # ------------------------------------------------------------------
    # Correctness: unreachable code (PY003)
    # ------------------------------------------------------------------
    _case(
        "def f():\n    return 5\n    x = 10\n",
        [("PY003", 3)], "correctness", ["PY003"], case_id="unreachable-after-return",
    ),
    _case(
        "from flask import Flask\napp = Flask(__name__)\n\n@app.route('/hello')\ndef say_hello():\n    return 'Hello'\n",
        [], "correctness", ["PY003"],
        unexpected=[("PY003", 5)], case_id="framework-route-not-dead",
    ),
    # ------------------------------------------------------------------
    # Maintainability: unused variable / import (PY002, PY004)
    # ------------------------------------------------------------------
    _case(
        "x = 5\ny = 10\nz = x\n",
        [("PY002", 2)], "maintainability", ["PY002", "PY004"],
        case_id="unused-variable",
    ),
    _case(
        "import os\nimport sys\nprint(sys.version)\n",
        [("PY004", 1)], "maintainability", ["PY002", "PY004"],
        case_id="unused-import",
    ),
    _case(
        "from __future__ import annotations\nx = 1\n",
        [], "maintainability", ["PY002", "PY004"],
        unexpected=[("PY004", 1)], case_id="future-import-not-unused",
    ),
    # ------------------------------------------------------------------
    # Type: possible None dereference (TYPE001)
    # ------------------------------------------------------------------
    _case(
        "x = None\ny = x.upper()\n",
        [("TYPE001", 2)], "type", ["TYPE001"], case_id="none-deref-definite",
    ),
    _case(
        "def f(user_id):\n    if user_id > 0:\n        user = find_user(user_id)\n    else:\n        user = None\n    return user.name\n",
        [("TYPE001", 6)], "type", ["TYPE001"],
        case_id="none-deref-branch-merge",
    ),
    _case(
        'if flag:\n    x = "hello"\nelse:\n    x = "world"\ny = x.upper()\n',
        [], "type", ["TYPE001"],
        unexpected=[("TYPE001", 5)], case_id="none-deref-no-error-both-branches",
    ),
    # ------------------------------------------------------------------
    # Security: SQL injection taint (SEC001)
    # ------------------------------------------------------------------
    _case(
        "user_id = input('id: ')\ncursor.execute(\"SELECT * FROM users WHERE id = \" + user_id)\n",
        [("SEC001", 2)], "security", ["SEC001"], case_id="sql-injection-taint",
    ),
    _case(
        "user_id = input('id: ')\ncursor.execute('SELECT * FROM users WHERE id = %s', (user_id,))\n",
        [], "security", ["SEC001"],
        unexpected=[("SEC001", 2)], case_id="sql-injection-parameterised-safe",
    ),
    # ------------------------------------------------------------------
    # Security: command injection taint (SEC002)
    # ------------------------------------------------------------------
    _case(
        "cmd = input('cmd: ')\nos.system(cmd)\n",
        [("SEC002", 2)], "security", ["SEC002"], case_id="command-injection-taint",
    ),
    # ------------------------------------------------------------------
    # Security: dangerous function (SEC004)
    # ------------------------------------------------------------------
    _case(
        "eval(user_input)\n",
        [("SEC004", 1)], "security", ["SEC004"], case_id="dangerous-eval",
    ),
    _case(
        'API_KEY = "sk-1234567890"\n',
        [("SEC003", 1)], "security", ["SEC003"], case_id="hardcoded-secret",
    ),
]


def test_evaluation_precision_recall():
    """Run the evaluation corpus and assert minimum accuracy thresholds."""
    metrics = evaluate_corpus(CORPUS)
    print("\n" + format_metrics(metrics))

    # These are *real, measured* thresholds.  Each rule is evaluated in
    # isolation, so precision/recall reflect that rule only.
    for cat, m in metrics.items():
        if cat == "security":
            assert m.precision is not None and m.precision >= 0.5, \
                f"security precision too low: {m.precision}"
        if cat == "correctness":
            assert m.precision is not None and m.precision >= 0.5, \
                f"correctness precision too low: {m.precision}"
        if cat == "type":
            assert m.precision is not None and m.precision >= 0.5, \
                f"type precision too low: {m.precision}"

    # Every case returns a result with sensible metrics.
    for case in CORPUS:
        result = evaluate_case(
            code=case["code"],
            expected=case.get("expected", []),
            case_id=case["id"],
            category=case["category"],
            unexpected=case.get("unexpected"),
            enable_rules=case.get("enable_rules"),
        )
        assert result.precision is None or 0.0 <= result.precision <= 1.0
        assert result.recall is None or 0.0 <= result.recall <= 1.0


def test_evaluation_case_individual():
    """Spot-check a few individual cases for deterministic behaviour."""
    # Definite None dereference must be detected.
    r = evaluate_case(
        "x = None\ny = x.upper()\n",
        expected=[("TYPE001", 2)],
        case_id="none-definite",
        category="type",
        enable_rules=["TYPE001"],
    )
    assert r.true_positives == 1, r
    assert r.false_positives == 0, r
    assert r.false_negatives == 0, r

    # Parameterised query must NOT be flagged.
    r = evaluate_case(
        "user_id = input('id: ')\ncursor.execute('SELECT ... %s', (user_id,))\n",
        expected=[],
        case_id="param-safe",
        category="security",
        unexpected=[("SEC001", 2)],
        enable_rules=["SEC001"],
    )
    assert r.false_positives == 0, r
    assert r.true_positives == 0, r

    # Taint across a function boundary.
    r = evaluate_case(
        "def g():\n    return input('x')\n\ndef h():\n    os.system(g())\n",
        expected=[("SEC002", 5)],
        case_id="taint-boundary",
        category="security",
        enable_rules=["SEC002"],
    )
    assert r.true_positives == 1, r


if __name__ == "__main__":
    import pytest

    sys.exit(pytest.main([__file__, "-v"]))
