import unittest
import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from pylint_pro.parser.ast_parser import ASTParser
from pylint_pro.parser.symbol_table import build_symbol_table
from pylint_pro.cfg.cfg_builder import build_cfg
from pylint_pro.detectors.unused_vars import detect_unused_vars
from pylint_pro.detectors.dead_code import detect_dead_code
from pylint_pro.detectors.type_checker import check_types
from pylint_pro.detectors.security import scan_security


class TestUnusedVarDetector(unittest.TestCase):
    
    def test_detect_unused_variable(self):
        code = """
x = 5
y = 10
z = x
"""
        parser = ASTParser(code)
        tree = parser.parse()
        sym_table = build_symbol_table(tree)
        
        unused = detect_unused_vars(sym_table)
        unused_names = [u['name'] for u in unused]
        self.assertIn('y', unused_names)
        
    def test_detect_unused_import(self):
        code = """
import os
import sys
print(sys.version)
"""
        parser = ASTParser(code)
        tree = parser.parse()
        sym_table = build_symbol_table(tree)
        
        unused = detect_unused_vars(sym_table)
        unused_imports = [u for u in unused if u['type'] == 'unused_import']
        self.assertGreater(len(unused_imports), 0)

    def test_flask_route_handlers_not_unused(self):
        code = '''
from flask import Flask
app = Flask(__name__)

@app.route('/hello')
def say_hello():
    return 'Hello'

@app.route('/goodbye')
def say_goodbye():
    return 'Goodbye'

def helper():
    return 42

result = helper()
'''
        parser = ASTParser(code)
        tree = parser.parse()
        sym_table = build_symbol_table(tree)
        
        unused = detect_unused_vars(sym_table, tree=tree)
        unused_names = [u['name'] for u in unused]
        # Flask route handlers are framework callbacks, not unused.
        self.assertNotIn('say_hello', unused_names)
        self.assertNotIn('say_goodbye', unused_names)
        # helper is called, so not unused either.
        self.assertNotIn('helper', unused_names)

    def test_pytest_fixtures_not_unused(self):
        code = '''
import pytest

def test_addition():
    assert 1 + 1 == 2

@pytest.fixture
def db_conn():
    return 'connection'

def real_func():
    return 42
'''
        parser = ASTParser(code)
        tree = parser.parse()
        sym_table = build_symbol_table(tree)
        
        unused = detect_unused_vars(sym_table, tree=tree)
        unused_names = [u['name'] for u in unused]
        # pytest fixtures are framework callbacks.
        self.assertNotIn('db_conn', unused_names)
        self.assertNotIn('test_addition', unused_names)
        # real_func is genuinely unused.
        self.assertIn('real_func', unused_names)

    def test_flask_blueprint_routes_not_unused(self):
        code = '''
from flask import Blueprint
bp = Blueprint('api', __name__)

@bp.route('/users')
def get_users():
    return {'users': []}

@bp.route('/users/<int:id>')
def get_user(id):
    return {'id': id}
'''
        parser = ASTParser(code)
        tree = parser.parse()
        sym_table = build_symbol_table(tree)
        
        unused = detect_unused_vars(sym_table, tree=tree)
        unused_names = [u['name'] for u in unused]
        self.assertNotIn('get_users', unused_names)
        self.assertNotIn('get_user', unused_names)

    def test_future_import_annotations_not_unused(self):
        code = '''
from __future__ import annotations
from typing import TypeVar

T = TypeVar('T')
'''
        parser = ASTParser(code)
        tree = parser.parse()
        sym_table = build_symbol_table(tree)
        
        unused = detect_unused_vars(sym_table, tree=tree)
        unused_names = [u['name'] for u in unused]
        # ``from __future__ import annotations`` is a compiler directive,
        # not an ordinary import that needs referencing.
        self.assertNotIn('annotations', unused_names)

    def test_type_annotation_imports_not_unused(self):
        code = '''
from typing import List, Optional
from mymodule import MyClass

x: List[int] = [1, 2, 3]
y: Optional[MyClass] = None
'''
        parser = ASTParser(code)
        tree = parser.parse()
        sym_table = build_symbol_table(tree)
        
        unused = detect_unused_vars(sym_table, tree=tree)
        unused_names = [u['name'] for u in unused]
        # Imports used only in type annotations are considered used.
        self.assertNotIn('List', unused_names)
        self.assertNotIn('Optional', unused_names)
        self.assertNotIn('MyClass', unused_names)

    def test_genuinely_unused_still_flagged(self):
        code = '''
def used_func():
    return 1

def unused_func():
    return 42

result = used_func()
'''
        parser = ASTParser(code)
        tree = parser.parse()
        sym_table = build_symbol_table(tree)
        
        unused = detect_unused_vars(sym_table, tree=tree)
        unused_names = [u['name'] for u in unused]
        self.assertIn('unused_func', unused_names)
        self.assertIn('result', unused_names)


