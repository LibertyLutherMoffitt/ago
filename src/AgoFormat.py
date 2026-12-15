"""``ago fmt``: format .ago files.

    ago fmt [PATH...]          format files in place (directories: every .ago in them)
    ago fmt --check [PATH...]  only report files that are not formatted; exit 1 if any
    ago fmt --stdout FILE      print the formatted file

The rules are deliberately few, so the formatter never has to guess:

* indent with 4 spaces per open ``{``, ``(`` or ``[``
* no trailing whitespace; the file ends with one newline
* at most two blank lines in a row at top level and one inside a block,
  and none just after ``{`` or just before ``}``
* one space after a comma and around ``:=``; none just inside ``(`` ``)`` ``[`` ``]``
* one space around binary operators (``=`` ``+`` ``-`` ``*`` ``/`` ``%`` the
  comparisons, ``&`` ``|`` ``^``, ``?:`` and the ``? :`` of a ternary), and none
  between a unary ``-`` or ``+`` and its operand. A ``-`` or ``+`` is binary
  when the token before it ends an operand (a name, number, string, ``)``,
  ``]`` or ``}``); the word operators ``et`` ``vel`` ``est`` ``in`` are spaced too
* ranges are written tight: ``0..X``, ``0.<na``
* ``"key": value`` in struct literals: no space before the colon, one after
* calls and indexing hug their operand (``fa(xa)``, ``xaem[0]``); a keyword
  is followed by a space (``non (xa)``, ``des (xa) {``)
* one space before ``{`` and after ``}`` (``} aluid {``); one-line blocks get
  spaces inside (``des { redeo id }``), struct literals do not (``{"ka": 1}``)
* no space around the ``.`` of a field or method
* a single space between other tokens where there were several

Strings and comments are never changed. Before a file is written the
formatter compiles both versions and compares the Rust they produce; if the
formatted file would mean anything different, the file is left alone and the
problem reported.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

_CODE_TOKEN = re.compile(
    r'"(?:\\.|[^"\\\n])*"?'  # string (kept as is)
    r"|#.*"  # comment (kept as is)
    r"|\s+"
    r"|:=|==|!=|<=|>=|\?:|\.\.|\.<"
    r"|[0-9]*\.[0-9]+|[0-9]+"
    r"|[A-Za-z_][A-Za-z_0-9]*"
    r'|[^\s"#]'
)
_OPENERS = "{(["
_CLOSERS = "})]"
_BINARY = frozenset({"=", "==", "!=", "<=", ">=", "<", ">", "*", "/", "%",
                     "&", "|", "^", "?:", "?", "et", "vel", "est", "in"})
_RANGE = frozenset({"..", ".<"})
_VALUE_WORDS = frozenset({"verum", "falsus", "inanis", "id"})


def _split_line(line: str) -> list[str]:
    return _CODE_TOKEN.findall(line)


def _ends_operand(tok: str) -> bool:
    from src.AgoParser import KEYWORDS

    if not tok:
        return False
    if tok[0] == '"' or tok[0].isdigit() or tok in (")", "]", "}"):
        return True
    if tok[0] == "." and len(tok) > 1 and tok[1].isdigit():
        return True  # a float like .5
    if tok[0].isalpha() or tok[0] == "_":
        return tok not in KEYWORDS or tok in _VALUE_WORDS
    return False


class _State:
    """What the spacing of a token depends on beyond its own line."""

    def __init__(self):
        self.prev = ""  # last code token (comments and spaces skipped)
        self.depth = 0  # open brackets of any kind
        self.ternaries: list[int] = []  # depth at each '?' still waiting for ':'
        self.braces: list[bool] = []  # for each open '{': is it a struct literal?


def _format_code(tokens: list[str], state: _State | None = None) -> str:
    """Join one line's tokens with the spacing rules (strings/comments kept)."""
    state = state or _State()
    out: list[str] = []
    space_before = False
    prev_kind = ""  # "binary", "unary", "colon" or "" for the previous token
    code = [t for t in tokens if not t.isspace() and not t.startswith("#")]
    pos = -1
    for tok in tokens:
        if tok.isspace():
            space_before = True
            continue
        if tok.startswith("#"):
            if out:
                out.append(" " * max(len(ws), 1) if (ws := _last_ws(tokens, tok)) else "")
            out.append(tok)
            space_before = False
            continue
        kind = ""
        if tok in ("+", "-"):
            kind = "binary" if _ends_operand(state.prev) else "unary"
        elif tok in _BINARY:
            kind = "binary"
            if tok == "?":
                state.ternaries.append(state.depth)
        elif tok == ":":
            if state.ternaries and state.ternaries[-1] == state.depth:
                state.ternaries.pop()
                kind = "binary"
            else:
                kind = "colon"
        elif tok == ":=":
            kind = "binary"
        pos += 1
        nxt = code[pos + 1] if pos + 1 < len(code) else ""

        prev = state.prev if out else ""
        prev_struct = prev == "{" and bool(state.braces) and state.braces[-1]
        if not out:
            sep = ""
        elif prev in ("(", "[") or tok in (")", "]", ","):
            sep = ""
        elif prev == "," or prev == "}" and tok not in (".", "("):
            sep = " "
        elif tok == "." or prev == "." or tok in _RANGE or prev in _RANGE:
            sep = ""  # field access, method calls and ranges (0..X)
        elif kind == "unary" and (prev[:1].isalpha() or prev[:1] == "_"):
            sep = " "  # redeo -xa
        elif tok == "{":
            sep = " "
        elif prev == "{":
            sep = "" if prev_struct or tok == "}" else " "
        elif tok == "}":
            sep = "" if state.braces and state.braces[-1] else " "
        elif tok in ("(", "[") and kind == "" and prev_kind not in ("binary", "unary", "colon"):
            # a call or an index right after its operand; a space after a keyword
            if prev == "}":  # an immediately called lambda needs "}(": keep the author's
                sep = " " if space_before else ""
            else:
                sep = "" if _ends_operand(prev) else " "
        elif kind == "binary" or prev_kind == "binary":
            sep = " "
        elif kind == "colon":
            sep = ""
        elif prev_kind == "colon":
            sep = " "
        elif prev_kind == "unary":
            sep = ""
        else:
            sep = " " if space_before else ""
        out.append(sep + tok)

        if tok in _OPENERS:
            state.depth += 1
            if tok == "{":
                state.braces.append(nxt.startswith('"') or nxt == "}")
        elif tok in _CLOSERS:
            state.depth = max(state.depth - 1, 0)
            if tok == "}" and state.braces:
                state.braces.pop()
            while state.ternaries and state.ternaries[-1] > state.depth:
                state.ternaries.pop()
        state.prev = tok
        prev_kind = kind
        space_before = False
    return "".join(out).rstrip()


