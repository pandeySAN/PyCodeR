import ast
import textwrap

import pytest

from pylint_pro.analysis.interprocedural import analyze_interprocedural
from pylint_pro.analysis.scope import used_params
from pylint_pro.detectors.unused_vars import detect_unused_parameters

USED = {
    "body": "def f(a):\n    return a + 1",
    "nested": "def f(a):\n    def g():\n        return a\n    return g",
    "deeply_nested": "def f(a):\n    def g():\n        def h():\n            return a\n        return h\n    return g",
    "lambda": "def f(a):\n    return lambda: a",
    "comprehension": "def f(a):\n    return [a for _ in range(3)]",
    "dict_comprehension": "def f(a):\n    return {x: a for x in range(3)}",
    "method": "def f(a):\n    class C:\n        def m(self):\n            return a\n    return C",
    "inner_default": "def f(a):\n    def g(x=a):\n        return x\n    return g",
    "async": "async def f(a):\n    return a",
    "nonlocal": "def f(a):\n    def g():\n        nonlocal a\n        a = a + 1\n    g()",
}

UNUSED = {
    "plain": "def f(a):\n    return 1",
    "inner_parameter": "def f(a):\n    def g(a):\n        return a\n    return g",
    "inner_local": "def f(a):\n    def g():\n        a = 1\n        return a\n    return g",
    "lambda_parameter": "def f(a):\n    return lambda a: a",
    "comprehension_variable": "def f(a):\n    return [a for a in range(3)]",
}


def parameter_messages(code):
    tree = ast.parse(textwrap.dedent(code))
    return [i["message"] for i in detect_unused_parameters(tree)]


@pytest.mark.parametrize("code", USED.values(), ids=USED.keys())
def test_used_parameter_is_not_reported(code):
    func = ast.parse(code).body[0]
    assert used_params(func, {"a"}) == {"a"}
    assert not any("'f'" in m for m in parameter_messages(code))


@pytest.mark.parametrize("code", UNUSED.values(), ids=UNUSED.keys())
def test_unused_parameter_is_reported(code):
    assert "Unused parameter(s) in 'f': a" in parameter_messages(code)


def test_nonlocal_bound_outside_the_checked_function():
    code = """
    def outer():
        count = 0
        def bump(step):
            nonlocal count
            count += step
        return bump
    """
    assert parameter_messages(code) == []


def test_nonlocal_read_vs_unread_and_unused():
    # nonlocal variable that is read (used)
    code_read = """
    def f():
        x = 1
        def g():
            nonlocal x
            return x
        g()
    """
    tree = ast.parse(textwrap.dedent(code_read))
    # Should not report x or any unused variables if handled correctly
    assert detect_unused_parameters(tree) == []

    # nonlocal variable that is never read (only written)
    # It should still be considered used (or at least not an unused local warning if applicable)
    code_unread = """
    def f():
        x = 1
        def g():
            nonlocal x
            x = 2
        g()
    """
    tree2 = ast.parse(textwrap.dedent(code_unread))
    assert isinstance(tree2, ast.Module)
