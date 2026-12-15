#!/usr/bin/env python3
"""Every valid Ago program must compile.

Collects Ago programs from everywhere they appear (the recorded parser corpus,
triple-quoted sources in test/*.py, test/resources, the benchmarks, and code
blocks in README.md and docs/), keeps those the checker accepts (`--check`
exits 0), builds each one, and reports any whose generated Rust fails to
compile, with the first rustc error.

    python3 bench/compile_all.py [-j JOBS] [--show N] [--extra DIR]
"""
import argparse
import ast
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MAIN = ROOT / "main.py"


def from_python_tests():
    for f in sorted((ROOT / "test").glob("test_*.py")):
        for node in ast.walk(ast.parse(f.read_text())):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                s = node.value
                if "\n" in s and (":=" in s or "des " in s or "dici" in s):
                    yield f"{f.name}", s


def from_markdown():
    for f in [ROOT / "README.md", *sorted((ROOT / "docs").glob("*.md"))]:
        for m in re.finditer(r"```(\w*)\n(.*?)```", f.read_text(), re.S):
            lang, body = m.group(1), m.group(2)
            if lang in ("", "go", "ago") and (":=" in body or "dici" in body):
                yield f.name, body


def programs(extra):
    seen = set()

    def add(origin, text):
        key = text.strip()
        if key and key not in seen:
            seen.add(key)
            out.append((origin, text))

    out: list = []
    for text, rule in json.loads((ROOT / "bench/parser_corpus.json").read_text()):
        if rule == "principio":
            add("corpus", text)
    for origin, text in from_python_tests():
        add(origin, text)
    for origin, text in from_markdown():
        add(origin, text)
    for p in sorted((ROOT / "test/resources").glob("*.ago")):
        add(p.name, p.read_text())
    for p in sorted((ROOT / "bench/programs").glob("*.ago")):
        add(p.name, p.read_text())
    for d in extra:
        for p in sorted(Path(d).glob("*.ago")):
            add(p.name, p.read_text())
    return out


def first_error(stderr: str) -> str:
    lines = stderr.splitlines()
    for i, ln in enumerate(lines):
        if ln.startswith("error") and "compilation failed" not in ln and "could not compile" not in ln:
            return " | ".join(x.strip() for x in lines[i:i + 3])
    return " | ".join(lines[-3:])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("-j", type=int, default=4)
    ap.add_argument("--show", type=int, default=50)
    ap.add_argument("--extra", nargs="*", default=[])
    ap.add_argument("--json", help="write failures to this file")
    a = ap.parse_args()
    progs = programs(a.extra)
    work = Path(tempfile.mkdtemp(prefix="ago-compile-all-"))

    def one(i):
        origin, text = progs[i]
        d = work / f"p{i}"
        d.mkdir()
        src = d / "prog.ago"
        src.write_text(text if text.endswith("\n") else text + "\n")
        env = dict(os.environ, XDG_CACHE_HOME=str(work / f"cache-{threading.get_ident()}"))
        r = subprocess.run([sys.executable, str(MAIN), str(src), "--check"],
                           capture_output=True, text=True, env=env)
        if r.returncode != 0:
            return "invalid", None
        r = subprocess.run([sys.executable, str(MAIN), str(src), "--emit=bin",
                            "-o", str(d / "bin"), "-q", "--verbose"],
                           capture_output=True, text=True, env=env)
        if r.returncode == 0:
            return "ok", None
        return "FAIL", (origin, text, first_error(r.stdout + r.stderr), str(src))

    counts: dict = {}
    fails = []
    with ThreadPoolExecutor(a.j) as ex:
        for kind, info in ex.map(one, range(len(progs))):
            counts[kind] = counts.get(kind, 0) + 1
            if info:
                fails.append(info)
    for origin, text, err, path in fails[: a.show]:
        print(f"--- {origin}: {path}\n{text.strip()[:500]}\n>>> {err}\n")
    if a.json:
        Path(a.json).write_text(json.dumps(fails, indent=1))
    print(f"{len(progs)} programs: {counts.get('invalid', 0)} rejected by the checker, "
          f"{counts.get('ok', 0)} valid and compile, {counts.get('FAIL', 0)} valid but FAIL to compile")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
