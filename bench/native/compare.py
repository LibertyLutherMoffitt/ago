#!/usr/bin/env python3
"""Compare Ago against hand-written Python and Rust versions of each benchmark.

    python3 bench/native/compare.py [-n RUNS] [filter ...]

Times only the program run (best of N). Ago and Rust are compiled first;
compile time is not counted. The output of all three must match.
"""
import argparse, subprocess, sys, tempfile, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent


def best(cmd, n):
    out, times = None, []
    for _ in range(n):
        t0 = time.perf_counter()
        r = subprocess.run(cmd, stdout=subprocess.PIPE, check=True)
        times.append(time.perf_counter() - t0)
        out = r.stdout
    return min(times), out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("-n", type=int, default=5)
    ap.add_argument("filter", nargs="*")
    a = ap.parse_args()
    tmp = Path(tempfile.mkdtemp(prefix="ago-native-"))
    print(f"{'program':<10}{'ago':>10}{'python':>10}{'rust':>10}{'ago/py':>9}{'ago/rs':>9}")
    for prog in sorted((ROOT / "bench/programs").glob("*.ago")):
        name = prog.stem
        if a.filter and not any(f in name for f in a.filter):
            continue
        exe = tmp / name
        subprocess.run([sys.executable, str(ROOT / "main.py"), str(prog), "--emit=bin",
                        "-o", str(exe), "-q"], check=True)
        rs = tmp / f"{name}_rs"
        subprocess.run(["rustc", "-O", "-o", str(rs), str(HERE / f"{name}.rs")], check=True)
        t_ago, o_ago = best([str(exe)], a.n)
        t_py, o_py = best([sys.executable, str(HERE / f"{name}.py")], a.n)
        t_rs, o_rs = best([str(rs)], a.n)
        ok = "" if o_ago.split() == o_py.split() == o_rs.split() else "  OUTPUT MISMATCH"
        print(f"{name:<10}{t_ago*1e3:>8.1f}ms{t_py*1e3:>8.1f}ms{t_rs*1e3:>8.1f}ms"
              f"{t_py/t_ago:>8.1f}x{t_ago/t_rs:>8.1f}x{ok}")


if __name__ == "__main__":
    main()
