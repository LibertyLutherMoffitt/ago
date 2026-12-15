# Ago tooling: what exists and what to build next

## Available now

| command | what it does |
|---|---|
| `ago file.ago` | Compile and run. The binary is cached, so a re-run takes about 0.15 s. |
| `ago file.ago --check [--json]` | Type-check only; `--json` prints diagnostics for editors and CI. |
| `ago file.ago --emit=rust` / `--emit=bin -o out` | Print the generated Rust, or build a standalone binary. |
| `ago vscode [--editor code\|codium\|cursor\|code-insiders] [--vsix out.vsix] [--uninstall]` | Install the VS Code extension: highlighting, snippets, live diagnostics, and the language server features below, with Run / Check / Show Rust / Format commands. |
| `ago fmt [--check] [PATH...]` | Format files (indentation, spacing, blank lines); `--check` for CI. Refuses any result that would compile to different Rust. |
| `ago test [PATH...] [-k TEXT]` | Run every top-level `test...` function with no parameters, each as its own program; `affirmi` and `aequalitasi` in the prelude are the assertions. |
| `ago watch FILE` / `ago watch --test [PATH]` | Re-run a file, or the tests, whenever an `.ago` file changes. |
| `ago doc [FILE...] [-o DIR] [--html]` | Reference pages from the `#` comments above `des`; with no FILE, the standard library. |
| `ago explain [CODE]` | Long-form explanation of an error code. Diagnostics carry codes (`[E0101]`) and "did you mean" suggestions for unknown names. |
| `ago lsp` | Language server over stdio: diagnostics, go to definition, references, rename that keeps endings, completion, hover, symbols. The VS Code extension uses it. |
| `ago playground [-o DIR] [--serve [PORT]]` | A static site running the compiler in the browser with Pyodide: errors as you type and the generated Rust. |

## Suggested next tools, roughly by value per effort

1. **`ago new <name>` / `ago init`.** Scaffold a project with `main.ago`, an
   example test and a `.vscode/settings.json` that points at the right `ago`.
2. **`ago repl`.** Front end runs take about 70 ms, so a REPL that re-generates and
   recompiles cumulative input is practical. Or interpret the AST directly for
   instant feedback.
3. **`ago run --time` / `ago bench`.** Print front end, build and run times and
   make benchmarking a first-class command.
4. **Running programs in the playground.** It shows errors and Rust today;
   running needs a server with rustc, or an interpreter backend.
5. **A formatter that also spaces operators.** `ago fmt` leaves operators alone
   because `-` can be unary; doing it needs the parser's tokens, not lines.

## Compiler work these tools would benefit from

- **Struct values in the runtime.** Struct locals with fixed keys are now one
  local per field; structs passed around still use a HashMap.
- **Scope-exact name resolution for the tools.** The language server resolves
  names from tokens (one variable per stem per function). Sharing the checker's
  symbol table would make it exact around lambdas.
