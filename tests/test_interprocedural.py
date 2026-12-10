"""Tests for interprocedural dataflow and taint analysis."""

import unittest
import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from pylint_pro.parser.ast_parser import ASTParser
from pylint_pro.cfg.cfg_builder import build_cfg
from pylint_pro.parser.symbol_table import build_symbol_table
from pylint_pro.analysis.interprocedural import analyze_interprocedural


class TestInterproceduralTaint(unittest.TestCase):

    def _analyze(self, code):
        parser = ASTParser(code)
        tree = parser.parse()
        cfg = build_cfg(tree)
        sym_table = build_symbol_table(tree)
        return analyze_interprocedural(tree, cfg, sym_table)

    def test_command_injection_taint(self):
        """input() -> get_input() -> os.system() should be flagged."""
        code = """
def get_input():
    return input('Enter command: ')

def execute():
    command = get_input()
    os.system(command)
"""
        diagnostics = self._analyze(code)
        injection = [d for d in diagnostics
                     if 'command_injection' in d.tags or
                     d.rule_id == 'SEC002']
        self.assertGreater(len(injection), 0, diagnostics)
        self.assertEqual(injection[0].severity, 'critical')

    def test_sql_injection_taint(self):
        """request.args.get() -> cursor.execute() should be flagged as SQL injection."""
        code = """
import sqlite3

def get_name(request):
    user_input = request.args.get('name')
    return user_input

def run_query(cursor, request):
    name = get_name(request)
    query = 'SELECT * FROM users WHERE name = ' + name
    cursor.execute(query)
"""
        diagnostics = self._analyze(code)
        sql = [d for d in diagnostics
               if 'sql_injection' in d.tags or d.rule_id == 'SEC001']
        self.assertGreater(len(sql), 0, diagnostics)
        self.assertEqual(sql[0].severity, 'critical')

    def test_parameterized_query_not_flagged(self):
        """Parameterized queries should NOT be flagged as SQL injection."""
        code = """
def run_query(cursor, user_input):
    query = 'SELECT * FROM users WHERE name = %s'
    cursor.execute(query, (user_input,))
"""
        diagnostics = self._analyze(code)
        sql = [d for d in diagnostics
               if 'sql_injection' in d.tags or d.rule_id == 'SEC001']
        self.assertEqual(len(sql), 0, diagnostics)

    def test_unused_parameters(self):
        """Unused function parameters should be flagged."""
        code = """
def foo(a, b, c):
    return a + b
"""
        diagnostics = self._analyze(code)
        unused = [d for d in diagnostics if 'unused_parameter' in d.tags]
        self.assertGreater(len(unused), 0, diagnostics)
        self.assertIn('c', unused[0].message)


if __name__ == '__main__':
    unittest.main()
