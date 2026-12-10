"""Tests for branch-sensitive type inference."""

import unittest
import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from pylint_pro.parser.ast_parser import ASTParser
from pylint_pro.cfg.cfg_builder import build_cfg
from pylint_pro.analysis.type_inference import (
    infer_types, NoneType, UnionType, UnknownType,
    ListType, DictType,
)


class TestTypeInference(unittest.TestCase):

    def _infer(self, code):
        parser = ASTParser(code)
        tree = parser.parse()
        cfg = build_cfg(tree)
        return infer_types(tree, cfg)

    def test_none_dereference_branch_sensitive(self):
        """user may be None after if/else; accessing user.name should be flagged."""
        code = """
def get_user(user_id):
    if user_id > 0:
        user = find_user(user_id)
    else:
        user = None
    return user.name
"""
        result = self._infer(code)
        self.assertGreater(len(result.type_errors), 0)
        # Should be a possible-none error (not definite, since find_user may return non-None).
        err = result.type_errors[0]
        self.assertEqual(err['type'], 'possible_none_dereference')
        self.assertIn('name', err['message'])

    def test_definite_none_dereference(self):
        """x = None; x.upper() is a definite None dereference."""
        code = """
x = None
y = x.upper()
"""
        result = self._infer(code)
        self.assertGreater(len(result.type_errors), 0)

    def test_no_none_dereference_when_always_assigned(self):
        """x is assigned in both branches; no None error."""
        code = """
if flag:
    x = "hello"
else:
    x = "world"
y = x.upper()
"""
        result = self._infer(code)
        none_errors = [e for e in result.type_errors
                       if e['type'] == 'possible_none_dereference']
        self.assertEqual(len(none_errors), 0, none_errors)

    def test_list_element_type(self):
        code = """
nums = [1, 2, 3]
first = nums[0]
"""
        result = self._infer(code)
        # list[int] -> element type int
        for block_id, typ in result.variable_types.get('nums', {}).items():
            self.assertIsInstance(typ, ListType)

    def test_dict_element_type(self):
        code = """
d = {'a': 1, 'b': 2}
val = d['a']
"""
        result = self._infer(code)
        for block_id, typ in result.variable_types.get('d', {}).items():
            self.assertIsInstance(typ, DictType)

    def test_function_return_type_inference(self):
        code = """
def add(a, b):
    return a + b
"""
        result = self._infer(code)
        sig = result.function_signatures.get('add')
        self.assertIsNotNone(sig)
        # return type is int + int = int (union of observed return types)
        self.assertIsNotNone(sig.return_type)

    def test_missing_return_annotation(self):
        code = """
def foo(x):
    return x
"""
        result = self._infer(code)
        sig = result.function_signatures.get('foo')
        self.assertIsNotNone(sig)
        self.assertEqual(sig.return_type, UnknownType())


if __name__ == '__main__':
    unittest.main()
