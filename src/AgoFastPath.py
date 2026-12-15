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
_BOOL = {"and": "&&", "or": "||"}

I128_MIN = -(2**127)
I128_MAX = 2**127 - 1

_INT_LIT = re.compile(r"\s*AgoType::Int\((-?[0-9]+)\)")
# A native i128 local (see AgoCodeGenerator: `-a` locals live in `__n_<name>`)
_NAT = re.compile(r"\s*AgoType::Int\((__n_[A-Za-z_0-9]+)\)")
_IDENT = re.compile(r"\s*([A-Za-z_][A-Za-z_0-9]*)")
_CLONE = re.compile(r"\.clone\(\)")
_KNOWN = set(_ARITH) | set(_CMP) | set(_BOOL) | {"unary_minus", "not"}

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
        m = _NAT.match(s, self.i)
        if m:
            self.i = m.end()
            return ("nat", m.group(1))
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
    if node[0] == "nat":
        return True
    return node[0] == "call" and any(_has_nat(a) for a in node[2])


def _pure_int(node) -> bool:
    """Arithmetic over literals and native locals only (no runtime tags)."""
    if node[0] in ("int", "nat"):
        return True
    if node[0] != "call":
        return False
    _, op, args = node
    if op in _ARITH and len(args) == 2 or op == "unary_minus" and len(args) == 1:
        return all(_pure_int(a) for a in args)
    return False


def native_int(expr: str) -> Optional[str]:
    """Native i128 Rust for `expr` if it is integer arithmetic over literals
    and native locals (so it is an Int without any runtime check), else None."""
    node = _parse(expr)
    if node is None or not _pure_int(node):
        return None
    folded = _fold(node)
    if folded is not None:
        return f"{folded}i128"
    return _int_expr(node, {})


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


def _int_expr(node, names: dict[str, str]) -> Optional[str]:
    """Native i128 expression for an arithmetic tree, or None."""
    kind = node[0]
    if kind == "int":
        return f"({node[1]}i128)"
    if kind == "nat":
        return node[1]
    if kind in ("var", "opaque"):
        return f"(*{names[node[1]]})"
    _, op, args = node
    if op in _ARITH and len(args) == 2:
        a = _int_expr(args[0], names)
        b = _int_expr(args[1], names)
        if a is None or b is None:
            return None
        return _ARITH[op].format(a, b)
    if op == "unary_minus" and len(args) == 1:
        a = _int_expr(args[0], names)
        return None if a is None else f"(-{a})"
    return None


def _bool_expr(node, names: dict[str, str]) -> Optional[str]:
    """Native bool expression for a comparison / and / or / not tree."""
    if node[0] != "call":
        return None
    _, op, args = node
    if op in _CMP and len(args) == 2:
        a = _int_expr(args[0], names)
        b = _int_expr(args[1], names)
        if a is None or b is None:
            return None
        return f"({a} {_CMP[op]} {b})"
    if op in _BOOL and len(args) == 2:
        a = _bool_expr(args[0], names)
        b = _bool_expr(args[1], names)
        if a is None or b is None:
            return None
        # Both sides are pure, so short-circuiting changes nothing.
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
    if node[0] in ("int", "nat"):
        return f"AgoType::Int({node[1]})"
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
    native = _int_expr(node, names)
    wrap = "AgoType::Int"
    if native is None:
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
