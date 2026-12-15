# 2026 optimization sweep: results

All numbers were measured on one 4-core Linux container (rustc 1.97, CPython 3.13).
Runtime figures are the best of 3–5 runs and count only the program run, not compilation.

## Original (`22eeba0`) vs. this branch

Measured with `python3 bench/run.py --base 22eeba0 -n 3`. Side A is the original
commit; side B is this branch, measured before the native range-loop change.

| program | front end A → B | cold build A → B | runtime A → B | runtime speedup |
|---|---|---|---|---|
| fib     | 6.80 s → 72 ms | 8.39 s → 1.07 s | 22.0 ms → 18.1 ms | 1.2× |
| loops   | 7.16 s → 71 ms | 7.54 s → 0.34 s | 243.7 ms → 131.5 ms | 1.9× |
| sieve   | 7.24 s → 70 ms | 8.00 s → 0.38 s | 552.6 ms → 109.2 ms | 5.1× |
| sort    | 7.56 s → 74 ms | 7.84 s → 1.54 s | 10.91 s → 11.3 ms | **968×** |
| strings | 7.40 s → 70 ms | 7.70 s → 0.25 s | 157.1 ms → 29.3 ms | 5.4× |
| structs | 6.96 s → 65 ms | 7.48 s → 0.40 s | 182.9 ms → 52.8 ms | 3.5× |

- **Front end** (parse, check and generate) is about 100× faster. The hand-written
  parser replaces TatSu and parses the prelude in about 20 ms instead of about 9 s.
- **Re-running an unchanged program** takes about 0.15 s in total, because the binary
  is cached and keyed by the hash of the generated Rust plus the stdlib.
- **Test suite** takes about 20 s instead of 7 min (447 passed, 2 xfailed).
- **sort** was quadratic before: every call cloned its list on entry and on return.
  Mutated parameters are now taken by value, `x = f(x)` moves through
  `std::mem::take`, and returns move out.

## Against hand-written Python and Rust (current branch)

Measured with `python3 bench/native/compare.py -n 5`. The Python and Rust versions
in `bench/native/` implement the same algorithms, and their output is checked
against Ago's.

| program | Ago | CPython | Rust | Ago vs Python | Ago vs Rust |
|---|---|---|---|---|---|
| fib     | 16.7 ms | 82.6 ms | 3.3 ms | 5.0× faster | 5.0× slower |
| loops   | 48.5 ms | 543.9 ms | 7.4 ms | 11.2× faster | 6.5× slower |
| sieve   | 118.8 ms | 388.4 ms | 7.1 ms | 3.3× faster | 16.7× slower |
| sort    | 11.0 ms | 35.0 ms | 5.1 ms | 3.2× faster | 2.2× slower |
| strings | 26.1 ms | 311.4 ms | 16.5 ms | 11.9× faster | 1.6× slower |
| structs | 52.1 ms | 92.7 ms | 55.9 ms | 1.8× faster | **on par** |

### Where the remaining gap to Rust comes from

- **`AgoType::Int` is an i128.** That makes every value 32 bytes and every return
  an out-pointer, and i128 `/` and `%` are library calls (they now try an i64
  fast path first).
- **Lists are `ListAny`.** The sieve's 2M booleans take 64 MB, against Rust's
  2 MB of `bool`. Converting literals to `BoolList` and similar types would change
  equality semantics (`ListAny` ≠ `BoolList`), so it was left alone.
- **No static typing in codegen yet.** Type is fixed by name ending (`-a` is an
  int), and values are now converted on the way into typed names, so the
  remaining step is to emit native `i128`/`f64`/`bool` locals for those names.
  A hand-edited `loops` run with native locals takes 11 ms (against 48 ms now
  and 7.4 ms in Rust).

### Cost of converting values into typed names

Converting at parameters, returns, declarations, assignments and loop
variables is placed inside the slow arm of each fast path. Values already
known to fit are not checked again: literals, `.as_type` casts, list literals,
and variables of the same ending. Interleaved best-of-15 runs against the
previous commit: fib 0.94–0.96× (one tag check per call), sieve 1.05×,
everything else within noise. Wrapping a list declaration in a conversion
call had cost the sieve 30%, so list literals skip it.

## A/B experiments that were rejected

| change | result |
|---|---|
| `lto = "thin"` / `"fat"`, `codegen-units = 1` | no measurable runtime gain, +3–4 s per build |
| `panic = "abort"` | no runtime gain |

## How correctness was checked

- `bench/ab_parser.py` checks that the new parser's AST equals TatSu's on every
  test file, the prelude, 433 recorded parse calls and 3000 fuzzed programs
  (0 mismatches). The one intended difference is that lines holding only spaces
  are now accepted inside blocks and struct literals (TatSu rejected them).
  The tool counts these as "extension" after checking that TatSu gives the same
  tree once those lines are emptied.
- `bench/codegen_snapshot.py` hashes the generated Rust and diagnostics for 658
  programs. Dead-code removal kept all of them byte-identical.
- `test/test_fastpath.py` covers the guarded native fast paths: rewriting,
  constant folding, evaluation order of hoisted calls, and runtime semantics.
