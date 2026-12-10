import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from pylint_pro.cli import should_skip_path, ProjectAnalyzer, main


class TestSkipLogic(unittest.TestCase):
    """Bug 2: _should_skip must match exact directory names relative to the
    analysis root, not substrings of the absolute path."""

    def _make_tree(self, root, spec):
        """spec: dict of dir -> list of files."""
        for d, files in spec.items():
            (root / d).mkdir(parents=True, exist_ok=True)
            for f in files:
                (root / d / f).write_text("x = 1\n")

    def test_env_substring_not_skipped(self):
        """environment_tools/ contains "env" but is not a dir named "env"."""
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            self._make_tree(root, {
                'environment_tools': ['a.py'],
                'distribution': ['b.py'],
                'venv': ['c.py'],
            })
            pa = ProjectAnalyzer(str(root))
            names = {os.path.basename(f) for f in pa.find_python_files()}
            self.assertIn('a.py', names)
            self.assertIn('b.py', names)
            self.assertNotIn('c.py', names)

    def test_venv_skipped(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            self._make_tree(root, {'venv': ['c.py'], 'src': ['keep.py']})
            pa = ProjectAnalyzer(str(root))
            names = {os.path.basename(f) for f in pa.find_python_files()}
            self.assertNotIn('c.py', names)
            self.assertIn('keep.py', names)

    def test_root_named_build_not_skipped(self):
        """The analysis root itself is never skipped, even if named 'build'."""
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / 'build'
            root.mkdir()
            (root / 'keep.py').write_text("x = 1\n")
            pa = ProjectAnalyzer(str(root))
            names = {os.path.basename(f) for f in pa.find_python_files()}
            self.assertIn('keep.py', names)

    def test_should_skip_path_exact_names(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / 'env').mkdir()
            (root / 'env' / 'x.py').write_text("x=1\n")
            (root / 'environment_tools').mkdir()
            (root / 'environment_tools' / 'y.py').write_text("y=1\n")
            self.assertTrue(should_skip_path(root / 'env' / 'x.py', root))
            self.assertFalse(should_skip_path(root / 'environment_tools' / 'y.py', root))


class TestMultiplePaths(unittest.TestCase):
    """Bug 3: CLI accepts multiple paths and merges results."""

    def _run_main(self, *paths):
        old_argv, old_stdout = sys.argv, sys.stdout
        sys.argv = ['pylint-pro', *paths]
        sys.stdout = io.StringIO()
        try:
            with self.assertRaises(SystemExit) as cm:
                main()
            return cm.exception.code
        finally:
            sys.argv, sys.stdout = old_argv, old_stdout

    def test_multiple_files_merged(self):
        """pylint-pro a.py b.py must not fail with 'unrecognized arguments'."""
        with tempfile.TemporaryDirectory() as d:
            f1 = Path(d) / 'a.py'
            f2 = Path(d) / 'b.py'
            f1.write_text("result = undefined_name\n")
            f2.write_text("ok = 1\n")
            code = self._run_main(str(f1), str(f2))
            # a.py has an error, so non-zero exit; b.py is clean.
            self.assertEqual(code, 1)

    def test_single_path_still_works(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / 'clean.py'
            f.write_text("ok = 1\n")
            code = self._run_main(str(f))
            self.assertEqual(code, 0)


if __name__ == '__main__':
    unittest.main()
