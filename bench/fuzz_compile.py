#!/usr/bin/env python3
"""Compile fuzzer: every program the checker accepts must compile.

Generates random programs over the whole language (functions, lambdas,
lists, structs, strings, casts by ending, method calls, prelude functions,
control flow, ...), keeps those `ago --check` accepts, and builds them.
A valid program whose generated Rust does not compile is a bug.

    python3 bench/fuzz_compile.py [-n PROGRAMS] [--seed S] [-j JOBS] [--keep DIR]

Programs are only compiled, not run, so they need not terminate or avoid
runtime errors.
"""
import argparse
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

SCALAR = {"int": "a", "float": "ae", "bool": "am", "str": "es"}
LISTS = {"intlist": "aem", "floatlist": "arum", "boollist": "as", "strlist": "erum", "anylist": "uum"}
OTHER = {"struct": "u", "any": "ium", "range": "e", "func": "o", "null": "i"}
ENDING = {**SCALAR, **LISTS, **OTHER}
ELEM = {"intlist": "int", "floatlist": "float", "boollist": "bool", "strlist": "str", "anylist": "any"}


class Scope:
    def __init__(self, parent=None):
        self.parent = parent
        self.vars: list[tuple[str, str]] = []  # (name, type)

    def all(self):
        s, out = self, []
        while s:
            out.extend(s.vars)
            s = s.parent
        return out


