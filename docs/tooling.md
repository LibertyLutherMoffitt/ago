# Ago tooling: what exists and what to build next

## Available now

| command | what it does |
|---|---|
| `ago file.ago` | Compile and run. The binary is cached, so a re-run takes about 0.15 s. |
| `ago file.ago --check [--json]` | Type-check only; `--json` prints diagnostics for editors and CI. |
| `ago file.ago --emit=rust` / `--emit=bin -o out` | Print the generated Rust, or build a standalone binary. |
| `ago vscode [--editor code\|codium\|cursor\|code-insiders] [--vsix out.vsix] [--uninstall]` | Install the VS Code extension: highlighting, snippets, live diagnostics, hover help for keywords and type endings, an outline, and Run / Check / Show Rust commands. |
| `python3 bench/run.py --base REF` | A/B benchmark two git refs (front end, build, runtime). |
| `python3 bench/native/compare.py` | Compare Ago with hand-written Python and Rust. |
| `python3 bench/compile_all.py` | Build every Ago program in the repo (corpus, tests, README/docs, examples) and list any the checker accepts whose Rust fails to build. |
| `python3 bench/fuzz_compile.py [-n N] [--seed S]` | Generate random programs over the whole language and build those the checker accepts; a valid program that fails to build is a compiler bug. |
| `python3 bench/ab_native.py`, `bench/fuzz_native.py` | Differential tests: native typed locals on vs off must behave identically. |

## Suggested next tools, roughly by value per effort

1. **`ago fmt`.** A canonical formatter. The hand-written parser already records
   positions, so a pretty-printer over the AST plus comment re-attachment is a
   contained project. Pair it with a `--check` mode for CI.
2. **`ago test`.** Discover `*_test.ago` files and run every `des testo_*` function
   (the `-o`/`-i` endings fit). Report pass and fail with source locations through the
   same `--json` diagnostics path.
3. **Language server (`ago lsp`).** Move what the VS Code extension does (diagnostics,
   hover) into an LSP server in Python on top of the checker and symbol table, then
   add go-to-definition, find references, rename (it must respect the
   one-variable-per-stem rule) and completion that knows type endings. Neovim,
   Helix and Zed would all get it for free.
4. **`ago new <name>` / `ago init`.** Scaffold a project with `main.ago`, an
   example test and a `.vscode/settings.json` that points at the right `ago`.
5. **`ago repl`.** Front end runs take about 70 ms, so a REPL that re-generates and
   recompiles cumulative input is practical. Or interpret the AST directly for
   instant feedback.
6. **`ago watch file.ago`.** Re-check, and optionally re-run, on save. Cheap now
   that checking is fast.
7. **`ago run --time` / `ago bench`.** Print front end, build and run times
   (`bench/run.py` already measures them) and make the benchmark harness a
   first-class command.
8. **`ago doc`.** Generate reference pages from `#` comments above `des`
   declarations. The stdlib docs (`docs/stdlib.md`) could be generated the same
   way from the prelude.
9. **`ago explain E####`.** Stable error codes on diagnostics, plus long-form
   explanations with examples. Most new-user errors are type-ending mistakes,
   which suit "did you mean `xes`?" suggestions.
10. **Online playground.** The front end is pure Python, so it can run under Pyodide.
    Showing the generated Rust next to the source needs no server; running the program
    would need one, or an interpreter backend.

## Compiler work these tools would benefit from

- **Typed codegen, next stage.** `-a`/`-ae`/`-am` locals are now native
  `i128`/`f64`/`bool` where provable (see `bench/RESULTS.md`). Next: specialise
  functions whose arguments are known to be native (fib-style recursion), and
  make `-es` strings native.
- **Typed list literals.** Use `BoolList` / `IntList` storage with equality
  that ignores the representation.
