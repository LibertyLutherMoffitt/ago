#!/usr/bin/env python3
"""
A/B test: hand-written parser (src/AgoParser.py) vs the original
TatSu-generated parser (bench/reference/AgoTatsuParser.py).

Both must produce structurally identical ASTs (same dict keys, same
tuple/list/str shapes) or both must reject the input.

    pip install tatsu==5.13.2
    python bench/ab_parser.py            # corpus + prelude + fuzz
    python bench/ab_parser.py --fuzz 5000
"""

from __future__ import annotations

import argparse
import re
import json
import random
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "bench" / "reference"))
sys.setrecursionlimit(20000)

from src.AgoParser import AgoParser as NewParser  # noqa: E402

try:
    from AgoTatsuParser import AgoParser as OldParser  # noqa: E402
except ImportError as e:  # pragma: no cover
    sys.exit(f"reference parser needs tatsu==5.13.2: {e}")


def shape(node):
    """Canonical form: dict / tuple / list / str, recursively."""
    if isinstance(node, dict):
        return ("D", tuple(sorted((k, shape(v)) for k, v in node.items() if k != "parseinfo")))
    if isinstance(node, tuple):
        return ("T", tuple(shape(x) for x in node))
    if isinstance(node, list):
        return ("L", tuple(shape(x) for x in node))
    if node is None or isinstance(node, str):
        return node
    return ("?", repr(node))


def run(parser, text, rule):
    try:
        return True, shape(parser.parse(text, rule_name=rule))
    except RecursionError:
        return None, "recursion"
    except Exception as e:  # noqa: BLE001
        return False, type(e).__name__


_BLANK_WS = re.compile(r"^[ \t]+$", re.M)


def compare(cases, label):
    old, new = OldParser(), NewParser()
    bad = extended = 0
    t_old = t_new = 0.0
    for text, rule in cases:
        t0 = time.perf_counter()
        ok_old, a = run(old, text, rule)
        t1 = time.perf_counter()
        ok_new, b = run(new, text, rule)
        t2 = time.perf_counter()
        t_old += t1 - t0
        t_new += t2 - t1
        if ok_old is None:
            continue
        if ok_old is False and ok_new:
            # Intended extension: blank lines holding only spaces are accepted
            # inside blocks/structs.  Check TatSu agrees once they are emptied.
            ok_fix, c = run(old, _BLANK_WS.sub("", text), rule)
            if ok_fix and c == b:
                extended += 1
                continue
        if ok_old != ok_new or (ok_old and a != b):
            bad += 1
            if bad <= 5:
                print(f"--- MISMATCH ({rule}) old_ok={ok_old} new_ok={ok_new}")
                print(text if len(text) < 600 else text[:600] + "...")
    print(f"{label}: {len(cases)} cases, {bad} mismatches, {extended} extension | "
          f"tatsu {t_old:.2f}s  new {t_new:.3f}s  ({t_old / max(t_new, 1e-9):.0f}x)")
    return bad


# --- fuzzing ---------------------------------------------------------------

ATOMS = ["xa", "yes", "zae", "lerum", "id", "ides", "verum", "falsus", "inanis",
         "1", "42", ".5", "3.25", '"s"', '"a\\n"', "XIV", "MM", "fo(xa)", "fo()",
         "[1, 2]", "[]", "[xa,]", "{}", '{"a": 1}', "{b: 2, c: 3}"]
BIN = ["+", "-", "*", "/", "%", "==", "!=", "<", ">", "<=", ">=", "et", "vel",
       "&", "|", "^", "?:", "..", ".<", "est", "in"]
WS = ["", " ", "  ", "\t"]


def gen_expr(r, d=0):
    k = r.random()
    if d > 3 or k < 0.35:
        e = r.choice(ATOMS)
    elif k < 0.6:
        e = gen_expr(r, d + 1) + r.choice(WS) + r.choice(BIN) + r.choice(WS) + gen_expr(r, d + 1)
    elif k < 0.67:
        e = r.choice(["-", "+", "non ", "- "]) + gen_expr(r, d + 1)
    elif k < 0.75:
        e = "(" + gen_expr(r, d + 1) + ")"
    elif k < 0.82:
        e = gen_expr(r, d + 1) + " ? " + gen_expr(r, d + 1) + " : " + gen_expr(r, d + 1)
    elif k < 0.9:
        e = r.choice(ATOMS) + r.choice([".len()", "[0]", ".a", '."k"', ".f(1, 2)", "[xa][1]"])
    else:
        e = "des (xa) { " + gen_expr(r, d + 1) + " }"
    return e


def gen_stmt(r, d=0):
    k = r.random()
    nl = r.choice(["\n", "\n\n", "\n  \n", "  # c\n", "\r\n"])
    if d > 2 or k < 0.3:
        return r.choice(["xa := ", "ya = ", "lerum[0] = ", "dici(", "redeo "]) + gen_expr(r) + \
            (")" if False else "")
    if k < 0.45:
        return f"si {gen_expr(r)} {{{nl}{gen_stmt(r, d + 1)}{nl}}}" + \
            r.choice(["", f" aluid {{ {gen_stmt(r, d + 1)} }}", f"{nl}aluid {gen_expr(r)} {{\n omitto\n}}"])
    if k < 0.55:
        return f"dum {gen_expr(r)} {{\n{gen_stmt(r, d + 1)}\nfrio\n}}"
    if k < 0.65:
        return f"pro ia in {gen_expr(r)} {{\n{gen_stmt(r, d + 1)}\n}}"
    if k < 0.72:
        return f"des fooa(xa, yes) {{\n{gen_stmt(r, d + 1)}\nredeo xa\n}}"
    if k < 0.8:
        return r.choice(["omitto", "frio", "pergo", "fo(1)", "xa.f()"])
    return gen_expr(r)


def fuzz(n, seed):
    r = random.Random(seed)
    cases = []
    for _ in range(n):
        if r.random() < 0.4:
            cases.append((gen_expr(r), "expression"))
        else:
            prog = "\n".join(gen_stmt(r) for _ in range(r.randint(1, 4)))
            if r.random() < 0.5:
                prog += "\n"
            # random mutation to exercise error paths
            if r.random() < 0.2 and prog:
                i = r.randrange(len(prog))
                prog = prog[:i] + r.choice(["", "(", "}", "\n", " ", ":="]) + prog[i + 1:]
            cases.append((prog, "principio"))
    return cases


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fuzz", type=int, default=2000)
    ap.add_argument("--seed", type=int, default=2026)
    args = ap.parse_args()

    corpus = [tuple(x) for x in json.loads((ROOT / "bench" / "parser_corpus.json").read_text())]
    prelude = (ROOT / "stdlib" / "prelude.ago").read_text() + "\n"
    files = [(p.read_text() + "\n", "principio") for p in sorted(ROOT.glob("test/resources/*.ago"))]
    files += [(prelude, "principio")]

    bad = compare(files, "files")
    bad += compare(corpus, "test corpus")
    bad += compare(fuzz(args.fuzz, args.seed), "fuzz")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