def _last_ws(tokens: list[str], comment: str) -> str:
    """The whitespace the author put before the trailing comment."""
    i = tokens.index(comment)
    return tokens[i - 1] if i > 0 and tokens[i - 1].isspace() else ""


def format_source(text: str) -> str:
    lines = text.replace("\r\n", "\n").split("\n")
    out: list[str] = []
    depth = 0
    blank_run = 0
    state = _State()
    for raw in lines:
        tokens = _split_line(raw.strip())
        if not tokens:
            blank_run += 1
            continue
        code = _format_code(tokens, state)
        leading_closers = 0
        for tok in tokens:
            if tok in _CLOSERS:
                leading_closers += 1
            elif not tok.isspace():
                break
        indent = max(depth - leading_closers, 0)
        if out and blank_run:
            prev_opens = out[-1].rstrip().endswith("{")
            if not prev_opens and not code.startswith("}"):
                limit = 2 if indent == 0 else 1
                out.extend([""] * min(blank_run, limit))
        blank_run = 0
        out.append(("    " * indent + code) if code else "")
        for tok in tokens:
            if tok in _OPENERS:
                depth += 1
            elif tok in _CLOSERS:
                depth = max(depth - 1, 0)
    return "\n".join(out).rstrip("\n") + "\n" if out else ""


def _rust_of(text: str):
    """The Rust a file compiles to, with line numbers removed; None if it
    does not compile."""
    from src import AgoIndex as ix
    from src.AgoCodeGenerator import generate
    from src.AgoParser import AgoParser, FailedParse
    from src.AgoSemanticChecker import AgoSemanticChecker

    prelude = ix.prelude()[0]
    if prelude and not prelude.endswith("\n"):
        prelude += "\n"
    source = prelude + text + "\n"
    semantics = AgoSemanticChecker()
    try:
        ast = AgoParser().parse(source, semantics=semantics)
    except (FailedParse, RecursionError):
        return None
    if semantics.errors:
        return ("errors", sorted(e.message for e in semantics.errors))
    try:
        rust = generate(ast, source_name="fmt.ago", prelude_lines=prelude.count("\n"))
    except Exception:
        return ("nogen",)
    rust = re.sub(r"/\*@\d+\*/", "", rust)
    rust = re.sub(r"ago_source\([^;]*;", "", rust)
    rust = re.sub(r"static __AGO_LINES[^\n]*", "", rust)
    return rust


class FormatError(Exception):
    pass


def format_checked(text: str) -> str:
    """Format, and make sure the result means the same as the input."""
    new = format_source(text)
    if new == text:
        return text
    before = _rust_of(text)
    if before is None:
        from src import AgoIndex as ix

        diags = ix.check(text)
        where = f"line {diags[0]['line']}: {diags[0]['message']}" if diags else "parse error"
        raise FormatError(f"cannot format a file that does not parse ({where})")
    if _rust_of(new) != before:
        raise FormatError("formatting would change what the program means; left unchanged "
                          "(please report this)")
    return new


def _files(paths: list[str]) -> list[Path]:
    out = []
    for p in paths or ["."]:
        path = Path(p)
        if path.is_dir():
            out.extend(sorted(f for f in path.rglob("*.ago")
                              if not any(part.startswith(".") for part in f.parts)))
        else:
            out.append(path)
    return out


def main(argv: list[str]) -> int:
    check = "--check" in argv
    to_stdout = "--stdout" in argv
    paths = [a for a in argv if not a.startswith("--")]
    if any(a in ("-h", "--help") for a in argv):
        print(__doc__.strip().split("\n\n")[1])
        return 0
    status = 0
    changed = 0
    for path in _files(paths):
        try:
            text = path.read_text()
        except OSError as e:
            print(f"error: {path}: {e.strerror}", file=sys.stderr)
            status = 1
            continue
        try:
            new = format_checked(text)
        except FormatError as e:
            print(f"error: {path}: {e}", file=sys.stderr)
            status = 1
            continue
        if to_stdout:
            sys.stdout.write(new)
            continue
        if new != text:
            changed += 1
            if check:
                print(f"would reformat {path}")
                status = 1
            else:
                path.write_text(new)
                print(f"formatted {path}")
    if not to_stdout and changed == 0 and status == 0:
        print("all files formatted" if check else "nothing to change")
    return status
