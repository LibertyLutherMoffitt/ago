"""
Hand-written recursive-descent parser for Ago.

This replaces the TatSu-generated PEG parser.  ``src/Ago.g4`` is still the
specification of the language; this module implements it directly and
produces *exactly* the same AST that TatSu produced (same dict keys, same
tuple / list / str shapes), so the semantic checker and code generator work
unchanged.

Why: TatSu's left-recursion memo pruning made parsing quadratic; the stdlib
prelude alone took ~9 s.  This parser handles the same input in a few
milliseconds.

TatSu behaviours that are reproduced on purpose (the AST depends on them):

* Rules with named elements produce an ``AST`` (a dict).  Rules without names
  produce their concrete syntax: a single node, or a *tuple* of nodes.
* ``{ ... }`` closures produce lists; a closure iteration with one element
  is that element, with several it is a list.
* Setting the same name twice in one rule turns its value into a list.
* Whitespace (and ``#`` comments) is skipped before tokens and before
  lower-case rules, but *not* before lexical patterns used directly after
  another element (e.g. ``{ CR }+`` only joins adjacent newlines).
* Alphabetic tokens have a name guard (``si`` does not match ``sium``).
"""

from __future__ import annotations

import re
import sys
from bisect import bisect_right
from typing import Any, NamedTuple, Optional

# Parser, checker and generator all recurse over the tree; deeply nested
# expressions (dozens of parentheses) overflow Python's default limit of 1000.
sys.setrecursionlimit(max(sys.getrecursionlimit(), 100_000))

__all__ = ["AST", "AgoParser", "FailedParse", "KEYWORDS", "ParseInfo"]


KEYWORDS: frozenset[str] = frozenset(
    {
        "aluid", "falsus", "frio", "id", "pergo", "omitto", "redeo",
        "si", "est", "pro", "dum", "inanis", "tunc", "verum",
        "et", "vel", "non", "des", "in", "inporto",
    }
)


class FailedParse(Exception):
    """Raised when the input does not match the grammar."""

    def __init__(self, message: str, line: int = 0, col: int = 0, pos: int = 0):
        super().__init__(message)
        self.line = line
        self.col = col
        self.pos = pos


class ParseInfo(NamedTuple):
    line: int  # 1-based
    col: int  # 1-based
    pos: int


class _LineIndex:
    __slots__ = ("starts",)

    def __init__(self, text: str):
        starts = [0]
        find = text.find
        i = find("\n")
        while i >= 0:
            starts.append(i + 1)
            i = find("\n", i + 1)
        self.starts = starts

    def info(self, pos: int) -> ParseInfo:
        line = bisect_right(self.starts, pos)
        return ParseInfo(line, pos - self.starts[line - 1] + 1, pos)


class AST(dict):
    """A dict with attribute access (missing names read as ``None``).

    Mirrors ``tatsu.ast.AST`` closely enough for the checker and generator.
    Statement and expression nodes also carry their source position, exposed
    as ``parseinfo`` (line, col) like TatSu's, so errors can point at code.
    """

    __slots__ = ("_pos", "_lines")

    def __getattr__(self, name: str) -> Any:
        if name in ("_pos", "_lines"):
            return None
        return self.get(name)

    @property
    def parseinfo(self) -> Optional[ParseInfo]:
        lines = getattr(self, "_lines", None)
        if lines is None:
            return None
        return lines.info(self._pos)

    def __reduce__(self):
        return (AST, (dict(self),))


class closure(list):
    """List produced by a ``{ ... }`` repetition (kept distinct from the
    plain lists produced by groups, to mirror TatSu's CST bookkeeping)."""

    __slots__ = ()


# --------------------------------------------------------------------------
# Lexical patterns
# --------------------------------------------------------------------------

# whitespace + comments, as TatSu's next_token(): /[ \t]+/ and /#[^\n]*/
_SKIP = re.compile(r"(?:[ \t]+|#[^\n]*)*")
_CR = re.compile(r"\r?\n")
_IDENT = re.compile(r"[A-Za-z_][A-Za-z_0-9]*")
_ROMAN = re.compile(r"[MCDLXIV]+")
_FLOAT = re.compile(r"[0-9]*\.[0-9]+")
_INT = re.compile(r"[0-9]+")
_STR = re.compile(r'"(?:\\[tnrf"\\]|\\[0-7]{3}|[^"\\\r\n])*"')

