# GEMINI.md: Project "Ago"

An overview of the codebase for future development and analysis.

## Project Overview

**Ago** is a language with Latin keywords and C-style syntax. The type of every
variable and function is given by its name ending (`-a` int, `-ae` float, `-am` bool,
`-es` string, `-aem`/`-arum`/`-as`/`-erum` typed lists, `-u` struct, `-uum` list,
`-ium` any, `-e` range, `-o` function, `-i` null). A Python front end transpiles
Ago to Rust, and cargo compiles it against the runtime crate `ago_stdlib`.

## Pipeline

1. **Parser (`src/AgoParser.py`):** a hand-written recursive-descent parser.
   It produces exactly the AST shapes the old TatSu-generated parser produced:
   tuples, closures, `AST` dicts with `parseinfo`, and TatSu's rule that a name
   assigned twice becomes a list. `src/Ago.g4` is the grammar specification.
   `bench/ab_parser.py` checks that the parser matches the TatSu reference
   (`bench/reference/AgoTatsuParser.py`, which needs `tatsu==5.13.2`).
2. **Semantic checker (`src/AgoSemanticChecker.py`, `src/AgoSymbolTable.py`):**
   type and scope rules, including the one-variable-per-stem rule.
3. **Code generator (`src/AgoCodeGenerator.py`):** emits Rust in which every value
   is an `AgoType`. Its optimizations:
   - tree-shaking of unused prelude functions;
   - mutated parameters taken by value, `std::mem::take` for `x = f(x)`, and
     move-out on return;
   - `add_assign`, `get_field`/`set_field`/`put` for indexing without clones;
   - guarded native-Int fast paths (`src/AgoFastPath.py`);
   - native i128 iteration over range literals (`int_range`).
4. **Driver (`main.py`):** prepends `stdlib/prelude.ago`, maps error lines back
   to the user's file (`--json` gives machine-readable diagnostics), and caches
   binaries in `~/.cache/ago/bin`, keyed by sha256 of the Rust + stdlib + version.
   Cargo builds in a single project at `~/.cache/ago/build`, so the stdlib
   is compiled only once.
5. **Runtime (`src/rust`):** `types.rs` (`AgoType`, 32 bytes; struct and range
   are boxed), `operators.rs` (inline fast paths, cold slow paths),
   `collections.rs`, `iterators.rs` (the `AgoIter` enum), and `functions.rs`
   (buffered stdout, flushed by `OutputGuard` and before input).

## Tooling

- `ago vscode`: installs `vscode_ext/` (see `src/AgoVSCode.py`).
- `bench/run.py --base REF`: A/B benchmarks between git refs.
- `bench/native/compare.py`: Ago vs Python vs Rust.
- `bench/codegen_snapshot.py [--write]`: snapshot of generated Rust, used to
  check that refactors leave the output unchanged.
- See `bench/RESULTS.md` for numbers and `docs/tooling.md` for planned tools.

## Testing

```sh
pytest -n 4                          # Python suite (about 20 s)
(cd src/rust && cargo test)          # runtime tests
node vscode_ext/test/extension.test.js
```

## Conventions

- Run `bench/codegen_snapshot.py --write` before a codegen refactor and
  `bench/codegen_snapshot.py` after it. Any diff must be intended.
- Benchmark runtime changes with `bench/run.py --base <previous ref>` and keep
  only measured wins.
- Parser changes must keep `bench/ab_parser.py` at 0 mismatches, or change
  the reference on purpose.
