"""Regression fixtures: loop-assigned variables.

Variables defined before (or inside) a loop and used later must not be
falsely reported as "used before definition" (Bug 1), while a genuine
use-before-definition inside a loop is still flagged.
"""


def for_loop_basic(items):
    t = 0
    for item in items:
        price = item["price"]
        t += price
    return t


def while_loop_basic(q):
    while True:
        data = q.get()
        if data is None:
            break
        print(data)


def for_loop_with_else(items):
    t = 0
    for item in items:
        t += item
    else:
        return t
    return 0


def while_loop_with_else(q):
    while True:
        data = q.get()
        if data is None:
            break
    else:
        return data
    return None


def nested_loops(matrix):
    total = 0
    for row in matrix:
        for val in row:
            total += val
    return total


def loop_continue(items):
    total = 0
    for item in items:
        if item is None:
            continue
        total += item
    return total


def loop_target_unpacking(pairs):
    total = 0
    for a, b in pairs:
        total += a + b
    return total


def loop_over_comprehension(n):
    total = 0
    for x in [i for i in range(n)]:
        total += x
    return total


def assigned_before_modified_inside(items):
    total = 0
    for item in items:
        total += item
    return total


def loop_undefined_inside(items):
    """True positive: ``price`` is used before definition inside the loop."""
    for item in items:
        return price
