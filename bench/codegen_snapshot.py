#!/usr/bin/env python3
"""
A/B guard for refactoring the checker / code generator.

    python bench/codegen_snapshot.py --write   # record current output
    python bench/codegen_snapshot.py           # compare against the record

Every principio program from the parser corpus, plus bench/programs, is
checked and compiled to Rust with and without the prelude; the semantic
errors and the generated Rust must be byte-identical to the snapshot.
"""

import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.AgoCodeGenerator import generate  # noqa: E402
from src.AgoParser import AgoParser  # noqa: E402
from src.AgoSemanticChecker import AgoSemanticChecker  # noqa: E402

SNAP = Path("/tmp/ago-codegen-snapshot.json")


def programs():
    prelude = (ROOT / "stdlib" / "prelude.ago").read_text() + "\n"
    corpus = json.loads((ROOT / "bench" / "parser_corpus.json").read_text())
    srcs = [t for t, rule in corpus if rule == "principio"]
    srcs += [p.read_text() + "\n" for p in sorted((ROOT / "bench" / "programs").glob("*.ago"))]
    for i, s in enumerate(srcs):
        yield f"{i}", s
        yield f"{i}+prelude", prelude + s + "\n"


def run(src):
    try:
        sem = AgoSemanticChecker()
        ast = AgoParser().parse(src, semantics=sem)
    except Exception as e:  # noqa: BLE001
        return f"parse:{type(e).__name__}"
    errs = [str(e) for e in sem.errors]
    try:
        code = generate(ast)
    except Exception as e:  # noqa: BLE001
        code = f"gen:{type(e).__name__}:{e}"
    return json.dumps(errs) + "\n" + code


def main():
    out = {k: hashlib.sha256(run(s).encode()).hexdigest() for k, s in programs()}
    if "--write" in sys.argv:
        SNAP.write_text(json.dumps(out))
        print(f"wrote {len(out)} entries to {SNAP}")
        return
    ref = json.loads(SNAP.read_text())
    bad = [k for k in ref if ref[k] != out.get(k)]
    print(f"{len(ref)} programs, {len(bad)} differ" + (f": {bad[:10]}" if bad else ""))
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
