"""Regression fixtures: nested scopes / closures.

Outer function parameters should be visible inside nested function bodies
(closure). Genuinely undefined names inside nested functions should still be
flagged.
"""


def outer_with_closure(x):
    """x is an outer parameter; inner should see it via closure."""
    def inner():
        return x

    return inner()


def outer_with_undefined_inside(x):
    """y is genuinely undefined even inside a nested function."""
    def inner():
        return y

    return inner()