_PA_OPS = ("vel", "|", "^", "?:")
_PB_OPS = ("et", "&")
_PC_OPS = ("==", "!=", ">=", "<=", "<", ">", "est", "in")
_PD_OPS = ("..", ".<")
_PE_OPS = ("+", "-")
_PF_OPS = ("*", "/", "%")
_PG_OPS = ("-", "+", "non")

_FAIL = None  # rule failure is signalled by returning None


class _Parser:
    __slots__ = ("text", "n", "far", "expected", "skip", "memo_expr", "lines")

    def __init__(self, text: str):
        self.text = text
        self.lines = _LineIndex(text)
        self.n = len(text)
        self.far = 0
        self.expected: set[str] = set()
        self.skip = _SKIP.match
        self.memo_expr: dict[int, Any] = {}

    # -- error bookkeeping -------------------------------------------------

    def _fail(self, p: int, what: str) -> None:
        if p > self.far:
            self.far = p
            self.expected = {what}
        elif p == self.far:
            self.expected.add(what)

    def error(self) -> FailedParse:
        p = self.far
        line = self.text.count("\n", 0, p) + 1
        col = p - (self.text.rfind("\n", 0, p) + 1) + 1
        line_text = self.text.split("\n")[line - 1] if self.text else ""
        exp = ", ".join(sorted(self.expected)) or "?"
        msg = (
            f"line {line}, col {col}: expecting one of: {exp}\n"
            f"    {line_text}\n    {' ' * (col - 1)}^"
        )
        return FailedParse(msg, line, col, p)

    # -- primitives ----------------------------------------------------------

    def tok(self, p: int, s: str) -> int:
        """Match token ``s`` after skipping whitespace. Returns new pos or -1."""
        p = self.skip(self.text, p).end()
        text = self.text
        if not text.startswith(s, p):
            self._fail(p, repr(s))
            return -1
        e = p + len(s)
        # TatSu's name guard: alphabetic tokens can't be followed by alnum.
        if s[0].isalpha() and e < self.n and text[e].isalnum() and s.isalnum():
            self._fail(p, repr(s))
            return -1
        return e

    def tok_any(self, p: int, options: tuple[str, ...]):
        for s in options:
            e = self.tok(p, s)
            if e >= 0:
                return s, e
        return None

    def ident(self, p: int):
        p = self.skip(self.text, p).end()
        m = _IDENT.match(self.text, p)
        if m is None or m.group() in KEYWORDS:
            self._fail(p, "<identifier>")
            return None
        return m.group(), m.end()

    def pat(self, rx: re.Pattern, p: int, what: str):
        """Lexical pattern: no whitespace skipping (TatSu upper-case rules)."""
        m = rx.match(self.text, p)
        if m is None:
            self._fail(p, what)
            return None
        return m.group(), m.end()

    # -- newlines ------------------------------------------------------------

    def nl(self, p: int):
        p = self.skip(self.text, p).end()
        text = self.text
        m = _CR.match(text, p)
        if m is None:
            self._fail(p, "<newline>")
            return None
        items = closure([m.group()])
        p = m.end()
        while True:
            m = _CR.match(text, p)
            if m is None:
                return items, p
            items.append(m.group())
            p = m.end()

    def opt_nl(self, p: int):
        r = self.nl(p)
        return r if r is not None else (None, p)

    def opt_nls(self, p: int):
        """``[nl]``, extended to swallow following blank lines that hold only
        spaces or comments (TatSu's grammar rejected ``{`` + blank line +
        statement).  Extra groups are merged into one closure, so inputs the
        old grammar accepted produce an identical tree."""
        r = self.nl(p)
        if r is None:
            return None, p
        items, p = r
        while True:
            r = self.nl(p)
            if r is None:
                return items, p
            items.extend(r[0])
            p = r[1]

    def nl_plus(self, p: int):
        """``{ nl }+`` -> closure of nl closures."""
        r = self.nl(p)
        if r is None:
            return None
        items = closure([r[0]])
        p = r[1]
        while True:
            r = self.nl(p)
            if r is None:
                return items, p
            items.append(r[0])
            p = r[1]

    # -- program -------------------------------------------------------------

    def principio(self, p: int):
        cst: list = []
        node, p = self.opt_nl(p)
        if node is not None:
            cst.append(node)
        r = self.sub_principio(p)
        if r is None:
            return None
        cst.append(r[0])
        p = r[1]
        nls = closure()
        while True:
            r = self.nl(p)
            if r is None:
                break
            nls.append(r[0])
            p = r[1]
        cst.append(nls)
        more = closure()
        while True:
            r = self.sub_principio(p)
            if r is None:
                break
            q = r[1]
            inner = closure()
            while True:
                r2 = self.nl(q)
                if r2 is None:
                    break
                inner.append(r2[0])
                q = r2[1]
            if q == p:  # empty iteration ends a TatSu closure
                break
            more.append([r[0], inner])
            p = q
        cst.append(more)
        node, p = self.opt_nl(p)
        if node is not None:
            cst.append(node)
        p = self.skip(self.text, p).end()
        if p != self.n:
            self._fail(p, "<end of text>")
            return None
        return tuple(cst), p

    def sub_principio(self, p: int):
        r = self.statement(p)
        if r is not None:
            return r
        r = self.method_decl(p)
        if r is not None:
            return r
        return self.nl(p)

    def statement(self, p: int, lam: bool = False):
        p = self.skip(self.text, p).end()
        r = self.declaration_stmt(p)
        if r is not None:
            return r
        r = self.reassignment_stmt(p)
        if r is not None:
            return r
        r = self.if_stmt(p)
        if r is not None:
            return AST(if_stmt=r[0]), r[1]
        r = self.for_stmt(p)
        if r is not None:
            return AST(for_stmt=r[0]), r[1]
        r = self.while_stmt(p)
        if r is not None:
            return AST(while_stmt=r[0]), r[1]
        if lam:
            r = self.return_stmt(p)
            if r is not None:
                return r
        else:
            r = self.item(p)
            if r is not None:
                return AST(call=AST(expr=r[0])), r[1]
        for kw in ("omitto", "frio", "pergo"):
            e = self.tok(p, kw)
            if e >= 0:
                return kw, e
        if lam:
            r = self.expression(p)
            if r is not None:
                return AST(implicit_return=r[0]), r[1]
            return None
        return self.return_stmt(p)

    def return_stmt(self, p: int):
        e = self.tok(p, "redeo")
        if e < 0:
            return None
        r = self.expression(e)
        if r is None:
            return None
        return AST(value=r[0], return_stmt=["redeo", r[0]]), r[1]

    def lambda_decl(self, p: int):
        e = self.tok(p, "des")
        if e < 0:
            return None
        params = None
        q = self.tok(e, "(")
        if q >= 0:
            r = self.expression_list(q)
            if r is not None:
                params, q2 = r
            else:
                q2 = q
            q3 = self.tok(q2, ")")
            if q3 >= 0:
                e = q3
            else:
                params = None
        r = self.block(e, lam=True)
        if r is None:
            return None
        return AST(body=r[0], params=params), r[1]

    def method_decl(self, p: int):
        e = self.tok(p, "des")
        if e < 0:
            return None
        r = self.ident(e)
        if r is None:
            return None
        name, e = r
        e = self.tok(e, "(")
        if e < 0:
            return None
        params = None
        r = self.expression_list(e)
        if r is not None:
            params, e = r
        e = self.tok(e, ")")
        if e < 0:
            return None
        r = self.block(e)
        if r is None:
            return None
        return AST(body=r[0], name=name, params=params), r[1]

    def declaration_stmt(self, p: int):
        r = self.ident(p)
        if r is None:
            return None
        name, e = r
        e = self.tok(e, ":=")
        if e < 0:
            return None
        r = self.expression(e)
        if r is None:
            return None
        return AST(name=name, value=r[0]), r[1]

    def reassignment_stmt(self, p: int):
        r = self.ident(p)
        if r is None:
            return None
        target, e = r
        index = closure()
        while True:
            r = self.indexing(e)
            if r is None:
                # s.keya = v is s["keya"] = v
                d = self.tok(e, ".")
                r = self.ident(d) if d >= 0 else None
                if r is None:
                    break
                r = AST(expr=AST(str=f'"{r[0]}"'), field=r[0]), r[1]
            index.append(r[0])
            e = r[1]
        e = self.tok(e, "=")
        if e < 0:
            return None
        r = self.expression(e)
        if r is None:
            return None
        return AST(index=index, target=target, value=r[0]), r[1]

    def indexing(self, p: int):
        e = self.tok(p, "[")
        if e < 0:
            return None
        r = self.expression(e)
        if r is None:
            return None
        e = self.tok(r[1], "]")
        if e < 0:
            return None
        return AST(expr=r[0]), e

    def if_stmt(self, p: int):
        e = self.tok(p, "si")
        if e < 0:
            return None
        r = self.expression(e)
        if r is None:
            return None
        cond = r[0]
        r = self.block(r[1])
        if r is None:
            return None
        then, e = r
        node = AST(cond=cond, then=then, elifs=None, elif_cond=None,
                   elif_body=None, else_frag=None)
        elifs = closure()
        while True:
            it: list = []
            nlnode, q = self.opt_nls(e)
            if nlnode is not None:
                it.append(nlnode)
            q = self.tok(q, "aluid")
            if q < 0:
                break
            r = self.expression(q)
            if r is None:
                break
            r2 = self.block(r[1])
            if r2 is None:
                break
            it += ["aluid", r[0], r2[0]]
            _ast_set(node, "elif_cond", r[0])
            _ast_set(node, "elif_body", r2[0])
            elifs.append(it)
            e = r2[1]
        node["elifs"] = elifs
        _, q = self.opt_nls(e)
        q = self.tok(q, "aluid")
        if q >= 0:
            r = self.block(q)
            if r is not None:
                node["else_frag"] = AST(else_body=r[0])
                e = r[1]
        return node, e

    def block(self, p: int, lam: bool = False):
        e = self.tok(p, "{")
        if e < 0:
            return None
        _, e = self.opt_nls(e)
        stmts = None
        r = self.statement_list(e, lam)
        if r is not None:
            stmts, e = r
        _, e = self.opt_nls(e)
        e = self.tok(e, "}")
        if e < 0:
            return None
        return AST(stmts=stmts), e

    def statement_list(self, p: int, lam: bool = False):
        r = self.statement(p, lam)
        if r is None:
            return None
        first, p = r
        rest = closure()
        while True:
            r = self.nl_plus(p)
            if r is None:
                break
            r2 = self.statement(r[1], lam)
            if r2 is None:
                break
            rest.append([r[0], r2[0]])
            p = r2[1]
        return AST(first=first, rest=rest), p

    def while_stmt(self, p: int):
        e = self.tok(p, "dum")
        if e < 0:
            return None
        r = self.expression(e)
        if r is None:
            return None
        r2 = self.block(r[1])
        if r2 is None:
            return None
        return AST(body=r2[0], cond=r[0]), r2[1]

    def for_stmt(self, p: int):
        e = self.tok(p, "pro")
        if e < 0:
            return None
        r = self.ident(e)
        if r is None:
            return None
        it, e = r
        e = self.tok(e, "in")
        if e < 0:
            return None
        r = self.expression(e)
        if r is None:
            return None
        r2 = self.block(r[1])
        if r2 is None:
            return None
        return AST(body=r2[0], iterable=r[0], iterator=it), r2[1]

    # -- calls -----------------------------------------------------------------

    def nodotcall_stmt(self, p: int):
        r = self.ident(p)
        if r is None:
            return None
        func, e = r
        e = self.tok(e, "(")
        if e < 0:
            return None
        args = None
        r = self.expression_list(e)
        if r is not None:
            args, e = r
        e = self.tok(e, ")")
        if e < 0:
            return None
        return AST(args=args, func=func), e

    def expression_list(self, p: int):
        r = self.expression(p)
        if r is None:
            return None
        first, p = r
        node = AST(expr=None, first=first, rest=None)
        rest = closure()
        while True:
            e = self.tok(p, ",")
            if e < 0:
                break
            r = self.expression(e)
            if r is None:
                break
            rest.append([",", r[0]])
            _ast_set(node, "expr", r[0])
            p = r[1]
        node["rest"] = rest
        return node, p

    # -- expressions -----------------------------------------------------------

    def expression(self, p: int):
        p = self.skip(self.text, p).end()
        memo = self.memo_expr
        if p in memo:
            return memo[p]
        r = self.ternary(p)
        memo[p] = r
        return r

    def ternary(self, p: int):
        r = self.pa(p)
        if r is None:
            return None
        e = self.tok(r[1], "?")
        if e >= 0:
            t = self.ternary(e)
            if t is not None:
                e = self.tok(t[1], ":")
                if e >= 0:
                    f = self.ternary(e)
                    if f is not None:
                        return AST(condition=r[0], false_val=f[0], true_val=t[0]), f[1]
        return r

    def _binary_loop(self, r, ops, sub):
        left, p = r
        while True:
            o = self.tok_any(p, ops)
            if o is None:
                return left, p
            r2 = sub(o[1])
            if r2 is None:
                return left, p
            left = AST(left=left, op=o[0], right=r2[0])
            p = r2[1]

    def pa(self, p: int):
        r = self.pb(p)
        return None if r is None else self._binary_loop(r, _PA_OPS, self.pb)

    def pb(self, p: int):
        r = self.pc(p)
        return None if r is None else self._binary_loop(r, _PB_OPS, self.pc)

    def pc(self, p: int):
        r = self.pd(p)
        if r is None:
            return None
        o = self.tok_any(r[1], _PC_OPS)
        if o is not None:
            r2 = self.pd(o[1])
            if r2 is not None:
                return AST(left=r[0], op=o[0], right=r2[0]), r2[1]
        return r

    def pd(self, p: int):
        r = self.pe(p)
        return None if r is None else self._binary_loop(r, _PD_OPS, self.pe)

    def pe(self, p: int):
        r = self.pf(p)
        return None if r is None else self._binary_loop(r, _PE_OPS, self.pf)

    def pf(self, p: int):
        r = self.pg(p)
        return None if r is None else self._binary_loop(r, _PF_OPS, self.pg)

    def pg(self, p: int):
        o = self.tok_any(p, _PG_OPS)
        if o is not None:
            r = self.pg(o[1])
            if r is not None:
                return AST(op=o[0], right=r[0]), r[1]
        r = self.item(p)
        if r is None:
            return None
        return AST(value=r[0]), r[1]

    def item(self, p: int):
        p = self.skip(self.text, p).end()
        r = self.primary_item(p)
        if r is None:
            return None
        base, p = r
        ops = closure()
        while True:
            r = self.item_postfix(p)
            if r is None:
                break
            ops.append(r[0])
            p = r[1]
        return AST(base=base, ops=ops, postfix=[base, ops]), p

    def item_postfix(self, p: int):
        r = self.indexing(p)
        if r is not None:
            return AST(idx=r[0]), r[1]
        if p < self.n and self.text[p] == "(":
            # f(1)(2): call what the item evaluated to.  The "(" must follow
            # directly, so a parenthesised expression on the next line is
            # never read as a call.
            args = None
            e = p + 1
            r = self.expression_list(e)
            if r is not None:
                args, e = r
            e = self.tok(e, ")")
            if e >= 0:
                return AST(apply=AST(args=args)), e
            return None
        e = self.tok(p, ".")
        if e < 0:
            return None
        r = self.nodotcall_stmt(e)
        if r is not None:
            return AST(call=r[0], meth=[".", r[0]]), r[1]
        r = self.ident(e)
        if r is not None:
            return AST(field=[".", r[0]], name=r[0]), r[1]
        r = self.pat(_STR, e, "<string>")
        if r is not None:
            return AST(name=r[0], strfield=[".", r[0]]), r[1]
        return None

    def primary_item(self, p: int):
        p = self.skip(self.text, p).end()
        text = self.text
        c = text[p] if p < self.n else ""
        if c == "(":
            r = self.expression(p + 1)
            if r is not None:
                e = self.tok(r[1], ")")
                if e >= 0:
                    return AST(expr=r[0], paren=["(", r[0], ")"]), e
        r = self.nodotcall_stmt(p)
        if r is not None:
            return AST(call=r[0]), r[1]
        if c == "[":
            r = self.list(p)
            if r is not None:
                return r
        elif c == "{":
            r = self.mapstruct(p)
            if r is not None:
                return r
        r = self.lambda_decl(p)
        if r is not None:
            return r
        r = self.pat(_ROMAN, p, "<roman numeral>")
        if r is not None:
            return AST(roman=r[0]), r[1]
        e = self.tok(p, "id")
        if e >= 0:
            return "id", e
        r = self.ident(p)
        if r is not None:
            return AST(id=r[0]), r[1]
        r = self.pat(_STR, p, "<string>")
        if r is not None:
            return AST(str=r[0]), r[1]
        r = self.pat(_FLOAT, p, "<float>")
        if r is not None:
            return AST(float=r[0]), r[1]
        r = self.pat(_INT, p, "<int>")
        if r is not None:
            return AST(int=r[0]), r[1]
        for kw in ("verum", "falsus", "inanis"):
            e = self.tok(p, kw)
            if e >= 0:
                return kw, e
        return None

    def list(self, p: int):
        e = self.tok(p, "[")
        if e < 0:
            return None
        cst: list = ["["]
        items = closure()
        while True:
            r = self.expression(e)
            if r is None:
                break
            q = self.tok(r[1], ",")
            if q < 0:
                break
            items.append([r[0], ","])
            e = q
        cst.append(items)
        r = self.expression(e)
        if r is not None:
            cst.append(r[0])
            e = r[1]
        e = self.tok(e, "]")
        if e < 0:
            return None
        cst.append("]")
        return tuple(cst), e

    def mapstruct(self, p: int):
        e = self.tok(p, "{")
        if e < 0:
            return None
        cst: list = ["{"]
        node, e = self.opt_nls(e)
        if node is not None:
            cst.append(node)
        r = self.mapcontent(e)
        if r is not None:
            cst.append(r[0])
            e = r[1]
        node, e = self.opt_nls(e)
        if node is not None:
            cst.append(node)
        e = self.tok(e, "}")
        if e < 0:
            return None
        cst.append("}")
        return tuple(cst), e

    def mapcontent(self, p: int):
        p = self.skip(self.text, p).end()
        cst: list = []
        node, e = self.opt_nls(p)
        if node is not None:
            cst.append(node)
        r = self.pat(_STR, e, "<string>")
        if r is None:
            r = self.ident(e)
            if r is None:
                return None
        cst.append(r[0])
        e = self.tok(r[1], ":")
        if e < 0:
            return None
        cst.append(":")
        r = self.item(e)
        if r is None:
            return None
        cst.append(r[0])
        e = r[1]
        q = self.tok(e, ",")
        if q >= 0:
            # option 1: key ':' item ',' [nl] [mapcontent]
            cst1 = cst + [","]
            node, q = self.opt_nls(q)
            if node is not None:
                cst1.append(node)
            r = self.mapcontent(q)
            if r is not None:
                cst1.append(r[0])
                q = r[1]
            return tuple(cst1), q
        # option 2: key ':' item [nl]
        node, e = self.opt_nls(e)
        if node is not None:
            cst.append(node)
        return tuple(cst), e


