import ast


# Decorator suffixes that mark a function as a framework entry point /
# callback.  These functions are invoked at runtime by the framework rather
# than by static calls within the module, so they should not be reported as
# dead code.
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
# ``app.route(...)`` or ``bp.route(...)``.
FRAMEWORK_ENTRY_OBJECTS = {
    'app', 'bp', 'blueprint', 'router', 'route',
    'pytest', 'app', 'api',
}

# Function name patterns that indicate framework-invoked callbacks.
FRAMEWORK_ENTRY_NAME_PREFIXES = ('test_', 'test')
FRAMEWORK_ENTRY_NAME_SUFFIXES = ('_test', '_case')


class DeadCodeDetector:
    def __init__(self, cfg, tree=None):
        self.cfg = cfg
        self.tree = tree
        self.dead_blocks = []
        self.unreachable_code = []
        # Map function name -> ast.FunctionDef node, collected from the tree.
        self._func_nodes: dict = {}
        if tree is not None:
            self._collect_function_nodes(tree)

    def detect(self):
        self.find_unreachable_blocks()
        if self.tree:
            self.find_code_after_terminator()
        # De-duplicate unreachable issues that refer to the same line (for
        # example a block flagged as unreachable and the same code flagged as
        # "code after terminator"), keeping the first occurrence.
        seen = set()
        deduped = []
        for issue in self.unreachable_code:
            key = issue.get('lineno')
            if key in seen:
                continue
            seen.add(key)
            deduped.append(issue)
        self.unreachable_code = deduped
        return self.unreachable_code

    # ------------------------------------------------------------------
    # Framework entry point detection
    # ------------------------------------------------------------------

    def _collect_function_nodes(self, tree: ast.Module) -> None:
        """Index all function definitions by name for entry-point checks."""
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                # Keep the first definition if a name is duplicated.
                self._func_nodes.setdefault(node.name, node)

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

    def _is_framework_entry_point(self, func_node: ast.FunctionDef) -> bool:
        """Return True if ``func_node`` is invoked by a framework at runtime.

        A function is treated as a framework entry point if:
        * It carries a route/fixture/view decorator (e.g. ``@app.route``,
          ``@pytest.fixture``), or
        * Its name matches pytest/test conventions (``test_*``).
        """
        # Check decorators.
        for decorator in func_node.decorator_list:
            name = self._decorator_full_name(decorator)
            if not name:
                continue
            # Direct decorator name match (e.g. @fixture, @route).
            if name in FRAMEWORK_ENTRY_DECORATORS:
                return True
            # Dotted decorator like ``app.route`` or ``pytest.fixture``.
            parts = name.split('.')
            if len(parts) >= 2:
                obj, method = parts[-2], parts[-1]
                if obj in FRAMEWORK_ENTRY_OBJECTS and method in FRAMEWORK_ENTRY_DECORATORS:
                    return True
                if method in FRAMEWORK_ENTRY_DECORATORS:
                    return True

        # Check name patterns: pytest test functions and unittest-style tests.
        fname = func_node.name
        if fname.startswith('test_') or fname.startswith('test'):
            return True
        if fname.endswith('_test') or fname.endswith('_case'):
            return True

        return False

    def _block_function_name(self, block) -> str:
        """Extract the enclosing function name from a block name like ``foo_entry``."""
        name = block.name or ''
        if name.endswith('_entry'):
            return name[:-len('_entry')]
        if block.function:
            return block.function
        return ''

    # ------------------------------------------------------------------
    # Unreachable block detection
    # ------------------------------------------------------------------

    def find_unreachable_blocks(self):
        reachable = set()
        worklist = [self.cfg.entry]

        while worklist:
            block = worklist.pop()
            if block in reachable:
                continue
            reachable.add(block)

            for succ in block.successors:
                if succ not in reachable:
                    worklist.append(succ)

        seen_names = set()
        for block in self.cfg.blocks:
            if block in reachable or block == self.cfg.exit:
                continue
            # Only report blocks that actually contain code; empty blocks
            # (e.g. an empty "after_return" with nothing after the return)
            # are not real unreachable code.
            if not block.statements:
                continue
            # De-duplicate blocks that share a name (e.g. multiple
            # "after_return" blocks) so the same problem is not reported
            # several times.
            if block.name in seen_names:
                continue
            seen_names.add(block.name)

            # Skip function entry blocks that are framework entry points.
            # These functions are invoked dynamically by the framework
            # (Flask routes, pytest tests, etc.) and are not statically
            # called from within the module, so they legitimately appear
            # unreachable to a purely static analysis.
            func_name = self._block_function_name(block)
            if func_name:
                func_node = self._func_nodes.get(func_name)
                if func_node is not None and self._is_framework_entry_point(func_node):
                    continue

            lineno = getattr(block.statements[0], 'lineno', None) or 0
            self.dead_blocks.append(block)
            self.unreachable_code.append({
                'type': 'unreachable_block',
                'block': block.name,
                'lineno': lineno,
                'message': f'Block {block.name} is unreachable',
                'severity': 'warning'
            })

    def find_code_after_terminator(self):
        visitor = DeadCodeVisitor()
        visitor.visit(self.tree)
        
        for issue in visitor.dead_code:
            self.unreachable_code.append({
                'type': 'code_after_terminator',
                'lineno': issue['lineno'],
                'message': issue['message'],
                'severity': 'warning'
            })
            
    def get_dead_blocks(self):
        return self.dead_blocks


