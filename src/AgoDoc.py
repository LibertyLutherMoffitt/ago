"""``ago doc``: reference pages from the comments above functions.

    ago doc                      the standard library (builtins and the prelude)
    ago doc FILE...              the functions in these files
    ago doc ... -o DIR           write one page per file (and index) into DIR
    ago doc ... --html           HTML instead of Markdown

The ``#`` comment lines directly above a ``des`` are its documentation.
Parameter and return types come from the names' endings. Functions whose
name starts with ``_`` are internal and left out.
"""

from __future__ import annotations

import html
import re
import sys
from pathlib import Path

from src import AgoIndex as ix

_TYPE_LINE = re.compile(r"^Name ends in .*$", re.MULTILINE)


def _clean_doc(fn: ix.Function) -> str:
    doc = fn.doc
    # "powa - returns xa to the na power" -> "Returns xa to the na power"
    m = re.match(rf"^{re.escape(fn.name)}\s*[-:]\s*", doc)
    if m:
        doc = doc[m.end():]
        doc = doc[:1].upper() + doc[1:]
    doc = _TYPE_LINE.sub("", doc)  # the ending already says this
    return "\n".join(line for line in doc.split("\n")).strip()


def _summary(doc: str) -> str:
    """The first sentence of a doc comment, on one line."""
    lines = [l.strip() for l in doc.split("\n") if l.strip()]
    if not lines:
        return ""
    # a line that starts with a capital begins a new thought
    taken = [lines[0]]
    for line in lines[1:]:
        if line[0].isupper() or taken[-1].endswith((".", "!", "?")):
            break
        taken.append(line)
    flat = " ".join(taken)
    m = re.match(r"^(.+?[.!?])(\s|$)", flat)
    first = m.group(1) if m else flat
    return first if len(first) <= 100 else first[:97].rstrip() + "..."


def _type(name: str) -> str:
    return ix.type_of(name) or "?"


def function_markdown(fn: ix.Function) -> str:
    out = [f"### `{fn.name}`", "", f"```ago\n{fn.signature}\n```", ""]
    doc = _clean_doc(fn)
    if doc:
        # comment lines are prose: keep their line breaks
        out += [doc.replace("\n", "  \n"), ""]
    if fn.params:
        out.append("| Parameter | Type |")
        out.append("|---|---|")
        out += [f"| `{p}` | {_type(p)} |" for p in fn.params]
        out.append("")
    out.append(f"**Returns** {_type(fn.name)}" + (" (nothing)" if _type(fn.name) == "null" else ""))
    out.append("")
    return "\n".join(out)


def file_markdown(title: str, text: str, intro: str = "") -> str:
    index = ix.build(text)
    fns = sorted((f for f in index.functions.values() if not f.name.startswith("_")),
                 key=lambda f: f.name)
    out = [f"# {title}", ""]
    if intro:
        out += [intro, ""]
    if not fns:
        out += ["No documented functions.", ""]
        return "\n".join(out)
    out += ["| Function | Returns | |", "|---|---|---|"]
    for fn in fns:
        first = _summary(_clean_doc(fn))
        out.append(f"| [`{fn.name}`](#{fn.name.lower()}) | {_type(fn.name)} | {first} |")
    out.append("")
    out += [function_markdown(fn) for fn in fns]
    return "\n".join(out)


def stdlib_markdown() -> str:
    out = ["# Ago standard library", "",
           "Every program can call these. The type of a parameter or result is "
           "given by its name's ending; call a function through another ending "
           "to convert its result (`powes(2, 3)` is the string \"8\").", "",
           "## Builtins", "", "| Function | |", "|---|---|"]
    for name, (sig, desc) in sorted(ix.BUILTINS.items()):
        out.append(f"| `{sig}` | {desc} |")
    out.append("")
    prelude = file_markdown("Prelude", ix.prelude()[0],
                            "Written in Ago, in `stdlib/prelude.ago`.")
    return "\n".join(out) + "\n" + prelude.replace("# Prelude", "## Prelude", 1).replace(
        "\n### ", "\n#### ").replace("\n# ", "\n## ")


