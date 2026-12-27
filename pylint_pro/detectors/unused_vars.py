import ast
from typing import List, Dict, Any, Set


# Decorator suffixes that mark a function as a framework entry point /
# callback.  These functions are invoked at runtime by the framework rather
# than by static calls within the module, so they should not be reported as
# unused.
FRAMEWORK_ENTRY_DECORATORS = {
    # Flask / Werkzeug route decorators.
    'route', 'get', 'post', 'put', 'delete', 'patch', 'head', 'options',
    'trace', 'before_request', 'after_request', 'errorhandler',
    # pytest fixtures.
    'fixture',
    # Common Django view decorators.
    'login_required', 'permission_required', 'require_GET', 'require_POST',
    'require_safe', 'require_http_methods',
}

# Object names whose attributes indicate a framework entry decorator, e.g.
# ``app.route(...)`` or ``pytest.fixture(...)``.
FRAMEWORK_ENTRY_OBJECTS = {
    'app', 'bp', 'blueprint', 'router', 'route', 'pytest', 'api',
}

# Function name patterns that indicate framework-invoked callbacks.
FRAMEWORK_ENTRY_NAME_PREFIXES = ('test_', 'test')
FRAMEWORK_ENTRY_NAME_SUFFIXES = ('_test', '_case')


class UnusedVarDetector:
    def __init__(self, symbol_table, cfg=None, tree=None):
        self.symbol_table = symbol_table
        self.cfg = cfg
        self.tree = tree
        self.unused = []
        # Map function name -> list of decorator full names.
        self._func_decorators: dict = {}
        if tree is not None:
            self._collect_function_decorators(tree)
        # Set of names imported from __future__ (compiler directives, never
        # referenced as ordinary names).
        self._future_import_names: set = set()
        if tree is not None:
            self._collect_future_imports(tree)

    # ------------------------------------------------------------------
    # Metadata collection
    # ------------------------------------------------------------------

    def _decorator_full_name(self, decorator: ast.AST) -> str:
        """Resolve a decorator to a dotted name like ``app.route`` or ``pytest.fixture``."""
        if isinstance(decorator, ast.Name):
            return decorator.id
        if isinstance(decorator, ast.Attribute):
            parts: list = []
            cur: ast.AST = decorator
            while isinstance(cur, ast.Attribute):
                parts.append(cur.attr)
                cur = cur.value
            if isinstance(cur, ast.Name):
                parts.append(cur.id)
                return '.'.join(reversed(parts))
            return decorator.attr
        if isinstance(decorator, ast.Call):
            return self._decorator_full_name(decorator.func)
        return ''

    def _collect_function_decorators(self, tree: ast.Module) -> None:
        """Index decorator names for every function definition."""
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                dec_names = [
                    self._decorator_full_name(d) for d in node.decorator_list
                ]
                self._func_decorators.setdefault(node.name, []).extend(dec_names)

    def _collect_future_imports(self, tree: ast.Module) -> None:
        """Collect names imported via ``from __future__ import ...``."""
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module == '__future__':
                for alias in node.names:
                    self._future_import_names.add(alias.name)

    def _is_framework_entry_point(self, func_name: str) -> bool:
        """Return True if ``func_name`` is invoked by a framework at runtime."""
        decorators = self._func_decorators.get(func_name, [])
        for dec in decorators:
            if not dec:
                continue
            # Direct decorator name match (e.g. @fixture, @route).
            if dec in FRAMEWORK_ENTRY_DECORATORS:
                return True
            # Dotted decorator like ``app.route`` or ``pytest.fixture``.
            parts = dec.split('.')
            if len(parts) >= 2:
                obj, method = parts[-2], parts[-1]
                if obj in FRAMEWORK_ENTRY_OBJECTS and method in FRAMEWORK_ENTRY_DECORATORS:
                    return True
                if method in FRAMEWORK_ENTRY_DECORATORS:
                    return True

        # Check name patterns: pytest test functions and unittest-style tests.
        if func_name.startswith('test_') or func_name.startswith('test'):
            return True
        if func_name.endswith('_test') or func_name.endswith('_case'):
            return True

        return False

    # ------------------------------------------------------------------
    # Detection
    # ------------------------------------------------------------------

    def detect(self):
        self.unused = []

        for scope in self.symbol_table.scopes:
            for symbol in scope.symbols.values():
                if self.is_unused(symbol):
                    # Create appropriate message based on symbol type
                    if symbol.type == 'import':
                        message = f"Imported module '{symbol.name}' is never used"
                    elif symbol.type == 'function':
                        message = f"Function '{symbol.name}' is defined but never called"
                    elif symbol.type == 'variable':
                        message = f"Variable '{symbol.name}' is assigned but never used"
                    elif symbol.type == 'class':
                        message = f"Class '{symbol.name}' is defined but never used"
                    else:
                        message = f"'{symbol.name}' is unused"

                    self.unused.append({
                        'name': symbol.name,
                        'type': f'unused_{symbol.type}',
                        'lineno': symbol.lineno,
                        'scope': scope.name,
                        'message': message,
                        'severity': 'warning'
                    })

        return self.unused

    def is_unused(self, symbol):
        # ``from __future__ import ...`` directives are compiler flags, not
        # ordinary imports that need to be referenced.
        if symbol.type == 'import':
            if symbol.name in self._future_import_names:
                return False
            return len(symbol.references) == 0

        if symbol.type == 'parameter':
            return False

        if symbol.type == 'function':
            # Framework entry points are invoked dynamically (Flask routes,
            # pytest fixtures/tests, Django views, etc.) and have no static
            # callers within the module.
            if self._is_framework_entry_point(symbol.name):
                return False
            # Ignore dunder methods (referenced by Python/data model).
            if symbol.name.startswith('__') and symbol.name.endswith('__'):
                return False
            return len(symbol.references) == 0

        if symbol.type == 'variable':
            return len(symbol.references) == 0

        if symbol.type == 'class':
            return len(symbol.references) == 0

        return False
        
    def get_unused_imports(self):
        unused_imports = []
        for item in self.unused:
            if item['type'] == 'unused_import':
                unused_imports.append(item)
        return unused_imports
        
    def get_unused_variables(self):
        unused_vars = []
        for item in self.unused:
            if item['type'] == 'unused_variable':
                unused_vars.append(item)
        return unused_vars
        
    def get_unused_functions(self):
        unused_funcs = []
        for item in self.unused:
            if item['type'] == 'unused_function':
                unused_funcs.append(item)
        return unused_funcs


