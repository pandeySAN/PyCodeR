"""Tests for the SARIF reporter.

Validates the generated SARIF output against the official SARIF 2.1.0
JSON schema (vendored in ``tests/sarif-schema-2.1.0.json``) and asserts
the constraints GitHub Code Scanning requires of the upload.
"""

import json
import os
import sys
import unittest
import jsonschema

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import jsonschema

from pylint_pro.reporters.sarif_reporter import generate_sarif

SCHEMA_PATH = os.path.join(
    os.path.dirname(__file__), "sarif-schema-2.1.0.json"
)

with open(SCHEMA_PATH, encoding="utf-8") as _f:
    SARIF_SCHEMA = json.load(_f)


def _make_result(rule_id="SEC001", message="taint found", severity="error",
                 filepath="src/app.py", lineno=10, column=5, trace=None,
                 tags=None, category="security", end_lineno=None,
                 end_column=None):
    """Build a single issue dict in Diagnostic.to_dict() format."""
    return {
        "rule_id": rule_id,
        "type": rule_id,
        "message": message,
        "severity": severity,
        "category": category,
        "lineno": lineno,
        "column": column,
        "end_lineno": end_lineno,
        "end_column": end_column,
        "trace": trace,
        "tags": tags or set(),
    }


class TestSarifSchemaValidation(unittest.TestCase):
    """The generated SARIF must validate against the SARIF 2.1.0 schema."""

    def _validate(self, sarif):
        jsonschema.validate(sarif, SARIF_SCHEMA)

    def test_basic_output_validates(self):
        sarif = generate_sarif(
            {"src/app.py": [_make_result()]},
            rules=[{"rule_id": "SEC001", "category": "security",
                    "description": "SQL injection taint"}],
        )
        self._validate(sarif)

    def test_output_without_explicit_rules_validates(self):
        # Rules inferred from the results themselves.
        sarif = generate_sarif(
            {"src/app.py": [_make_result(rule_id="SEC002",
                                         message="hardcoded credential",
                                         severity="warning")]},
        )
        self._validate(sarif)

    def test_multiple_files_and_rules_validate(self):
        sarif = generate_sarif({
            "src/app.py": [
                _make_result(rule_id="SEC001", message="sql injection",
                             severity="error", lineno=10),
                _make_result(rule_id="SEC003", message="path traversal",
                             severity="warning", lineno=25),
            ],
            "src/utils.py": [
                _make_result(rule_id="SEC001", message="sql injection",
                             severity="error", lineno=3),
            ],
        }, rules=[
            {"rule_id": "SEC001", "category": "security",
             "description": "SQL injection taint"},
            {"rule_id": "SEC003", "category": "security",
             "description": "Path traversal"},
        ])
        self._validate(sarif)

    def test_result_with_dataflow_trace_validates(self):
        # Exercises the code-flow / related-locations branch.
        trace = [
            {"kind": "source", "description": "input()",
             "variable": "data", "location": {"path": "src/app.py",
                                              "line": 1, "column": 1}},
            {"kind": "sink", "description": "os.system()",
             "variable": "data", "location": {"path": "src/app.py",
                                              "line": 10, "column": 10}},
        ]
        sarif = generate_sarif(
            {"src/app.py": [_make_result(rule_id="SEC001",
                                         message="command injection",
                                         severity="error", lineno=10,
                                         trace=trace)]},
            rules=[{"rule_id": "SEC001", "category": "security",
                    "description": "Command injection taint"}],
        )
        self._validate(sarif)

    def test_result_with_none_location_in_trace_validates(self):
        # A trace step without a location must not break validation.
        trace = [
            {"kind": "source", "description": "input()",
             "variable": "data", "location": None},
        ]
        sarif = generate_sarif(
            {"src/app.py": [_make_result(rule_id="SEC001",
                                         message="command injection",
                                         severity="error", lineno=10,
                                         trace=trace)]},
        )
        self._validate(sarif)


class TestSarifInvocationConstraints(unittest.TestCase):
    """GitHub Code Scanning constraints on runs[].invocations."""

    def _sarif(self):
        return generate_sarif(
            {"src/app.py": [_make_result()]},
            rules=[{"rule_id": "SEC001", "category": "security",
                    "description": "SQL injection taint"}],
        )

    def test_invocation_has_no_tool_property(self):
        # SARIF 2.1.0 forbids ``tool`` on invocation (additionalProperties:
        # False); tool info lives at runs[].tool.driver instead.
        sarif = self._sarif()
        invocation = sarif["runs"][0]["invocations"][0]
        self.assertNotIn("tool", invocation)

    def test_invocation_has_boolean_executionSuccessful(self):
        sarif = self._sarif()
        invocation = sarif["runs"][0]["invocations"][0]
        self.assertIsInstance(invocation.get("executionSuccessful"), bool)

    def test_run_tool_driver_has_name(self):
        sarif = self._sarif()
        driver = sarif["runs"][0]["tool"]["driver"]
        self.assertIsInstance(driver.get("name"), str)
        self.assertTrue(driver["name"])

    def test_schema_version_and_uri(self):
        sarif = self._sarif()
        self.assertEqual(sarif["version"], "2.1.0")
        self.assertEqual(
            sarif["$schema"],
            "https://docs.oasis-open.org/ns/sarif/sarif-2.1.0",
        )
