"""
Guarded native fast paths for integer expressions.

The code generator represents every Ago value as ``AgoType`` and every
operator as a runtime call (``add(&a, &b)``), which costs an enum match and
an enum construction per operation.  This pass looks at a generated Rust
expression and, when it is an arithmetic / comparison tree whose leaves are
plain variables and integer literals, rewrites it to::

    match (&a, &b) {
        (AgoType::Int(a), AgoType::Int(b)) => AgoType::Int(<native i128 math>),
        _ => <the original expression>,
    }

The guard checks the runtime tags, so the result is identical to the
original whatever the variables actually hold: the fast arm runs exactly
when the generic operators would take their Int/Int branch.  Integer
semantics are preserved: i128 with wrapping arithmetic (release build), and
``/`` and ``%`` go through ``idiv``/``imod``, which mirror the runtime's
``divide``/``modulo`` (including their panics).

Anything that doesn't fit the pattern is returned unchanged.
"""

from __future__ import annotations

import re
from typing import Optional, Union

# generated operator call -> (kind, native template)
_ARITH = {
    "add": "({0} + {1})",
    "subtract": "({0} - {1})",
    "multiply": "({0} * {1})",
    "divide": "idiv({0}, {1})",
    "modulo": "imod({0}, {1})",
}
_CMP = {
    "less_than": "<",
    "less_equal": "<=",
    "greater_than": ">",
    "greater_equal": ">=",
}
# Non-short-circuit, like the runtime's and()/or() calls (both operands are
# evaluated there, so a panic on the right-hand side must still happen).
_BOOL = {"and": "&", "or": "|"}
_FLOAT_OP = {"add": "+", "subtract": "-", "multiply": "*", "divide": "/", "modulo": "%"}

I128_MIN = -(2**127)
I128_MAX = 2**127 - 1

_INT_LIT = re.compile(r"\s*AgoType::Int\((-?[0-9]+)\)")
# Native typed locals (see AgoCodeGenerator): `-a` locals live in an i128
# `__n_<name>`, `-ae` in an f64 `__nf_<name>`, `-am` in a bool `__nb_<name>`.
_NAT = re.compile(r"\s*AgoType::(Int|Float|Bool)\((__n[fb]?_[A-Za-z_0-9]+)\)")
_NAT_PREFIX = {"Int": "__n_", "Float": "__nf_", "Bool": "__nb_"}
# A call to a function's native twin (see AgoCodeGenerator): `__fni_<f>`
# returns an i128, `__fnf_<f>` an f64, `__fnb_<f>` a bool.
_NATCALL = re.compile(r"\s*AgoType::(Int|Float|Bool)\((__fn([ifb])_[A-Za-z_0-9]+)\(")
_NATCALL_KIND = {"Int": "i", "Float": "f", "Bool": "b"}
_FLOAT_LIT = re.compile(r"\s*AgoType::Float\((-?[0-9][0-9.]*(?:[eE][-+]?[0-9]+)?)\)")
_BOOL_LIT = re.compile(r"\s*AgoType::Bool\((true|false)\)")
_IDENT = re.compile(r"\s*([A-Za-z_][A-Za-z_0-9]*)")
_CLONE = re.compile(r"\.clone\(\)")
_KNOWN = set(_ARITH) | set(_CMP) | set(_BOOL) | {"unary_minus", "not", "aequalam"}

Node = Union[tuple, None]


def _match_paren(s: str, i: int) -> int:
    """Index of the ')' closing the '(' at s[i], skipping string literals; -1 if none."""
    depth = 0
    n = len(s)
    while i < n:
        ch = s[i]
        if ch == '"':
            i += 1
            while i < n and s[i] != '"':
                i += 2 if s[i] == "\\" else 1
        elif ch == "'":
            # char literal like '\n' or 'a'
            j = s.find("'", i + 1)
            if j == -1:
                return -1
            i = j
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


