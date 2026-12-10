"""Regression fixtures: undefined-variable false positives that should NOT be flagged."""

import os
import sys
from pathlib import Path

MODULE_CONST = 42


def walrus_in_while():
    """Walrus operator defines its target; should not be flagged."""
    while (line := sys.stdin.readline()) != "":
        os.write(1, line.encode())


def walrus_in_if():
    """Walrus in if condition defines its target."""
    if (n := len("hello")) > 0:
        return n
    return 0


def imported_module_names_in_function():
    """Imported module names used inside a function are defined at module level."""
    path = Path("/tmp/test")
    print(os.path.join(path, "file.txt"))
    print(sys.version)


def module_level_variable_in_function():
    """Module-level variables are visible inside function bodies."""
    return MODULE_CONST


def except_as_inside_handler():
    """except-as names are defined inside their handler scope."""
    try:
        x = 1 / 0
    except ZeroDivisionError as exc:
        return str(exc)
    return None


def genuinely_undefined():
    """This SHOULD be flagged: y is used before definition."""
    print(undefined_name)
    undefined_name = 1


def conditionally_defined(flag):
    """This SHOULD be flagged: x may be undefined on some paths."""
    if flag:
        x = 1
    return x


def type_checking_only_import():
    """Names imported only under ``TYPE_CHECKING`` are available for type
    checking and should not be reported as undefined."""
    from typing import TYPE_CHECKING
    if TYPE_CHECKING:
        from mymodule import SomeType
    x: SomeType = None
    return x
