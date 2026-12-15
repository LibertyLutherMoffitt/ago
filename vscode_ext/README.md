# Ago for VS Code

Install from the compiler:

```bash
ago vscode                 # uses `code` (or code-insiders / codium / cursor) if on PATH
ago vscode --editor codium
ago vscode --vsix ago.vsix # just build a .vsix
ago vscode --uninstall
```

## Features

- The Ago eagle as the extension icon, and a simplified eagle as the file icon
  for `.ago` files (shown when your file icon theme has no icon for Ago).
- Syntax highlighting (keywords, Roman numerals, typed names by ending)
- The `ago lsp` language server: live diagnostics with error codes and
  "did you mean" suggestions, go to definition (into the stdlib prelude too),
  find references, rename that keeps each use's ending, completion of names,
  every ending of a known stem, functions and keywords, hover with types and
  doc comments, highlights and outline. (`ago.diagnostics`: `onType` / `onSave` / `off`)
- Format Document runs `ago fmt`
- **Ago: Run File** (Ctrl/Cmd+F5, or the ▶ button), **Ago: Check File**, **Ago: Show Generated Rust**
- Without the language server (`ago.languageServer`: false, or an older
  compiler), diagnostics come from `ago --check --json` and hover from the endings
- Snippets: `des`, `lambda`, `desid`, `si`, `sialuid`, `pro`, `proin`, `dum`, `dici`, `struct`

## Settings

| Setting | Default | |
|---|---|---|
| `ago.command` | `ago` (set by `ago vscode`) | how to invoke the compiler |
| `ago.diagnostics` | `onType` | when to check |
| `ago.languageServer` | `true` | use `ago lsp` |

Test: `node vscode_ext/test/extension.test.js`