class TestDeadCodeDetector(unittest.TestCase):
    
    def test_detect_code_after_return(self):
        code = """
def foo():
    return 5
    x = 10
"""
        parser = ASTParser(code)
        tree = parser.parse()
        cfg = build_cfg(tree)
        
        dead = detect_dead_code(cfg, tree)
        self.assertGreater(len(dead), 0)

    def test_flask_route_handler_not_dead(self):
        code = '''
from flask import Flask
app = Flask(__name__)

@app.route('/hello')
def say_hello():
    return 'Hello'

@app.route('/goodbye')
def say_goodbye():
    return 'Goodbye'

def helper():
    return 42

result = helper()
'''
        parser = ASTParser(code)
        tree = parser.parse()
        cfg = build_cfg(tree)
        
        dead = detect_dead_code(cfg, tree)
        # Flask route handlers are framework callbacks, not dead code.
        self.assertEqual(len(dead), 0, dead)

    def test_pytest_test_functions_not_dead(self):
        code = '''
import pytest

def test_addition():
    assert 1 + 1 == 2

def test_subtraction():
    assert 2 - 1 == 1

@pytest.fixture
def db_conn():
    return 'connection'

def real_func():
    return 42
'''
        parser = ASTParser(code)
        tree = parser.parse()
        cfg = build_cfg(tree)
        
        dead = detect_dead_code(cfg, tree)
        # pytest test functions and fixtures are framework callbacks.
        self.assertEqual(len(dead), 0, dead)

    def test_flask_blueprint_route_not_dead(self):
        code = '''
from flask import Blueprint
bp = Blueprint('api', __name__)

@bp.route('/users')
def get_users():
    return {'users': []}

@bp.route('/users/<int:id>')
def get_user(id):
    return {'id': id}
'''
        parser = ASTParser(code)
        tree = parser.parse()
        cfg = build_cfg(tree)
        
        dead = detect_dead_code(cfg, tree)
        self.assertEqual(len(dead), 0, dead)

    def test_genuine_unreachable_still_flagged(self):
        code = '''
def foo():
    return 1
    print('unreachable after return')

def bar():
    x = 10
    return x
    y = 20
'''
        parser = ASTParser(code)
        tree = parser.parse()
        cfg = build_cfg(tree)
        
        dead = detect_dead_code(cfg, tree)
        self.assertGreater(len(dead), 0, 'expected unreachable code to be flagged')

    def test_detect_infinite_loop(self):
        code = """
while True:
    x = 5
"""
        parser = ASTParser(code)
        tree = parser.parse()
        cfg = build_cfg(tree)
        
        from pylint_pro.detectors.dead_code import InfiniteLoopDetector
        detector = InfiniteLoopDetector(tree)
        loops = detector.detect()
        self.assertGreater(len(loops), 0)