class _Parse:
    """Parses generated operator-call trees; other calls become opaque leaves."""

    def __init__(self, s: str):
        self.s = s
        self.i = 0

    def ws(self):
        while self.i < len(self.s) and self.s[self.i] == " ":
            self.i += 1

    def expr(self) -> Node:
        s = self.s
        self.ws()
        m = _INT_LIT.match(s, self.i)
        if m:
            self.i = m.end()
            return ("int", int(m.group(1)))
        m = _FLOAT_LIT.match(s, self.i)
        if m:
            self.i = m.end()
            return ("float", m.group(1))
        m = _BOOL_LIT.match(s, self.i)
        if m:
            self.i = m.end()
            return ("bool", m.group(1))
        m = _NATCALL.match(s, self.i)
        if m:
            if _NATCALL_KIND[m.group(1)] != m.group(3):
                return None
            close = _match_paren(s, m.end() - 1)
            if close < 0 or not s.startswith(")", close + 1):
                return None
            self.i = close + 2
            return ("nat", s[m.start(2) : close + 1])
        m = _NAT.match(s, self.i)
        if m:
            kind, name = m.group(1), m.group(2)
            if not name.startswith(_NAT_PREFIX[kind]) or (
                kind == "Int" and name.startswith(("__nf_", "__nb_"))
            ):
                return None
            self.i = m.end()
            return ("nat", name)
        m = _IDENT.match(s, self.i)
        if not m:
            return None
        name = m.group(1)
        start = m.start(1)
        self.i = m.end()
        if s.startswith("(", self.i):
            if name not in _KNOWN:
                if name == "AgoType" or not name.islower():
                    return None
                close = _match_paren(s, self.i)
                if close < 0:
                    return None
                self.i = close + 1
                return ("opaque", s[start : self.i])
            self.i += 1
            args = []
            while True:
                self.ws()
                if s.startswith("&", self.i):
                    self.i += 1
                a = self.expr()
                if a is None:
                    return None
                args.append(a)
                self.ws()
                if s.startswith(")", self.i):
                    self.i += 1
                    break
                if not s.startswith(",", self.i):
                    return None
                self.i += 1
            return ("call", name, args)
        m = _CLONE.match(s, self.i)
        if m:
            self.i = m.end()
        if s.startswith("::", self.i):
            return None
        return ("var", name)


def _parse(expr: str) -> Node:
    p = _Parse(expr)
    node = p.expr()
    p.ws()
    if node is None or p.i != len(expr):
        return None
    return node


def _has_nat(node) -> bool:
    if node[0] in ("nat", "float", "bool"):
        return True
    return node[0] == "call" and any(_has_nat(a) for a in node[2])


def _pure(node) -> bool:
    """No AgoType variables or calls: the value needs no runtime check."""
    if node[0] in ("int", "float", "bool", "nat"):
        return True
    return node[0] == "call" and node[1] in _KNOWN and all(_pure(a) for a in node[2])


def native_num(expr: str, want: str) -> Optional[str]:
    """Native Rust for `expr` as an i128 (want='i') or f64 (want='f'), if it
    is arithmetic over literals and native locals, else None.  An Int result
    for an f64 (or vice versa) is converted like the runtime cast does."""
    node = _parse(expr)
    if node is None or not _pure(node):
        return None
    if want == "i":
        folded = _fold(node)
        if folded is not None:
            return f"{folded}i128"
    v = _num(node, {})
    if v is None:
        return None
    if v[0] == want:
        return v[1]
    return f"({v[1]} as f64)" if want == "f" else f"({v[1]} as i128)"


def native_int(expr: str) -> Optional[str]:
    return native_num(expr, "i")


def native_bool(expr: str) -> Optional[str]:
    """Native Rust bool for a pure comparison / logic tree, else None."""
    node = _parse(expr)
    if node is None or not _pure(node):
        return None
    return _bool_expr(node, {})


def _may_panic(node) -> bool:
    """Can evaluating this (pure) tree panic?  Only integer / and % can:
    by zero, or i128::MIN / -1.  Float division and division by a literal
    other than 0 and -1 cannot.  A call to a native function can panic."""
    if node[0] == "nat":
        return "(" in node[1]
    if node[0] != "call":
        return False
    _, op, args = node
    if any(_may_panic(a) for a in args):
        return True
    if op in ("divide", "modulo") and len(args) == 2:
        a, b = _num(args[0], {}), _num(args[1], {})
        if a is None or b is None:
            return True
        if a[0] == "f" or b[0] == "f":
            return False
        d = args[1]
        return not (d[0] == "int" and d[1] not in (0, -1))
    return False


def may_panic(expr: str) -> bool:
    node = _parse(expr)
    return node is None or not _pure(node) or _may_panic(node)


