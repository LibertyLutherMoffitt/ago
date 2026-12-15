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
- Live diagnostics from `ago --check --json` as you type (`ago.diagnostics`: `onType` / `onSave` / `off`)
- **Ago: Run File** (Ctrl/Cmd+F5, or the ▶ button), **Ago: Check File**, **Ago: Show Generated Rust**
- Hover a name to see the type its ending gives it; hover a keyword for its English meaning
- Outline / breadcrumbs for functions and top-level declarations
- Snippets: `des`, `lambda`, `desid`, `si`, `sialuid`, `pro`, `proin`, `dum`, `dici`, `struct`

## Settings

| Setting | Default | |
|---|---|---|
| `ago.command` | `ago` (set by `ago vscode`) | how to invoke the compiler |
| `ago.diagnostics` | `onType` | when to check |

Test: `node vscode_ext/test/extension.test.js`