def to_html(title: str, md: str) -> str:
    """A small Markdown-to-HTML conversion for the subset ``ago doc`` writes."""
    lines = md.split("\n")
    out = []
    i = 0

    def inline(s: str) -> str:
        s = html.escape(s)
        s = re.sub(r"`([^`]+)`", r"<code>\1</code>", s)
        s = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", s)
        s = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r'<a href="\2">\1</a>', s)
        return s.replace("  \n", "<br>")

    while i < len(lines):
        line = lines[i]
        if line.startswith("```"):
            j = i + 1
            while j < len(lines) and not lines[j].startswith("```"):
                j += 1
            out.append("<pre><code>" + html.escape("\n".join(lines[i + 1:j])) + "</code></pre>")
            i = j + 1
            continue
        m = re.match(r"^(#+) (.*)$", line)
        if m:
            level = len(m.group(1))
            text = m.group(2)
            anchor = re.sub(r"[^a-z0-9_]", "", text.lower())
            out.append(f'<h{level} id="{anchor}">{inline(text)}</h{level}>')
        elif line.startswith("|"):
            rows = []
            while i < len(lines) and lines[i].startswith("|"):
                if not re.match(r"^\|[-|]+\|$", lines[i]):
                    rows.append([c.strip() for c in lines[i].strip("|").split("|")])
                i += 1
            out.append("<table>")
            for r, row in enumerate(rows):
                tag = "th" if r == 0 else "td"
                out.append("<tr>" + "".join(f"<{tag}>{inline(c)}</{tag}>" for c in row) + "</tr>")
            out.append("</table>")
            continue
        elif line.strip():
            para = [line]
            while i + 1 < len(lines) and lines[i + 1].strip() and not re.match(
                    r"^(#|\||```)", lines[i + 1]):
                i += 1
                para.append(lines[i])
            out.append("<p>" + inline("\n".join(para)) + "</p>")
        i += 1
    body = "\n".join(out)
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>{html.escape(title)}</title>
<style>
body {{ font: 16px/1.5 system-ui, sans-serif; max-width: 860px; margin: 2em auto; padding: 0 1em; color: #222; }}
h1, h2 {{ color: #8f1620; }} code {{ background: #f4efe6; padding: 0 .2em; border-radius: 3px; }}
pre {{ background: #f4efe6; padding: .6em .8em; border-left: 3px solid #c9a227; overflow-x: auto; }}
table {{ border-collapse: collapse; }} td, th {{ border: 1px solid #ddd; padding: .2em .6em; text-align: left; }}
</style></head><body>
{body}
</body></html>
"""


def main(argv: list[str]) -> int:
    out_dir = None
    as_html = False
    files: list[str] = []
    it = iter(argv)
    for a in it:
        if a in ("-h", "--help"):
            print(__doc__.strip())
            return 0
        if a in ("-o", "--out"):
            out_dir = Path(next(it, "docs"))
        elif a == "--html":
            as_html = True
        else:
            files.append(a)

    pages: list[tuple[str, str, str]] = []  # (file stem, title, markdown)
    if not files:
        pages.append(("stdlib", "Ago standard library", stdlib_markdown()))
    for f in files:
        path = Path(f)
        try:
            text = path.read_text()
        except OSError as e:
            print(f"error: {f}: {e.strerror}", file=sys.stderr)
            return 1
        pages.append((path.stem, path.name, file_markdown(path.name, text)))

    ext = ".html" if as_html else ".md"
    render = (lambda t, md: to_html(t, md)) if as_html else (lambda t, md: md)
    if out_dir is None:
        for _, title, md in pages:
            sys.stdout.write(render(title, md))
        return 0
    out_dir.mkdir(parents=True, exist_ok=True)
    for stem, title, md in pages:
        (out_dir / (stem + ext)).write_text(render(title, md))
    if len(pages) > 1:
        links = "\n".join(f"- [{title}]({stem}{ext})" for stem, title, _ in pages)
        (out_dir / ("index" + ext)).write_text(render("Ago reference", f"# Reference\n\n{links}\n"))
    print(f"wrote {len(pages)} page(s) to {out_dir}")
    return 0