def _has_div(node) -> bool:
    if node[0] != "call":
        return False
    return node[1] in ("divide", "modulo") or any(_has_div(a) for a in node[2])


def _vars(node, acc: list[str]) -> None:
    """Leaves to guard, in evaluation order: variable names and opaque calls."""
    if node[0] in ("var", "opaque"):
        if node[0] == "opaque" or node[1] not in acc:
            acc.append(node[1])
    elif node[0] == "call":
        for a in node[2]:
            _vars(a, acc)


def _nat_type(name: str) -> str:
    if name.startswith(("__nf_", "__fnf_")):
        return "f"
    if name.startswith(("__nb_", "__fnb_")):
        return "b"
    return "i"


def _num(node, names: dict[str, str]) -> Optional[tuple[str, str]]:
    """(type, native Rust) for a numeric tree; type 'i' (i128) or 'f' (f64).

    Mirrors the runtime's numeric ops: Int op Int stays Int (/ and % via
    idiv/imod), anything involving a Float is f64 with ints converted.
    Guarded variables and hoisted calls are Ints (that is what the guard
    checks).
    """
    kind = node[0]
    if kind == "int":
        return "i", f"({node[1]}i128)"
    if kind == "float":
        return "f", f"({node[1]}f64)"
    if kind == "nat":
        t = _nat_type(node[1])
        return None if t == "b" else (t, node[1])
    if kind in ("var", "opaque"):
        return "i", f"(*{names[node[1]]})"
    if kind != "call":
        return None
    _, op, args = node
    if op in _ARITH and len(args) == 2:
        a = _num(args[0], names)
        b = _num(args[1], names)
        if a is None or b is None:
            return None
        if a[0] == b[0] == "i":
            return "i", _ARITH[op].format(a[1], b[1])
        return "f", f"({_as_f(a)} {_FLOAT_OP[op]} {_as_f(b)})"
    if op == "unary_minus" and len(args) == 1:
        a = _num(args[0], names)
        return None if a is None else (a[0], f"(-{a[1]})")
    return None


def _as_f(v: tuple[str, str]) -> str:
    return v[1] if v[0] == "f" else f"({v[1]} as f64)"


def _int_expr(node, names: dict[str, str]) -> Optional[str]:
    """Native i128 expression for an integer arithmetic tree, or None."""
    v = _num(node, names)
    return v[1] if v is not None and v[0] == "i" else None


def _bool_expr(node, names: dict[str, str]) -> Optional[str]:
    """Native bool expression for a comparison / and / or / not tree."""
    kind = node[0]
    if kind == "bool":
        return node[1]
    if kind == "nat":
        return node[1] if _nat_type(node[1]) == "b" else None
    if kind != "call":
        return None
    _, op, args = node
    if op in _CMP and len(args) == 2:
        a = _num(args[0], names)
        b = _num(args[1], names)
        if a is None or b is None:
            return None
        if a[0] == b[0] == "i":
            return f"({a[1]} {_CMP[op]} {b[1]})"
        return f"({_as_f(a)} {_CMP[op]} {_as_f(b)})"
    if op == "aequalam" and len(args) == 2:
        # Derived equality: same variant and equal payload.
        a = _num(args[0], names)
        b = _num(args[1], names)
        if a is not None and b is not None:
            return f"({a[1]} == {b[1]})" if a[0] == b[0] else None
        x = _bool_expr(args[0], names)
        y = _bool_expr(args[1], names)
        return None if x is None or y is None else f"({x} == {y})"
    if op in _BOOL and len(args) == 2:
        a = _bool_expr(args[0], names)
        b = _bool_expr(args[1], names)
        if a is None or b is None:
            return None
        return f"({a} {_BOOL[op]} {b})"
    if op == "not" and len(args) == 1:
        a = _bool_expr(args[0], names)
        return None if a is None else f"(!{a})"
    return None


def _fold(node) -> Optional[int]:
    """Constant-fold + - * over literals (exact, within i128)."""
    if node[0] == "int":
        return node[1]
    if node[0] != "call":
        return None
    _, op, args = node
    vals = [_fold(a) for a in args]
    if any(v is None for v in vals):
        return None
    if op == "add" and len(vals) == 2:
        r = vals[0] + vals[1]
    elif op == "subtract" and len(vals) == 2:
        r = vals[0] - vals[1]
    elif op == "multiply" and len(vals) == 2:
        r = vals[0] * vals[1]
    elif op == "unary_minus" and len(vals) == 1:
        r = -vals[0]
    else:
        return None
    return r if I128_MIN <= r <= I128_MAX else None


