"""Lexical index of an Ago source file, shared by the editor tools.

``ago lsp`` (go-to-definition, references, rename, completion, hover),
``ago doc`` and ``ago explain`` all need the same facts about a file:
where each name appears, which function it belongs to, which names are
declared, and the ``#`` comments written above each function. This module
finds them from the tokens alone, so it works on files that do not parse.

Scopes follow the language's rule that a stem names one variable per
scope: every top-level ``des`` is a scope, and the code outside functions
is another. Lambdas share the variables of the scope they are written in,
so they do not start a scope of their own.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from src.AgoParser import KEYWORDS

STDLIB_DIR = Path(__file__).resolve().parent.parent / "stdlib"
PRELUDE_FILE = STDLIB_DIR / "prelude.ago"

ENDING_TYPES = {
    "a": "int",
    "ae": "float",
    "am": "bool",
    "aem": "int list",
    "arum": "float list",
    "as": "bool list",
    "es": "string",
    "erum": "string list",
    "u": "struct",
    "uum": "list of any",
    "e": "range",
    "o": "function",
    "i": "null",
    "ium": "any",
}
ENDINGS = sorted(ENDING_TYPES, key=len, reverse=True)

# Runtime functions every program can call, with a one-line description.
BUILTINS = {
    "dici": ("dici(textes)", "Print a string followed by a newline."),
    "audies": ("audies()", "Read one line from standard input, as a string."),
    "apertu": ("apertu(pathes)",
               'Read a file. Returns a struct with "filenames", "contentes" and "filesizea".'),
    "scribi": ("scribi(pathes, textes)", "Write a string to a file, replacing its contents."),
    "species": ("species(xium)", 'The name of a value\'s type, as a string ("Int", "String", ...).'),
    "exei": ("exei(codea)", "Exit the program with a status code."),
    "aequalam": ("aequalam(aium, bium)", "True if two values are equal."),
    "claverum": ("claverum(su)", "The keys of a struct, as a string list."),
    "inseri": ("inseri(luum, indexa, xium)", "Insert a value into a list at an index."),
    "removium": ("removium(luum, indexa)", "Remove the element at an index and return it."),
}

_TOKEN = re.compile(
    r'(?P<str>"(?:\\.|[^"\\\n])*"?)'
    r"|(?P<comment>#[^\n]*)"
    r"|(?P<ident>[A-Za-z_][A-Za-z_0-9]*)"
    r"|(?P<num>[0-9]+(?:\.[0-9]+)?)"
    r"|(?P<punct>:=|\.\.|\.<|[{}()\[\],.=])"
    r"|(?P<nl>\n)"
    r"|(?P<other>[^\sA-Za-z_0-9])"
    r"|(?P<ws>[ \t\r]+)"
)
_ROMAN = re.compile(r"^[MCDLXIV]+$")


def split_name(name: str) -> tuple[Optional[str], Optional[str]]:
    """Return (stem, ending) of a typed name, or (None, None)."""
    for ending in ENDINGS:
        if name.endswith(ending) and len(name) > len(ending):
            return name[: -len(ending)], ending
    return None, None


def type_of(name: str) -> Optional[str]:
    return ENDING_TYPES.get(split_name(name)[1] or "")


@dataclass
class Token:
    name: str
    line: int  # 0-based
    col: int  # 0-based
    scope: str  # function name, or "" for top-level code
    after_dot: bool = False

    @property
    def end(self) -> int:
        return self.col + len(self.name)


@dataclass
class Function:
    name: str
    line: int
    col: int
    params: list[str]
    doc: str
    end_line: int = 0

    @property
    def signature(self) -> str:
        return f"des {self.name}({', '.join(self.params)})"


@dataclass
class Index:
    text: str
    tokens: list[Token] = field(default_factory=list)
    functions: dict[str, Function] = field(default_factory=dict)
    # (scope, stem) -> the token that declares the variable
    decls: dict[tuple[str, str], Token] = field(default_factory=dict)

    # ------------------------------------------------------------ lookups
    def token_at(self, line: int, col: int) -> Optional[Token]:
        for tok in self.tokens:
            if tok.line == line and tok.col <= col <= tok.end:
                return tok
        return None

    def function_by_stem(self, name: str) -> Optional[Function]:
        if name in self.functions:
            return self.functions[name]
        stem = split_name(name)[0]
        for fn in self.functions.values():
            if split_name(fn.name)[0] == stem:
                return fn
        return None

    def is_variable(self, tok: Token) -> bool:
        stem = split_name(tok.name)[0]
        return stem is not None and (tok.scope, stem) in self.decls

    def same_symbol(self, tok: Token) -> list[Token]:
        """Every token naming the same variable or function as ``tok``."""
        if tok.after_dot:
            return [tok]
        stem = split_name(tok.name)[0]
        if stem is None:
            return [t for t in self.tokens if t.name == tok.name and not t.after_dot]
        if self.is_variable(tok):
            return [
                t for t in self.tokens
                if t.scope == tok.scope and not t.after_dot
                and split_name(t.name)[0] == stem
                and not (t.name in self.functions and (t.scope, stem) not in self.decls)
            ]
        # a function: every use outside scopes where the stem is a variable
        return [
            t for t in self.tokens
            if not t.after_dot and split_name(t.name)[0] == stem
            and (t.scope, stem) not in self.decls
        ]

    def scope_names(self, scope: str) -> list[Token]:
        return [t for (s, _), t in self.decls.items() if s == scope]

    def scope_at(self, line: int) -> str:
        for fn in self.functions.values():
            if fn.line <= line <= fn.end_line:
                return fn.name
        return ""


def build(text: str) -> Index:
    index = Index(text)
    toks: list[tuple[str, str, int, int]] = []  # kind, text, line, col
    line, line_start = 0, 0
    comments: dict[int, str] = {}
    for m in _TOKEN.finditer(text):
        kind = m.lastgroup
        if kind == "nl":
            line += 1
            line_start = m.end()
            continue
        if kind in ("ws", None):
            continue
        if kind == "comment":
            comments[line] = m.group()[1:].strip()
            continue
        toks.append((kind, m.group(), line, m.start() - line_start))

    depth = 0
    scope = ""
    scope_depth = -1
    i = 0
    n = len(toks)
    while i < n:
        kind, value, ln, col = toks[i]
        if kind == "punct" and value == "{":
            depth += 1
        elif kind == "punct" and value == "}":
            depth -= 1
            if scope and depth == scope_depth:
                index.functions[scope].end_line = ln
                scope, scope_depth = "", -1
        if kind != "ident" or value in KEYWORDS or _ROMAN.match(value):
            # a top-level "des name(" opens a function scope
            if kind == "ident" and value == "des" and depth == 0 and i + 1 < n \
                    and toks[i + 1][0] == "ident":
                name = toks[i + 1][1]
                params = []
                j = i + 2
                if j < n and toks[j][1] == "(":
                    j += 1
                    while j < n and toks[j][1] != ")":
                        if toks[j][0] == "ident":
                            params.append(toks[j][1])
                        j += 1
                index.functions[name] = Function(
                    name, toks[i + 1][2], toks[i + 1][3], params,
                    _doc_above(comments, ln),
                )
                index.tokens.append(Token(name, toks[i + 1][2], toks[i + 1][3], ""))
                scope, scope_depth = name, 0
                for p_i in range(i + 2, j):
                    pk, pv, pl, pc = toks[p_i]
                    if pk == "ident":
                        tok = Token(pv, pl, pc, name)
                        index.tokens.append(tok)
                        stem = split_name(pv)[0]
                        if stem is not None:
                            index.decls.setdefault((name, stem), tok)
                i = j
            i += 1
            continue
        prev = toks[i - 1][1] if i else ""
        nxt = toks[i + 1][1] if i + 1 < n else ""
        tok = Token(value, ln, col, scope, after_dot=(prev == "."))
        index.tokens.append(tok)
        stem = split_name(value)[0]
        if stem is not None and not tok.after_dot:
            declaring = (
                nxt == ":="
                or (prev == "pro" and nxt == "in")
                or (prev in ("(", ",") and _is_lambda_params(toks, i))
            )
            if declaring:
                index.decls.setdefault((scope, stem), tok)
        i += 1
    return index


def _is_lambda_params(toks, i: int) -> bool:
    """True if the identifier at i sits in the parameter list of ``des (``."""
    j = i - 1
    while j >= 0 and toks[j][1] != "(":
        j -= 1
    return j > 0 and toks[j - 1][1] == "des"


def _doc_above(comments: dict[int, str], line: int) -> str:
    """The run of ``#`` comment lines directly above ``line``."""
    out = []
    ln = line - 1
    while ln in comments:
        out.append(comments[ln])
        ln -= 1
    return "\n".join(reversed(out))


_prelude_cache: Optional[tuple[str, Index]] = None


def prelude() -> tuple[str, Index]:
    """The stdlib prelude's text and index (read once)."""
    global _prelude_cache
    if _prelude_cache is None:
        text = PRELUDE_FILE.read_text() if PRELUDE_FILE.exists() else ""
        _prelude_cache = (text, build(text))
    return _prelude_cache


def check(user_text: str) -> list[dict]:
    """Parse and check a file the way ``ago --check`` does.

    Returns diagnostics with 1-based line and column in the user's text.
    Problems inside the prelude itself are left out."""
    from src.AgoParser import AgoParser, FailedParse
    from src.AgoSemanticChecker import AgoSemanticChecker

    prelude_text = prelude()[0]
    if prelude_text and not prelude_text.endswith("\n"):
        prelude_text += "\n"
    offset = prelude_text.count("\n")
    source = prelude_text + user_text + "\n"
    semantics = AgoSemanticChecker()
    try:
        AgoParser().parse(source, semantics=semantics)
    except FailedParse as e:
        msg = str(e).split("\n", 1)[0].split(": ", 1)[-1]
        line = (e.line or offset + 1) - offset
        return [{"line": max(line, 1), "col": e.col or 1, "message": f"parse error: {msg}"}]
    except RecursionError:
        return [{"line": 1, "col": 1, "message": "the file is nested too deeply to check"}]
    out = []
    for err in semantics.errors:
        if err.line is not None and err.line <= offset:
            continue
        out.append({
            "line": (err.line - offset) if err.line is not None else 1,
            "col": err.col or 1,
            "message": err.message,
        })
    return out
