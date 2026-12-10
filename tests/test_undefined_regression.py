import unittest
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from pylint_pro.cli import PyLintPro

FIXTURES_DIR = os.path.join(os.path.dirname(__file__), 'fixtures')

REGRESSION_FIXTURES = [
    'clean_code.py',
    'regress_params.py',
    'regress_defaults.py',
    'regress_lambdas.py',
    'regress_comprehensions.py',
    'regress_try_except.py',
    'regress_with.py',
    'regress_global_nonlocal.py',
    'regress_decorators.py',
    'regress_undefined_fp.py',
]


def _undefined_variable_issues(filepath):
    analyzer = PyLintPro(filepath, use_cache=False)
    issues = analyzer.analyze()
    return [i for i in issues if i.get('type') in ('undefined_variable', 'PY001')]


class TestUndefinedVariableRegression(unittest.TestCase):
    """Regression tests: no false "used before definition" errors."""

    def test_clean_code_no_errors(self):
        issues = _undefined_variable_issues(
            os.path.join(FIXTURES_DIR, 'clean_code.py'))
        self.assertEqual(issues, [], issues)

    def test_function_parameters_defined_at_entry(self):
        issues = _undefined_variable_issues(
            os.path.join(FIXTURES_DIR, 'regress_params.py'))
        self.assertEqual(issues, [], issues)

    def test_default_argument_values(self):
        issues = _undefined_variable_issues(
            os.path.join(FIXTURES_DIR, 'regress_defaults.py'))
        self.assertEqual(issues, [], issues)

    def test_lambda_parameters(self):
        issues = _undefined_variable_issues(
            os.path.join(FIXTURES_DIR, 'regress_lambdas.py'))
        self.assertEqual(issues, [], issues)

    def test_comprehension_variables(self):
        issues = _undefined_variable_issues(
            os.path.join(FIXTURES_DIR, 'regress_comprehensions.py'))
        self.assertEqual(issues, [], issues)

    def test_try_except_finally(self):
        issues = _undefined_variable_issues(
            os.path.join(FIXTURES_DIR, 'regress_try_except.py'))
        self.assertEqual(issues, [], issues)

    def test_with_target(self):
        issues = _undefined_variable_issues(
            os.path.join(FIXTURES_DIR, 'regress_with.py'))
        self.assertEqual(issues, [], issues)

    def test_global_and_nonlocal(self):
        issues = _undefined_variable_issues(
            os.path.join(FIXTURES_DIR, 'regress_global_nonlocal.py'))
        self.assertEqual(issues, [], issues)

    def test_decorators(self):
        issues = _undefined_variable_issues(
            os.path.join(FIXTURES_DIR, 'regress_decorators.py'))
        self.assertEqual(issues, [], issues)

    def test_undefined_false_positives(self):
        """No false positives for walrus, imports, module-level vars,
        except-as inside handler."""
        import re
        issues = _undefined_variable_issues(
            os.path.join(FIXTURES_DIR, 'regress_undefined_fp.py'))
        messages = " ".join(i.get('message', '') for i in issues)
        # These should NOT appear as whole words in any message:
        # walrus targets (line, n), imported names (os, sys, Path),
        # module-level const (MODULE_CONST), except-as (exc)
        for name in ('line', 'n', 'os', 'sys', 'Path', 'MODULE_CONST', 'exc'):
            self.assertIsNone(re.search(rf'\b{re.escape(name)}\b', messages),
                              f"False positive for '{name}' ({issues})")

    def test_type_checking_only_imports(self):
        """Names imported only under ``TYPE_CHECKING`` are not undefined."""
        import re
        issues = _undefined_variable_issues(
            os.path.join(FIXTURES_DIR, 'regress_undefined_fp.py'))
        messages = " ".join(i.get('message', '') for i in issues)
        self.assertIsNone(re.search(r'\bSomeType\b', messages),
                          f"TYPE_CHECKING import flagged as undefined ({issues})")

    def test_nested_scope_closure_sees_outer_params(self):
        """Nested functions can close over outer parameters; genuinely
        undefined names inside nested functions are still flagged."""
        import re
        issues = _undefined_variable_issues(
            os.path.join(FIXTURES_DIR, 'regress_nested_scopes.py'))
        messages = " ".join(i.get('message', '') for i in issues)
        # Outer parameter 'x' must NOT be flagged inside the closure.
        self.assertIsNone(re.search(r'\bx\b', messages),
                          f"Outer parameter flagged in closure ({issues})")
        # Genuinely undefined 'y' MUST be flagged.
        self.assertIsNotNone(re.search(r'\by\b', messages),
                             f"Expected 'y' to be flagged ({issues})")

    def test_undefined_true_positives(self):
        """Genuinely undefined variables ARE flagged."""
        import re
        issues = _undefined_variable_issues(
            os.path.join(FIXTURES_DIR, 'regress_undefined_fp.py'))
        messages = " ".join(i.get('message', '') for i in issues)
        self.assertIsNotNone(re.search(r'\bundefined_name\b', messages),
                             f"Expected 'undefined_name' to be flagged ({issues})")

    def test_loop_assignments_no_false_positives(self):
        """Loop-assigned variables defined before use are not false positives
        (for/else, while/else, nested loops, continue, target unpacking,
        for-over-comprehension, assigned-before-modified)."""
        import re
        issues = _undefined_variable_issues(
            os.path.join(FIXTURES_DIR, 'regress_loops.py'))
        messages = " ".join(i.get('message', '') for i in issues)
        # All of these are defined before use; none may be flagged.
        for name in ('t', 'data', 'row', 'val', 'total', 'item', 'a', 'b',
                     'x', 'i', 'n'):
            self.assertIsNone(re.search(rf'\b{re.escape(name)}\b', messages),
                              f"False positive for '{name}' ({issues})")
        # A genuine use-before-definition inside a loop IS still flagged.
        self.assertIsNotNone(re.search(r'\bprice\b', messages),
                             f"Expected 'price' to be flagged ({issues})")


if __name__ == '__main__':
    unittest.main()