def _guard(varlist: list[str]) -> tuple[str, str, dict[str, str]]:
    names = {v: f"__f{i}" for i, v in enumerate(varlist)}
    scrut = "(" + "".join(f"&{v}, " for v in varlist) + ")"
    pat = "(" + "".join(f"AgoType::Int({names[v]}), " for v in varlist) + ")"
    return scrut, pat, names


def _with_temps(node, varlist: list[str]):
    """Opaque calls are evaluated once, into temps, in source order.

    Returns (let-prefix, varlist with temps, node with opaque -> temp vars,
    fallback node text substitutions).
    """
    lets = []
    mapping = {}
    out = []
    for i, v in enumerate(varlist):
        if v.isidentifier():
            out.append(v)
        else:
            t = f"__t{i}"
            lets.append(f"let {t} = {v};")
            mapping[v] = t
            out.append(t)

    def sub(n):
        if n[0] == "opaque":
            return ("var", mapping[n[1]])
        if n[0] == "call":
            return ("call", n[1], [sub(a) for a in n[2]])
        return n

    return " ".join(lets), out, sub(node)


def _render(node) -> str:
    """Generic (AgoType) Rust for a node."""
    if node[0] == "int":
        return f"AgoType::Int({node[1]})"
    if node[0] == "float":
        return f"AgoType::Float({node[1]})"
    if node[0] == "bool":
        return f"AgoType::Bool({node[1]})"
    if node[0] == "nat":
        ctor = {"i": "Int", "f": "Float", "b": "Bool"}[_nat_type(node[1])]
        return f"AgoType::{ctor}({node[1]})"
    if node[0] in ("var", "opaque"):
        return node[1]
    args = ", ".join("&" + _render(a) for a in node[2])
    return f"{node[1]}({args})"


def _prepare(expr: str):
    """(let-prefix, guarded leaves, node, generic fallback) or None."""
    if "(" not in expr:
        return None
    node = _parse(expr)
    if node is None or node[0] != "call":
        return None
    leaves: list[str] = []
    _vars(node, leaves)
    if not leaves and not _has_nat(node):
        return None
    opaque = any(not v.isidentifier() for v in leaves)
    if not opaque:
        return "", leaves, node, expr
    # Hoisting calls ahead of the arithmetic only reorders side effects
    # against panics, and only / and % can panic.
    if _has_div(node):
        return None
    lets, leaves, node = _with_temps(node, leaves)
    return lets, leaves, node, _render(node)


def fast_value(expr: str, conv=None) -> str:
    """Rewrite an AgoType-valued expression with an Int fast path.

    ``conv`` (optional) converts a value to the type of the name it is
    stored in; it is applied to each arm separately so that a fast arm
    which already has the right type stays free of checks.
    """
    if conv is None:
        conv = _identity
    if "(" not in expr:
        return conv(expr)
    node = _parse(expr)
    if node is not None and node[0] == "call":
        folded = _fold(node)
        if folded is not None:
            return conv(f"AgoType::Int({folded})")
    prep = _prepare(expr)
    if prep is None:
        return conv(expr)
    lets, leaves, node, generic = prep
    scrut, pat, names = _guard(leaves)
    v = _num(node, names)
    if v is not None:
        wrap = "AgoType::Int" if v[0] == "i" else "AgoType::Float"
        native = v[1]
    else:
        native = _bool_expr(node, names)
        wrap = "AgoType::Bool"
    if native is None:
        return conv(expr)
    if not leaves:
        # Only native locals: the value is known without a runtime check.
        body = conv(f"{wrap}({native})")
        return f"{{ {lets} {body} }}" if lets else body
    body = f"match {scrut} {{ {pat} => {conv(f'{wrap}({native})')}, _ => {conv(generic)} }}"
    return f"{{ {lets} {body} }}" if lets else f"({body})"


def _identity(expr: str) -> str:
    return expr


