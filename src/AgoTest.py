"""``ago test``: run the test functions in .ago files.

    ago test [PATH...] [-k TEXT] [-j N]

A test is a top-level function with no parameters whose name starts with
``test``, for example ``des test_additioi() { ... }``. Each test is built as
its own program from the file's functions (top-level statements are left
out) and passes if it runs to the end. A test whose name ends in ``-am``
also has to return ``verum``.

Inside a test, ``affirmi(condam, nuntiumes)`` fails unless the condition is
true, and ``aequalitasi(habitium, exspectatium)`` fails unless the two values
are equal; any runtime error fails the test too. A failing test's output is
shown, with errors pointing at lines in the original file.
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from src import AgoIndex as ix

MAIN = Path(__file__).resolve().parent.parent / "main.py"


def find_tests(text: str) -> tuple[list[str], list[str]]:
    """(tests, skipped): test function names, and those that take parameters."""
    index = ix.build(text)
    tests, skipped = [], []
    for fn in index.functions.values():
        if fn.name.startswith("test"):
            (skipped if fn.params else tests).append(fn.name)
    return tests, skipped


def test_program(text: str, test: str) -> str:
    """The file's functions (and imports) followed by a call of ``test``.

    Lines that are not part of a function are blanked, not removed, so
    line numbers in errors are the file's own."""
    index = ix.build(text)
    lines = text.split("\n")
    keep = set()
    for fn in index.functions.values():
        keep.update(range(fn.line, max(fn.end_line, fn.line) + 1))
    for n, line in enumerate(lines):
        if line.lstrip().startswith(("inporto", "#")):
            keep.add(n)
    body = [line if n in keep else "" for n, line in enumerate(lines)]
    if ix.split_name(test)[1] == "am":
        call = f'affirmi({test}(), "{test} returned falsus")'
    else:
        call = f"{test}()"
    return "\n".join(body) + "\n" + call + "\n"


def run_one(path: Path, text: str, test: str, workdir: Path) -> tuple[bool, str, float]:
    t0 = time.time()
    # same file name, so messages name the user's file
    sub = workdir / test
    sub.mkdir(parents=True, exist_ok=True)
    prog = sub / path.name
    prog.write_text(test_program(text, test))
    try:
        res = subprocess.run(
            [sys.executable, str(MAIN), str(prog), "--quiet", "--no-color"],
            capture_output=True, text=True, timeout=300, cwd=path.parent,
        )
    except subprocess.TimeoutExpired:
        return False, "timed out after 300 s", time.time() - t0
    out = (res.stdout + res.stderr).replace(str(prog), str(path))
    # the call of the test is appended after the file's last line
    call_line = len(text.split("\n")) + 1
    out = "\n".join(l for l in out.split("\n")
                    if not l.strip().endswith(f"{path.name}:{call_line}"))
    return res.returncode == 0, out, time.time() - t0


def _files(paths: list[str]) -> list[Path]:
    out = []
    for p in paths or ["."]:
        path = Path(p)
        if path.is_dir():
            out.extend(sorted(f for f in path.rglob("*.ago")
                              if not any(part.startswith(".") for part in f.parts)))
        elif path.exists():
            out.append(path)
        else:
            print(f"error: {p}: no such file", file=sys.stderr)
    return out


def main(argv: list[str]) -> int:
    paths: list[str] = []
    keyword = None
    jobs = 4
    it = iter(argv)
    for a in it:
        if a in ("-h", "--help"):
            print(__doc__.strip())
            return 0
        if a == "-k":
            keyword = next(it, "")
        elif a == "-j":
            jobs = max(int(next(it, "4")), 1)
        else:
            paths.append(a)

    work = []
    broken = 0
    for path in _files(paths):
        text = path.read_text()
        tests, skipped = find_tests(text)
        if not tests:
            continue
        errors = ix.check(text)
        if errors:
            broken += 1
            print(f"FAIL {path}: does not compile, so its tests were not run")
            for e in errors:
                print(f"     {path}:{e['line']}:{e['col']}: {e['message']}")
            continue
        for name in skipped:
            print(f"skip {path}::{name} (tests cannot take parameters)")
        for name in tests:
            if keyword is None or keyword in name:
                work.append((path, text, name))
    if not work and broken:
        return 1
    if not work:
        print("no tests found (a test is a function named test... with no parameters)")
        return 0

    failed = 0
    t0 = time.time()
    with tempfile.TemporaryDirectory(prefix="ago-test-") as tmp:
        with ThreadPoolExecutor(jobs) as pool:
            futures = [(p, n, pool.submit(run_one, p, t, n, Path(tmp) / str(i)))
                       for i, (p, t, n) in enumerate(work)]
            for path, name, fut in futures:
                ok, out, secs = fut.result()
                print(f"{'ok  ' if ok else 'FAIL'} {path}::{name} ({secs:.2f}s)")
                if not ok:
                    failed += 1
                    for line in out.rstrip().split("\n"):
                        print("     " + line)
    passed = len(work) - failed
    print(f"\n{passed} passed, {failed} failed in {time.time() - t0:.2f}s"
          + (f"; {broken} file(s) did not compile" if broken else ""))
    return 1 if failed or broken else 0