class TestTypeChecker(unittest.TestCase):
    
    def test_none_type_error(self):
        code = """
x = None
y = x.upper()
"""
        parser = ASTParser(code)
        tree = parser.parse()
        
        issues = check_types(tree)
        self.assertGreater(len(issues), 0)


class TestArgCountMismatch(unittest.TestCase):
    """Argument-count mismatch should model defaults, keyword arguments,
    ``*args``, ``**kwargs`` and should not flag calls to external functions."""

    def _check(self, code):
        parser = ASTParser(code)
        tree = parser.parse()
        return check_types(tree)

    def _arg_issues(self, issues):
        return [i for i in issues if i.get('type') == 'arg_count_mismatch']

    def test_too_few_positional_is_flagged(self):
        code = """
def f(a, b, c):
    return a + b + c

f(1, 2)
"""
        issues = self._arg_issues(self._check(code))
        self.assertGreater(len(issues), 0, issues)

    def test_defaults_make_trailing_args_optional(self):
        code = """
def f(a, b, c=2):
    return a + b + c

f(1, 2)
f(1, 2, 3)
"""
        self.assertEqual(self._arg_issues(self._check(code)), [], code)

    def test_keyword_arguments_cover_required_positionals(self):
        code = """
def f(a, b, c=2):
    return a + b + c

f(1, c=3)
"""
        self.assertEqual(self._arg_issues(self._check(code)), [], code)

    def test_vararg_absorbs_extra_positional(self):
        code = """
def f(*args):
    return sum(args)

f(1, 2, 3, 4)
"""
        self.assertEqual(self._arg_issues(self._check(code)), [], code)

    def test_kwarg_absorbs_extra_keywords(self):
        code = """
def f(**kwargs):
    return kwargs

f(a=1, b=2)
"""
        self.assertEqual(self._arg_issues(self._check(code)), [], code)

    def test_external_function_not_flagged(self):
        code = """
external_func(1, 2, 3)
"""
        self.assertEqual(self._arg_issues(self._check(code)), [], code)

    def test_too_many_positional_without_vararg_is_flagged(self):
        code = """
def f(a, b):
    return a + b

f(1, 2, 3)
"""
        issues = self._arg_issues(self._check(code))
        self.assertGreater(len(issues), 0, issues)

    def test_missing_required_keyword_only_is_flagged(self):
        code = """
def f(*, a, b):
    return a + b

f()
"""
        issues = self._arg_issues(self._check(code))
        self.assertGreater(len(issues), 0, issues)


class TestSecurityScanner(unittest.TestCase):
    
    def test_sql_injection_taint(self):
        """Tainted input reaching cursor.execute() is SQL injection (SEC001)."""
        code = """
user_id = input('Enter id: ')
cursor.execute("SELECT * FROM users WHERE id = " + user_id)
"""
        parser = ASTParser(code)
        tree = parser.parse()
        
        vulns = scan_security(tree, code)
        sql_issues = [v for v in vulns if v.rule_id == 'SEC001']
        self.assertGreater(len(sql_issues), 0, [v.message for v in vulns])
        
    def test_sql_injection_parameterised_not_flagged(self):
        """Parameterised queries are NOT flagged as SQL injection."""
        code = """
user_id = input('Enter id: ')
cursor.execute('SELECT * FROM users WHERE id = %s', (user_id,))
"""
        parser = ASTParser(code)
        tree = parser.parse()
        
        vulns = scan_security(tree, code)
        sql_issues = [v for v in vulns if v.rule_id == 'SEC001']
        self.assertEqual(len(sql_issues), 0, [v.message for v in vulns])

    def test_dangerous_function(self):
        code = """
eval(user_input)
"""
        parser = ASTParser(code)
        tree = parser.parse()
        
        vulns = scan_security(tree, code)
        dangerous = [v for v in vulns if v.rule_id == 'SEC004']
        self.assertGreater(len(dangerous), 0, [v.message for v in vulns])


if __name__ == '__main__':
    unittest.main()