def fast_cond(expr: str) -> str:
    """A Rust `bool` for an Ago condition (generic: matches!(.., Bool(true)))."""
    generic_cond = f"matches!({expr}, AgoType::Bool(true))"
    prep = _prepare(expr)
    if prep is None:
        return generic_cond
    lets, leaves, node, generic = prep
    scrut, pat, names = _guard(leaves)
    native = _bool_expr(node, names)
    if native is None:
        return generic_cond
    if not leaves:
        return f"{{ {lets} {native} }}" if lets else native
    body = f"match {scrut} {{ {pat} => {native}, _ => matches!({generic}, AgoType::Bool(true)) }}"
    return f"{{ {lets} {body} }}" if lets else f"({body})"


# -- string concatenation ----------------------------------------------------
#
# `"line " + ies + ": "` is generated as nested `add(&a, &b)` calls, each
# allocating an intermediate AgoType::String.  When every part is known to be
# a string (a literal, a native string local, or anything converted with
# `.as_type(TargetType::String)`), the chain is one `format!` instead.  The
# runtime turns ints, floats and bools into text with `to_string()`, which is
# what `{}` prints, and string + non-string is an error, so a chain is only
# folded when all its parts are strings.

_STR_LIT = re.compile(r'AgoType::String\(("(?:[^"\\]|\\.)*")\.to_string\(\)\)')
_STR_NAT = re.compile(r"AgoType::String\((__ns_[A-Za-z_0-9]+)\.clone\(\)\)")
_AS_STRING = ".as_type(TargetType::String)"
_SCALAR = re.compile(r"AgoType::(Int|Float|Bool)\(")
_FMT_HEAD = 'AgoType::String(format!("'


def _split_args(text: str) -> Optional[list[str]]:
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


def _closed(expr: str, open_idx: int) -> bool:
    """The '(' at open_idx closes at the end of expr."""
    return _match_paren(expr, open_idx) == len(expr) - 1


def _str_parts(expr: str) -> Optional[list[str]]:
    """format! arguments that concatenate to `expr`'s string, or None."""
    expr = expr.strip()
    if expr.startswith("add(") and _closed(expr, 3):
        args = _split_args(expr[4:-1])
        if not args or len(args) != 2 or not all(a.startswith("&") for a in args):
            return None
        left = _str_parts(args[0][1:])
        right = _str_parts(args[1][1:]) if left is not None else None
        return None if right is None else left + right
    if expr.startswith(_FMT_HEAD) and _closed(expr, len("AgoType::String")):
        inner = expr[len("AgoType::String(format!("):-2]
        args = _split_args(inner)
        if not args or args[0] != '"' + "{}" * (len(args) - 1) + '"':
            return None
        return args[1:]
    m = _STR_LIT.fullmatch(expr)
    if m:
        return [m.group(1)]
    m = _STR_NAT.fullmatch(expr)
    if m:
        return [m.group(1)]
    if expr.endswith(_AS_STRING):
        inner = expr[: -len(_AS_STRING)]
        m = _SCALAR.match(inner)
        if m and _closed(inner, m.end() - 1):
            kind = m.group(1)
            native = (
                native_num(inner, "i") if kind == "Int"
                else native_num(inner, "f") if kind == "Float"
                else native_bool(inner)
            )
            if native is not None:
                return [native]
        return [f"ago_text(&{inner})"]
    return None


def fold_concat(expr: str) -> Optional[str]:
    """`AgoType::String(format!(..))` for a string concatenation chain."""
    if not expr.startswith("add("):
        return None
    parts = _str_parts(expr)
    if parts is None:
        return None
    return f'AgoType::String(format!("{"{}" * len(parts)}", {", ".join(parts)}))'


def native_str(expr: str) -> Optional[str]:
    """A Rust `String` for `expr` when it is certainly a string, else None."""
    expr = expr.strip()
    folded = fold_concat(expr) or expr
    if folded.startswith(_FMT_HEAD) and _closed(folded, len("AgoType::String")):
        return folded[len("AgoType::String("):-1]
    parts = _str_parts(folded)
    if parts is None or len(parts) != 1:
        return None
    part = parts[0]
    if part.startswith('"'):
        return f"{part}.to_string()"
    if part.startswith("__ns_") and part.isidentifier():
        return f"{part}.clone()"
    if part.startswith("ago_text("):
        return f"{part}.into_owned()"
    return f"{part}.to_string()"
