"""Tests for call graph generation."""

import unittest
import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from pylint_pro.parser.ast_parser import ASTParser
from pylint_pro.analysis.call_graph import build_call_graph, find_unreachable_functions


class TestCallGraph(unittest.TestCase):

    def _build(self, code):
        parser = ASTParser(code)
        tree = parser.parse()
        return build_call_graph(tree)

    def test_basic_call_graph(self):
        code = """
def foo():
    bar()

def bar():
    pass
"""
        cg = self._build(code)
        self.assertIn('foo', cg.nodes)
        self.assertIn('bar', cg.nodes)
        edges = [(e.caller, e.callee) for e in cg.edges]
        self.assertIn(('foo', 'bar'), edges)

    def test_indirect_call(self):
        code = """
import os
def foo():
    os.system('ls')
"""
        cg = self._build(code)
        edges = [(e.caller, e.callee) for e in cg.edges]
        self.assertIn(('foo', 'os.system'), edges)

    def test_method_call(self):
        code = """
class MyClass:
    def method(self):
        self.helper()

    def helper(self):
        pass
"""
        cg = self._build(code)
        self.assertIn('MyClass.method', cg.nodes)
        self.assertIn('MyClass.helper', cg.nodes)

    def test_unreachable_functions(self):
        code = """
def used():
    pass

def unused():
    pass
"""
        parser = ASTParser(code)
        tree = parser.parse()
        cg = build_call_graph(tree)
        defined = {'used', 'unused'}
        # Only 'used' is an entry point; 'unused' is not reachable from it.
        unreachable = find_unreachable_functions(
            cg, entry_points={'used'}, defined_functions=defined)
        self.assertIn('unused', unreachable)
        self.assertNotIn('used', unreachable)

    def test_no_false_unreachable_for_entry_point(self):
        code = """
def main():
    helper()

def helper():
    pass
"""
        parser = ASTParser(code)
        tree = parser.parse()
        cg = build_call_graph(tree)
        defined = {'main', 'helper'}
        unreachable = find_unreachable_functions(cg, defined_functions=defined)
        self.assertEqual(len(unreachable), 0, unreachable)


if __name__ == '__main__':
    unittest.main()