class Gen:
    def __init__(self, rng: random.Random):
        self.r = rng
        self.n = 0
        self.funcs: list[tuple[str, str, list[str]]] = []  # name, return type, param types
        self.scope = Scope()
        self.in_loop = 0
        self.in_func = None  # return type
        self.out: list[str] = []
        self.ind = 0

    # -- names ---------------------------------------------------------------
    def stem(self):
        # consonant-only stems never merge with a type ending
        self.n += 1
        return "k" + format(self.n, "b").replace("0", "x").replace("1", "z")

    def declare(self, typ):
        name = self.stem() + ENDING[typ]
        self.scope.vars.append((name, typ))
        return name

    def vars_of(self, typ):
        return [n for n, t in self.scope.all() if t == typ]

    def any_var(self, types, assignable=False):
        vs = [(n, t) for n, t in self.scope.all() if t in types and not (assignable and n == "id")]
        return self.r.choice(vs) if vs else (None, None)

    # -- expressions ----------------------------------------------------------
    def lit(self, typ, d=2):
        r = self.r
        sub = d + 1
        if typ == "int":
            return r.choice([str(r.randint(-5, 50)), "I", "IV", "X", "XLII", "0"])
        if typ == "float":
            return r.choice(["0.5", "1.0", "3.25", ".5", "2.5", "-1.5"])
        if typ == "bool":
            return r.choice(["verum", "falsus"])
        if typ == "str":
            return r.choice(['"a"', '"hello"', '""', '"x y"', '"3"', '"line\\n"'])
        if typ in LISTS:
            et = ELEM[typ]
            k = r.randint(0, 3) if d < 4 else 0
            if et == "any":
                kinds = ["int", "str", "float", "bool", "intlist", "anylist", "struct"]
                return "[" + ", ".join(self.expr(r.choice(kinds), sub) for _ in range(k)) + "]"
            return "[" + ", ".join(self.expr(et, sub) for _ in range(k)) + "]"
        if typ == "struct":
            fields = []
            for _ in range(r.randint(1, 3)):
                t = r.choice(list(SCALAR))
                key = f'"{self.stem()}{SCALAR[t]}"' if r.random() < 0.7 else f"{self.stem()}{SCALAR[t]}"
                fields.append(f"{key}: {self.wrap(self.expr(t, sub))}")
            return "{" + ", ".join(fields) + "}"
        if typ == "range":
            return f"{self.sub('int', sub)}{r.choice(['..', '.<'])}{self.sub('int', sub)}"
        if typ == "any":
            return self.expr(r.choice(["int", "str", "float", "bool", "intlist"]), sub)
        if typ == "func":
            return self.lambda_expr(d=sub)
        if typ == "anylist" and False:
            pass
        return "inanis"

    def cast_ref(self, typ):
        """A variable of another type referenced with this type's ending."""
        if typ not in SCALAR:
            return None
        n, t = self.any_var([t for t in SCALAR if t != typ])
        if not n:
            return None
        stem = n[: -len(ENDING[t])]
        return stem + ENDING[typ]

    def call(self, typ, d):
        cands = [f for f in self.funcs if f[1] == typ]
        if not cands:
            return None
        name, _, params = self.r.choice(cands)
        args = [self.expr(p, d + 1) for p in params]
        if args and self.r.random() < 0.3:
            return f"{self.wrap(args[0])}.{name}({', '.join(args[1:])})"
        return f"{name}({', '.join(args)})"

    def wrap(self, e):
        if e in ("verum", "falsus", "inanis", "id") or re.fullmatch(r"[IVXLCDM]+", e):
            return f"({e})"
        return e if re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*|\d+|\"[^\"]*\"", e) else f"({e})"

    def sub(self, typ, d):
        return self.wrap(self.expr(typ, d))

    def expr(self, typ, d=0):
        r = self.r
        opts = []
        vs = self.vars_of(typ)
        if vs:
            opts += [lambda: r.choice(vs)] * 4
        opts += [lambda: self.lit(typ, d)] * 2
        if d < 3:
            c = self.cast_ref(typ)
            if c:
                opts.append(lambda: c)
            cl = self.call(typ, d)
            if cl:
                opts.append(lambda: cl)
            if typ in ("int", "float"):
                opts += [lambda: f"{self.sub(typ, d + 1)} {r.choice(['+', '-', '*', '/', '%'])} {self.sub(r.choice(['int', typ]), d + 1)}"] * 3
                opts.append(lambda: f"-{self.wrap(self.expr(typ, d + 1))}")
            if typ == "int":
                opts.append(lambda: f"{self.sub('int', d + 1)} {r.choice(['&', '|', '^'])} {self.sub('int', d + 1)}")
                lv = self.vars_of("intlist") + self.vars_of("anylist")
                if lv:
                    opts.append(lambda lv=lv: f"{r.choice(lv)}[{self.expr('int', d + 1)}]")
            if typ == "bool":
                opts += [lambda t=t: f"{self.sub(t, d + 1)} {r.choice(['<', '<=', '>', '>=', '==', '!=', 'est'])} {self.sub(t, d + 1)}"
                         for t in ("int", "float")]
                opts.append(lambda: f"{self.sub('bool', d + 1)} {r.choice(['et', 'vel'])} {self.sub('bool', d + 1)}")
                opts.append(lambda: f"non {self.wrap(self.expr('bool', d + 1))}")
                opts.append(lambda: f"{self.sub('int', d + 1)} in {self.wrap(self.expr('intlist', d + 1))}")
                opts.append(lambda: f"{self.sub('str', d + 1)} in {self.wrap(self.expr('str', d + 1))}")
            if typ == "str":
                opts += [lambda: f"{self.sub('str', d + 1)} + {self.sub(r.choice(['str', 'int']), d + 1)}"] * 2
                opts.append(lambda: f"{self.wrap(self.expr(r.choice(['int', 'float', 'bool', 'intlist']), d + 1))}.es()")
                stv = self.vars_of("str")
                if stv:
                    opts.append(lambda stv=stv: f"{r.choice(stv)}[{self.expr('int', d + 1)}]")
                sv = self.vars_of("strlist")
                if sv:
                    opts.append(lambda sv=sv: f"{r.choice(sv)}[{self.expr('int', d + 1)}]")
                opts.append(lambda: f"spoliares({self.expr('str', d + 1)})")
                opts.append(lambda: f"{self.expr('strlist', d + 1)}.iunges({self.expr('str', d + 1)})")
            if typ in LISTS:
                opts.append(lambda: f"{self.wrap(self.expr(typ, d + 1))}[{self.sub('int', d + 1)} .< {self.sub('int', d + 1)}]")
                opts.append(lambda: f"appenduum({self.expr(typ, d + 1)}, {self.expr(ELEM[typ] if ELEM[typ] != 'any' else 'int', d + 1)})")
                opts.append(lambda: f"{self.wrap(self.expr(typ, d + 1))}.liquum({self.lambda_expr('bool', d + 1)})")
                opts.append(lambda: f"vicissuum({self.expr(typ, d + 1)})")
                if typ in ("intlist", "floatlist"):
                    opts.append(lambda: f"{self.wrap(self.expr(typ, d + 1))}.celerorduum(des {{ redeo id }})")
                    opts.append(lambda: f"{self.wrap(self.expr(typ, d + 1))}.mutatuum({self.lambda_expr(ELEM[typ], d + 1)})")
            if typ == "intlist":
                opts.append(lambda: f"({self.sub('int', d + 1)}..{self.sub('int', d + 1)}).aem()")
            if typ == "any":
                opts.append(lambda: f"{self.expr('intlist', d + 1)}.plicium(des (aium, bium) {{ redeo aium + bium }})")
                opts.append(lambda: f"{self.expr('intlist', d + 1)}.invena({self.expr('int', d + 1)})")
                opts.append(lambda: f"sumium({self.expr('intlist', d + 1)})")
                lv = self.vars_of("anylist")
                if lv:
                    opts.append(lambda lv=lv: f"{r.choice(lv)}[{self.expr('int', d + 1)}]")
                sv = self.vars_of("struct")
                if sv:
                    opts.append(lambda sv=sv: f"{r.choice(sv)}[{self.expr('str', d + 1)}]")
            if typ in SCALAR:
                sv = self.vars_of("struct")
                if sv:
                    opts.append(lambda sv=sv: f"{r.choice(sv)}.{self.stem()}{SCALAR[typ]}")
                opts.append(lambda: f"{self.sub('bool', d + 1)} ? {self.sub(typ, d + 1)} : {self.sub(typ, d + 1)}")
                opts.append(lambda: f"{self.sub(typ, d + 1)} ?: {self.sub(typ, d + 1)}")
            if typ == "func":
                fv = self.vars_of("func")
                if fv:
                    opts.append(lambda: r.choice(fv))
        return r.choice(opts)()

    def lambda_expr(self, ret=None, d=2):
        r = self.r
        ret = ret or r.choice(["int", "str", "bool"])
        outer = self.scope
        self.scope = Scope(outer)
        if r.random() < 0.5:
            pt = r.choice(["int", "str", "float"])
            p = self.declare(pt)
            head = f"des ({p})"
        else:
            self.scope.vars.append(("id", "any"))
            head = "des"
        if d <= 3 and r.random() < 0.35:
            # multi-statement body: may assign to captures, loop, nest lambdas
            saved = (self.out, self.ind, self.in_func, self.in_loop)
            self.out, self.ind, self.in_func, self.in_loop = [], 1, ret, 0
            for _ in range(r.randint(1, 2)):
                self.stmt(1)
            self.emit(f"redeo {self.expr(ret, max(d, 2))}")
            lines = self.out
            self.out, self.ind, self.in_func, self.in_loop = saved
            self.scope = outer
            return f"{head} {{\n" + "\n".join(lines) + "\n}"
        body = self.expr(ret, max(d, 2))
        self.scope = outer
        return f"{head} {{ redeo {body} }}"

    # -- statements -----------------------------------------------------------
    def emit(self, line):
        self.out.append("    " * self.ind + line)

    def block(self, header, n):
        self.emit(header + " {")
        self.ind += 1
        outer = self.scope
        self.scope = Scope(outer)
        for _ in range(n):
            self.stmt(1)
        self.scope = outer
        self.ind -= 1
        self.emit("}")

    def body(self, depth, n=1):
        outer = self.scope
        self.scope = Scope(outer)
        self.ind += 1
        for _ in range(n):
            self.stmt(depth)
        self.ind -= 1
        self.scope = outer

    def stmt(self, depth=0):
        r = self.r
        c = r.random()
        if c < 0.25 or not self.scope.all():
            t = r.choice(list(ENDING))
            e = self.expr(t)
            self.emit(f"{self.declare(t)} := {e}")
        elif c < 0.42:
            n, t = self.any_var([t for t in ENDING if t != "func"], assignable=True)
            if n:
                self.emit(f"{n} = {self.expr(t)}")
        elif c < 0.5:
            n, t = self.any_var(["intlist", "floatlist", "boollist", "strlist", "anylist"])
            if n:
                et = ELEM[t] if ELEM[t] != "any" else r.choice(["int", "str"])
                k = r.choice(["idx", "inseri", "removium"])
                if k == "idx" and t == "anylist" and r.random() < 0.4:
                    self.emit(f"{n}[{self.expr('int')}][{self.expr('int')}] = {self.expr(et)}")
                elif k == "idx":
                    self.emit(f"{n}[{self.expr('int')}] = {self.expr(et)}")
                elif k == "inseri":
                    self.emit(f"{n}.inseri({self.expr('int')}, {self.expr(et)})")
                else:
                    self.emit(f"{n}.removium({self.expr('int')})")
        elif c < 0.55:
            n, _ = self.any_var(["struct"])
            if n:
                t = r.choice(list(SCALAR))
                self.emit(f'{n}["{self.stem()}{SCALAR[t]}"] = {self.expr(t)}')
        elif c < 0.65:
            self.emit(f"dici({self.expr('str')})")
        elif c < 0.72 and depth < 2:
            self.emit(f"si {self.expr('bool')} {{")
            self.body(depth + 1, r.randint(1, 2))
            if r.random() < 0.4:
                self.emit(f"}} aluid {self.expr('bool')} {{")
                self.body(depth + 1)
            if r.random() < 0.5:
                self.emit("} aluid {")
                self.body(depth + 1, r.randint(1, 2))
            self.emit("}")
        elif c < 0.8 and depth < 2:
            it_t = r.choice(["int", "range", "intlist", "strlist", "str", "anylist"])
            outer = self.scope
            self.scope = Scope(outer)
            if it_t in ("int", "range"):
                iterable = f"{self.sub('int', 2)}{r.choice(['..', '.<'])}{self.sub('int', 2)}" if it_t == "int" else self.expr("range", 1)
                v = self.declare("int")
            elif it_t == "str":
                iterable = self.expr("str", 1)
                v = self.declare("str")
            else:
                iterable = self.expr(it_t, 1)
                v = self.declare({"intlist": "int", "strlist": "str", "anylist": "any"}[it_t])
            self.emit(f"pro {v} in {iterable} {{")
            self.ind += 1
            self.in_loop += 1
            for _ in range(r.randint(1, 2)):
                self.stmt(depth + 1)
            if r.random() < 0.3:
                self.emit(r.choice(["frio", "pergo"]))
            self.in_loop -= 1
            self.ind -= 1
            self.emit("}")
            self.scope = outer
        elif c < 0.85 and depth < 2:
            self.emit(f"dum {self.expr('bool')} {{")
            self.in_loop += 1
            self.body(depth + 1)
            self.emit("    frio")
            self.in_loop -= 1
            self.emit("}")
        elif c < 0.9 and self.funcs:
            cl = self.call(r.choice([f[1] for f in self.funcs]), 1)
            if cl:
                self.emit(cl)
        elif c < 0.92:
            self.emit("omitto")
        elif c < 0.95:
            fv = self.vars_of("func")
            if fv:
                self.emit(f"dici({r.choice(fv)}({self.expr('int')}).es())")
        elif self.in_func and self.in_func != "null":
            self.emit(f"redeo {self.expr(self.in_func)}")

    def function(self):
        r = self.r
        ret = r.choice(["int", "float", "str", "bool", "intlist", "anylist", "struct", "any", "null", "func"])
        params = [r.choice(["int", "float", "str", "bool", "intlist", "strlist", "struct", "any", "func"])
                  for _ in range(r.randint(0, 3))]
        name = self.stem() + (ENDING[ret] if ret != "null" else "i")
        outer = self.scope
        self.scope = Scope(Scope())  # functions see globals? keep them isolated
        pnames = [self.declare(p) for p in params]
        self.funcs.append((name, ret, params))  # recursion allowed
        self.emit(f"des {name}({', '.join(pnames)}) {{")
        self.ind += 1
        self.in_func = ret
        for _ in range(r.randint(1, 4)):
            self.stmt(1)
        if ret != "null":
            self.emit(f"redeo {self.expr(ret)}")
        self.in_func = None
        self.ind -= 1
        self.emit("}")
        self.scope = outer

    def program(self):
        for _ in range(self.r.randint(0, 3)):
            self.function()
        for _ in range(self.r.randint(4, 14)):
            self.stmt()
        return "\n".join(self.out) + "\n"


