// Ago language support for VS Code.
//
// No dependencies and no build step: this file is the whole extension.
//  * live diagnostics from `ago FILE --check --json`
//  * commands: Run File (Ctrl/Cmd+F5), Check File, Show Generated Rust
//  * hover: what a name's type ending means
//  * outline: functions (`des name(...)`) and top-level declarations
"use strict";

const vscode = require("vscode");
const cp = require("child_process");
const fs = require("fs");
const os = require("os");
const path = require("path");

const ENDINGS = [
  // longest first, as the compiler matches them
  ["arum", "float list"],
  ["erum", "string list"],
  ["aem", "int list"],
  ["ium", "any"],
  ["uum", "list of any"],
  ["ae", "float"],
  ["am", "bool"],
  ["as", "bool list"],
  ["es", "string"],
  ["a", "int"],
  ["e", "range"],
  ["i", "null (inanis)"],
  ["o", "function / lambda"],
  ["u", "struct"],
];

const KEYWORDS = {
  si: "if", aluid: "else / else-if", dum: "while", pro: "for", in: "in",
  des: "define a function or lambda", redeo: "return", frio: "break",
  pergo: "continue", omitto: "pass (do nothing)", et: "and", vel: "or",
  non: "not", est: "is", verum: "true", falsus: "false", inanis: "null",
  id: "the implicit lambda parameter",
};

function config() {
  return vscode.workspace.getConfiguration("ago");
}

function agoCommand() {
  return config().get("command") || "ago";
}

function quote(p) {
  return process.platform === "win32" ? `"${p}"` : `'${p.replace(/'/g, `'\\''`)}'`;
}

/** Run `ago <file> <args>` through the shell (ago.command may be multi-word). */
function runAgo(file, args, cwd) {
  return new Promise((resolve) => {
    const cmd = `${agoCommand()} ${quote(file)} ${args.join(" ")}`;
    cp.exec(cmd, { cwd, timeout: 20000, maxBuffer: 16 << 20 }, (err, stdout, stderr) => {
      resolve({ code: err ? err.code ?? 1 : 0, stdout, stderr, spawnError: err && err.code === "ENOENT" });
    });
  });
}

// ---------------------------------------------------------------- diagnostics

const timers = new Map();
let warnedMissing = false;

async function check(doc, collection) {
  if (doc.languageId !== "ago") return;
  // Check the editor contents, saved or not, via a temp copy.
  const tmp = path.join(os.tmpdir(), `ago-check-${process.pid}-${path.basename(doc.fileName)}`);
  let target = doc.fileName;
  if (doc.isDirty || doc.isUntitled) {
    fs.writeFileSync(tmp, doc.getText());
    target = tmp;
  }
  const cwd = doc.isUntitled ? undefined : path.dirname(doc.fileName);
  const res = await runAgo(target, ["--check", "--json", "--no-color"], cwd);

  let parsed = null;
  for (const line of res.stdout.split("\n")) {
    if (line.startsWith("{")) {
      try { parsed = JSON.parse(line); } catch (_) { /* ignore */ }
    }
  }
  if (!parsed) {
    if (!warnedMissing && /not found|not recognized|No such file/i.test(res.stderr)) {
      warnedMissing = true;
      vscode.window.showWarningMessage(
        `Ago: could not run "${agoCommand()}". Set "ago.command" or run \`ago vscode\` again.`);
    }
    return;
  }
  const diags = [];
  for (const d of parsed.diagnostics) {
    if (d.prelude) continue; // errors inside the stdlib prelude
    const line = Math.max((d.line || 1) - 1, 0);
    const col = Math.max((d.col || 1) - 1, 0);
    const text = doc.lineAt(Math.min(line, doc.lineCount - 1)).text;
    // underline the word at the error position (or the rest of the line)
    const m = /^[A-Za-z_0-9]+/.exec(text.slice(col));
    const end = m ? col + m[0].length : text.length;
    const range = new vscode.Range(line, col, line, Math.max(end, col + 1));
    const diag = new vscode.Diagnostic(range, d.message, vscode.DiagnosticSeverity.Error);
    diag.source = "ago";
    diags.push(diag);
  }
  collection.set(doc.uri, diags);
}

function schedule(doc, collection, delay) {
  if (doc.languageId !== "ago") return;
  const key = doc.uri.toString();
  clearTimeout(timers.get(key));
  timers.set(key, setTimeout(() => check(doc, collection), delay));
}

// ------------------------------------------------------------------- commands

function activeAgoFile() {
  const ed = vscode.window.activeTextEditor;
  if (!ed || ed.document.languageId !== "ago") {
    vscode.window.showErrorMessage("Ago: open an .ago file first.");
    return null;
  }
  return ed.document;
}

