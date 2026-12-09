"""CFG-aware, branch-sensitive type inference for Python.

This module performs intraprocedural type inference over the control flow
graph.  It tracks variable types at every program point, merging types with
unions at control-flow join points (e.g. after ``if/else``), and infers
function return types from ``return`` statements.

Type lattice (simplified):

    Unknown  <-  every concrete type
    NoneType
    Int / Float / Str / Bool
    List[T], Dict[K, V], Set[T], Tuple[T1, T2, ...]
    Union[T1, T2, ...]   (result of merging at join points)

A value of type ``Union[NoneType, StrType]`` models an Optional[str]-like
value, which enables detection of possible None dereferences.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import (
    Dict, List, Set, Optional, Tuple, FrozenSet, Any, Iterator
)
import ast

# ---------------------------------------------------------------------------
# Type representations
# ---------------------------------------------------------------------------


class Type:
    """Base class for all types."""

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Type) and self._key() == other._key()

    def __hash__(self) -> int:
        return hash(self._key())

    def _key(self) -> Any:
        return (self.__class__.__name__,)

    def __str__(self) -> str:
        return self.__class__.__name__

    def __repr__(self) -> str:
        return f"{self.__class__.__name__}()"

    def contains_none(self) -> bool:
        """Return True if this type may be None (directly or via a union)."""
        return False


class UnknownType(Type):
    def _key(self):
        return ("Unknown",)
    def __str__(self):
        return "unknown"


class NoneType(Type):
    def _key(self):
        return ("NoneType",)
    def __str__(self):
        return "None"
    def contains_none(self) -> bool:
        return True


class IntType(Type):
    def _key(self):
        return ("Int",)
    def __str__(self):
        return "int"


class FloatType(Type):
    def _key(self):
        return ("Float",)
    def __str__(self):
        return "float"


class StrType(Type):
    def _key(self):
        return ("Str",)
    def __str__(self):
        return "str"


class BoolType(Type):
    def _key(self):
        return ("Bool",)
    def __str__(self):
        return "bool"


class ListType(Type):
    def __init__(self, element_type: Type = None):
        self.element_type = element_type or UnknownType()

    def _key(self):
        return ("List", self.element_type)

    def __str__(self):
        return f"list[{self.element_type}]"


class DictType(Type):
    def __init__(self, key_type: Type = None, value_type: Type = None):
        self.key_type = key_type or UnknownType()
        self.value_type = value_type or UnknownType()

    def _key(self):
        return ("Dict", self.key_type, self.value_type)

    def __str__(self):
        return f"dict[{self.key_type}, {self.value_type}]"


class SetType(Type):
    def __init__(self, element_type: Type = None):
        self.element_type = element_type or UnknownType()

    def _key(self):
        return ("Set", self.element_type)

    def __str__(self):
        return f"set[{self.element_type}]"


class TupleType(Type):
    def __init__(self, element_types: Tuple[Type, ...] = ()):
        self.element_types = tuple(element_types)

    def _key(self):
        return ("Tuple", self.element_types)

    def __str__(self):
        return f"tuple[{', '.join(str(t) for t in self.element_types)}]"


class FunctionType(Type):
    def __init__(self, param_types: Tuple[Type, ...] = (), return_type: Type = None):
        self.param_types = tuple(param_types)
        self.return_type = return_type or UnknownType()

    def _key(self):
        return ("Function", self.param_types, self.return_type)

    def __str__(self):
        return f"function[{', '.join(str(t) for t in self.param_types)} -> {self.return_type}]"


class UnionType(Type):
    """A union of types, used to model branch merges and Optional values."""

    def __init__(self, types: FrozenSet[Type]):
        # Flatten nested unions and deduplicate.
        flat: Set[Type] = set()
        for t in types:
            if isinstance(t, UnionType):
                flat.update(t.types)
            else:
                flat.add(t)
        self.types = frozenset(flat)
        # Canonical representative for hashing/equality.
        self._representative = min(self.types, key=str) if self.types else UnknownType()

    def _key(self):
        return ("Union", self._representative, len(self.types))

    def __str__(self):
        return " | ".join(sorted(str(t) for t in self.types))

    def contains_none(self) -> bool:
        return any(t.contains_none() for t in self.types)


# ---------------------------------------------------------------------------
# Type helpers
# ---------------------------------------------------------------------------


def union(*types: Type) -> Type:
    """Combine types into a union, collapsing single-element unions.

    ``UnknownType`` is kept in the union when there are other concrete types,
    so that ``Union[UnknownType, NoneType]`` correctly represents "could be
    anything including None" rather than collapsing to just ``NoneType``.
    """
    unique: List[Type] = []
    for t in types:
        if t not in unique:
            unique.append(t)
    if len(unique) == 1:
        return unique[0]
    return UnionType(frozenset(unique))


def literal_type(node: ast.AST) -> Type:
    """Infer the type of a literal expression."""
    if isinstance(node, ast.Constant):
        if node.value is None:
            return NoneType()
        if isinstance(node.value, bool):
            return BoolType()
        if isinstance(node.value, int):
            return IntType()
        if isinstance(node.value, float):
            return FloatType()
        if isinstance(node.value, str):
            return StrType()
        return UnknownType()
    if isinstance(node, ast.List):
        elts = [infer_expression_type(e) for e in node.elts]
        elem = union(*elts) if elts else UnknownType()
        return ListType(elem)
    if isinstance(node, ast.Dict):
        keys = [infer_expression_type(k) for k in node.keys]
        vals = [infer_expression_type(v) for v in node.values]
        k = union(*keys) if keys else UnknownType()
        v = union(*vals) if vals else UnknownType()
        return DictType(k, v)
    if isinstance(node, ast.Set):
        elts = [infer_expression_type(e) for e in node.elts]
        elem = union(*elts) if elts else UnknownType()
        return SetType(elem)
    if isinstance(node, ast.Tuple):
        elts = tuple(infer_expression_type(e) for e in node.elts)
        return TupleType(elts)
    return UnknownType()


def infer_expression_type(node: ast.AST, env: "TypeEnvironment") -> Type:
    """Infer the type of an expression given a variable environment."""
    if isinstance(node, ast.Constant):
        return literal_type(node)
    if isinstance(node, ast.Name):
        return env.get(node.id, UnknownType())
    if isinstance(node, ast.List):
        elts = [infer_expression_type(e, env) for e in node.elts]
        elem = union(*elts) if elts else UnknownType()
        return ListType(elem)
    if isinstance(node, ast.Dict):
        keys = [infer_expression_type(k, env) for k in node.keys]
        vals = [infer_expression_type(v, env) for v in node.values]
        k = union(*keys) if keys else UnknownType()
        v = union(*vals) if vals else UnknownType()
        return DictType(k, v)
    if isinstance(node, ast.Set):
        elts = [infer_expression_type(e, env) for e in node.elts]
        elem = union(*elts) if elts else UnknownType()
        return SetType(elem)
    if isinstance(node, ast.Tuple):
        elts = tuple(infer_expression_type(e, env) for e in node.elts)
        return TupleType(elts)
    if isinstance(node, ast.BinOp):
        left = infer_expression_type(node.left, env)
        right = infer_expression_type(node.right, env)
        if isinstance(node.op, ast.Add):
            # str + str -> str, list + list -> list, int + int -> int
            if isinstance(left, StrType) or isinstance(right, StrType):
                return StrType()
            if isinstance(left, ListType) and isinstance(right, ListType):
                return ListType(union(left.element_type, right.element_type))
            if isinstance(left, IntType) and isinstance(right, IntType):
                return IntType()
            if isinstance(left, FloatType) or isinstance(right, FloatType):
                return FloatType()
            return UnknownType()
        if isinstance(node.op, ast.Mod):
            return StrType()
        if isinstance(node.op, (ast.Mult, ast.Div, ast.FloorDiv, ast.Pow,
                                ast.Sub, ast.Mod)):
            if isinstance(left, (IntType, FloatType)) and isinstance(right, (IntType, FloatType)):
                return FloatType() if isinstance(left, FloatType) or isinstance(right, FloatType) else IntType()
            return UnknownType()
        return UnknownType()
    if isinstance(node, ast.UnaryOp):
        operand = infer_expression_type(node.operand, env)
        if isinstance(node.op, ast.Not):
            return BoolType()
        if isinstance(node.op, (ast.UAdd, ast.USub)):
            return operand
        return UnknownType()
    if isinstance(node, ast.Compare):
        return BoolType()
    if isinstance(node, ast.BoolOp):
        return BoolType()
    if isinstance(node, ast.IfExp):
        return union(
            infer_expression_type(node.body, env),
            infer_expression_type(node.orelse, env),
        )
    if isinstance(node, ast.Call):
        return _infer_call_type(node, env)
    if isinstance(node, ast.Attribute):
        # Attribute access: obj.attr. We don't know the object's attributes,
        # so return Unknown unless we can infer from context.
        obj_type = infer_expression_type(node.value, env)
        if isinstance(obj_type, StrType) and node.attr in {"upper", "lower", "strip", "replace", "format", "split", "join"}:
            return StrType()
        return UnknownType()
    if isinstance(node, ast.Subscript):
        obj_type = infer_expression_type(node.value, env)
        if isinstance(obj_type, ListType):
            return obj_type.element_type
        if isinstance(obj_type, DictType):
            return obj_type.value_type
        if isinstance(obj_type, TupleType):
            return UnknownType()  # element type depends on index
        return UnknownType()
    if isinstance(node, ast.Lambda):
        return FunctionType(return_type=UnknownType())
    if isinstance(node, ast.NameConstant):  # deprecated, Python < 3.8
        if node.value is None:
            return NoneType()
        if isinstance(node.value, bool):
            return BoolType()
        return UnknownType()
    return UnknownType()


def _infer_call_type(node: ast.Call, env: "TypeEnvironment") -> Type:
    """Infer the return type of a call expression."""
    if isinstance(node.func, ast.Name):
        name = node.func.id
        # Built-in type constructors.
        if name == "str":
            return StrType()
        if name == "int":
            return IntType()
        if name == "float":
            return FloatType()
        if name == "bool":
            return BoolType()
        if name == "list":
            arg = infer_expression_type(node.args[0], env) if node.args else UnknownType()
            if isinstance(arg, ListType):
                return arg
            if isinstance(arg, TupleType):
                return ListType(UnknownType())
            if isinstance(arg, SetType):
                return ListType(arg.element_type)
            return ListType(UnknownType())
        if name == "dict":
            return DictType(UnknownType(), UnknownType())
        if name == "set":
            arg = infer_expression_type(node.args[0], env) if node.args else UnknownType()
            if isinstance(arg, (ListType, TupleType, SetType)):
                return SetType(arg.element_type if hasattr(arg, 'element_type') else UnknownType())
            return SetType(UnknownType())
        # User-defined function: look up its inferred type.
        func_type = env.get_function_type(name)
        if func_type:
            return func_type.return_type
        return UnknownType()
    if isinstance(node.func, ast.Attribute):
        # method call: obj.method(...)
        obj_type = infer_expression_type(node.func.value, env)
        if isinstance(obj_type, StrType):
            if node.func.attr in {"upper", "lower", "strip", "replace", "format", "split"}:
                return StrType()
        return UnknownType()
    return UnknownType()


# ---------------------------------------------------------------------------
# Type environment
# ---------------------------------------------------------------------------


class TypeEnvironment:
    """Maps variable names to types, with function-type registry."""

    def __init__(self, parent: Optional["TypeEnvironment"] = None):
        self._types: Dict[str, Type] = {}
        self._function_types: Dict[str, FunctionType] = {}
        self.parent = parent

    def set(self, name: str, typ: Type) -> None:
        self._types[name] = typ

    def get(self, name: str, default: Type = UnknownType()) -> Type:
        if name in self._types:
            return self._types[name]
        if self.parent:
            return self.parent.get(name, default)
        return default

    def set_function_type(self, name: str, func_type: FunctionType) -> None:
        self._function_types[name] = func_type

    def get_function_type(self, name: str) -> Optional[FunctionType]:
        if name in self._function_types:
            return self._function_types[name]
        if self.parent:
            return self.parent.get_function_type(name)
        return None

    def copy(self) -> "TypeEnvironment":
        env = TypeEnvironment(self.parent)
        env._types = dict(self._types)
        env._function_types = dict(self._function_types)
        return env

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, TypeEnvironment):
            return NotImplemented
        return self._types == other._types

    def __hash__(self) -> int:
        return hash(tuple(sorted(self._types.items())))

    def merge(self, other: "TypeEnvironment") -> "TypeEnvironment":
        """Merge two environments by taking the union of variable types."""
        result = TypeEnvironment(self.parent)
        all_names = set(self._types) | set(other._types)
        for name in all_names:
            t1 = self._types.get(name)
            t2 = other._types.get(name)
            if t1 is None:
                result._types[name] = t2
            elif t2 is None:
                result._types[name] = t1
            else:
                result._types[name] = union(t1, t2)
        # Merge function types (second wins).
        result._function_types = dict(self._function_types)
        result._function_types.update(other._function_types)
        return result


# ---------------------------------------------------------------------------
# Per-function type inference
# ---------------------------------------------------------------------------


@dataclass
class FunctionSignature:
    name: str
    param_types: Dict[str, Type] = field(default_factory=dict)
    return_type: Type = UnknownType()
    return_types_seen: Set[Type] = field(default_factory=set)
    lineno: int = 0


@dataclass
class TypeInferenceResult:
    function_signatures: Dict[str, FunctionSignature] = field(default_factory=dict)
    type_errors: List[Dict[str, Any]] = field(default_factory=list)
    variable_types: Dict[str, Dict[int, Type]] = field(default_factory=dict)
    # var_name -> {block_id: type_at_block_exit}


class TypeInferenceEngine:
    """Runs branch-sensitive type inference over a CFG."""

    def __init__(self, tree: ast.Module, cfg: Any):
        self.tree = tree
        self.cfg = cfg
        self.result = TypeInferenceResult()

    def run(self) -> TypeInferenceResult:
        # Collect function definitions and their signatures.
        self._collect_functions()
        # Run intraprocedural inference for each function (including module level).
        self._infer_module_level()
        for name, sig in self.result.function_signatures.items():
            self._infer_function(name, sig)
        # After inference, run error checks.
        self._check_errors()
        return self.result

    # -- collection -------------------------------------------------------

    def _collect_functions(self) -> None:
        for node in ast.walk(self.tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                sig = FunctionSignature(name=node.name, lineno=node.lineno)
                # Parameter types from annotations.
                all_args = (
                    node.args.posonlyargs + node.args.args + node.args.kwonlyargs
                )
                for arg in all_args:
                    if arg.annotation:
                        sig.param_types[arg.arg] = self._annotation_type(arg.annotation)
                    else:
                        sig.param_types[arg.arg] = UnknownType()
                if node.args.vararg:
                    sig.param_types[node.args.vararg.arg] = UnknownType()
                if node.args.kwarg:
                    sig.param_types[node.args.kwarg.arg] = UnknownType()
                # Return type annotation.
                if node.returns:
                    sig.return_type = self._annotation_type(node.returns)
                self.result.function_signatures[node.name] = sig

    def _annotation_type(self, ann: ast.AST) -> Type:
        if isinstance(ann, ast.Name):
            if ann.id == "None":
                return NoneType()
            if ann.id == "int":
                return IntType()
            if ann.id == "float":
                return FloatType()
            if ann.id == "str":
                return StrType()
            if ann.id == "bool":
                return BoolType()
            if ann.id == "list":
                return ListType(UnknownType())
            if ann.id == "dict":
                return DictType(UnknownType(), UnknownType())
            if ann.id == "set":
                return SetType(UnknownType())
            return UnknownType()
        if isinstance(ann, ast.Subscript):
            # Optional[X] == Union[X, None]
            if isinstance(ann.value, ast.Name) and ann.value.id == "Optional":
                inner = self._annotation_type(ann.slice)
                return union(inner, NoneType())
            if isinstance(ann.value, ast.Name) and ann.value.id == "Union":
                parts = []
                if isinstance(ann.slice, ast.Tuple):
                    for elt in ann.slice.elts:
                        parts.append(self._annotation_type(elt))
                elif isinstance(ann.slice, ast.Name):
                    parts.append(self._annotation_type(ann.slice))
                return union(*parts) if parts else UnknownType()
            if isinstance(ann.value, ast.Name) and ann.value.id == "List":
                inner = self._annotation_type(ann.slice)
                return ListType(inner)
            if isinstance(ann.value, ast.Name) and ann.value.id == "Dict":
                if isinstance(ann.slice, ast.Tuple) and len(ann.slice.elts) == 2:
                    return DictType(
                        self._annotation_type(ann.slice.elts[0]),
                        self._annotation_type(ann.slice.elts[1]),
                    )
                return DictType(UnknownType(), UnknownType())
        return UnknownType()

    # -- module level -----------------------------------------------------

    def _infer_module_level(self) -> None:
        env = TypeEnvironment()
        self._propagate_block(self.cfg.entry, env, module_level=True)

    # -- function level ---------------------------------------------------

    def _infer_function(self, name: str, sig: FunctionSignature) -> None:
        # Find the entry block for this function.
        entry_block = self._find_function_entry(name)
        if entry_block is None:
            return

        env = TypeEnvironment()
        # Parameters are defined at function entry.
        for param, typ in sig.param_types.items():
            env.set(param, typ)

        self._propagate_block(entry_block, env, module_level=False, func_name=name)

        # Collect return types from return statements within this function.
        for block in self.cfg.blocks:
            if block.function != name:
                continue
            for stmt in block.statements:
                if isinstance(stmt, ast.Return) and stmt.value is not None:
                    ret_type = infer_expression_type(stmt.value, env)
                    sig.return_types_seen.add(ret_type)
        # If an explicit return type annotation exists, use it; otherwise
        # union all observed return types.
        if sig.return_types_seen:
            sig.return_type = union(*sig.return_types_seen)
        # Register the function type so calls to it can be resolved.
        param_tuple = tuple(sig.param_types.get(p, UnknownType()) for p in sig.param_types)
        env_func = TypeEnvironment()
        env_func.set_function_type(name, FunctionType(param_tuple, sig.return_type))

    def _find_function_entry(self, name: str) -> Optional[Any]:
        for block in self.cfg.blocks:
            if block.name == f"{name}_entry":
                return block
        return None

    # -- propagation ------------------------------------------------------

    def _propagate_block(
        self,
        block: Any,
        env_in: TypeEnvironment,
        module_level: bool = False,
        func_name: Optional[str] = None,
    ) -> None:
        """Propagate types through a block and its successors (worklist)."""

        # Worklist algorithm over blocks reachable from this entry.
        worklist: List[Tuple[Any, TypeEnvironment]] = [(block, env_in)]
        visited_in: Dict[Any, TypeEnvironment] = {}

        while worklist:
            current_block, current_env = worklist.pop(0)

            # Merge with previously seen input at this block (join point).
            if current_block in visited_in:
                merged = visited_in[current_block].merge(current_env)
                if merged == visited_in[current_block]:
                    # No change; skip to avoid infinite loops.
                    continue
                visited_in[current_block] = merged
                current_env = merged
            else:
                visited_in[current_block] = current_env

            env = current_env.copy()

            # Process statements in order.
            for stmt in current_block.statements:
                env = self._process_stmt(stmt, env, module_level, func_name)

            # Record variable types at block exit.
            for name, typ in env._types.items():
                self.result.variable_types.setdefault(name, {})[current_block.id] = typ

            # Propagate to successors.
            for succ in current_block.successors:
                # Don't cross into nested function definitions; they have
                # their own entry blocks.
                if isinstance(succ.statements[0] if succ.statements else None, ast.FunctionDef):
                    continue
                worklist.append((succ, env))

    def _process_stmt(
        self,
        stmt: ast.AST,
        env: TypeEnvironment,
        module_level: bool,
        func_name: Optional[str],
    ) -> TypeEnvironment:
        if isinstance(stmt, ast.Assign):
            return self._process_assign(stmt, env)
        if isinstance(stmt, ast.AnnAssign):
            return self._process_ann_assign(stmt, env)
        if isinstance(stmt, ast.AugAssign):
            return self._process_aug_assign(stmt, env)
        if isinstance(stmt, ast.For):
            return self._process_for(stmt, env)
        if isinstance(stmt, ast.While):
            return self._process_while(stmt, env)
        if isinstance(stmt, ast.If):
            return self._process_if(stmt, env)
        if isinstance(stmt, ast.Try):
            return self._process_try(stmt, env)
        if isinstance(stmt, ast.With):
            return self._process_with(stmt, env)
        if isinstance(stmt, ast.Return):
            return self._process_return(stmt, env)
        if isinstance(stmt, ast.Raise):
            return env
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            # Nested scopes: handled separately.
            return env
        if isinstance(stmt, ast.Import):
            return self._process_import(stmt, env)
        if isinstance(stmt, ast.ImportFrom):
            return self._process_import_from(stmt, env)
        if isinstance(stmt, ast.Expr):
            # Expression statement: evaluate for side effects, no bindings.
            return env
        return env

    # -- statement processors ---------------------------------------------

    def _process_assign(self, stmt: ast.Assign, env: TypeEnvironment) -> TypeEnvironment:
        value_type = infer_expression_type(stmt.value, env)
        for target in stmt.targets:
            env = self._bind_target(target, value_type, env)
        return env

    def _process_ann_assign(self, stmt: ast.AnnAssign, env: TypeEnvironment) -> TypeEnvironment:
        value_type = infer_expression_type(stmt.value, env) if stmt.value else UnknownType()
        if stmt.target and isinstance(stmt.target, ast.Name):
            ann_type = self._annotation_type(stmt.annotation) if stmt.annotation else value_type
            # Annotation takes precedence; combine with inferred value.
            combined = union(ann_type, value_type) if stmt.annotation else value_type
            env.set(stmt.target.id, combined)
        return env

    def _process_aug_assign(self, stmt: ast.AugAssign, env: TypeEnvironment) -> TypeEnvironment:
        if isinstance(stmt.target, ast.Name):
            current = env.get(stmt.target.id, UnknownType())
            operand = infer_expression_type(stmt.value, env)
            if isinstance(stmt.op, ast.Add):
                if isinstance(current, StrType) or isinstance(operand, StrType):
                    new_type = StrType()
                elif isinstance(current, ListType) and isinstance(operand, ListType):
                    new_type = ListType(union(current.element_type, operand.element_type))
                elif isinstance(current, (IntType, FloatType)) and isinstance(operand, (IntType, FloatType)):
                    new_type = FloatType() if isinstance(current, FloatType) or isinstance(operand, FloatType) else IntType()
                else:
                    new_type = UnknownType()
            else:
                new_type = current
            env.set(stmt.target.id, new_type)
        return env

    def _bind_target(self, target: ast.AST, typ: Type, env: TypeEnvironment) -> TypeEnvironment:
        if isinstance(target, ast.Name):
            env.set(target.id, typ)
        elif isinstance(target, (ast.Tuple, ast.List)):
            if isinstance(typ, TupleType):
                for elt, elem_type in zip(target.elts, typ.element_types):
                    env = self._bind_target(elt, elem_type, env)
            elif isinstance(typ, ListType):
                for elt in target.elts:
                    env = self._bind_target(elt, typ.element_type, env)
        return env

    def _process_for(self, stmt: ast.For, env: TypeEnvironment) -> TypeEnvironment:
        iter_type = infer_expression_type(stmt.iter, env)
        if isinstance(iter_type, ListType):
            elem_type = iter_type.element_type
        elif isinstance(iter_type, SetType):
            elem_type = iter_type.element_type
        elif isinstance(iter_type, TupleType):
            elem_type = UnknownType()  # heterogeneous
        else:
            elem_type = UnknownType()
        if isinstance(stmt.target, ast.Name):
            env.set(stmt.target.id, elem_type)
        return env

    def _process_while(self, stmt: ast.While, env: TypeEnvironment) -> TypeEnvironment:
        # While loop: condition doesn't bind variables; body handled by CFG.
        return env

    def _process_if(self, stmt: ast.If, env: TypeEnvironment) -> TypeEnvironment:
        # The CFG already splits into then/else blocks. We just continue
        # with the same environment; type merging happens at the join block.
        return env

    def _process_try(self, stmt: ast.Try, env: TypeEnvironment) -> TypeEnvironment:
        return env

    def _process_with(self, stmt: ast.With, env: TypeEnvironment) -> TypeEnvironment:
        return env

    def _process_return(self, stmt: ast.Return, env: TypeEnvironment) -> TypeEnvironment:
        return env

    def _process_import(self, stmt: ast.Import, env: TypeEnvironment) -> TypeEnvironment:
        for alias in stmt.names:
            name = alias.asname if alias.asname else alias.name.split(".")[0]
            env.set(name, UnknownType())  # module type unknown
        return env

    def _process_import_from(self, stmt: ast.ImportFrom, env: TypeEnvironment) -> TypeEnvironment:
        for alias in stmt.names:
            name = alias.asname if alias.asname else alias.name
            env.set(name, UnknownType())
        return env

    # -- error checking ---------------------------------------------------

    def _check_errors(self) -> None:
        errors = self.result.type_errors

        # Re-walk the tree to find potential None dereferences and type errors.
        visitor = TypeErrorVisitor(self)
        visitor.visit(self.tree)
        errors.extend(visitor.errors)


class TypeErrorVisitor(ast.NodeVisitor):
    """Finds type errors such as possible None dereferences."""

    def __init__(self, engine: TypeInferenceEngine):
        self.engine = engine
        self.errors: List[Dict[str, Any]] = []

    def visit_Call(self, node: ast.Call) -> None:
        self.generic_visit(node)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        # Covers both x.attr and x.attr() (the Attribute is visited as a child
        # of the Call), so we only need to check here to avoid duplicates.
        self._check_none_dereference(node.value, node.attr, node.lineno)
        self.generic_visit(node)

    def _check_none_dereference(self, obj: ast.AST, attr: str, lineno: int) -> None:
        if isinstance(obj, ast.Name):
            # Look up the types we've inferred for this variable at each block exit.
            for block_id, typ in self.engine.result.variable_types.get(obj.id, {}).items():
                if typ.contains_none():
                    non_none = [t for t in (typ.types if isinstance(typ, UnionType) else [typ])
                                if not isinstance(t, NoneType)]
                    if non_none:
                        # Possible None: the value might be None, might not be.
                        confidence = 0.8
                        kind = "Possible None dereference"
                    else:
                        # Definite None: the value is always None here.
                        confidence = 1.0
                        kind = "Definite None dereference"
                    self.errors.append({
                        "type": "possible_none_dereference",
                        "rule_id": "TYPE001",
                        "lineno": lineno,
                        "message": (
                            f"{kind}: calling '{attr}' on '{obj.id}' "
                            f"which may be None ({typ})"
                        ),
                        "severity": "error",
                        "category": "type",
                        "confidence": confidence,
                    })
                    return


def infer_types(tree: ast.Module, cfg: Any) -> TypeInferenceResult:
    """Entry point: run branch-sensitive type inference on a module."""
    engine = TypeInferenceEngine(tree, cfg)
    return engine.run()
