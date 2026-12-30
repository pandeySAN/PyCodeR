"""Scope-aware lookup of which parameters a function really uses."""

import ast
import copy
import symtable
from typing import Set


class _AsGenerators(ast.NodeTransformer):
    """Python 3.12 hides list, set and dict comprehension scopes from
    ``symtable``. Generator expressions scope names the same way and stay visible."""

    def visit_ListComp(self, node):
        self.generic_visit(node)
        return ast.GeneratorExp(elt=node.elt, generators=node.generators)

    visit_SetComp = visit_ListComp

    def visit_DictComp(self, node):
        self.generic_visit(node)
        pair = ast.Tuple(elts=[node.key, node.value], ctx=ast.Load())
        return ast.GeneratorExp(elt=pair, generators=node.generators)


def used_params(func_node, param_names: Set[str]) -> Set[str]:
    """Return the names in ``param_names`` that the function reads.

    Python's own ``symtable`` resolves scopes, so a nested function that
    reuses a name (as its parameter or local) does not count as a use.
    """
    # A nested function may use ``nonlocal`` for names bound further out, so
    # compile it inside a wrapper that binds those names.
    outer = sorted({
        name for n in ast.walk(func_node)
        if isinstance(n, ast.Nonlocal) for name in n.names
    })
    body = [ast.parse(f"{name} = None").body[0] for name in outer]
    wrapper = ast.parse("def _wrapper(): pass").body[0]
    wrapper.body = body + [_AsGenerators().visit(copy.deepcopy(func_node))]
    module = ast.fix_missing_locations(ast.Module(body=[wrapper], type_ignores=[]))
    top = symtable.symtable(ast.unparse(module), "<function>", "exec")

    wrapper_table = top.get_children()[0]
    func_table = next(
        t for t in wrapper_table.get_children() if t.get_name() == func_node.name
    )

    def captured(table, name):
        """True if a scope inside ``table`` refers to the outer ``name``."""
        for child in table.get_children():
            if name in child.get_identifiers() and child.lookup(name).is_free():
                return True
            if captured(child, name):
                return True
        return False

    res = set()
    for name in param_names:
        try:
            sym = func_table.lookup(name)
            # If the parameter itself is referenced in its own scope, or captured/used by inner scopes:
            if (sym.is_parameter() and sym.is_referenced()) or (sym.is_local() and not sym.is_parameter()):
                res.add(name)
            elif captured(func_table, name):
                res.add(name)
            else:
                # Check if it's referenced anywhere in the function body not shadowed by a parameter/local definition
                used = False
                for child in func_table.get_children():
                    if name in child.get_identifiers() and not (child.lookup(name).is_parameter() or child.lookup(name).is_local()):
                        if child.lookup(name).is_referenced():
                            used = True
                if used:
                    res.add(name)
        except KeyError:
            # If the symbol is not in the function table, check if any child scope references it without shadowing
            if captured(func_table, name):
                res.add(name)
    return res
