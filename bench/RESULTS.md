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

Measured with `python3 bench/native/compare.py -n 7`. The Python and Rust versions
in `bench/native/` implement the same algorithms, and their output is checked
against Ago's. This run was on a busier machine than the earlier tables (CPython
itself was about 1.3× slower), so the ratios are the figures to compare.

| program | Ago | CPython | Rust | Ago vs Python | Ago vs Rust |
|---|---|---|---|---|---|
| fib     | 20.6 ms | 91.3 ms | 4.1 ms | 4.4× faster | 5.1× slower |
| loops   | 29.8 ms | 687.9 ms | 9.8 ms | 23× faster | 3.1× slower |
| mandel  | 11.7 ms | 669.2 ms | 10.7 ms | 57× faster | **on par** |
| sieve   | 140.1 ms | 598.1 ms | 8.3 ms | 4.3× faster | 17× slower |
| sort    | 13.9 ms | 43.9 ms | 5.8 ms | 3.2× faster | 2.4× slower |
| strings | 33.4 ms | 471.3 ms | 20.8 ms | 14× faster | 1.6× slower |
| structs | 60.3 ms | 113.1 ms | 67.3 ms | 1.9× faster | **on par** |

### Native typed locals

A local named with `-a`, `-ae` or `-am` whose every assignment is arithmetic or
logic over literals and other native locals can never hold `inanis`, so it is
stored as a plain `i128`, `f64` or `bool`. Range-loop variables are native too,
and list indexing with a native index skips building an `AgoType` for it.
Generation is optimistic and then checked: if a native local still appears under
its plain name anywhere in the output, the generator does not cover that use, so
the name falls back to `AgoType` and the function is generated again.

Interleaved best-of-15, `AGO_NO_NATIVE=1` against the default:

| program | native off | native on | speedup |
|---|---|---|---|
| mandel | 183.3 ms | 11.0 ms | **16.7×** |
| loops  | 52.1 ms | 26.9 ms | 1.9× |
| sieve  | 184.9 ms | 102.4 ms | 1.8× |
| fib    | 21.5 ms | 21.5 ms | 1.0× (its hot value is a parameter, which can be `inanis`) |

### Where the remaining gap to Rust comes from

- **Parameters and return values are still `AgoType`**, because they can carry
  `inanis`. This is fib's whole cost. Specialising functions whose arguments are
  known to be native, with a checked fallback, is the next step.
- **`AgoType::Int` is an i128**, so every dynamic value is 32 bytes, and i128 `/`
  and `%` are library calls (they try an i64 fast path first).
- **Lists are `ListAny`.** The sieve's 2M booleans take 64 MB, against Rust's
  2 MB of `bool`. Converting literals to `BoolList` and similar types would change
  equality semantics (`ListAny` ≠ `BoolList`), so it was left alone.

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
- `bench/ab_native.py` runs every corpus program and benchmark with native
  locals on and off. Of 330 programs, 121 generate different Rust, and all of
  them behave identically (stdout, exit status, panic message).
- `bench/fuzz_native.py` generates random int/float/bool programs (arithmetic,
  comparisons, `et`/`vel`/`non`, loops, branches, sometimes division by a
  variable that can be zero). 300 programs across two seeds (120 + 180) behaved
  identically with native locals on and off, including the roughly 25% that
  panic on division by zero.
  It also found a pre-existing bug: `x et flagam` moved `flagam`, which failed
  to compile inside loops. That is fixed.

### Every valid program compiles

- `bench/compile_all.py` builds every Ago program in the repository: the parser
  corpus, programs embedded in tests, README and docs code blocks, and the
  example programs. Of 391 programs, 97 are rejected by the checker (most are
  deliberate error cases), and all 294 valid ones build. It began with 5
  valid programs that failed to build.
- `bench/fuzz_compile.py` generates random programs across the language:
  functions (including `-o` functions returning lambdas and lambda
  parameters), multi-statement lambdas that capture and assign, lists,
  nested lists, structs, strings, casts by ending, method-call syntax, prelude
  functions, `si`/`aluid`, `pro`, `dum`, `frio`/`pergo`/`omitto`, and deeply
  nested expressions. The final runs used three seeds: 700 programs, of which
  670 were valid, and every valid one compiled. Earlier runs found these bugs,
  all fixed and covered by tests:
  - **Ownership:** list and struct literals, and arguments to lambda calls,
    could move locals or `&AgoType` params.
  - **Floats:** `.5` and `-.1` were invalid Rust floats.
  - **Lambdas:**
    - `ida` / `ides` did not work in single-param lambdas.
    - A by-reference parameter captured by a closure was not owned.
    - Whether a function returned a lambda was guessed from its body; it
      now comes from the `-o` name ending.
    - `-o` arguments were passed as `&Rc`.
  - **Assignment:** assigned loop variables, lambda params and captures
    were bound without `mut`. Captures are by value, so a lambda changes
    its own per-call copy.
  - **Borrows:** `x[f(x)] = v` conflicted; looping over a list that the body
    mutates now iterates a snapshot.
  - **Hang:** the AST shares subtrees, so the mutation and capture scans were
    2^depth. One 70-line program kept the compiler busy for more than 14
    minutes; it now takes 0.15 s. Expressions nested deeper than about 35
    levels also hit Python's recursion limit.
  - **Checker:** it never checked a plain `aluid { }` body. Method-call
    syntax skipped argument checks. Every call was typed `Any`, because the
    new parser's call shape wasn't recognised.
- When the generated Rust does fail to build, `ago` now says this is a
  compiler bug to report, rather than showing raw rustc errors as if they
  were the user's.
