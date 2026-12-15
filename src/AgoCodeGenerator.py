"""
Ago Code Generator - Generates Rust code from parsed Ago AST.

This module walks the AST produced by the parser and generates
equivalent Rust code using the ago_stdlib runtime library.
"""

import json
import os
import re
from typing import Any, Optional

from src.AgoFastPath import (
    fast_cond, fast_value, fold_concat, may_panic, native_bool, native_num, native_str,
)


def to_dict(node: Any) -> dict:
    """Convert an AST node to a dict for easier access."""
    if isinstance(node, dict):
        return node
    if hasattr(node, "items"):
        return dict(node)
    if hasattr(node, "__dict__"):
        return node.__dict__
    return {}


# Type suffix to Rust TargetType mapping
ENDING_TO_TARGET_TYPE = {
    "a": "Int",
    "ae": "Float",
    "am": "Bool",
    "aem": "IntList",
    "arum": "FloatList",
    "as": "BoolList",
    "es": "String",
    "erum": "StringList",
    "u": "Struct",
    "uum": "ListAny",
    "e": "Range",
    "ium": "Any",
}

# Sorted by length descending for proper matching
ENDINGS_BY_LENGTH = sorted(ENDING_TO_TARGET_TYPE.keys(), key=len, reverse=True)

# Standard library functions (take &AgoType parameters)
STDLIB_FUNCTIONS = {
    "dici",
    "apertu",
    "species",
    "scribi",
    "audies",
    "exei",
    "aequalam",
    "claverum",
    "add",
    "subtract",
    "multiply",
    "divide",
    "modulo",
    "greater_than",
    "greater_equal",
    "less_than",
    "less_equal",
    "and",
    "or",
    "not",
    "bitwise_and",
    "bitwise_or",
    "bitwise_xor",
    "slice",
    "sliceto",
    "contains",
    "elvis",
    "unary_minus",
    "unary_plus",
    "get",
    "set",
    "inseri",
    "removium",
    "into_iter",
}

# Stdlib functions that mutate their first argument (need &mut)
MUTATING_STDLIB_FUNCTIONS = {
    "set",
    "inseri",
    "removium",
}


_LINE_TAG = re.compile(r"/\*@(\d+)\*/")
_STR_KEY = re.compile(r'^AgoType::String\(("(?:[^"\\]|\\.)*")\.to_string\(\)\)$')
_INT_IDX = r"&AgoType::Int\((__n_[A-Za-z_0-9]+|-?[0-9]+)\)"
_GET_INT_IDX = re.compile(r"\bget\(&([A-Za-z_][A-Za-z_0-9]*), " + _INT_IDX + r"\)")
_PUT_INT_IDX = re.compile(r"\bput\(&mut ([A-Za-z_][A-Za-z_0-9]*), " + _INT_IDX + ", ")
_GET_STR_KEY = re.compile(
    r'\bget\(&([A-Za-z_][A-Za-z_0-9]*), &AgoType::String\(("(?:[^"\\]|\\.)*")\.to_string\(\)\)\)'
)


def _closes_at_end(expr: str, open_idx: int) -> bool:
    """True if the '(' at open_idx is closed by the last character of expr.

    Skips over Rust string/char literals so parentheses inside them don't count.
    """
    depth = 0
    i = open_idx
    n = len(expr)
    while i < n:
        ch = expr[i]
        if ch == '"':
            i += 1
            while i < n and expr[i] != '"':
                i += 2 if expr[i] == "\\" else 1
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return i == n - 1
        i += 1
    return False


def get_suffix_and_stem(name: str) -> tuple[Optional[str], Optional[str]]:
    """Get the type suffix and stem from a variable name."""
    for ending in ENDINGS_BY_LENGTH:
        if name.endswith(ending) and len(name) > len(ending):
            return ending, name[: -len(ending)]
    return None, None


# Mapping from Ago type suffixes to Rust TargetType enum
ENDING_TO_RUST_TARGET = {
    "a": "Int",
    "ae": "Float",
    "am": "Bool",
    "es": "String",
    "aem": "IntList",
    "arum": "FloatList",
    "as": "BoolList",
    "erum": "StringList",
    "u": "Struct",
    "uum": "ListAny",
    "ium": "Any",
    # These don't have direct TargetType equivalents
    # "e": "Range",
    # "o": "Function",
    # "i": "Null",
}



def _split_top_args(text: str):
    """Split a call's argument text on top-level commas (quotes respected)."""
    parts, depth, start, i, n = [], 0, 0, 0, len(text)
    while i < n:
        c = text[i]
        if c == '"':
            i += 1
            while i < n and text[i] != '"':
                i += 2 if text[i] == "\\" else 1
        elif c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
            if depth < 0:
                return None
        elif c == "," and depth == 0:
            parts.append(text[start:i].strip())
            start = i + 1
        i += 1
    if depth != 0:
        return None
    parts.append(text[start:].strip())
    return parts


_LITERAL_CTOR = {
    "Int": "AgoType::Int(",
    "Float": "AgoType::Float(",
    "Bool": "AgoType::Bool(",
    "String": "AgoType::String(",
}


# Native typed locals: TargetType -> (Rust name prefix, Rust type)
_NATIVE_KINDS = {
    "Int": ("__n_", "i128"), "Float": ("__nf_", "f64"), "Bool": ("__nb_", "bool"),
    "String": ("__ns_", "String"),
    "IntList": ("__nvi_", "Vec<i128>"), "FloatList": ("__nvf_", "Vec<f64>"),
    "BoolList": ("__nvb_", "Vec<bool>"),
    # a struct local with fixed literal keys: one AgoType local per field,
    # `__nsf_<name>__<key>_f` (see _struct_literal; the `_f` keeps
    # the key's ending from passing for a typed variable's); `__nsu_<name>` marks a
    # read of the whole struct, which this scheme does not cover
    "Struct": ("__nsu_", None),
}
_STRUCT_PAIR = re.compile(r'\("([A-Za-z_][A-Za-z0-9_]*)"\.to_string\(\), (.*)\)', re.S)
_LIST_ELEM_KIND = {"IntList": "Int", "FloatList": "Float", "BoolList": "Bool"}
# AgoType of a native list local (a copy): only used where a copy is needed
_NATIVE_LIST_REF = re.compile(r"AgoType::(Int|Float|Bool)List\((__nv[ifb]_[A-Za-z_0-9]+)\.clone\(\)\)")
# kinds a native function twin can take and return
_TWIN_KINDS = ("Int", "Float", "Bool")
# a native string local passed to dici: print it without wrapping it
_DICI_NATIVE = re.compile(r"\bdici\(&AgoType::String\((__ns_[A-Za-z_0-9]+)\.clone\(\)\)\)")

# AGO_NO_NATIVE=1 turns native typed locals off (for A/B comparisons).
_NATIVE_ENABLED = os.environ.get("AGO_NO_NATIVE", "") in ("", "0")

class _NativeFnFail(Exception):
    """A function body cannot be compiled as its native twin."""


_LIST_TARGETS = {"IntList", "FloatList", "BoolList", "StringList", "ListAny"}


def _rust_float(text) -> str:
    """A valid Rust f64 literal for an Ago float literal (`.5`, `-.1`, `1e400`)."""
    v = float(str(text))
    if v != v:
        return "f64::NAN"
    if v in (float("inf"), float("-inf")):
        return "f64::INFINITY" if v > 0 else "f64::NEG_INFINITY"
    r = repr(v)
    return r if any(c in r for c in ".e") else r + ".0"


def conform_target(name: str) -> Optional[str]:
    """TargetType a value stored in `name` is converted to, or None.

    Function (-o), range (-e), null (-i) and any (-ium) names are not converted.
    """
    suffix, _ = get_suffix_and_stem(name)
    target = ENDING_TO_RUST_TARGET.get(suffix) if suffix else None
    return None if target in (None, "Any") else target


_LIST_ELEM_TARGET = {"IntList": "Int", "FloatList": "Float", "BoolList": "Bool", "StringList": "String"}


def elem_target(name: str) -> Optional[str]:
    """Element TargetType of a typed list name (-aem/-arum/-as/-erum), or None."""
    return _LIST_ELEM_TARGET.get(conform_target(name) or "")


def conform_expr(expr: str, target: Optional[str]) -> str:
    """Wrap an owned expression in `conform(.., T)` unless it visibly has type T."""
    if target is None:
        return expr
    ctor = _LITERAL_CTOR.get(target)
    if ctor and expr.startswith(ctor) and _closes_at_end(expr, len(ctor) - 1):
        return expr
    cast = f".as_type(TargetType::{target})"
    if expr.endswith(cast):
        return expr
    # List literals (validated or not) fit every list ending.
    if target in _LIST_TARGETS and (
        expr.startswith("AgoType::ListAny(vec![")
        or expr.startswith("validate_list(AgoType::ListAny(vec![")
    ):
        return expr
    # Every way into a typed name converts, so a typed variable of the same
    # type already fits (invariant: `xa` always holds an Int or inanis).
    m = _PLAIN_VAR.fullmatch(expr)
    if m and conform_target(m.group(1)) == target:
        return expr
    return f"conform({expr}, TargetType::{target})"


_PLAIN_VAR = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)(?:\.clone\(\))?")


def typed_value(expr: str, name: str) -> str:
    """Fast-path `expr` and convert it to the type of `name`'s ending."""
    target = conform_target(name)
    if target is None:
        return fast_value(expr)
    return fast_value(expr, lambda e: conform_expr(e, target))


def _range_literal(expr: str):
    """If expr is exactly `slice(&a, &b)` / `sliceto(&a, &b)`, return (a, b, inclusive)."""
    for name, inclusive in (("sliceto(", False), ("slice(", True)):
        if expr.startswith(name) and expr.endswith(")"):
            args = _split_top_args(expr[len(name):-1])
            if args and len(args) == 2 and all(a.startswith("&") for a in args):
                return args[0][1:], args[1][1:], inclusive
    return None