class DeadCodeVisitor(ast.NodeVisitor):
    def __init__(self):
        self.dead_code = []
        self.in_function = False
        
    def visit_FunctionDef(self, node):
        old_in_func = self.in_function
        self.in_function = True
        
        self.check_function_body(node.body)
        
        self.in_function = old_in_func
        
    def check_function_body(self, body):
        found_terminator = False
        terminator_line = None
        
        for i, stmt in enumerate(body):
            if found_terminator:
                self.dead_code.append({
                    'lineno': stmt.lineno,
                    'message': f'Code after return/raise at line {terminator_line} is unreachable'
                })
                
            if isinstance(stmt, (ast.Return, ast.Raise)):
                found_terminator = True
                terminator_line = stmt.lineno
                
            if isinstance(stmt, ast.If):
                self.check_function_body(stmt.body)
                self.check_function_body(stmt.orelse)
                
            elif isinstance(stmt, (ast.While, ast.For)):
                self.check_function_body(stmt.body)
                
            elif isinstance(stmt, ast.Try):
                self.check_function_body(stmt.body)
                for handler in stmt.handlers:
                    self.check_function_body(handler.body)
                self.check_function_body(stmt.orelse)
                self.check_function_body(stmt.finalbody)


class InfiniteLoopDetector:
    def __init__(self, tree):
        self.tree = tree
        self.infinite_loops = []
        
    def detect(self):
        visitor = InfiniteLoopVisitor()
        visitor.visit(self.tree)
        self.infinite_loops = visitor.infinite_loops
        return self.infinite_loops


class InfiniteLoopVisitor(ast.NodeVisitor):
    def __init__(self):
        self.infinite_loops = []
        
    def visit_While(self, node):
        if self.is_constant_true(node.test):
            has_break = self.has_break_statement(node.body)
            if not has_break:
                self.infinite_loops.append({
                    'type': 'infinite_loop',
                    'lineno': node.lineno,
                    'message': 'Potential infinite loop without break',
                    'severity': 'error'
                })
        self.generic_visit(node)
        
    def is_constant_true(self, node):
        if isinstance(node, ast.Constant):
            return node.value is True
        if isinstance(node, ast.NameConstant):
            return node.value is True
        return False
        
    def has_break_statement(self, body):
        for stmt in body:
            if isinstance(stmt, ast.Break):
                return True
            if isinstance(stmt, (ast.If, ast.While, ast.For)):
                if hasattr(stmt, 'body') and self.has_break_statement(stmt.body):
                    return True
        return False


def detect_dead_code(cfg, tree=None):
    detector = DeadCodeDetector(cfg, tree)
    return detector.detect()