class UnusedCodeDetector:
    def __init__(self, tree):
        self.tree = tree
        self.issues = []
        
    def detect(self):
        self.issues = []
        visitor = UnusedCodeVisitor()
        visitor.visit(self.tree)
        
        for issue in visitor.unused_code:
            self.issues.append({
                'type': 'unused_code',
                'message': issue['message'],
                'lineno': issue['lineno'],
                'severity': 'info'
            })
            
        return self.issues


class UnusedCodeVisitor(ast.NodeVisitor):
    def __init__(self):
        self.unused_code = []
        self.defined_vars = set()
        self.used_vars = set()
        
    def visit_Assign(self, node):
        for target in node.targets:
            if isinstance(target, ast.Name):
                self.defined_vars.add(target.id)
        self.generic_visit(node)
        
    def visit_Name(self, node):
        if isinstance(node.ctx, ast.Load):
            self.used_vars.add(node.id)
        self.generic_visit(node)
        
    def get_unused(self):
        return self.defined_vars - self.used_vars


def detect_unused_vars(symbol_table, cfg=None, tree=None, reaching=None):
    detector = UnusedVarDetector(symbol_table, cfg, tree)
    return detector.detect()


# ------------------------------------------------------------------
# Unused-parameter detection
# ------------------------------------------------------------------

class UnusedParameterDetector:
    """Detects function parameters that are never referenced in the body."""

    def __init__(self, tree):
        self.tree = tree
        self.issues = []

    def detect(self):
        self.issues = []
        if self.tree is None:
            return self.issues
        for node in ast.walk(self.tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            self._check_function(node)
        return self.issues

    def _check_function(self, func_node):
        param_names = {arg.arg for arg in func_node.args.args}
        if func_node.args.vararg:
            param_names.add(func_node.args.vararg.arg)
        if func_node.args.kwarg:
            param_names.add(func_node.args.kwarg.arg)

        used: Set[str] = set()

        class UseVisitor(ast.NodeVisitor):
            def __init__(self, outer_param_names):
                self.outer_param_names = outer_param_names
                self.used = set()

            def visit_Name(self, n):
                if isinstance(n.ctx, ast.Load) and n.id in self.outer_param_names:
                    self.used.add(n.id)
                self.generic_visit(n)

            def visit_FunctionDef(self, n):
                # Do not visit nested function definitions/params, but do visit their bodies
                for stmt in n.body:
                    self.visit(stmt)

            def visit_AsyncFunctionDef(self, n):
                for stmt in n.body:
                    self.visit(stmt)

            def visit_ClassDef(self, n):
                pass

        visitor = UseVisitor(param_names)
        for stmt in func_node.body:
            visitor.visit(stmt)

        unused = param_names - visitor.used
        unused -= {"self", "cls"}
        if unused:
            self.issues.append({
                "rule_id": "PY002",
                "type": "unused_parameter",
                "message": (
                    f"Unused parameter(s) in '{func_node.name}': "
                    + ", ".join(sorted(unused))
                ),
                "lineno": func_node.lineno,
                "severity": "info",
                "category": "maintainability",
                "tags": {"unused_parameter"},
                "confidence": 0.9,
            })


def detect_unused_parameters(tree) -> List[Dict[str, Any]]:
    """Convenience: detect unused function parameters."""
    if tree is None:
        return []
    detector = UnusedParameterDetector(tree)
    return detector.detect()

