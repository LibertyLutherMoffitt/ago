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
* a single space between tokens where there were several

Strings and comments are never changed. Before a file is written the
formatter compiles both versions and compares the Rust they produce; if the
formatted file would mean anything different, the file is left alone and the
problem reported.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

_CODE_TOKEN = re.compile(r'"(?:\\.|[^"\\\n])*"?|#.*|\s+|:=|[^\s"#]')
_OPENERS = "{(["
_CLOSERS = "})]"


def _split_line(line: str) -> list[str]:
    return _CODE_TOKEN.findall(line)


def _format_code(tokens: list[str]) -> str:
    """Join one line's tokens with the spacing rules (strings/comments kept)."""
    out: list[str] = []
    for i, tok in enumerate(tokens):
        if tok.isspace():
            nxt = tokens[i + 1] if i + 1 < len(tokens) else ""
            prev = out[-1] if out else ""
            if not out or not nxt:
                continue
            if nxt.startswith("#"):
                out.append(tok)  # spacing before a trailing comment is the author's
            elif prev in ("(", "[") or nxt in (")", "]", ","):
                continue
            else:
                out.append(" ")
            continue
        if tok == ":=":
            if out and not out[-1].isspace():
                out.append(" ")
            out.append(":=")
            nxt = tokens[i + 1] if i + 1 < len(tokens) else ""
            if nxt and not nxt.isspace():
                out.append(" ")
            continue
        out.append(tok)
        if tok == ",":
            nxt = tokens[i + 1] if i + 1 < len(tokens) else ""
            if nxt and not nxt.isspace():
                out.append(" ")
    return "".join(out).rstrip()


def format_source(text: str) -> str:
    lines = text.replace("\r\n", "\n").split("\n")
    out: list[str] = []
    depth = 0
    blank_run = 0
    for raw in lines:
        tokens = _split_line(raw.strip())
        if not tokens:
            blank_run += 1
            continue
        code = _format_code(tokens)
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
