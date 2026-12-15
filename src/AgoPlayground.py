"""``ago playground``: build the browser playground.

    ago playground [-o DIR]              write the site into DIR (default: ago-playground)
    ago playground [-o DIR] --serve [PORT]   ...and serve it on http://localhost:PORT

The playground is a static page. Pyodide (Python compiled to WebAssembly,
loaded from a CDN) runs this compiler's own parser, checker and code
generator in the browser, so it shows the same errors (with their codes and
suggestions) and the Rust the compiler would build. It does not run
programs: that needs rustc. Host the folder anywhere static files are served.

``web_compile`` and ``web_format`` below are what the page calls.
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PAGE = ROOT / "playground" / "index.html"

# compiler modules the page loads into Pyodide
MODULES = [
    "__init__.py", "AgoParser.py", "AgoSymbolTable.py", "AgoSemanticChecker.py",
    "AgoFastPath.py", "AgoCodeGenerator.py", "AgoIndex.py", "AgoExplain.py",
    "AgoFormat.py", "AgoPlayground.py",
]


def web_compile(text: str) -> str:
    """Check ``text`` and generate Rust; JSON for the page."""
    from src import AgoIndex as ix
    from src.AgoExplain import code_for, suggest

    diags = []
    for d in ix.check(text):
        hint = suggest(d["message"], text)
        diags.append({
            "line": d["line"], "col": d["col"],
            "message": d["message"] + (f" ({hint})" if hint else ""),
            "code": code_for(d["message"]),
        })
    rust = None
    if not diags:
        from src.AgoCodeGenerator import generate
        from src.AgoParser import AgoParser
        from src.AgoSemanticChecker import AgoSemanticChecker

        prelude = ix.prelude()[0]
        if prelude and not prelude.endswith("\n"):
            prelude += "\n"
        ast = AgoParser().parse(prelude + text + "\n", semantics=AgoSemanticChecker())
        try:
            rust = generate(ast, source_name="playground.ago",
                            prelude_lines=prelude.count("\n"))
        except Exception as e:  # report, don't break the page
            diags.append({"line": 1, "col": 1, "code": None,
                          "message": f"internal error while generating Rust: {e}"})
    return json.dumps({"diagnostics": diags, "rust": rust})


def web_format(text: str) -> str:
    from src.AgoFormat import FormatError, format_checked

    try:
        return json.dumps({"text": format_checked(text)})
    except FormatError as e:
        return json.dumps({"error": str(e)})


def web_explain(code: str) -> str:
    from src.AgoExplain import ERRORS

    for c, _, title, text in ERRORS:
        if c == code:
            return json.dumps({"title": f"{c}: {title}", "text": text.strip()})
    return json.dumps(None)


def build(out: Path) -> Path:
    out.mkdir(parents=True, exist_ok=True)
    files = []
    for name in MODULES:
        dst = out / "py" / "src" / name
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / "src" / name, dst)
        files.append(f"src/{name}")
    prelude = out / "py" / "stdlib" / "prelude.ago"
    prelude.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(ROOT / "stdlib" / "prelude.ago", prelude)
    files.append("stdlib/prelude.ago")
    (out / "py" / "files.json").write_text(json.dumps(files))
    shutil.copyfile(PAGE, out / "index.html")
    logo = ROOT / "vscode_ext" / "images" / "ago.svg"
    if logo.exists():
        shutil.copyfile(logo, out / "ago.svg")
    return out


def main(argv: list[str]) -> int:
    out = Path("ago-playground")
    port = None
    it = iter(argv)
    for a in it:
        if a in ("-h", "--help"):
            print(__doc__.strip().split("\n\n")[0])
            return 0
        if a in ("-o", "--out"):
            out = Path(next(it, "ago-playground"))
        elif a == "--serve":
            port = 8000
        elif port is not None and a.isdigit():
            port = int(a)
    build(out)
    print(f"playground written to {out}/")
    if port is None:
        print(f"serve it with: ago playground -o {out} --serve")
        return 0
    import functools
    import http.server

    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(out))
    with http.server.ThreadingHTTPServer(("127.0.0.1", port), handler) as httpd:
        print(f"serving on http://localhost:{port}/ (Ctrl+C to stop)")
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            print()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