let terminal = null;

async function runFile() {
  const doc = activeAgoFile();
  if (!doc) return;
  if (doc.isDirty) await doc.save();
  if (!terminal || terminal.exitStatus !== undefined) {
    terminal = vscode.window.createTerminal("Ago");
  }
  terminal.show(true);
  terminal.sendText(`${agoCommand()} ${quote(doc.fileName)}`);
}

async function checkFile(collection) {
  const doc = activeAgoFile();
  if (!doc) return;
  await check(doc, collection);
  const n = (collection.get(doc.uri) || []).length;
  if (n === 0) vscode.window.setStatusBarMessage("$(check) Ago: no errors", 3000);
  else vscode.commands.executeCommand("workbench.actions.view.problems");
}

async function showRust() {
  const doc = activeAgoFile();
  if (!doc) return;
  if (doc.isDirty) await doc.save();
  const res = await runAgo(doc.fileName, ["--emit=rust", "--no-color"], path.dirname(doc.fileName));
  if (res.code !== 0) {
    vscode.window.showErrorMessage(`Ago: ${res.stderr.trim().split("\n")[0] || "compilation failed"}`);
    return;
  }
  const rust = await vscode.workspace.openTextDocument({ language: "rust", content: res.stdout });
  vscode.window.showTextDocument(rust, vscode.ViewColumn.Beside, true);
}

// -------------------------------------------------------------- hover/outline

function endingOf(word) {
  for (const [ending, type] of ENDINGS) {
    if (word.length > ending.length && word.endsWith(ending)) return [ending, type];
  }
  return null;
}

const hoverProvider = {
  provideHover(doc, pos) {
    const range = doc.getWordRangeAtPosition(pos, /[A-Za-z_][A-Za-z_0-9]*/);
    if (!range) return null;
    const word = doc.getText(range);
    if (KEYWORDS[word]) {
      return new vscode.Hover(`**${word}** — ${KEYWORDS[word]}`);
    }
    const e = endingOf(word);
    if (!e) return null;
    const [ending, type] = e;
    const stem = word.slice(0, -ending.length);
    const md = new vscode.MarkdownString(
      `\`${word}\`: **${type}** (ending \`-${ending}\`, stem \`${stem}\`)\n\n` +
      `Use another ending on the same stem to cast, e.g. \`${stem}es\` for a string.`);
    return new vscode.Hover(md, range);
  },
};

const symbolProvider = {
  provideDocumentSymbols(doc) {
    const out = [];
    const re = /^\s*des\s+([A-Za-z_][A-Za-z_0-9]*)\s*\(([^)]*)\)|^([A-Za-z_][A-Za-z_0-9]*)\s*:=/;
    for (let i = 0; i < doc.lineCount; i++) {
      const text = doc.lineAt(i).text;
      const m = re.exec(text);
      if (!m) continue;
      const range = new vscode.Range(i, 0, i, text.length);
      if (m[1]) {
        const type = endingOf(m[1]);
        out.push(new vscode.DocumentSymbol(m[1], `(${m[2].trim()})${type ? " → " + type[1] : ""}`,
          vscode.SymbolKind.Function, range, range));
      } else if (!/^\s/.test(text)) {
        const type = endingOf(m[3]);
        out.push(new vscode.DocumentSymbol(m[3], type ? type[1] : "", vscode.SymbolKind.Variable, range, range));
      }
    }
    return out;
  },
};

// ------------------------------------------------------------------ lifecycle

function activate(context) {
  const collection = vscode.languages.createDiagnosticCollection("ago");
  context.subscriptions.push(collection);

  const mode = () => config().get("diagnostics");
  context.subscriptions.push(
    vscode.workspace.onDidOpenTextDocument((d) => mode() !== "off" && schedule(d, collection, 0)),
    vscode.workspace.onDidSaveTextDocument((d) => mode() !== "off" && schedule(d, collection, 0)),
    vscode.workspace.onDidChangeTextDocument((e) => mode() === "onType" && schedule(e.document, collection, 400)),
    vscode.workspace.onDidCloseTextDocument((d) => collection.delete(d.uri)),
    vscode.commands.registerCommand("ago.run", runFile),
    vscode.commands.registerCommand("ago.check", () => checkFile(collection)),
    vscode.commands.registerCommand("ago.showRust", showRust),
    vscode.languages.registerHoverProvider("ago", hoverProvider),
    vscode.languages.registerDocumentSymbolProvider("ago", symbolProvider),
  );
  if (mode() !== "off") {
    vscode.workspace.textDocuments.forEach((d) => schedule(d, collection, 0));
  }
}

function deactivate() {}

module.exports = { activate, deactivate };
