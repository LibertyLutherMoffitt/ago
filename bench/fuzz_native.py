#!/usr/bin/env python3
"""Fuzz native typed locals: random int/float/bool programs, run with native
locals on and off (AGO_NO_NATIVE=1), outputs must match exactly.

    python3 bench/fuzz_native.py [-n PROGRAMS] [--seed S] [-j JOBS]
"""
import argparse
import os
import random
import subprocess
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INTS = ["ia", "ja", "ka"]
FLOATS = ["xae", "yae"]
BOOLS = ["pam", "qam"]


class Gen:
    def __init__(self, rng: random.Random):
        self.r = rng

    def int_lit(self):
        return str(self.r.randint(-20, 20))

    def float_lit(self):
        return self.r.choice(["0.5", "1.25", "2.0", "3.75", "0.1", "10.0", "0.0"])

    def int_expr(self, d=0):
        r = self.r
        if d > 2 or r.random() < 0.35:
            return r.choice(INTS) if r.random() < 0.6 else self.int_lit()
        op = r.choice(["+", "-", "*", "/", "%"])
        if op in "/%":
            # mostly literal divisors; sometimes a variable, which may be zero,
            # so panics (and whether they happen) are compared too
            div = r.choice(INTS) if r.random() < 0.15 else r.choice(["2", "3", "7", "-4"])
            return f"({self.int_expr(d + 1)} {op} {div})"
        return f"({self.int_expr(d + 1)} {op} {self.int_expr(d + 1)})"

    def float_expr(self, d=0):
        r = self.r
        if d > 2 or r.random() < 0.35:
            c = r.random()
            if c < 0.5:
                return r.choice(FLOATS)
            return self.float_lit() if c < 0.8 else r.choice(INTS)
        op = r.choice(["+", "-", "*", "/", "%"])
        a = self.float_expr(d + 1)
        b = self.float_expr(d + 1) if r.random() < 0.7 else self.int_expr(d + 1)
        if r.random() < 0.5:
            a, b = b, a
        return f"({a} {op} {b})"

    def num_expr(self, d=0):
        return self.int_expr(d) if self.r.random() < 0.5 else self.float_expr(d)

    def bool_expr(self, d=0):
        r = self.r
        c = r.random()
        if d > 1 or c < 0.2:
            return r.choice(BOOLS + ["verum", "falsus"])
        if c < 0.6:
            return f"({self.num_expr(1)} {r.choice(['<', '<=', '>', '>=', '=='])} {self.num_expr(1)})"
        if c < 0.75:
            return f"non {self.bool_expr(d + 1)}"
        return f"({self.bool_expr(d + 1)} {r.choice(['et', 'vel'])} {self.bool_expr(d + 1)})"

    def assign(self):
        r = self.r
        c = r.random()
        if c < 0.4:
            return f"{r.choice(INTS)} = {self.int_expr()}"
        if c < 0.75:
            return f"{r.choice(FLOATS)} = {self.float_expr()}"
        return f"{r.choice(BOOLS)} = {self.bool_expr()}"

    def show(self):
        names = INTS + FLOATS + BOOLS
        return "\n".join(f"dici({n[:-1] if n.endswith('a') else n[:-2]}es)" for n in names)

    def program(self, steps=25):
        lines = [f"{n} := {self.int_lit()}" for n in INTS]
        lines += [f"{n} := {self.float_lit()}" for n in FLOATS]
        # (bools start from comparisons: a bool_expr could name an undeclared bool)
        lines += [f"{n} := ({self.num_expr(1)} < {self.num_expr(1)})" for n in BOOLS]
        for _ in range(steps):
            c = self.r.random()
            if c < 0.6:
                lines.append(self.assign())
            elif c < 0.8:
                lines.append(f"si {self.bool_expr()} {{\n    {self.assign()}\n}} aluid {{\n    {self.assign()}\n}}")
            else:
                lines.append(f"pro na in 0.<{self.r.randint(1, 4)} {{\n    {self.assign()}\n}}")
            lines.append(self.show())
        return "\n".join(lines) + "\n"


def run(src: Path, native: bool, cache: Path, exe: Path):
    env = dict(os.environ, XDG_CACHE_HOME=str(cache), AGO_NO_NATIVE="0" if native else "1")
    r = subprocess.run([sys.executable, str(ROOT / "main.py"), str(src), "--emit=bin",
                        "-o", str(exe), "-q"], capture_output=True, text=True, env=env)
    if r.returncode != 0:
        return ("build-failed", r.stdout[-1500:] + r.stderr[-1500:])
    p = subprocess.run([str(exe)], capture_output=True, text=True, timeout=20)
    # stdout + exit status + the panic message (without its source location)
    err = [ln for ln in p.stderr.splitlines() if ln and not ln.startswith(("thread ", "note:"))]
    return (p.returncode, p.stdout, err)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("-n", type=int, default=40)
    ap.add_argument("--seed", type=int, default=2026)
    ap.add_argument("-j", type=int, default=4)
    a = ap.parse_args()
    work = Path(tempfile.mkdtemp(prefix="ago-fuzz-native-"))

    def one(i):
        text = Gen(random.Random(a.seed * 1000 + i)).program()
        d = work / f"p{i}"
        d.mkdir()
        src = d / "prog.ago"
        src.write_text(text)
        cache = work / f"cache-{threading.get_ident()}"
        off = run(src, False, cache, d / "off")
        on = run(src, True, cache, d / "on")
        return text, off, on

    bad = skipped = 0
    with ThreadPoolExecutor(a.j) as ex:
        for text, off, on in ex.map(one, range(a.n)):
            if off[0] == "build-failed":
                skipped += 1  # program the checker/generator rejects either way
                if on[0] != "build-failed":
                    bad += 1
                    print("--- builds only with native locals\n", text[:1500], off[1])
                continue
            if off != on:
                bad += 1
                if bad <= 3:
                    print("--- MISMATCH\n" + text[:3000])
                    print("off:", off[0], off[1][-600:])
                    print("on: ", on[0], on[1][-600:])
    print(f"{a.n} programs: {a.n - skipped - bad} identical, {skipped} rejected either way, {bad} mismatches")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