def _located(method):
    """Record the start position of AST nodes a rule returns."""

    def wrapper(self, p, *args, **kwargs):
        r = method(self, p, *args, **kwargs)
        if r is not None:
            node = r[0]
            if type(node) is AST and getattr(node, "_lines", None) is None:
                node._pos = self.skip(self.text, p).end()
                node._lines = self.lines
        return r

    wrapper.__name__ = method.__name__
    return wrapper


for _name in (
    "statement", "method_decl", "declaration_stmt", "reassignment_stmt",
    "if_stmt", "while_stmt", "for_stmt", "return_stmt", "lambda_decl",
    "nodotcall_stmt", "expression", "pg", "item", "item_postfix",
    "primary_item", "indexing", "block",
):
    setattr(_Parser, _name, _located(getattr(_Parser, _name)))


def _ast_set(node: AST, key: str, value: Any) -> None:
    """TatSu's AST._set: a name assigned twice becomes a list."""
    prev = node.get(key)
    if prev is None:
        node[key] = value
    elif type(prev) is list:
        node[key] = [*prev, value]
    else:
        node[key] = [prev, value]


_RULES = {
    "principio": "principio",
    "statement": "statement",
    "expression": "expression",
    "expression_list": "expression_list",
    "item": "item",
    "block": "block",
    "list": "list",
    "mapstruct": "mapstruct",
    "indexing": "indexing",
    "method_decl": "method_decl",
    "lambda_decl": "lambda_decl",
    "if_stmt": "if_stmt",
    "while_stmt": "while_stmt",
    "for_stmt": "for_stmt",
    "declaration_stmt": "declaration_stmt",
    "reassignment_stmt": "reassignment_stmt",
    "nodotcall_stmt": "nodotcall_stmt",
}


class AgoParser:
    """Drop-in replacement for the TatSu-generated ``AgoParser``."""

    def __init__(self, *args: Any, **kwargs: Any):
        pass

    def parse(
        self,
        text: str,
        rule_name: str = "principio",
        semantics: Optional[Any] = None,
        **_kwargs: Any,
    ) -> Any:
        try:
            method = _RULES[rule_name]
        except KeyError:
            raise ValueError(f"unknown rule: {rule_name}") from None
        parser = _Parser(text)
        p0 = 0
        if rule_name != "principio":
            p0 = parser.skip(text, 0).end()
        result = getattr(parser, method)(p0)
        if result is None:
            raise parser.error()
        node = result[0]
        if semantics is not None:
            action = getattr(semantics, rule_name, None)
            if action is not None:
                node = action(node)
        return node
