#!/usr/bin/env python3
"""Differential test for native typed locals.

For every whole program in bench/parser_corpus.json (plus the benchmark
programs), generate Rust with native locals on and off (AGO_NO_NATIVE=1).
Where the two differ, build and run both and require identical stdout,
exit status and panic message.

    python3 bench/ab_native.py [-j JOBS]
"""
import argparse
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
PANIC_LOC = re.compile(r"panicked at [^\n]*\n")
THREAD_ID = re.compile(r"thread '([^']*)' \(\d+\)")


def programs():
    seen = set()
    for text, rule in json.loads((ROOT / "bench/parser_corpus.json").read_text()):
        if rule == "principio" and text not in seen:
            seen.add(text)
            yield text
    for p in sorted((ROOT / "bench/programs").glob("*.ago")):
        yield p.read_text()


def env_for(native: bool, cache: Path) -> dict:
    env = dict(os.environ, XDG_CACHE_HOME=str(cache))
    env["AGO_NO_NATIVE"] = "0" if native else "1"
    return env


def emit(src: Path, native: bool, cache: Path) -> str | None:
    r = subprocess.run([sys.executable, str(MAIN), str(src), "--emit=rust", "-q"],
                       capture_output=True, text=True, env=env_for(native, cache))
    return r.stdout if r.returncode == 0 else None


def run(src: Path, native: bool, cache: Path, exe: Path):
    r = subprocess.run([sys.executable, str(MAIN), str(src), "--emit=bin", "-o", str(exe), "-q"],
                       capture_output=True, text=True, env=env_for(native, cache))
    if r.returncode != 0:
        return ("build-failed", r.stderr[-2000:])
    try:
        p = subprocess.run([str(exe)], capture_output=True, text=True, timeout=20,
                           stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return ("timeout",)
    err = THREAD_ID.sub(r"thread '\1'", PANIC_LOC.sub("panicked\n", p.stderr))
    return (p.returncode, p.stdout, err)


def check(i: int, text: str, work: Path):
    d = work / f"p{i}"
    d.mkdir()
    src = d / "prog.ago"
    src.write_text(text)
    # One cargo build dir per worker thread: builds never share a directory.
    cache = work / f"cache-{threading.get_ident()}"
    a, b = emit(src, False, cache), emit(src, True, cache)
    if a is None or a == b:
        return "same", None
    ra = run(src, False, cache, d / "off")
    rb = run(src, True, cache, d / "on")
    if ra == rb:
        return "checked", None
    if ra[0] == rb[0] == "build-failed":
        # Invalid in both modes (a pre-existing generator limitation).
        return "both-fail", None
    return "DIFF", (text, ra, rb)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("-j", type=int, default=4)
    args = ap.parse_args()
    progs = list(programs())
    work = Path(tempfile.mkdtemp(prefix="ago-ab-native-"))
    counts: dict[str, int] = {}
    diffs = []
    with ThreadPoolExecutor(args.j) as ex:
        for kind, info in ex.map(lambda t: check(t[0], t[1], work), enumerate(progs)):
            counts[kind] = counts.get(kind, 0) + 1
            if info:
                diffs.append(info)
    for text, ra, rb in diffs[:10]:
        print("--- DIFF\n" + text[:800])
        print("off:", ra)
        print("on: ", rb)
    print(f"{len(progs)} programs: {counts.get('same', 0)} identical Rust, "
          f"{counts.get('checked', 0)} differ in Rust but behave identically, "
          f"{counts.get('both-fail', 0)} fail to build either way, "
          f"{counts.get('DIFF', 0)} behave differently")
    return 1 if diffs else 0


if __name__ == "__main__":
    sys.exit(main())