def check_and_build(text: str, d: Path, cache: Path):
    src = d / "prog.ago"
    src.write_text(text)
    env = dict(os.environ, XDG_CACHE_HOME=str(cache))
    try:
        r = subprocess.run([sys.executable, str(ROOT / "main.py"), str(src), "--check"],
                           capture_output=True, text=True, env=env, timeout=60)
    except subprocess.TimeoutExpired:
        return "FAIL", "checker timed out (60 s)"
    if r.returncode != 0:
        return "invalid", (r.stdout + r.stderr)
    try:
        r = subprocess.run([sys.executable, str(ROOT / "main.py"), str(src), "--emit=bin",
                            "-o", str(d / "bin"), "-q", "--verbose"],
                           capture_output=True, text=True, env=env, timeout=600)
    except subprocess.TimeoutExpired:
        return "FAIL", "build timed out (600 s)"
    if r.returncode == 0:
        return "ok", None
    errs = [ln for ln in (r.stdout + r.stderr).splitlines()
            if ln.startswith("error") and "compilation failed" not in ln and "could not compile" not in ln]
    return "FAIL", "\n".join(errs[:4]) or (r.stdout + r.stderr)[-800:]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("-n", type=int, default=200)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("-j", type=int, default=4)
    ap.add_argument("--keep", help="copy failing programs into this directory")
    ap.add_argument("--show", type=int, default=8)
    a = ap.parse_args()
    work = Path(tempfile.mkdtemp(prefix="ago-fuzz-compile-"))

    def one(i):
        text = Gen(random.Random(a.seed * 100003 + i)).program()
        d = work / f"p{i}"
        d.mkdir()
        kind, info = check_and_build(text, d, work / f"cache-{threading.get_ident()}")
        return i, text, kind, info

    counts: dict = {}
    fails = []
    with ThreadPoolExecutor(a.j) as ex:
        for i, text, kind, info in ex.map(one, range(a.n)):
            counts[kind] = counts.get(kind, 0) + 1
            if kind == "FAIL":
                fails.append((i, text, info))
    shutil.rmtree(work, ignore_errors=True)
    if a.keep and fails:
        Path(a.keep).mkdir(parents=True, exist_ok=True)
        for i, text, info in fails:
            (Path(a.keep) / f"seed{a.seed}_{i}.ago").write_text(text)
            (Path(a.keep) / f"seed{a.seed}_{i}.err").write_text(info)
    for i, text, info in fails[: a.show]:
        print(f"--- program {i}\n{text}>>> {info}\n")
    print(f"{a.n} programs: {counts.get('invalid', 0)} rejected by the checker, "
          f"{counts.get('ok', 0)} valid and compile, {counts.get('FAIL', 0)} valid but FAIL to compile")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