class AgoCodeGenerator:
    """
    Generates Rust code from an Ago AST.
    """

    def __init__(self):
        self.indent_level = 0
        self.output_lines: list[str] = []
        # Track declared variables for mutability
        self.declared_vars: set[str] = set()
        # Track functions for forward declarations
        self.functions: list[str] = []
        # Track user-defined function names for stem-based resolution
        self.user_functions: set[str] = set()
        # Track generated lambdas
        self.lambdas: list[str] = []
        self.lambda_counter = 0
        # Counter for temp variables
        self.temp_counter = 0
        # (name, first line, end line) of each emitted user function
        self.function_spans: list[tuple[str, int, int]] = []
        # func name -> per-parameter flag: taken by value (mutated in body)
        self.byval_params: dict[str, list[bool]] = {}
        self.lambda_param_flags: dict[str, list[bool]] = {}
        # Ago source line of the statement being generated (for error locations)
        self._ago_line: int = 0
        self.source_name = "program.ago"
        self.prelude_lines = 0
        # Return-value conversion target of the function being generated
        self._return_target: Optional[str] = None
        # >0 while generating a closure body / a for-loop body
        self._closure_depth = 0
        self._for_depth = 0
        self._in_function = False
        # Native typed locals (see _with_native_locals): `-a` names stored as
        # an i128 in `__n_<name>` in the function being generated.
        self._natives: set[str] = set()
        self._native_blocked: set[str] = set()
        self._native_failed: set[str] = set()
        self._struct_fields: dict[str, list[str]] = {}
        # Shared variables (see _shared_vars): captured by a lambda and
        # written somewhere, so they live in an `AgoCell` named `__cell_<x>`.
        # `_suspended` holds those loaded into a plain local for one statement.
        self._cells: set[str] = set()
        self._suspended: set[str] = set()
        self._return_stores: list[str] = []
        # Native twins (see _prepare_native_fns): function name ->
        # (return kind, params, param kinds); `_native_ret` is the return
        # kind while a twin is being generated.
        self._native_fns: dict[str, tuple[str, list[str], list[str]]] = {}
        self._native_ret: Optional[str] = None

    # -- native typed locals -------------------------------------------------
    #
    # An `-a` local always holds an Int or inanis (values are converted on
    # the way in).  When every assignment to it is integer arithmetic over
    # literals and other native locals, it can never be inanis, so it is
    # stored as a plain i128.  Reads materialise `AgoType::Int(__n_x)`, which
    # the rest of the generator handles like any other value, and which the
    # fast path turns back into native arithmetic.
    #
    # Code is generated optimistically, then checked: a native local that
    # appears under its plain name anywhere in the output is used in a way
    # this scheme does not cover, so it is blocked and the function is
    # generated again.  A miss costs speed, never behaviour.

    _STRING_LIT = re.compile(r'"(?:[^"\\]|\\.)*"')

    def _with_native_locals(self, gen) -> None:
        start = len(self.output_lines)
        saved = (self.declared_vars.copy(), self.temp_counter, self.indent_level)
        outer = (self._natives, self._native_blocked, self._native_failed)
        blocked: set[str] = set()
        while True:
            self._natives, self._native_blocked, self._native_failed = set(), blocked, set()
            self._struct_fields = {}
            gen()
            bad = self._native_failed & self._natives
            if self._natives:
                text = self._STRING_LIT.sub('""', "\n".join(self.output_lines[start:]))
                bad |= {n for n in self._natives if re.search(rf"\b{re.escape(n)}\b", text)}
                # A native string read as an AgoType costs a copy (an AgoType
                # local would lend it): only concatenation and dici read it.
                text = _DICI_NATIVE.sub("", text)
                bad |= {
                    n for n in self._natives
                    if f"AgoType::String(__ns_{n}.clone())" in text
                }
                bad |= {n for n in self._natives if f"__nsu_{n}" in text}
                for m in _NATIVE_LIST_REF.finditer(text):
                    if not text.startswith(".as_type(TargetType::String)", m.end()):
                        bad |= {n for n in self._natives if self._native_name(n) == m.group(2)}
            if not bad:
                break
            blocked = blocked | bad
            del self.output_lines[start:]
            self.declared_vars = saved[0].copy()
            self.temp_counter, self.indent_level = saved[1], saved[2]
        self._natives, self._native_blocked, self._native_failed = outer

    def _native_candidate(self, name: str) -> bool:
        return (
            _NATIVE_ENABLED
            and conform_target(name) in _NATIVE_KINDS
            and name not in self._native_blocked
            and name not in self._cells
        )

    @staticmethod
    def _native_name(name: str) -> str:
        return _NATIVE_KINDS[conform_target(name)][0] + name

    def _native_ref(self, name: str) -> str:
        """The AgoType value of a native local."""
        if conform_target(name) == "Struct":
            return f"__nsu_{name}"
        if conform_target(name) == "String" or conform_target(name) in _LIST_ELEM_KIND:
            return f"AgoType::{conform_target(name)}({self._native_name(name)}.clone())"
        return f"AgoType::{conform_target(name)}({self._native_name(name)})"

    @staticmethod
    def _native_code(expr: str, name: str) -> Optional[str]:
        """Native Rust for `expr` stored into `name`, if it needs no check."""
        target = conform_target(name)
        if target == "Int":
            return native_num(expr, "i")
        if target == "Float":
            return native_num(expr, "f")
        if target == "String":
            return native_str(expr)
        if target in _LIST_ELEM_KIND:
            return AgoCodeGenerator._native_list(expr, target)
        return native_bool(expr)

    @staticmethod
    def _native_list(expr: str, target: str) -> Optional[str]:
        """`vec![..]` for a list literal whose elements are all native."""
        m = _NATIVE_LIST_REF.fullmatch(expr)
        if m and m.group(1) + "List" == target:
            return f"{m.group(2)}.clone()"
        head = "AgoType::ListAny(vec!["
        if not (expr.startswith(head) and expr.endswith("])")):
            return None
        body = expr[len(head):-2].strip()
        if not body:
            return "Vec::new()"
        items = _split_top_args(body)
        if items is None:
            return None
        kind = _LIST_ELEM_KIND[target]
        out = []
        for item in items:
            n = AgoCodeGenerator._native_value(item, kind)
            if n is None:
                return None
            out.append(n)
        return f"vec![{', '.join(out)}]"

    @staticmethod
    def _struct_literal(expr: str) -> Optional[list[tuple[str, str]]]:
        """(key, value) pairs of a struct literal with distinct identifier keys."""
        head = "AgoType::Struct(Box::new(HashMap::from(["
        if expr == "AgoType::Struct(Box::default())":
            return []
        if not (expr.startswith(head) and expr.endswith("])))")):
            return None
        items = _split_top_args(expr[len(head):-4])
        if items is None:
            return None
        pairs = []
        for item in items:
            m = _STRUCT_PAIR.fullmatch(item.strip())
            if not m:
                return None
            pairs.append((m.group(1), m.group(2)))
        keys = [k for k, _ in pairs]
        return pairs if len(set(keys)) == len(keys) else None

    def _struct_field(self, result: str, key: str) -> Optional[str]:
        """The local holding field `key` if `result` reads a native struct."""
        if not result.startswith("__nsu_"):
            return None
        name = result[len("__nsu_"):]
        if key in self._struct_fields.get(name, ()):
            return f"__nsf_{name}__{key}_f"
        return None

    def _native_list_insert(self, func: str, receiver: str, args: list) -> Optional[str]:
        """`list_insert(..)` for inseri on a native list, else None.

        The call is a statement (inseri returns nothing), so it stays a
        unit expression like the generic one.
        """
        nl = self._native_list_name(receiver)
        if func != "inseri" or nl is None:
            return None
        name, kind = nl
        if len(args) == 2:
            ni = native_num(args[0], "i")
            nv = self._native_value(args[1], kind)
            if ni is not None and nv is not None:
                vals = []
                for v in (ni, nv):
                    if re.search(rf"\b{name}\b", v):  # reads the list itself
                        tmp = f"__temp_{self._get_temp_counter()}"
                        self.emit(f"let {tmp} = {v};")
                        v = tmp
                    vals.append(v)
                return f"list_insert(&mut {name}, {vals[0]}, {vals[1]})"
        return None

    def _native_list_name(self, expr: str) -> Optional[tuple[str, str]]:
        """(native name, element kind) if expr reads a native list local."""
        m = _NATIVE_LIST_REF.fullmatch(expr.strip())
        return (m.group(2), m.group(1)) if m else None

    def _is_native(self, name: str) -> bool:
        return name in self._natives and name in self.declared_vars

    def _optimize_cast_chain(self, result: str, new_target: str) -> str:
        """
        Optimize chained casts by detecting patterns and short-circuiting.
        
        Currently optimizes:
        - String -> StringList -> Int: Returns char count without allocating StringList
        
        Args:
            result: The current expression (may already have casts applied)
            new_target: The new TargetType we're about to cast to
        
        Returns:
            Optimized expression string
        """
        # Pattern: .as_type(TargetType::StringList).as_type(TargetType::Int)
        # This gets length of a string - optimize to avoid StringList allocation
        # ONLY optimize when StringList cast is at the END (not in the middle of the expr)
        stringlist_cast = ".as_type(TargetType::StringList)"
        if new_target == "Int" and result.endswith(stringlist_cast):
            # Extract the base expression before the StringList cast
            base_expr = result[:-len(stringlist_cast)]
            # Emit optimized code that checks if it's a String and short-circuits
            return (
                f"(match &{base_expr} {{ "
                f"AgoType::String(s) => AgoType::Int(s.chars().count() as i128), "
                f"v => v.clone().as_type(TargetType::StringList).as_type(TargetType::Int) }})"
            )
        
        # No optimization applicable - do normal cast
        return f"{result}.as_type(TargetType::{new_target})"

    def _get_temp_counter(self) -> int:
        """Get a unique temp variable counter."""
        count = self.temp_counter
        self.temp_counter += 1
        return count

    def _ensure_owned(self, expr: str) -> str:
        """
        Ensure the expression results in an owned value, adding .clone() if needed.
        
        Ownership is already present for:
        - Literals (AgoType::Int(...), etc.)
        - Function/method call results (anything ending in ')')
        - Already cloned expressions
        - Expressions with .as_type() (returns owned)
        - Lambda expressions (Rc<dyn Fn> - needs .clone() for sharing)
        
        Needs cloning:
        - Bare variable references
        - Reference parameters (they're &AgoType, need to clone to get AgoType)
        """
        # Skip if already looks owned
        if (
            expr.startswith("AgoType::") or  # Literal
            expr.startswith("(match ") or     # Our optimization match
            expr.startswith("(if ") or        # Conditional expression
            expr.endswith(")") or             # Function call or grouping
            ".clone()" in expr                # Already cloned
        ):
            return expr
        
        # Lambda expressions are Rc<dyn Fn>, can be cloned
        # A bare lambda looks like: Rc::new(__lambda_N) as AgoLambda
        if (
            expr.startswith("Rc::new(") and " as AgoLambda" in expr
        ):
            return expr
        
        # Block-wrapped lambdas with captures: { let x = x.clone(); Rc::new(move |...|) as AgoLambda }
        if expr.startswith("{ ") and "as AgoLambda }" in expr:
            return expr
        
        # Check if this is a reference parameter - needs cloning
        ref_params = getattr(self, "_ref_params", set())
        if expr in ref_params:
            return f"{expr}.clone()"
        
        # For bare variable names, add clone
        # These are simple identifiers without special syntax
        return f"{expr}.clone()"

    def _make_ref(self, expr: str) -> str:
        """
        Convert an expression to a reference for passing to stdlib functions.
        
        Removes unnecessary .clone() calls since we're just borrowing.
        Does NOT add & to lambdas (they're passed by value, with .clone() if needed).
        """
        # Don't add & to lambda expressions - they're passed by value
        # A bare lambda looks like: Rc::new(__lambda_N) as AgoLambda
        if expr.startswith("Rc::new(") and " as AgoLambda" in expr:
            return expr
        
        # Block-wrapped lambdas with captures: { let x = x.clone(); Rc::new(move |...|) as AgoLambda }
        if expr.startswith("{ ") and "as AgoLambda }" in expr:
            return expr
        
        # Check if this is a lambda parameter - clone it instead of referencing
        lambda_params = getattr(self, "_lambda_params", set())
        if expr in lambda_params:
            return f"{expr}.clone()"
        
        # If expression ends with .clone(), remove it and add &
        if expr.endswith(".clone()"):
            return f"&{expr[:-8]}"
        
        # If already a reference, return as-is
        if expr.startswith("&"):
            return expr
        
        # Check if this is a reference parameter (already &AgoType)
        ref_params = getattr(self, "_ref_params", set())
        if expr in ref_params:
            # It's already a reference, just return it
            return expr
        
        # Otherwise add &
        return f"&{expr}"

    def _user_args(self, func: str, args: list[str]) -> list[str]:
        """Arguments for a call to a user function.

        Parameters the callee mutates are taken by value (the callee owns
        its copy anyway), everything else by reference.  Passing ownership
        lets temporaries flow in without a clone and lets ``x = f(x)`` move
        ``x`` instead of copying it.
        """
        byval = self.byval_params.get(func, ())
        lambdas = self.lambda_param_flags.get(func, ())
        out = []
        for i, arg in enumerate(args):
            if i < len(lambdas) and lambdas[i]:
                # -o parameters take an AgoLambda (an Rc) by value
                owned = arg.endswith((")", "as AgoLambda", "as AgoLambda }"))
                out.append(arg if owned else f"{arg}.clone()")
            elif i < len(byval) and byval[i]:
                out.append(self._ensure_owned(arg))
            else:
                out.append(self._make_ref(arg))
        return out

    def indent(self) -> str:
        """Return current indentation string."""
        return "    " * self.indent_level

    def _generate_variable_ref(self, name: str, need_owned: bool = False) -> str:
        """
        Generate a variable reference, with casting if needed.

        Args:
            name: The variable name (possibly with type suffix for casting)
            need_owned: If True, return an owned value (with .clone() if needed).
                       If False, return the variable name directly (caller adds & if needed).

        If `name` is directly declared, return `name` or `name.clone()`.
        If `name` has a suffix that differs from a declared variable with same stem,
        generate a cast: `base_var.as_type(TargetType::X)`.
        Special case: `id` variants (ides, ida, etc.) in lambdas.
        Special case: bare `id` without suffix works like `idium` (Any type).
        
        Note: as_type() takes &self, so we don't need to clone before casting.
        """
        clone_suffix = ".clone()" if need_owned else ""

        if self._is_native(name):
            return self._native_ref(name)

        # Direct reference to declared variable
        if name in self.declared_vars:
            if self._is_cell(name):
                return f"cell_get(&__cell_{name})"
            return f"{name}{clone_suffix}"

        # Special case: bare `id` without suffix (works like idium - Any type)
        if name == "id" and "id" in self.declared_vars:
            return f"id{clone_suffix}"

        # Check for variable casting via suffix
        suffix, stem = get_suffix_and_stem(name)
        if stem and suffix:
            # Special case: `id` variants in lambdas (ides, ida, idam, etc.)
            if stem == "id" and "id" in self.declared_vars:
                target_type = ENDING_TO_TARGET_TYPE.get(suffix)
                if target_type:
                    # as_type takes &self and returns owned, so no clone needed before
                    # but if caller needs owned, we already have it from as_type result
                    return f"id.as_type(TargetType::{target_type})"

            # Look for a variable with the same stem but different suffix
            for declared_var in self.declared_vars:
                decl_suffix, decl_stem = get_suffix_and_stem(declared_var)
                if decl_stem == stem and decl_suffix != suffix:
                    # Found a base variable - generate cast
                    target_type = ENDING_TO_TARGET_TYPE.get(suffix)
                    if target_type:
                        if (
                            self._is_native(declared_var)
                            and conform_target(declared_var) in _LIST_ELEM_KIND
                            and target_type == "Int"
                        ):
                            return f"AgoType::Int({self._native_name(declared_var)}.len() as i128)"
                        if self._is_native(declared_var):
                            base = self._native_ref(declared_var)
                        elif self._is_cell(declared_var):
                            base = f"cell_get(&__cell_{declared_var})"
                        else:
                            base = declared_var
                        # as_type takes &self and returns owned AgoType
                        return f"{base}.as_type(TargetType::{target_type})"

        # Fall back to direct reference (may be undefined, will error at Rust compile)
        return f"{name}{clone_suffix}"

    def emit(self, line: str) -> None:
        """Emit a line of code, tagged with the Ago line it comes from."""
        mark = f"/*@{self._ago_line}*/" if self._ago_line else ""
        self.output_lines.append(f"{self.indent()}{mark}{line}")

    def emit_raw(self, line: str) -> None:
        """Emit a line without indentation."""
        self.output_lines.append(line)

    def generate(self, ast: Any) -> str:
        """Generate Rust code from the AST and return as string."""
        # Emit prelude
        self._emit_prelude()

        # First pass: collect user function NAMES (needed for stem resolution in lambdas)
        self._collect_function_names(ast)

        # Note: Lambdas are now generated inline as closures (not as top-level functions)
        # This allows them to capture variables from their surrounding scope

        # Native twins of numeric functions, then the generic functions
        self._prepare_native_fns(ast)
        self._collect_functions(ast)

        # Generate main function wrapper
        self.emit_raw("")
        self.emit_raw("fn main() {")
        self.indent_level += 1
        self.emit("let _ago_out = OutputGuard;")

        # Process the AST
        self._cells = self._shared_vars(ast)
        self._with_native_locals(lambda: self._process_principio(ast))
        self._cells = set()

        self.indent_level -= 1
        self.emit_raw("}")

        self._tree_shake()
        code = "\n".join(self.output_lines)
        # s["key"] on a plain variable: look the key up without allocating it
        code = _GET_STR_KEY.sub(r"get_field(&\1, \2)", code)
        # list[i] with a native local or literal index: no AgoType for i
        code = _GET_INT_IDX.sub(r"get_at(&\1, \2)", code)
        code = _PUT_INT_IDX.sub(r"put_at(&mut \1, \2, ", code)
        code = _DICI_NATIVE.sub(r"dici_str(&\1)", code)
        return self._attach_source_map(code)

    def _attach_source_map(self, code: str) -> str:
        """Strip the /*@N*/ line tags and append a Rust-line -> Ago-line table.

        At a runtime error the panic hook walks the backtrace, finds frames in
        main.rs, and reports the Ago file and line (see source_map.rs).
        """
        table = []
        out = []
        for rust_line, line in enumerate(code.split("\n"), start=1):
            if "/*@" in line:
                parts = _LINE_TAG.split(line)
                text = parts[0]
                for i in range(1, len(parts), 2):
                    table.append((rust_line, len(text) + 1, int(parts[i])))
                    text += parts[i + 1]
                line = text
            out.append(line)
        code = "\n".join(out)
        name = json.dumps(self.source_name)
        code = code.replace(
            "let _ago_out = OutputGuard;",
            f"let _ago_out = OutputGuard; ago_source({name}, {self.prelude_lines}, &__AGO_LINES);",
            1,
        )
        rows = ", ".join(f"({a}, {b}, {c})" for a, b, c in table)
        return code + f"\n\nstatic __AGO_LINES: [(u32, u32, u32); {len(table)}] = [{rows}];\n"

    def _tree_shake(self) -> None:
        """Drop functions that are never referenced from main.

        Every program is prefixed with the whole stdlib prelude; most of it
        is unused, and rustc time grows with the amount of code it is given.
        Reachability is computed over identifiers in the generated Rust, so
        it is conservative (a name that merely appears keeps the function).
        """
        if not self.function_spans:
            return
        word = re.compile(r"[A-Za-z_][A-Za-z_0-9]*")
        lines = self.output_lines
        bodies = {}
        covered = set()
        for name, start, end in self.function_spans:
            bodies[name] = (start, end, set(word.findall("\n".join(lines[start:end]))))
            covered.update(range(start, end))
        rest = "\n".join(line for i, line in enumerate(lines) if i not in covered)
        live: set[str] = set()
        todo = [w for w in set(word.findall(rest)) if w in bodies]
        while todo:
            name = todo.pop()
            if name in live:
                continue
            live.add(name)
            todo.extend(w for w in bodies[name][2] if w in bodies and w not in live)
        dead = set()
        for name, (start, end, _) in bodies.items():
            if name not in live:
                dead.update(range(start, end))
        if dead:
            self.output_lines = [line for i, line in enumerate(lines) if i not in dead]

    def _process_lambda_block(self, block: Any) -> None:
        """Process a lambda block where the final statement is implicitly returned."""
        if block is None:
            self.emit("AgoType::Null")
            return

        d = to_dict(block)
        
        stmts = d.get("stmts")
        if stmts is None:
            self.emit("AgoType::Null")
            return

        stmts_d = to_dict(stmts)
        first = stmts_d.get("first")
        rest = stmts_d.get("rest")

        # Collect all statements
        all_stmts = []
        if first:
            all_stmts.append(first)

        if rest:
            for item in rest:
                if isinstance(item, list):
                    for sub in item:
                        if (
                            sub
                            and sub != "\n"
                            and not (isinstance(sub, str) and sub.strip() == "")
                        ):
                            all_stmts.append(sub)
                elif item and item != "\n":
                    all_stmts.append(item)

        if not all_stmts:
            self.emit("AgoType::Null")
            return

        # Process all statements except the last normally
        for stmt in all_stmts[:-1]:
            self._generate_lambda_statement(stmt)

        # For the last statement, check if it's an expression that should be returned
        last_stmt = all_stmts[-1]
        self._generate_lambda_final_statement(last_stmt)

    def _generate_lambda_statement(self, stmt: Any) -> None:
        """Generate code for a lambda statement (may include implicit_return)."""
        if stmt is None:
            return
        
        d = to_dict(stmt)
        
        # Check for implicit_return (expression statement in lambda)
        # This includes function calls since they are valid expressions
        if "implicit_return" in d:
            # This is an expression statement - just evaluate it (not return, since it's not last)
            self._with_cells(
                stmt, lambda: self.emit(f"{self._generate_expr(d['implicit_return'])};")
            )
            return
        
        # Otherwise, generate as normal statement (declarations, control flow, etc.)
        self._generate_statement(stmt)

    def _generate_lambda_final_statement(self, stmt: Any) -> None:
        """
        Generate the final statement of a lambda, implicitly returning expressions.
        
        If the final statement is a pure expression (not a declaration, assignment,
        control flow, etc.), it's returned implicitly. Otherwise, process it normally
        and return Null.
        """
        if stmt is None:
            self.emit("AgoType::Null")
            return

        if isinstance(stmt, str):
            # Keywords like verum, falsus, inanis are expressions
            if stmt == "verum":
                self.emit("AgoType::Bool(true)")
            elif stmt == "falsus":
                self.emit("AgoType::Bool(false)")
            elif stmt == "inanis":
                self.emit("AgoType::Null")
            elif stmt in ("frio", "pergo", "omitto"):
                # Control flow - process normally and return Null
                self._generate_statement(stmt)
                self.emit("AgoType::Null")
            else:
                # Likely a variable reference - return it
                expr = self._generate_variable_ref(stmt)
                self.emit(expr)
            return

        if isinstance(stmt, list):
            # Could be an expression wrapped in a list
            for sub in stmt:
                if sub is not None and sub not in (",", "[", "]", "{", "}"):
                    self._generate_lambda_final_statement(sub)
                    return
            self.emit("AgoType::Null")
            return

        d = to_dict(stmt)

        # Check for implicit_return (expression statement in lambda) - return it
        if "implicit_return" in d:
            self._with_cells(stmt, lambda: self._generate_expr(d["implicit_return"]), value=True)
            return

        # Check if this is a statement (should be processed normally)
        # vs an expression (should be returned)
        
        # Return statement - handle explicitly
        if "return_stmt" in d or ("value" in d and d.get("return_stmt") is not None):
            self._generate_statement(stmt)
            return
        
        # Declaration - process normally, return Null
        if "name" in d and "value" in d and "target" not in d:
            self._generate_statement(stmt)
            self.emit("AgoType::Null")
            return
        
        # Reassignment - process normally, return Null
        if "target" in d and "value" in d:
            self._generate_statement(stmt)
            self.emit("AgoType::Null")
            return
        
        # Control flow (if, while, for) - process normally, return Null
        if "if_stmt" in d or ("cond" in d and "then" in d):
            self._generate_if(d.get("if_stmt") or stmt)
            self.emit("AgoType::Null")
            return
        if "while_stmt" in d or ("cond" in d and "body" in d and "iterator" not in d):
            self._generate_while(d.get("while_stmt") or stmt)
            self.emit("AgoType::Null")
            return
        if "for_stmt" in d or ("iterator" in d and "iterable" in d):
            self._generate_for(d.get("for_stmt") or stmt)
            self.emit("AgoType::Null")
            return

        # Call statement - the result should be returned
        if "call" in d:
            self._with_cells(stmt, lambda: self._call_stmt_expr(d), value=True)
            return

        # Everything else is treated as an expression - return it
        expr = self._generate_expr(stmt)
        self.emit(expr)

    def _emit_prelude(self) -> None:
        """Emit the Rust prelude with imports."""
        self.emit_raw("use ago_stdlib::{")
        self.emit_raw("    AgoType, AgoRange, AgoLambda, TargetType,")
        self.emit_raw("    add, subtract, multiply, divide, modulo,")
        self.emit_raw("    greater_than, greater_equal, less_than, less_equal,")
        self.emit_raw("    and, or, not, bitwise_and, bitwise_or, bitwise_xor,")
        self.emit_raw("    slice, sliceto, contains, elvis,")
        self.emit_raw("    unary_minus, unary_plus,")
        self.emit_raw("    get, set, inseri, removium, validate_list_type, into_iter,")
        self.emit_raw("    get_field, set_field, put, validate_list, add_assign, OutputGuard, idiv, imod, int_range,")
        self.emit_raw("    conform, fits, add_assign_as, get_at, put_at,")
        self.emit_raw("    dici, apertu, species, exei, aequalam, scribi, audies, ago_source,")
        self.emit_raw("    cell_new, cell_get, cell_set, ago_text, dici_str,")
        self.emit_raw("    __fni_at, __fnf_at, __fnb_at, list_put, list_insert,")
        self.emit_raw("};")
        self.emit_raw("use std::collections::HashMap;")
        self.emit_raw("use std::rc::Rc;")

    def _collect_function_names(self, ast: Any, seen: Optional[set] = None) -> None:
        """Pre-pass: collect all user function names for stem resolution."""
        if ast is None:
            return
        if isinstance(ast, str):
            return
        if seen is None:
            seen = set()  # shared subtrees: visit each node once
        if isinstance(ast, (list, tuple)):
            for item in ast:
                self._collect_function_names(item, seen)
            return
        if id(ast) in seen:
            return
        seen.add(id(ast))

        d = to_dict(ast)
        # Method declaration: has name, params, body
        if "name" in d and "body" in d and "params" in d:
            func_name = str(d["name"])
            self.user_functions.add(func_name)
            params = self._parse_params(d.get("params"))
            plain = {p for p in params if not (len(p) > 1 and p.endswith("o"))}
            mutated = self._find_mutated_vars(d.get("body"), plain)
            self.byval_params[func_name] = [p in mutated for p in params]
            self.lambda_param_flags[func_name] = [p not in plain for p in params]
        
        # Recurse into nested structures
        for key, val in d.items():
            if val is not None and key != "parseinfo":
                self._collect_function_names(val, seen)

    def _collect_functions(self, ast: Any) -> None:
        """Generate all function declarations."""
        if ast is None:
            return
        if isinstance(ast, str):
            return
        if isinstance(ast, (list, tuple)):
            for item in ast:
                self._collect_functions(item)
            return

        d = to_dict(ast)
        # Method declaration: has name, params, body
        if "name" in d and "body" in d and "params" in d:
            start = len(self.output_lines)
            self._with_native_locals(lambda: self._generate_function(ast))
            self.function_spans.append(
                (str(d["name"]), start, len(self.output_lines))
            )

    # -- native twins of numeric functions ------------------------------------
    #
    # A function whose name and parameters all end in -a / -ae / -am, and
    # whose body ends in `redeo`, gets a twin over native values:
    # `fiba(na)` -> `fn __fni_fiba(__n_na: i128) -> i128`.  Parameters are
    # native locals (see _with_native_locals) and every `redeo` must compute
    # a native value; otherwise the function has no twin.  The generic
    # function calls the twin when its (converted) arguments have their
    # parameters' types, and calls whose arguments are native call the twin
    # directly.  inanis arguments, which never convert, keep the generic body.

    @staticmethod
    def _native_fn_name(name: str, kind: str) -> str:
        return f"__fn{kind[0].lower()}_{name}"

    def _block_stmts(self, block: Any) -> list:
        if block is None:
            return []
        stmts = to_dict(block).get("stmts")
        if stmts is None:
            return []
        sd = to_dict(stmts)
        out = [sd["first"]] if sd.get("first") else []
        for item in sd.get("rest") or []:
            subs = item if isinstance(item, list) else [item]
            for sub in subs:
                if isinstance(sub, list):
                    out.extend(x for x in sub if x and not isinstance(x, str))
                elif sub and not isinstance(sub, str):
                    out.append(sub)
        return out

    def _native_signature(self, d: dict):
        if not _NATIVE_ENABLED:
            return None
        name = str(d["name"])
        ret = conform_target(name)
        if ret not in _TWIN_KINDS:
            return None
        params = self._parse_params(d.get("params"))
        kinds = [conform_target(p) for p in params]
        if any(k not in _TWIN_KINDS for k in kinds) or len(set(params)) != len(params):
            return None
        stmts = self._block_stmts(d.get("body"))
        if not stmts or isinstance(stmts[-1], str):
            return None
        last = to_dict(stmts[-1])
        if not ("return_stmt" in last or ("value" in last and last.get("return_stmt") is not None)):
            return None
        return ret, params, kinds

    def _native_call(self, func: str, args: list[str]) -> Optional[str]:
        """`AgoType::K(__fnk_f(native args))` when every argument is native."""
        sig = self._native_fns.get(func)
        if sig is None:
            return None
        ret, params, kinds = sig
        if len(args) != len(params):
            return None
        nargs = []
        for arg, kind in zip(args, kinds):
            n = self._native_value(arg, kind)
            if n is None:
                return None
            nargs.append(n)
        return f"AgoType::{ret}({self._native_fn_name(func, ret)}({', '.join(nargs)}))"

    @staticmethod
    def _native_value(expr: str, kind: str) -> Optional[str]:
        if kind == "Int":
            return native_num(expr, "i")
        if kind == "Float":
            return native_num(expr, "f")
        return native_bool(expr)

    def _function_decls(self, ast: Any, out: list) -> list:
        if ast is None or isinstance(ast, str):
            return out
        if isinstance(ast, (list, tuple)):
            for item in ast:
                self._function_decls(item, out)
            return out
        d = to_dict(ast)
        if "name" in d and "body" in d and "params" in d:
            out.append(ast)
        return out

    def _prepare_native_fns(self, ast: Any) -> None:
        cands = {}
        decls = self._function_decls(ast, [])
        for decl in decls:
            d = to_dict(decl)
            sig = self._native_signature(d)
            if sig is not None:
                cands[str(d["name"])] = (decl, sig)
        while cands:
            self._native_fns = {n: sig for n, (_, sig) in cands.items()}
            start = len(self.output_lines)
            spans, failed = [], []
            for name, (decl, sig) in cands.items():
                s0 = len(self.output_lines)
                if self._generate_native_function(decl, sig):
                    spans.append((self._native_fn_name(name, sig[0]), s0, len(self.output_lines)))
                else:
                    failed.append(name)
            if not failed:
                self.function_spans.extend(spans)
                return
            # a twin may call one that failed: generate them all again
            del self.output_lines[start:]
            for name in failed:
                del cands[name]
        self._native_fns = {}

    def _generate_native_function(self, decl: Any, sig) -> bool:
        d = to_dict(decl)
        name = str(d["name"])
        ret, params, kinds = sig
        body = d.get("body")
        start = len(self.output_lines)
        saved = (
            self.declared_vars.copy(), self.indent_level, self._ref_params
            if hasattr(self, "_ref_params") else set(),
            getattr(self, "_lambda_params", set()), self._cells, self._suspended,
            self._return_target, self._in_function, self._native_ret,
            self._ago_line,
        )

        def gen() -> None:
            sig_params = ", ".join(
                f"mut {_NATIVE_KINDS[k][0]}{p}: {_NATIVE_KINDS[k][1]}"
                for p, k in zip(params, kinds)
            )
            rust_ret = _NATIVE_KINDS[ret][1]
            self.emit_raw("")
            self.emit_raw(f"fn {self._native_fn_name(name, ret)}({sig_params}) -> {rust_ret} {{")
            self.indent_level += 1
            self._cells, self._suspended = self._shared_vars(body), set()
            self._ref_params, self._lambda_params = set(), set()
            for p, k in zip(params, kinds):
                self.declared_vars.add(p)
                if p in self._native_blocked or p in self._cells:
                    self.emit(f"let mut {p} = AgoType::{k}({_NATIVE_KINDS[k][0]}{p});")
                    self._bind_cell(p)
                else:
                    self._natives.add(p)
            self._native_ret = ret
            self._return_target = ret
            self._in_function = True
            self._process_block(body)
            self.indent_level -= 1
            self.emit_raw("}")

        ok = True
        outer = (self._natives, self._native_blocked, self._native_failed)
        try:
            self._with_native_locals(gen)
        except _NativeFnFail:
            del self.output_lines[start:]
            self._natives, self._native_blocked, self._native_failed = outer
            ok = False
        (
            self.declared_vars, self.indent_level, self._ref_params,
            self._lambda_params, self._cells, self._suspended,
            self._return_target, self._in_function, self._native_ret,
            self._ago_line,
        ) = saved
        return ok

    def _process_principio(self, ast: Any) -> None:
        """Process the top-level principio rule."""
        if ast is None:
            return
        if isinstance(ast, (list, tuple)):
            for item in ast:
                self._process_top_level(item)
            return
        self._process_top_level(ast)

    def _process_top_level(self, item: Any) -> None:
        """Process a top-level item (skip function decls, process statements)."""
        if item is None:
            return
        if isinstance(item, str):
            # Newlines, etc.
            return
        if isinstance(item, (list, tuple)):
            for sub in item:
                self._process_top_level(sub)
            return

        d = to_dict(item)
        # Skip method declarations (already processed)
        if "name" in d and "body" in d and "params" in d:
            return
        # Check for call statement
        if "call" in d:
            info = getattr(item, "parseinfo", None)
            outer = self._ago_line
            if info is not None:
                self._ago_line = info.line
            self._with_cells(item, lambda: self.emit(f"{self._call_stmt_expr(d)};"))
            self._ago_line = outer
            return
        # Process as statement
        self._generate_statement(item)

    # -- shared variables ---------------------------------------------------
    #
    # A lambda sees the variables of the scope it was made in, not a copy of
    # them: when either side assigns to one, the other sees the new value.
    # Only variables that some lambda captures *and* something writes need
    # this; they are stored in an `AgoCell` (Rc<RefCell<AgoType>>).  Reads
    # copy the current value out.  A statement that writes one loads it into
    # a plain local of the same name, runs as usual, and stores it back, so
    # no borrow is ever held while user code (a lambda) runs.

    @staticmethod
    def _is_lambda_node(d: dict) -> bool:
        return set(d) - {"parseinfo"} == {"body", "params"}

    @staticmethod
    def _first_id(node: Any) -> Optional[str]:
        """The variable a simple reference expression names, if any."""
        for _ in range(8):
            if node is None or isinstance(node, str):
                return node if isinstance(node, str) and node.isidentifier() else None
            if isinstance(node, (list, tuple)):
                return None
            d = to_dict(node)
            if isinstance(d.get("id"), str):
                return d["id"]
            for key in ("value", "base", "first", "expr"):
                if d.get(key) is not None:
                    node = d[key]
                    break
            else:
                return None
        return None

    def _writes(self, node: Any, into_lambdas: bool) -> tuple[set[str], dict[str, int]]:
        """Names assigned or mutated in place, and how often each is declared."""
        written: set[str] = set()
        declared: dict[str, int] = {}
        seen: set[int] = set()

        def visit(n: Any) -> None:
            if n is None or isinstance(n, str):
                return
            if isinstance(n, (list, tuple)):
                for item in n:
                    visit(item)
                return
            if id(n) in seen:
                return
            seen.add(id(n))
            d = to_dict(n)
            if not into_lambdas and self._is_lambda_node(d):
                return
            target = d.get("target")
            if isinstance(target, str):
                written.add(target)
            if "name" in d and "value" in d and "target" not in d and "params" not in d:
                name = str(d["name"])
                declared[name] = declared.get(name, 0) + 1
            func = d.get("func")
            if func is not None and str(func) in MUTATING_STDLIB_FUNCTIONS:
                args = d.get("args")
                if args is not None and not isinstance(args, str):
                    first = self._first_id(to_dict(args).get("first"))
                    if first:
                        written.add(first)
            if "base" in d and "ops" in d:
                ops = d.get("ops") or []
                for op in ops if isinstance(ops, (list, tuple)) else [ops]:
                    if op is None or isinstance(op, str):
                        continue
                    call = to_dict(op).get("call")
                    if call is not None and not isinstance(call, str):
                        f = to_dict(call).get("func")
                        if f is not None and str(f) in MUTATING_STDLIB_FUNCTIONS:
                            base = self._first_id(d["base"])
                            if base:
                                written.add(base)
                    break  # only the receiver itself is mutated in place
            for key, val in d.items():
                if key != "parseinfo" and val is not None:
                    visit(val)

        visit(node)
        return written, declared

    def _shared_vars(self, body: Any) -> set[str]:
        """Variables of `body` that a lambda captures and something writes."""
        lambdas: list[dict] = []
        seen: set[int] = set()

        def find(n: Any) -> None:
            if n is None or isinstance(n, str):
                return
            if isinstance(n, (list, tuple)):
                for item in n:
                    find(item)
                return
            if id(n) in seen:
                return
            seen.add(id(n))
            d = to_dict(n)
            if "name" in d and "body" in d and "params" in d:
                return  # a named function: its own scope
            if self._is_lambda_node(d):
                lambdas.append(d)
            for key, val in d.items():
                if key != "parseinfo" and val is not None:
                    find(val)

        find(body)
        if not lambdas:
            return set()
        captured: set[str] = set()
        for lam in lambdas:
            used: set[str] = set()
            seen_ids: set[int] = set()

            def names(n: Any) -> None:
                if n is None:
                    return
                if isinstance(n, str):
                    if n.isidentifier():
                        used.add(n)
                    return
                if isinstance(n, (list, tuple)):
                    for item in n:
                        names(item)
                    return
                if id(n) in seen_ids:
                    return
                seen_ids.add(id(n))
                for key, val in to_dict(n).items():
                    if key != "parseinfo" and val is not None:
                        names(val)

            names(lam["body"])
            captured |= used - set(self._parse_params(lam.get("params")))
        written, declared = self._writes(body, into_lambdas=True)
        written |= {n for n, k in declared.items() if k > 1}
        shared = captured & written
        # Lambda-valued names hold an AgoLambda, not an AgoType; `id` is
        # always a lambda's own parameter.
        return {
            n for n in shared
            if n != "id" and not (len(n) > 1 and n.endswith("o"))
            and get_suffix_and_stem(n)[0]
        }

    def _unit_as_null(self, expr: str) -> str:
        """A lambda's last expression as a value: `inseri`/`set` give inanis."""
        for f in ("inseri(", "set("):
            if expr.startswith(f) and _closes_at_end(expr, len(f) - 1):
                self.emit(f"{expr};")
                return "AgoType::Null"
        return expr

    def _is_cell(self, name: str) -> bool:
        return name in self._cells and name not in self._suspended

    def _resolve_var(self, name: str) -> str:
        if name in self.declared_vars:
            return name
        _, stem = get_suffix_and_stem(name)
        if stem:
            for dv in self.declared_vars:
                if get_suffix_and_stem(dv)[1] == stem:
                    return dv
        return name

    def _bind_cell(self, name: str) -> None:
        """Move a freshly bound local into its shared cell."""
        if name in self._cells:
            self.emit(f"let __cell_{name} = cell_new({name}.clone());")

    def _with_cells(self, stmt: Any, gen, value: bool = False) -> None:
        """Run `gen` for a simple statement, routing writes to shared cells.

        With `value`, `gen` returns the statement's value (a lambda's last
        expression), which is kept in a temporary across the stores.
        """
        if value:
            inner = gen
            gen = lambda: self._unit_as_null(inner())
        if not self._cells:
            r = gen()
            if value:
                self.emit(r)
            return
        written, declared = self._writes(stmt, into_lambdas=False)
        cells = {v for v in declared if self._is_cell(v)} | {
            v for v in (self._resolve_var(w) for w in written) if self._is_cell(v)
        }
        if not cells:
            r = gen()
            if value:
                self.emit(r)
            return
        for v in sorted(cells):
            if v in self.declared_vars:
                self.emit(f"let mut {v} = cell_get(&__cell_{v});")
        old_suspended, old_stores = self._suspended, self._return_stores
        self._suspended = self._suspended | cells
        self._return_stores = sorted(cells)
        try:
            r = gen()
        finally:
            self._suspended, self._return_stores = old_suspended, old_stores
        tmp = None
        if value:
            tmp = f"__val_{self._get_temp_counter()}"
            self.emit(f"let {tmp} = {r};")
        for v in sorted(cells):
            if v not in self.declared_vars:
                continue
            if v in declared:
                self.emit(f"let __cell_{v} = cell_new({v});")
            else:
                self.emit(f"cell_set(&__cell_{v}, {v});")
        if tmp:
            self.emit(tmp)

    def _find_mutated_vars(self, body: Any, params: set[str]) -> set[str]:
        """
        Analyze a function body to find which parameters are mutated.
        
        A parameter is mutated if:
        - It's directly assigned to (param = value)
        - It has an indexed assignment (param[i] = value)
        - A mutating method is called on it (param.inseri, param.removium)
        
        Returns the set of parameter names that are mutated.
        """
        mutated = set()
        
        def get_first_identifier(node: Any) -> Optional[str]:
            """Extract the first identifier from a node."""
            if isinstance(node, str):
                return node
            if node is None:
                return None
            d = to_dict(node)
            if d.get("id"):
                return str(d["id"])
            # Handle 'field' which is used for method chain receivers
            if d.get("field"):
                return str(d["field"])
            if d.get("first"):
                return get_first_identifier(d["first"])
            # Also check for 'call' wrapper and look inside
            if d.get("call"):
                return get_first_identifier(d["call"])
            return None
        
        def check_for_mutating_calls(node: Any, base_id: str) -> bool:
            """Check if a chain/call contains mutating functions."""
            if node is None:
                return False
            if isinstance(node, str):
                return node in MUTATING_STDLIB_FUNCTIONS
            if isinstance(node, (list, tuple)):
                return any(check_for_mutating_calls(item, base_id) for item in node)
            
            d = to_dict(node)
            
            # Check func directly
            func = d.get("func")
            if func and str(func) in MUTATING_STDLIB_FUNCTIONS:
                return True
            
            # Check inside call wrapper
            if d.get("call"):
                if check_for_mutating_calls(d["call"], base_id):
                    return True
            
            return False
        
        # The AST shares subtrees between keys (ops/postfix, call/meth):
        # visit each node once, or nested expressions cost 2^depth.
        seen: set[int] = set()

        def visit(node: Any) -> None:
            if node is None:
                return
            if isinstance(node, str):
                return
            if isinstance(node, (list, tuple)):
                for item in node:
                    visit(item)
                return
            if id(node) in seen:
                return
            seen.add(id(node))

            d = to_dict(node)
            
            # Check for reassignment: target = value
            target = d.get("target")
            if target and isinstance(target, str) and target in params:
                mutated.add(target)
            
            # Check for indexed assignment: would have target and index
            if target and d.get("index") and isinstance(target, str) and target in params:
                mutated.add(target)
            
            # Check for call statements that might mutate
            # Old patterns:
            # - {call: {first: {id: "param"}, chain: [...]}}
            # - {first: {id: "param"}, chain: [...]}
            # New pattern:
            # - {call: {expr: {base: {id: "param"}, ops: [{call: {func: "inseri"}}]}}}
            
            call_node = d.get("call") or d
            if isinstance(call_node, dict) or hasattr(call_node, "parseinfo"):
                call_d = to_dict(call_node)
                
                
                # {expr: {base: {id: ...}, ops: [...]}}, or a bare postfix
                # node {base, ops} (e.g. a lambda's implicit-return statement)
                expr = call_d.get("expr")
                if not expr and "base" in d and "ops" in d:
                    expr = d
                if expr:
                    expr_d = to_dict(expr)
                    base = expr_d.get("base")
                    ops = expr_d.get("ops", [])
                    
                    # Get base identifier
                    if base:
                        base_id = get_first_identifier(base)
                        if base_id and base_id in params:
                            # Check if any op is a mutating call
                            for op in (ops if isinstance(ops, (list, tuple)) else [ops]):
                                if op is None:
                                    continue
                                op_d = to_dict(op) if not isinstance(op, str) else {}
                                call = op_d.get("call")
                                if call:
                                    call_d2 = to_dict(call)
                                    func = call_d2.get("func")
                                    if func and str(func) in MUTATING_STDLIB_FUNCTIONS:
                                        mutated.add(base_id)
            
            # Recurse into all dict values
            for key, val in d.items():
                if key != "parseinfo" and val is not None:
                    visit(val)
        
        visit(body)
        return mutated

    def _function_returns_lambda(self, body: Any) -> bool:
        """Check if function body returns a lambda directly (not as an argument)."""
        if body is None:
            return False
        if isinstance(body, (list, tuple)):
            for item in body:
                if self._function_returns_lambda(item):
                    return True
            return False
        if isinstance(body, dict) or hasattr(body, "parseinfo"):
            d = to_dict(body)
            # Check if this is a return statement with a lambda
            if d.get("value") is not None:
                value = d["value"]
                value_d = to_dict(value) if not isinstance(value, str) else {}
                # The return value is wrapped: value -> value -> base (for new structure)
                inner = value_d.get("value")
                if inner:
                    inner_d = to_dict(inner) if not isinstance(inner, str) else {}
                    # Direct lambda return (old structure): inner has 'body'
                    if inner_d.get("body") is not None:
                        return True
                    # New structure: inner has 'base' which contains the lambda
                    base = inner_d.get("base")
                    if base:
                        base_d = to_dict(base) if not isinstance(base, str) else {}
                        if base_d.get("body") is not None:
                            return True
            # Recurse into statements but NOT into expression arguments
            stmts = d.get("stmts")
            if stmts:
                if self._function_returns_lambda(stmts):
                    return True
            # Check first/rest for statement lists
            first = d.get("first")
            if first and self._function_returns_lambda(first):
                return True
            rest = d.get("rest")
            if rest and self._function_returns_lambda(rest):
                return True
            # Check if/else branches
            if_body = d.get("if_body")
            if if_body and self._function_returns_lambda(if_body):
                return True
            else_body = d.get("else_body")
            if else_body and self._function_returns_lambda(else_body):
                return True
        return False

    def _generate_function(self, ast: Any) -> None:
        """Generate a Rust function from a method declaration."""
        d = to_dict(ast)
        func_name = str(d["name"])

        # Track this function for stem-based resolution
        self.user_functions.add(func_name)

        # Parse parameters
        params = self._parse_params(d.get("params"))
        body = d.get("body")
        
        # Identify lambda parameters (end in 'o')
        lambda_params = set()
        non_lambda_params = set()
        for name in params:
            if len(name) > 1 and name.endswith("o"):
                lambda_params.add(name)
            else:
                non_lambda_params.add(name)
        
        # Find which non-lambda params are mutated in the body
        mutated_params = self._find_mutated_vars(body, non_lambda_params)
        
        # Generate parameter string:
        # - Lambda params: AgoLambda (by value, can't be referenced)
        # - All other params: &AgoType (passed by reference)
        param_parts = []
        for name in params:
            if name in lambda_params:
                param_parts.append(f"{name}: AgoLambda")
            elif name in mutated_params:
                # Mutated params are owned by the callee (see _user_args)
                param_parts.append(f"mut {name}: AgoType")
            else:
                param_parts.append(f"{name}: &AgoType")
        param_str = ", ".join(param_parts)

        # Check if this function returns a lambda
        # The name's ending is the return type: only -o functions return
        # lambdas (AgoType has no function variant).
        returns_lambda = len(func_name) > 1 and func_name.endswith("o")
        return_type = "AgoLambda" if returns_lambda else "AgoType"

        # Emit function signature
        self.emit_raw("")
        self.emit_raw(f"fn {func_name}({param_str}) -> {return_type} {{")
        self.indent_level += 1

        # Arguments are converted to the type of their parameter's ending.
        for name in params:
            target = conform_target(name)
            if target is None or name in lambda_params:
                continue
            if name in mutated_params:
                self.emit(f"let mut {name} = conform({name}, TargetType::{target});")
            else:
                # Converted copy only when needed; no Cow, so no drop check
                # on the (common) fitting path.
                self.emit(f"let __cv_{name};")
                self.emit(
                    f"let {name}: &AgoType = if fits({name}, TargetType::{target}) "
                    f"{{ {name} }} else {{ __cv_{name} = {name}.as_type(TargetType::{target}); &__cv_{name} }};"
                )

        twin = self._native_fns.get(func_name)
        if twin is not None:
            # arguments of the parameters' types: run the native twin
            ret, _, kinds = twin
            call = self._native_fn_name(func_name, ret)
            if params:
                pats = ", ".join(f"AgoType::{k}(__d{i})" for i, k in enumerate(kinds))
                vals = ", ".join(f"&{p}" for p in params)
                args = ", ".join(f"*__d{i}" for i in range(len(params)))
                self.emit(
                    f"if let ({pats},) = ({vals},) {{ return AgoType::{ret}({call}({args})); }}"
                )
            else:
                self.emit(f"return AgoType::{ret}({call}());")

        old_cells, old_suspended = self._cells, self._suspended
        self._cells, self._suspended = self._shared_vars(body), set()
        for name in params:
            if name not in lambda_params:
                self._bind_cell(name)

        # Track parameters as declared
        old_declared = self.declared_vars.copy()
        old_lambda_params = getattr(self, "_lambda_params", set()).copy()
        old_ref_params = getattr(self, "_ref_params", set()).copy()
        
        self._lambda_params = lambda_params
        # Track which params are still references (not cloned)
        self._ref_params = non_lambda_params - mutated_params
        
        for p in params:
            self.declared_vars.add(p)

        # Track if current function returns lambda (for use in return generation)
        old_returns_lambda = getattr(self, "_current_func_returns_lambda", False)
        self._current_func_returns_lambda = returns_lambda
        old_return_target = self._return_target
        self._return_target = None if returns_lambda else conform_target(func_name)

        # Process body
        old_in_function = self._in_function
        self._in_function = True
        if body:
            self._process_block(body)
        self._in_function = old_in_function

        # Default return if no explicit return (only for non-lambda returning functions)
        if not returns_lambda:
            self.emit("AgoType::Null")

        self.indent_level -= 1
        self.emit_raw("}")

        # Restore state
        self.declared_vars = old_declared
        self._lambda_params = old_lambda_params
        self._ref_params = old_ref_params
        self._current_func_returns_lambda = old_returns_lambda
        self._return_target = old_return_target
        self._cells, self._suspended = old_cells, old_suspended

    def _parse_params(self, params_node: Any) -> list[str]:
        """Parse parameter list into variable names."""
        if params_node is None:
            return []

        d = to_dict(params_node)
        names = []

        first = d.get("first")
        if first:
            name = self._extract_identifier(first)
            if name:
                names.append(name)

        rest = d.get("rest")
        if rest:
            for item in rest:
                item_d = to_dict(item) if not isinstance(item, list) else {}
                expr = item_d.get("expr") if item_d else None
                if expr is None and isinstance(item, list) and len(item) >= 2:
                    expr = item[1]
                if expr:
                    name = self._extract_identifier(expr)
                    if name:
                        names.append(name)

        return names

    def _extract_identifier(self, node: Any) -> Optional[str]:
        """Extract identifier name from node."""
        if isinstance(node, str):
            return node
        d = to_dict(node)
        if "id" in d:
            return str(d["id"])
        if "value" in d:
            inner = d["value"]
            if isinstance(inner, dict) or hasattr(inner, "parseinfo"):
                return self._extract_identifier(inner)
        # Handle new postfix structure: base contains the identifier
        if "base" in d:
            base = d["base"]
            if isinstance(base, dict) or hasattr(base, "parseinfo"):
                return self._extract_identifier(base)
        return None

    def _process_block(self, block: Any) -> None:
        """Process a block of statements."""
        if block is None:
            return

        d = to_dict(block)
        stmts = d.get("stmts")
        if stmts is None:
            return

        stmts_d = to_dict(stmts)
        first = stmts_d.get("first")
        if first:
            self._generate_statement(first)

        rest = stmts_d.get("rest")
        if rest:
            for item in rest:
                if isinstance(item, list):
                    for sub in item:
                        if (
                            sub
                            and sub != "\n"
                            and not (isinstance(sub, str) and sub.strip() == "")
                        ):
                            self._generate_statement(sub)
                elif item and item != "\n":
                    self._generate_statement(item)

    def _generate_statement(self, stmt: Any) -> None:
        """Generate code for a statement."""
        if stmt is None:
            return
        info = getattr(stmt, "parseinfo", None)
        if info is None:
            self._generate_statement_at(stmt)
            return
        outer, self._ago_line = self._ago_line, info.line
        try:
            self._generate_statement_at(stmt)
        finally:
            self._ago_line = outer

    def _generate_statement_at(self, stmt: Any) -> None:

        if isinstance(stmt, str):
            if stmt == "frio":
                self.emit("break;")
            elif stmt == "pergo":
                self.emit("continue;")
            elif stmt == "omitto":
                pass  # No-op
            return

        if isinstance(stmt, list):
            for sub in stmt:
                self._generate_statement(sub)
            return

        d = to_dict(stmt)

        # Return statement
        if "return_stmt" in d or ("value" in d and d.get("return_stmt") is not None):
            self._with_cells(stmt, lambda: self._generate_return(stmt))
        # Declaration: has name and value, no target
        elif "name" in d and "value" in d and "target" not in d:
            self._with_cells(stmt, lambda: self._generate_declaration(stmt))
        # Reassignment: has target and value
        elif "target" in d and "value" in d:
            self._with_cells(stmt, lambda: self._generate_reassignment(stmt))
        # If statement
        elif "if_stmt" in d:
            self._generate_if(d["if_stmt"])
        elif "cond" in d and "then" in d:
            self._generate_if(stmt)
        # While statement
        elif "while_stmt" in d:
            self._generate_while(d["while_stmt"])
        elif "cond" in d and "body" in d and "iterator" not in d:
            self._generate_while(stmt)
        # For statement
        elif "for_stmt" in d:
            self._generate_for(d["for_stmt"])
        elif "iterator" in d and "iterable" in d:
            self._generate_for(stmt)
        # Call statement (now wraps an item via expr:)
        elif "call" in d:
            self._with_cells(stmt, lambda: self.emit(f"{self._call_stmt_expr(d)};"))
        # Check for nested return
        elif "value" in d:
            inner = d["value"]
            if isinstance(inner, dict):
                inner_d = to_dict(inner)
                if "return_stmt" in inner_d:
                    self._generate_return(inner)

    def _call_stmt_expr(self, d: dict) -> str:
        call_d = to_dict(d["call"]) if not isinstance(d["call"], str) else {}
        # New grammar: call_stmt = expr:item
        if call_d.get("expr") is not None:
            return self._generate_expr(call_d["expr"])
        return self._generate_expr(d["call"])

    def _generate_declaration(self, stmt: Any) -> None:
        """Generate variable declaration."""
        d = to_dict(stmt)
        var_name = str(d["name"])
        value = d.get("value")

        # First, generate the RHS expression (before removing old variables with same stem)
        # This allows `xarum := xarum` to work - RHS refers to existing `xas` variable
        expr = self._generate_expr(value)
        native = None
        if self._native_candidate(var_name):
            if conform_target(var_name) == "Struct":
                native = self._struct_literal(expr)
                known = self._struct_fields.get(var_name)
                if native is not None and known is not None and [k for k, _ in native] != known:
                    native = None  # a struct name keeps one set of fields
            else:
                native = self._native_code(expr, var_name)
            if native is None:
                self._native_failed.add(var_name)
        # Declaration needs an owned value
        expr = self._ensure_owned(expr)

        # In Ago, only one variable per stem can exist at a time.
        # Remove any existing variable with the same stem AFTER evaluating RHS.
        new_suffix, new_stem = get_suffix_and_stem(var_name)
        if new_stem:
            to_remove = []
            for existing_var in self.declared_vars:
                existing_suffix, existing_stem = get_suffix_and_stem(existing_var)
                if existing_stem == new_stem and existing_var != var_name:
                    to_remove.append(existing_var)
            for var in to_remove:
                self.declared_vars.discard(var)

        # Add runtime type validation for typed lists
        # Map suffixes to expected element types
        list_elem_types = {
            "aem": "int",
            "arum": "float",
            "as": "bool",
            "erum": "string",
        }
        if native is not None and conform_target(var_name) == "Struct":
            for key, val in native:
                self.emit(f"let mut __nsf_{var_name}__{key}_f: AgoType = {self._ensure_owned(val)};")
            self._struct_fields[var_name] = [k for k, _ in native]
            self.declared_vars.add(var_name)
            self._natives.add(var_name)
            return
        if native is not None:
            rust_type = _NATIVE_KINDS[conform_target(var_name)][1]
            self.emit(f"let mut {self._native_name(var_name)}: {rust_type} = {native};")
            self.declared_vars.add(var_name)
            self._natives.add(var_name)
            return

        if new_suffix in list_elem_types:
            elem_type = list_elem_types[new_suffix]
            expr = f'validate_list({self._ensure_owned(expr)}, "{elem_type}")'

        self.emit(f"let mut {var_name} = {typed_value(expr, var_name)};")
        self.declared_vars.add(var_name)

    def _generate_reassignment(self, stmt: Any) -> None:
        """Generate variable reassignment."""
        d = to_dict(stmt)
        var_name = str(d["target"])
        value = d.get("value")
        index = d.get("index")
        
        # index is now always a list (possibly empty)
        has_index = index and isinstance(index, (list, tuple)) and len(index) > 0

        expr = self._generate_expr(value)
        if not has_index and self._is_native(var_name) and conform_target(var_name) != "Struct":
            native = self._native_code(expr, var_name)
            if native is not None:
                nn = self._native_name(var_name)
                head = f'format!("{{}}'
                if native.startswith(head) and conform_target(var_name) == "String":
                    args = _split_top_args(native[len("format!("):-1])
                    rest = args[2:] if args and len(args) > 2 and args[1] == nn else None
                    if rest is not None and not any(
                        re.search(rf"\b{nn}\b", a) for a in rest
                    ):
                        # s = s + ...: append in place (linear, not quadratic)
                        if len(rest) == 1 and rest[0].startswith('"'):
                            self.emit(f"{nn}.push_str({rest[0]});")
                        else:
                            fmt = "{}" * len(rest)
                            self.emit(
                                f'{{ use std::fmt::Write as _; let _ = write!({nn}, "{fmt}", {", ".join(rest)}); }}'
                            )
                        return
                self.emit(f"{nn} = {native};")
                return
            self._native_failed.add(var_name)
        # Reassignment needs an owned value
        expr = self._ensure_owned(expr)

        if self._is_native(var_name) and conform_target(var_name) == "Struct":
            fields = self._struct_fields.get(var_name, [])
            if has_index and len(index) == 1:
                lit = _STR_KEY.match(self._generate_indexing(index[0]))
                key = lit.group(1)[1:-1] if lit else None
                if key in fields:
                    tmp = f"__temp_{self._get_temp_counter()}"
                    self.emit(f"let {tmp} = {fast_value(self._ensure_owned(expr))};")
                    self.emit(f"__nsf_{var_name}__{key}_f = {tmp};")
                    return
            elif not has_index:
                pairs = self._struct_literal(expr)
                if pairs is not None and [k for k, _ in pairs] == fields:
                    tmps = []
                    for _, val in pairs:  # all values first: they may read fields
                        tmp = f"__temp_{self._get_temp_counter()}"
                        self.emit(f"let {tmp} = {self._ensure_owned(val)};")
                        tmps.append(tmp)
                    for key, tmp in zip(fields, tmps):
                        self.emit(f"__nsf_{var_name}__{key}_f = {tmp};")
                    return
            self._native_failed.add(var_name)
            return
        if has_index and self._is_native(var_name) and conform_target(var_name) in _LIST_ELEM_KIND:
            # native list: xaem[i] = v with a native index and value
            kind = _LIST_ELEM_KIND[conform_target(var_name)]
            value = self._native_value(expr, kind) if len(index) == 1 else None
            if value is not None:
                tmp = f"__temp_{self._get_temp_counter()}"
                self.emit(f"let {tmp} = {value};")
                ni = native_num(self._generate_indexing(index[0]), "i")
                if ni is not None:
                    nn = self._native_name(var_name)
                    if re.search(rf"\b{nn}\b", ni):  # xaem[xaem[1]] = v
                        itmp = f"__idx_{self._get_temp_counter()}"
                        self.emit(f"let {itmp} = {ni};")
                        ni = itmp
                    self.emit(f"list_put(&mut {nn}, {ni}, {tmp});")
                    return
            self._native_failed.add(var_name)
            return
        if has_index:
            # Indexed assignment: var[idx] = value or var[idx1][idx2] = value
            # Evaluate RHS first to avoid borrow conflicts when RHS references var
            temp_val = f"__temp_{self._get_temp_counter()}"
            if len(index) == 1:
                # an element of a typed list name takes the list's element type
                expr = conform_expr(expr, elem_target(var_name))
            self.emit(f"let {temp_val} = {expr};")
            
            if len(index) == 1:
                # Single index: var[idx] = value
                idx_expr = self._hoist_self_index(self._generate_indexing(index[0]), var_name)
                lit = _STR_KEY.match(idx_expr)
                if lit:
                    self.emit(f"set_field(&mut {var_name}, {lit.group(1)}, {temp_val});")
                else:
                    self.emit(f"put(&mut {var_name}, {self._make_ref(idx_expr)}, {temp_val});")
            else:
                # Multiple indices: var[idx1][idx2]... = value
                # Strategy: get each nested container, modify innermost, set back up the chain
                # Example: griduum[1][1] = -1
                #   let inner = get(&griduum, &1).clone();
                #   let mut inner = inner;
                #   set(&mut inner, &1, &-1);
                #   set(&mut griduum, &1, &inner);
                
                # Generate index expressions
                idx_exprs = [self._hoist_self_index(self._generate_indexing(idx), var_name)
                             for idx in index]
                
                # Get nested containers (all but the last index)
                temp_vars = []
                current = var_name
                for i, idx_expr in enumerate(idx_exprs[:-1]):
                    temp_container = f"__nested_{self._get_temp_counter()}"
                    self.emit(f"let mut {temp_container} = get(&{current}, &{idx_expr}).clone();")
                    temp_vars.append((temp_container, idx_expr, current))
                    current = temp_container
                
                # Set the innermost value
                last_idx = idx_exprs[-1]
                self.emit(f"set(&mut {current}, &{last_idx}, &{temp_val});")
                
                # Set back up the chain (in reverse order)
                for temp_container, idx_expr, parent in reversed(temp_vars):
                    self.emit(f"set(&mut {parent}, &{idx_expr}, &{temp_container});")
        else:
            # `x = f(x, ..)`: move x into the call instead of copying it.
            # Safe when x occurs exactly once in the RHS (it is overwritten
            # right after the call, and nothing else can observe the hole).
            cloned = f"{var_name}.clone()"
            uses = len(re.findall(rf"\b{re.escape(var_name)}\b", expr))
            if cloned in expr and expr != cloned and uses == 1:
                expr = expr.replace(cloned, f"std::mem::take(&mut {var_name})")
            # `x = add(&x, rhs)` -> append in place (linear string building)
            head = f"add(&{var_name}, "
            if uses == 1 and expr.startswith(head) and _closes_at_end(expr, 3):
                rhs = expr[len(head):-1]
                if rhs.startswith("&"):
                    fast = fast_value(rhs[1:])
                    if fast != rhs[1:]:
                        rhs = f"&{fast}"
                target = conform_target(var_name)
                if target is not None:
                    self.emit(f"add_assign_as(&mut {var_name}, {rhs}, TargetType::{target});")
                else:
                    self.emit(f"add_assign(&mut {var_name}, {rhs});")
                return
            self.emit(f"{var_name} = {typed_value(expr, var_name)};")

    def _hoist_self_index(self, idx_expr: str, var_name: str) -> str:
        """`x[f(x)] = v`: evaluate the index before `x` is borrowed mutably."""
        if not re.search(rf"\b{re.escape(var_name)}\b", idx_expr):
            return idx_expr
        tmp = f"__idx_{self._get_temp_counter()}"
        self.emit(f"let {tmp} = {self._ensure_owned(idx_expr)};")
        return tmp

    def _generate_indexing(self, index_node: Any) -> str:
        """Generate index expression."""
        d = to_dict(index_node)

        # The index expression is in 'expr' at the top level
        expr = d.get("expr")
        if expr:
            return self._generate_expr(expr)

        # Fallback: check indexes array for backwards compatibility
        indexes = d.get("indexes", [])
        if indexes:
            if isinstance(indexes, list) and len(indexes) > 0:
                first = indexes[0]
                first_d = to_dict(first)
                expr = first_d.get("expr")
                if expr:
                    return self._generate_expr(expr)

        return "AgoType::Int(0)"

    def _move_out(self, expr: str) -> str:
        """``return local.clone()`` -> ``return local``: the local dies anyway.

        Only in named functions, outside closures (captured values can't be
        moved out of an ``Fn``) and outside for-loops (the loop iterator may
        still borrow the variable).
        """
        if (
            self._in_function
            and self._closure_depth == 0
            and self._for_depth == 0
            and expr.endswith(".clone()")
        ):
            name = expr[:-8]
            if (
                name.isidentifier()
                and name in self.declared_vars
                and name not in getattr(self, "_ref_params", set())
                and name not in getattr(self, "_lambda_params", set())
                and name not in self._suspended
            ):
                return name
        return expr

    def _generate_return(self, stmt: Any) -> None:
        """Generate return statement."""
        if self._native_ret is not None and not self._return_stores:
            d = to_dict(stmt)
            rs = d.get("return_stmt")
            value = rs[1] if isinstance(rs, list) and len(rs) >= 2 else d.get("value")
            if value is None:
                raise _NativeFnFail()
            native = self._native_value(self._generate_expr(value), self._native_ret)
            if native is None:
                raise _NativeFnFail()
            self.emit(f"return {native};")
            return
        stores = [v for v in self._return_stores if v in self.declared_vars]
        if stores:
            # the value is computed before the shared variables are stored
            start = len(self.output_lines)
            self._return_stores = []
            self._generate_return(stmt)
            ret = self.output_lines.pop()
            assert len(self.output_lines) >= start
            indent, _, rest = ret.partition("return ")
            tmp = f"__ret_{self._get_temp_counter()}"
            self.output_lines.append(f"{indent}let {tmp} = {rest}")
            for v in stores:
                self.emit(f"cell_set(&__cell_{v}, {v});")
            self.emit(f"return {tmp};")
            return
        d = to_dict(stmt)
        return_stmt = d.get("return_stmt")
        if return_stmt and isinstance(return_stmt, list) and len(return_stmt) >= 2:
            value = return_stmt[1]
            expr = self._generate_expr(value)
            # Return needs an owned value
            expr = self._move_out(self._ensure_owned(expr))
            self.emit(f"return {fast_value(expr, (lambda e, t=self._return_target: conform_expr(e, t)) if self._return_target else None)};")
        elif d.get("value"):
            expr = self._generate_expr(d["value"])
            # Return needs an owned value
            expr = self._move_out(self._ensure_owned(expr))
            self.emit(f"return {fast_value(expr, (lambda e, t=self._return_target: conform_expr(e, t)) if self._return_target else None)};")
        else:
            self.emit("return AgoType::Null;")

    def _generate_if(self, stmt: Any) -> None:
        """Generate if statement."""
        d = to_dict(stmt)

        cond = d.get("cond")
        cond_expr = self._generate_expr(cond)

        self.emit(f"if {fast_cond(cond_expr)} {{")
        self.indent_level += 1
        self._process_block(d.get("then"))
        self.indent_level -= 1

        # Handle elifs
        elifs = d.get("elifs")
        if elifs:
            for elif_block in elifs:
                elif_cond = None
                elif_body = None

                if isinstance(elif_block, (list, tuple)):
                    for item in elif_block:
                        if item == "aluid":
                            continue
                        if elif_cond is None and item is not None:
                            if isinstance(item, dict) or hasattr(item, "parseinfo"):
                                elif_cond = item
                        elif elif_body is None and item is not None:
                            if isinstance(item, dict) or hasattr(item, "parseinfo"):
                                elif_body = item

                if elif_cond:
                    elif_expr = self._generate_expr(elif_cond)
                    self.emit(
                        f"}} else if {fast_cond(elif_expr)} {{"
                    )
                    self.indent_level += 1
                    if elif_body:
                        self._process_block(elif_body)
                    self.indent_level -= 1

        # Handle else
        else_frag = d.get("else_frag") or d.get("else_fragment")
        if else_frag:
            else_d = to_dict(else_frag)
            self.emit("} else {")
            self.indent_level += 1
            self._process_block(else_d.get("else_body"))
            self.indent_level -= 1

        self.emit("}")

    def _generate_while(self, stmt: Any) -> None:
        """Generate while loop."""
        d = to_dict(stmt)

        cond = d.get("cond")
        cond_expr = self._generate_expr(cond)

        self.emit(f"while {fast_cond(cond_expr)} {{")
        self.indent_level += 1
        self._process_block(d.get("body"))
        self.indent_level -= 1
        self.emit("}")

    def _generate_for(self, stmt: Any) -> None:
        """Generate for loop."""
        d = to_dict(stmt)

        iterator = self._extract_identifier(d.get("iterator"))
        iterable = d.get("iterable")
        iterable_expr = self._generate_expr(iterable)

        # In Ago, only one variable per stem can exist at a time.
        # Save and remove variables with the same stem as the iterator.
        iter_suffix, iter_stem = get_suffix_and_stem(iterator)
        shadowed_vars = []
        if iter_stem:
            for existing_var in list(self.declared_vars):
                existing_suffix, existing_stem = get_suffix_and_stem(existing_var)
                if existing_stem == iter_stem and existing_var != iterator:
                    shadowed_vars.append(existing_var)
                    self.declared_vars.discard(existing_var)

        # A loop variable the body assigns to must be bound `mut`
        mut = "mut " if self._find_mutated_vars(d.get("body"), {iterator}) else ""
        bounds = _range_literal(iterable_expr)
        if bounds is not None:
            # Range literal: iterate native i128 so rustc can see the
            # iterator is always an Int (lets fast paths fold their checks).
            lo, hi, inclusive = bounds
            incl = "true" if inclusive else "false"
            if conform_target(iterator) == "Int" and self._native_candidate(iterator):
                self.emit(f"for {mut}__n_{iterator} in int_range(&{lo}, &{hi}, {incl}) {{")
                self.indent_level += 1
                self._natives.add(iterator)
            else:
                native = f"__it_{iterator}"
                self.emit(f"for {native} in int_range(&{lo}, &{hi}, {incl}) {{")
                self.indent_level += 1
                self.emit(f"let {mut}{iterator} = AgoType::Int({native});")
        else:
            target = conform_target(iterator)
            loop_var = iterator if target is not None else f"{mut}{iterator}"
            src = iterable_expr
            if src.isidentifier() and self._find_mutated_vars(d.get("body"), {src}):
                # the body changes the list: iterate over a snapshot of it
                src = f"{src}.clone()"
            self.emit(f"for {loop_var} in into_iter(&{src}) {{")
            self.indent_level += 1
            if target is not None:
                self.emit(f"let {mut}{iterator} = conform({iterator}, TargetType::{target});")
        self.declared_vars.add(iterator)
        if iterator not in self._natives:
            self._bind_cell(iterator)
        
        # Track this as a loop iterator (needs cloning when passed to lambdas)
        if not hasattr(self, "_loop_iterators"):
            self._loop_iterators = set()
        self._loop_iterators.add(iterator)
        
        self._for_depth += 1
        self._process_block(d.get("body"))
        self._for_depth -= 1
        
        # Remove from loop iterators
        self._loop_iterators.discard(iterator)
        
        self.indent_level -= 1
        self.emit("}")

        # Restore shadowed variables after loop exits
        self.declared_vars.discard(iterator)
        for var in shadowed_vars:
            self.declared_vars.add(var)

    def _generate_expr(self, expr: Any) -> str:
        """Generate an expression and return as string."""
        if expr is None:
            return "AgoType::Null"

        if isinstance(expr, str):
            if expr == "verum":
                return "AgoType::Bool(true)"
            if expr == "falsus":
                return "AgoType::Bool(false)"
            if expr == "inanis":
                return "AgoType::Null"
            # Variable reference
            return expr

        if isinstance(expr, (list, tuple)):
            # Could be a list literal or struct
            if len(expr) >= 2 and expr[0] == "{" and expr[-1] == "}":
                return self._generate_struct(expr)
            if len(expr) >= 2 and expr[0] == "[" and expr[-1] == "]":
                return self._generate_list(expr)
            # Process first non-None element
            for item in expr:
                if item is not None and item not in (",", "[", "]", "{", "}"):
                    return self._generate_expr(item)
            return "AgoType::Null"

        d = to_dict(expr)

        # Unwrap value wrapper
        if "value" in d and d.get("value") is not None:
            inner = d["value"]
            if isinstance(inner, str):
                if inner == "verum":
                    return "AgoType::Bool(true)"
                if inner == "falsus":
                    return "AgoType::Bool(false)"
                if inner == "inanis":
                    return "AgoType::Null"
                return inner
            return self._generate_expr(inner)

        # Literals
        if d.get("int") is not None:
            return f"AgoType::Int({d['int']})"
        if d.get("float") is not None:
            return f"AgoType::Float({_rust_float(d['float'])})"
        if d.get("str") is not None:
            # String literal - remove surrounding quotes for Rust
            s = d["str"]
            return f"AgoType::String({s}.to_string())"
        if d.get("roman") is not None:
            val = self._roman_to_int(d["roman"])
            return f"AgoType::Int({val})"

        # Boolean literals
        if d.get("TRUE") is not None:
            return "AgoType::Bool(true)"
        if d.get("FALSE") is not None:
            return "AgoType::Bool(false)"
        if d.get("NULL") is not None:
            return "AgoType::Null"

        # Identifier
        if d.get("id") is not None:
            name = str(d["id"])
            if name == "id":
                return "id"  # Lambda parameter
            return self._generate_variable_ref(name)

        # Parenthesized expression
        if d.get("paren") is not None:
            paren = d["paren"]
            if isinstance(paren, (list, tuple)) and len(paren) >= 2:
                return self._generate_expr(paren[1])
            return self._generate_expr(paren)

        # List literal
        if d.get("list") is not None:
            return self._generate_list(d["list"])

        # Struct literal
        if d.get("mapstruct") is not None:
            return self._generate_struct(d["mapstruct"])

        # Function call
        if d.get("call") is not None:
            return self._generate_call(d["call"])

        # Direct call_stmt (has first with func, or has chain for method calls)
        if d.get("first") is not None:
            first = d["first"]
            # Simple function call
            first_d = to_dict(first) if not isinstance(first, str) else {}
            # Handle new chain_elem structure: {call: {...}} or {field: ...}
            if first_d.get("call"):
                first_d = to_dict(first_d["call"])
            if first_d.get("func") is not None:
                return self._generate_call(d)

        # New unified postfix structure (indexing and method chains)
        # The grammar creates both 'base'/'ops' and 'postfix' at the same level
        if d.get("base") is not None:
            return self._generate_postfix(d)

        # Ternary operator (condition ? true_val : false_val)
        if d.get("condition") is not None and d.get("true_val") is not None and d.get("false_val") is not None:
            return self._generate_ternary(d)

        # Binary operators
        if d.get("op") is not None and d.get("left") is not None:
            return self._generate_binary_op(d)

        # Unary operators
        if (
            d.get("op") is not None
            and d.get("right") is not None
            and d.get("left") is None
        ):
            return self._generate_unary_op(d)

        # Lambda declaration
        if d.get("body") is not None and "name" not in d:
            return self._generate_lambda(d)

        return "AgoType::Null"

    @staticmethod
    def _native_logic(op: str, left: str, right: str) -> Optional[str]:
        """`et`/`vel` as and()/or() when both sides are native bools whose
        evaluation cannot panic: then evaluating the right side unconditionally
        (as the fast path does) is indistinguishable from short-circuiting."""
        expr = f"{op}(&{left}, &{right})"
        if native_bool(expr) is None or may_panic(left) or may_panic(right):
            return None
        return expr

    def _generate_ternary(self, d: dict) -> str:
        """Generate ternary operator (condition ? true_val : false_val)."""
        condition = self._generate_expr(d.get("condition"))
        true_val = self._generate_expr(d.get("true_val"))
        false_val = self._generate_expr(d.get("false_val"))
        # Ensure both branches return owned values (important for reference params)
        true_val = self._ensure_owned(true_val)
        false_val = self._ensure_owned(false_val)
        return f"(if matches!(({condition}).as_type(TargetType::Bool), AgoType::Bool(true)) {{ {true_val} }} else {{ {false_val} }})"

    def _generate_binary_op(self, d: dict) -> str:
        """Generate binary operation."""
        op = d.get("op")

        # Short-circuit evaluation for et (and) and vel (or)
        # We need to NOT evaluate the right side if the left side determines the result
        if op == "et":
            left = self._generate_expr(d.get("left"))
            right = self._generate_expr(d.get("right"))
            # If left is false, return false without evaluating right
            native = self._native_logic("and", left, right)
            if native:
                return native
            # The branch value is returned by value: a plain variable must be
            # cloned, or `x et flagam` moves flagam (use-after-move in loops).
            right = self._ensure_owned(right)
            return f"(if matches!(({left}).as_type(TargetType::Bool), AgoType::Bool(true)) {{ {right} }} else {{ AgoType::Bool(false) }})"

        if op == "vel":
            left = self._generate_expr(d.get("left"))
            right = self._generate_expr(d.get("right"))
            # If left is true, return true without evaluating right
            native = self._native_logic("or", left, right)
            if native:
                return native
            right = self._ensure_owned(right)
            return f"(if matches!(({left}).as_type(TargetType::Bool), AgoType::Bool(true)) {{ AgoType::Bool(true) }} else {{ {right} }})"

        left = self._generate_expr(d.get("left"))
        right = self._generate_expr(d.get("right"))

        op_map = {
            "+": "add",
            "-": "subtract",
            "*": "multiply",
            "/": "divide",
            "%": "modulo",
            ">": "greater_than",
            ">=": "greater_equal",
            "<": "less_than",
            "<=": "less_equal",
            "&": "bitwise_and",
            "|": "bitwise_or",
            "^": "bitwise_xor",
            "..": "slice",
            ".<": "sliceto",
            "?:": "elvis",
            "in": "contains",
        }

        # Use _make_ref to avoid unnecessary clones when passing to stdlib functions
        left_ref = self._make_ref(left)
        right_ref = self._make_ref(right)

        if op == "==":
            return f"aequalam({left_ref}, {right_ref})"
        if op == "!=":
            return f"not(&aequalam({left_ref}, {right_ref}))"
        if op == "est":
            # Type equality - check if same variant
            return f"AgoType::Bool(std::mem::discriminant({left_ref}) == std::mem::discriminant({right_ref}))"

        if op in op_map:
            func = op_map[op]
            if op == "in":
                # 'in' operator: needle in haystack -> contains(haystack, needle)
                return f"{func}({right_ref}, {left_ref})"
            call = f"{func}({left_ref}, {right_ref})"
            if op == "+":
                return fold_concat(call) or call
            return call

        return f"/* unknown op {op} */ AgoType::Null"

    def _generate_unary_op(self, d: dict) -> str:
        """Generate unary operation."""
        op = d.get("op")
        right = self._generate_expr(d.get("right"))
        right_ref = self._make_ref(right)

        if op == "-":
            return f"unary_minus({right_ref})"
        if op == "+":
            return f"unary_plus({right_ref})"
        if op == "non":
            return f"not({right_ref})"

        return f"/* unknown unary op {op} */ {right}"

    def _generate_call(self, call_node: Any) -> str:
        """Generate function call or method chain."""
        d = to_dict(call_node)

        first = d.get("first")

        # Check for recv (method chain on literal like "string".dici())
        recv = d.get("recv")

        # Simple function call
        func_name = None
        args = []

        if first:
            first_d = to_dict(first) if not isinstance(first, str) else {}
            # Handle new chain_elem structure: {call: {...}} or {field: ...}
            if first_d.get("call"):
                first_d = to_dict(first_d["call"])
            func = first_d.get("func") if first_d else None
            if func:
                func_name = str(func)
                args_node = first_d.get("args")
                if args_node:
                    args = self._parse_args(args_node)

        if not func_name:
            # Direct call node (from nodotcall_stmt)
            func = d.get("func")
            if func:
                func_name = str(func)
            args_node = d.get("args")
            if args_node:
                args = self._parse_args(args_node)

        if func_name:
            # If there's a receiver (method chain), it becomes the first argument
            if recv is not None:
                recv_expr = self._generate_expr(recv)
                
                # Check if func_name is a bare type suffix (e.g., .aem(), .es())
                # If so, this is a type cast, not a function call
                if (
                    not args  # no additional args
                    and func_name in ENDING_TO_TARGET_TYPE
                    and func_name not in STDLIB_FUNCTIONS
                    and func_name not in self.user_functions
                ):
                    target_type = ENDING_TO_TARGET_TYPE[func_name]
                    return f"{recv_expr}.as_type(TargetType::{target_type})"
                
                args = [recv_expr] + args

            # Check if this is a lambda variable (ends with 'o' and is a declared var)
            if func_name in self.declared_vars:
                # Lambda call - pass args as slice
                # The slice holds owned values: clone references and locals
                args_str = ", ".join(self._ensure_owned(arg) for arg in args)
                return f"{func_name}(&[{args_str}])"

            # Check for stem-based function call (e.g., aae() to call aa() and cast to float)
            actual_func_name = func_name
            cast_target = None

            # If function doesn't exist directly, try to find by stem
            if (
                func_name not in self.user_functions
                and func_name not in STDLIB_FUNCTIONS
            ):
                call_suffix, call_stem = get_suffix_and_stem(func_name)
                if call_stem and call_suffix:
                    # Look for user-defined function with the same stem
                    for uf in self.user_functions:
                        uf_suffix, uf_stem = get_suffix_and_stem(uf)
                        if uf_stem == call_stem and uf != func_name:
                            # Found a function with the same stem
                            actual_func_name = uf
                            # Determine the cast target type
                            cast_target = ENDING_TO_RUST_TARGET.get(call_suffix)
                            break

            native = (
                self._native_list_insert(actual_func_name, args[0], args[1:]) if args else None
            )
            if native is not None:
                return native
            # Only add references for stdlib functions (they take &AgoType)
            # User-defined functions take AgoType by value
            if actual_func_name in STDLIB_FUNCTIONS:
                ref_args = []
                if actual_func_name in MUTATING_STDLIB_FUNCTIONS and args:
                    # inseri(xs, xs[0], v): read xs before it is borrowed mutably
                    target = args[0][:-8] if args[0].endswith(".clone()") else args[0]
                    if target.isidentifier():
                        for i in range(1, len(args)):
                            if re.search(rf"\b{re.escape(target)}\b", args[i]):
                                tmp = f"__temp_{self._get_temp_counter()}"
                                self.emit(f"let {tmp} = {self._ensure_owned(args[i])};")
                                args[i] = tmp
                for i, arg in enumerate(args):
                    # For mutating functions, first arg needs &mut
                    if actual_func_name in MUTATING_STDLIB_FUNCTIONS and i == 0:
                        # Remove .clone() and add &mut
                        if arg.endswith(".clone()"):
                            arg = arg[:-8]  # Remove .clone()
                        if not arg.startswith("&mut"):
                            ref_args.append(f"&mut {arg}")
                        else:
                            ref_args.append(arg)
                    elif not arg.startswith("&"):
                        ref_args.append(f"&{arg}")
                    else:
                        ref_args.append(arg)
                if actual_func_name == "inseri" and len(ref_args) == 3:
                    elem = elem_target(ref_args[0][len("&mut "):])
                    if elem:
                        value = self._ensure_owned(ref_args[2][1:])
                        ref_args[2] = f"&{conform_expr(value, elem)}"
                args_str = ", ".join(ref_args)
            else:
                native = self._native_call(actual_func_name, args)
                if native is not None:
                    if cast_target:
                        return f"{native}.as_type(TargetType::{cast_target})"
                    return native
                # User-defined function - pass by reference
                args_str = ", ".join(self._user_args(actual_func_name, args))

            call_expr = f"{actual_func_name}({args_str})"

            # If we need to cast the result, wrap with .as_type()
            if cast_target:
                return f"{call_expr}.as_type(TargetType::{cast_target})"

            return call_expr

        return "AgoType::Null"

    def _parse_args(self, args_node: Any) -> list[str]:
        """Parse argument list."""
        d = to_dict(args_node)
        args = []

        first = d.get("first")
        if first:
            args.append(self._generate_expr(first))

        rest = d.get("rest")
        if rest:
            for item in rest:
                if isinstance(item, list) and len(item) >= 2:
                    args.append(self._generate_expr(item[1]))
                else:
                    item_d = to_dict(item)
                    if "expr" in item_d:
                        args.append(self._generate_expr(item_d["expr"]))

        return args

    def _generate_postfix(self, postfix: Any) -> str:
        """Generate postfix operations: indexing and method chains unified.
        
        Handles patterns like:
        - x[0] -> indexing
        - x[0].foo() -> indexing then method
        - x.foo()[0] -> method then indexing
        - x[0][1] -> chained indexing
        - (expr)[0] -> indexing on expression result
        """
        d = to_dict(postfix)
        base = d.get("base")
        ops = d.get("ops", [])
        
        # Generate base expression (recursively handle primary_item)
        base_d = to_dict(base) if not isinstance(base, str) else {}
        
        # Handle different primary_item types
        if base_d.get("int") is not None:
            result = f"AgoType::Int({base_d['int']})"
        elif base_d.get("float") is not None:
            result = f"AgoType::Float({_rust_float(base_d['float'])})"
        elif base_d.get("str") is not None:
            result = f"AgoType::String({base_d['str']}.to_string())"
        elif base_d.get("roman") is not None:
            result = f"AgoType::Int({self._roman_to_int(base_d['roman'])})"
        elif base_d.get("TRUE") is not None:
            result = "AgoType::Bool(true)"
        elif base_d.get("FALSE") is not None:
            result = "AgoType::Bool(false)"
        elif base_d.get("NULL") is not None:
            result = "AgoType::Null"
        elif base_d.get("id") is not None:
            name = str(base_d["id"])
            if name == "id":
                result = "id"
            else:
                result = self._generate_variable_ref(name)
        elif base_d.get("paren") is not None:
            paren = base_d["paren"]
            if isinstance(paren, (list, tuple)):
                # Find the expression inside parens
                for item in paren:
                    if item not in ("(", ")") and item is not None:
                        result = self._generate_expr(item)
                        break
                else:
                    result = "AgoType::Null"
            else:
                result = self._generate_expr(paren)
        elif base_d.get("call") is not None:
            result = self._generate_call(base_d["call"])
        elif base_d.get("list") is not None:
            result = self._generate_list(base_d["list"])
        elif base_d.get("mapstruct") is not None:
            result = self._generate_struct(base_d["mapstruct"])
        elif base_d.get("body") is not None and "name" not in base_d:
            # Lambda
            result = self._generate_lambda(base_d)
        else:
            # Fallback - try generic expression
            result = self._generate_expr(base)
        
        # Track base variable name for mutating functions
        base_var_name = None
        if isinstance(base, str):
            base_var_name = base
        elif base_d.get("id"):
            base_var_name = str(base_d["id"])
        
        # Process each postfix operation
        if not isinstance(ops, (list, tuple)):
            ops = [ops] if ops else []
        
        for op in ops:
            if op is None:
                continue
            
            op_d = to_dict(op) if not isinstance(op, str) else {}
            
            # Handle indexing operation
            if op_d.get("idx") is not None:
                idx_node = op_d["idx"]
                idx_d = to_dict(idx_node)
                
                # New simplified indexing: just has 'expr'
                idx_expr_node = idx_d.get("expr")
                if idx_expr_node:
                    idx_expr = self._generate_expr(idx_expr_node)
                    lit = _STR_KEY.match(idx_expr)
                    field = self._struct_field(result, lit.group(1)[1:-1]) if lit else None
                    if field:
                        result = field
                        continue
                    nl = self._native_list_name(result)
                    ni = native_num(idx_expr, "i") if nl else None
                    if ni is not None:  # (a range index is a slice: not native)
                        name, kind = nl
                        result = f"AgoType::{kind}(__fn{kind[0].lower()}_at(&{name}, {ni}))"
                        continue
                    if not result.startswith("&"):
                        result = f"get(&{result}, &{idx_expr})"
                    else:
                        result = f"get({result}, &{idx_expr})"
            
            # f(1)(2): call the lambda an -o function returned
            elif op_d.get("apply") is not None:
                args_node = to_dict(op_d["apply"]).get("args")
                args = self._parse_args(args_node) if args_node else []
                args_str = ", ".join(self._ensure_owned(a) for a in args)
                result = f"({result})(&[{args_str}])"

            # Handle method call: meth:(PERIOD call:nodotcall_stmt)
            # Grammar creates both 'call' and 'meth' keys at the same level
            elif op_d.get("meth") is not None or op_d.get("call") is not None:
                # Prefer 'call' key which is the dict, 'meth' is a list
                call_d = None
                if op_d.get("call") is not None:
                    call_d = to_dict(op_d["call"])
                else:
                    meth_info = op_d["meth"]
                    if isinstance(meth_info, (list, tuple)):
                        for item in meth_info:
                            if item != "." and item is not None:
                                if isinstance(item, dict) or hasattr(item, "parseinfo"):
                                    call_d = to_dict(item)
                                    break
                    else:
                        meth_d = to_dict(meth_info) if not isinstance(meth_info, str) else {}
                        call_node = meth_d.get("call")
                        call_d = to_dict(call_node) if call_node else meth_d
                
                if call_d:
                    func_name = call_d.get("func")
                    if func_name:
                        func_name_str = str(func_name)
                        args = []
                        args_node = call_d.get("args")
                        if args_node:
                            args = self._parse_args(args_node)
                        
                        result = self._apply_method_call(result, func_name_str, args, base_var_name)
            
            # Handle field access: field:(PERIOD name:identifier) or strfield:(PERIOD name:STR_LIT)
            # Grammar creates both 'name' and 'field'/'strfield' keys at the same level
            elif op_d.get("field") is not None or op_d.get("strfield") is not None or op_d.get("name") is not None:
                # 'name' key has the identifier or string literal directly
                field_name = op_d.get("name")
                if field_name:
                    field_name_str = str(field_name)
                    # If it's a string literal, it will have quotes - strip them
                    if field_name_str.startswith('"') and field_name_str.endswith('"'):
                        field_name_str = field_name_str[1:-1]
                    field = self._struct_field(result, field_name_str)
                    result = field or f'get_field(&{result}, "{field_name_str}")'
        
        return result

    def _apply_method_call(self, receiver_expr: str, func_name: str, args: list, base_var_name: str = None) -> str:
        """Apply a method call to a receiver expression.
        
        This handles type casting, stem resolution, stdlib vs user functions, and mutating functions.
        """
        # Check if this is a type cast (no args, name is a type suffix)
        if (
            not args
            and func_name not in STDLIB_FUNCTIONS
            and func_name not in self.user_functions
        ):
            # Check if name IS a type suffix
            if func_name in ENDING_TO_TARGET_TYPE:
                target_type = ENDING_TO_TARGET_TYPE[func_name]
                nl = self._native_list_name(receiver_expr)
                if nl and target_type == "Int":
                    return f"AgoType::Int({nl[0]}.len() as i128)"
                return self._optimize_cast_chain(receiver_expr, target_type)
            
            # Check for stem-based function call
            suffix, stem = get_suffix_and_stem(func_name)
            if suffix and stem:
                # Look for a user function with the same stem
                for uf in self.user_functions:
                    uf_suffix, uf_stem = get_suffix_and_stem(uf)
                    if uf_stem == stem and uf != func_name:
                        # Call the function with receiver as first arg, then cast result
                        ref_receiver = self._make_ref(receiver_expr)
                        call_result = f"{uf}({ref_receiver})"
                        if suffix in ENDING_TO_TARGET_TYPE:
                            target_type = ENDING_TO_TARGET_TYPE[suffix]
                            return self._optimize_cast_chain(call_result, target_type)
                        return call_result
        
        # Stem-based function resolution
        actual_func_name = func_name
        cast_target = None
        if (
            func_name not in self.user_functions
            and func_name not in STDLIB_FUNCTIONS
        ):
            call_suffix, call_stem = get_suffix_and_stem(func_name)
            if call_stem and call_suffix:
                for uf in self.user_functions:
                    uf_suffix, uf_stem = get_suffix_and_stem(uf)
                    if uf_stem == call_stem and uf != func_name:
                        actual_func_name = uf
                        cast_target = ENDING_TO_RUST_TARGET.get(call_suffix)
                        break
        
        native = self._native_list_insert(actual_func_name, receiver_expr, args)
        if native is not None:
            return native
        # Method chaining: receiver becomes first arg
        if actual_func_name in MUTATING_STDLIB_FUNCTIONS and base_var_name:
            # Resolve actual variable name
            actual_var = base_var_name
            if base_var_name not in self.declared_vars:
                suffix, stem = get_suffix_and_stem(base_var_name)
                if stem:
                    for dv in self.declared_vars:
                        dv_suffix, dv_stem = get_suffix_and_stem(dv)
                        if dv_stem == stem:
                            actual_var = dv
                            break
            
            # Handle args that reference the mutated variable
            ref_args = []
            for arg in args:
                _, base_stem = get_suffix_and_stem(actual_var)
                if base_stem and actual_var in arg:
                    temp_var = f"__temp_{self._get_temp_counter()}"
                    self.emit(f"let {temp_var} = {arg};")
                    ref_args.append(f"&{temp_var}")
                elif not arg.startswith("&"):
                    ref_args.append(f"&{arg}")
                else:
                    ref_args.append(arg)
            
            elem = elem_target(actual_var)
            if actual_func_name == "inseri" and elem and len(ref_args) == 2:
                value = self._ensure_owned(ref_args[1][1:])
                ref_args[1] = f"&{conform_expr(value, elem)}"
            receiver = f"&mut {actual_var}"
            all_args = [receiver] + ref_args
        elif actual_func_name in STDLIB_FUNCTIONS:
            receiver = f"&{receiver_expr}" if not receiver_expr.startswith("&") else receiver_expr
            ref_args = [f"&{arg}" if not arg.startswith("&") else arg for arg in args]
            all_args = [receiver] + ref_args
        else:
            # User-defined functions
            native = self._native_call(actual_func_name, [receiver_expr] + args)
            if native is not None:
                if cast_target:
                    return f"{native}.as_type(TargetType::{cast_target})"
                return native
            all_args = self._user_args(actual_func_name, [receiver_expr] + args)
        
        result = f"{actual_func_name}({', '.join(all_args)})"
        
        # Apply cast if stem resolution found a different suffix
        if cast_target:
            result = f"{result}.as_type(TargetType::{cast_target})"
        
        return result

    def _generate_list(self, list_node: Any) -> str:
        """Generate list literal."""
        items = []

        def collect_items(node: Any) -> None:
            if node is None:
                return
            if isinstance(node, str):
                if node not in (",", "[", "]"):
                    # Handle boolean and null literals
                    if node == "verum":
                        items.append("AgoType::Bool(true)")
                    elif node == "falsus":
                        items.append("AgoType::Bool(false)")
                    elif node == "inanis":
                        items.append("AgoType::Null")
                    else:
                        # Variable reference
                        items.append(self._generate_variable_ref(node))
                return
            if isinstance(node, (list, tuple)):
                for item in node:
                    collect_items(item)
                return
            d = to_dict(node)
            # Check if this is an actual value node
            if d.get("int") or d.get("float") or d.get("str") or d.get("roman"):
                items.append(self._generate_expr(node))
            elif d.get("id"):
                items.append(self._generate_expr(node))
            elif d.get("value"):
                items.append(self._generate_expr(node))
            elif d.get("list"):
                items.append(self._generate_expr(node))
            elif d.get("op") and d.get("right"):
                # Unary operation (e.g., -3)
                items.append(self._generate_expr(node))
            elif d.get("left") and d.get("op") and d.get("right"):
                # Binary operation
                items.append(self._generate_expr(node))

        if hasattr(list_node, "__iter__") and not isinstance(list_node, str):
            for item in list_node:
                if item is not None and item not in (",", "[", "]"):
                    collect_items(item)

        if not items:
            return "AgoType::ListAny(vec![])"

        # Elements are moved into the vec: variables and by-ref params must
        # be cloned (else `[xa, ya]` moves xa, or puts a &AgoType in the vec).
        items_str = ", ".join(self._ensure_owned(item) for item in items)
        return f"AgoType::ListAny(vec![{items_str}])"

    def _generate_struct(self, struct_node: Any) -> str:
        """Generate struct/map literal."""
        # Parse key-value pairs
        pairs = []

        def extract_pairs(content: Any) -> None:
            if content is None:
                return
            if isinstance(content, str):
                return
            if isinstance(content, (list, tuple)):
                i = 0
                while i < len(content):
                    item = content[i]
                    if isinstance(item, str) and item not in ("{", "}", ",", ":", "\n"):
                        # Key - look for colon and value
                        if i + 2 < len(content) and content[i + 1] == ":":
                            key = item
                            value = content[i + 2]
                            if key.startswith('"'):
                                key_str = key
                            else:
                                key_str = f'"{key}"'
                            val_expr = self._ensure_owned(self._generate_expr(value))
                            pairs.append(f"({key_str}.to_string(), {val_expr})")
                            i += 3
                            continue
                    elif isinstance(item, (list, tuple)):
                        extract_pairs(item)
                    i += 1
            elif hasattr(content, "parseinfo") or isinstance(content, dict):
                d = to_dict(content)
                for key, val in d.items():
                    if key not in ("parseinfo",) and val is not None:
                        if isinstance(val, (list, tuple)):
                            extract_pairs(val)

        if isinstance(struct_node, (list, tuple)):
            extract_pairs(struct_node)
        else:
            d = to_dict(struct_node)
            for key, val in d.items():
                if key not in ("parseinfo",) and isinstance(val, (list, tuple)):
                    extract_pairs(val)

        if pairs:
            pairs_str = ", ".join(pairs)
            return f"AgoType::Struct(Box::new(HashMap::from([{pairs_str}])))"
        return "AgoType::Struct(Box::default())"

    def _find_captured_vars(self, body: Any, local_vars: set) -> set:
        """Find variables used in lambda body that aren't locally declared.
        
        These are 'captured' variables that need to be cloned for move closures.
        """
        used_vars = set()
        seen: set[int] = set()  # shared subtrees: visit each node once

        def visit(node):
            if node is None:
                return
            if isinstance(node, str):
                # Check if this looks like a variable name (simple identifier)
                if node.isidentifier() and not node.startswith("_"):
                    used_vars.add(node)
                return
            if isinstance(node, (list, tuple)):
                for item in node:
                    visit(item)
                return
            if isinstance(node, dict) or hasattr(node, "parseinfo"):
                if id(node) in seen:
                    return
                seen.add(id(node))
                d = to_dict(node)
                # Check for identifier references
                if "id" in d and isinstance(d["id"], str):
                    used_vars.add(d["id"])
                # Recurse into all values
                for key, val in d.items():
                    if key != "parseinfo" and val is not None:
                        visit(val)
        
        visit(body)
        
        # Captured = used but not locally declared
        captured = set()
        for var in used_vars:
            # Check if this is a variable in the outer scope (declared_vars)
            # and not in the local lambda scope
            if var not in local_vars and var in self.declared_vars:
                captured.add(var)
            else:
                # Also check for stem-based variable references
                suffix, stem = get_suffix_and_stem(var)
                if stem:
                    for dv in self.declared_vars:
                        dv_suffix, dv_stem = get_suffix_and_stem(dv)
                        if dv_stem == stem and dv not in local_vars:
                            captured.add(dv)
        
        return captured

    def _generate_lambda(self, d: dict) -> str:
        """Generate lambda/closure as an inline Rust closure.
        
        This generates move closures that capture cloned values from their
        surrounding scope, allowing them to be stored in Rc<dyn Fn>.
        """
        params = self._parse_params(d.get("params"))
        body = d.get("body")
        
        # Build the set of local variables (params + id if implicit).
        # With exactly one parameter, `id` (and ida, ides, ...) names it too.
        local_vars = set(params) if params else {"id"}
        if params and len(params) == 1:
            local_vars.add("id")
        
        # Find captured variables from outer scope
        captured = self._find_captured_vars(body, local_vars)
        
        # Save current state
        old_lines = self.output_lines
        old_indent = self.indent_level
        old_declared = self.declared_vars.copy()
        old_in_lambda = getattr(self, "_in_id_lambda", False)
        old_return_target = self._return_target
        self._return_target = None
        # Inside the closure, captures are owned clones and params are owned
        # locals: neither is a by-reference parameter any more.
        old_ref_params = getattr(self, "_ref_params", set())
        self._ref_params = old_ref_params - captured - local_vars

        # Set up for lambda body generation
        self.output_lines = []
        self.indent_level = 0
        self._closure_depth += 1
        
        old_suspended, old_stores = self._suspended, self._return_stores
        self._suspended, self._return_stores = set(), []
        old_native_ret, self._native_ret = self._native_ret, None
        shared = captured & self._cells
        mutated = self._find_mutated_vars(body, local_vars | captured)
        # A captured variable nothing writes is captured as a copy; one that
        # is written is shared through its cell (see _shared_vars).  What is
        # left here is a write the analysis does not cover: it stays local.
        for var in sorted((captured & mutated) - shared):
            self.emit(f"let mut {var} = {var}.clone();")
        if params:
            # Explicit params - unpack from args array
            for i, p in enumerate(params):
                arg = f"args.get({i}).cloned().unwrap_or(AgoType::Null)"
                mut = "mut " if p in mutated else ""
                self.emit(f"let {mut}{p} = {conform_expr(arg, conform_target(p))};")
                self.declared_vars.add(p)
                self._bind_cell(p)
            if len(params) == 1 and params[0] != "id":
                # `id` aliases the single parameter (checker allows id, ida, ides...)
                self.emit(f"#[allow(unused_variables)] let id = {params[0]}.clone();")
                self.declared_vars.add("id")
            self._in_id_lambda = False
        else:
            # No explicit params - this is an `id` lambda
            mut = "mut " if "id" in mutated else ""
            self.emit(f"let {mut}id = args.get(0).cloned().unwrap_or(AgoType::Null);")
            self.declared_vars.add("id")
            self._in_id_lambda = True
        
        # Generate body
        if body:
            self._process_lambda_block(body)
        else:
            self.emit("AgoType::Null")
        
        # Capture the generated body
        body_lines = self.output_lines
        
        # Restore state
        self.output_lines = old_lines
        self.indent_level = old_indent
        self.declared_vars = old_declared
        self._in_id_lambda = old_in_lambda
        self._return_target = old_return_target
        self._ref_params = old_ref_params
        self._suspended, self._return_stores = old_suspended, old_stores
        self._native_ret = old_native_ret
        self._closure_depth -= 1
        
        # Build the inline move closure
        # Format: { let cap = cap.clone(); Rc::new(move |args: &[AgoType]| -> AgoType { body }) as AgoLambda }
        # one statement per Rust line, so runtime errors can name the Ago line
        body_code = "\n".join(line.strip() for line in body_lines)
        
        if captured:
            # Clone captured variables before the closure
            clone_stmts = " ".join(
                f"let __cell_{var} = Rc::clone(&__cell_{var});" if var in shared
                else f"let {var} = {var}.clone();"
                for var in sorted(captured)
            )
            return f"{{ {clone_stmts} Rc::new(move |args: &[AgoType]| -> AgoType {{ {body_code} }}) as AgoLambda }}"
        else:
            # No captures - simple closure
            return f"Rc::new(|args: &[AgoType]| -> AgoType {{ {body_code} }}) as AgoLambda"

    def _roman_to_int(self, roman: str) -> int:
        """Convert Roman numeral to integer."""
        values = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100, "D": 500, "M": 1000}
        result = 0
        prev = 0
        for c in reversed(roman):
            curr = values.get(c, 0)
            if curr < prev:
                result -= curr
            else:
                result += curr
            prev = curr
        return result


def generate(ast: Any, source_name: str = "program.ago", prelude_lines: int = 0) -> str:
    """Generate Rust code from an Ago AST.

    `source_name` and `prelude_lines` (lines of prelude in front of the user's
    code) let runtime errors name the user's file and line.
    """
    generator = AgoCodeGenerator()
    generator.source_name = source_name
    generator.prelude_lines = prelude_lines
    return generator.generate(ast)
