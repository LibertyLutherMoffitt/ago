// Smoke test for extension.js with a mocked `vscode` module.
//   node vscode_ext/test/extension.test.js   (needs the ago compiler; uses AGO_COMMAND or `python3 main.py`)
"use strict";
const Module = require("module");
const path = require("path");
const fs = require("fs");
const os = require("os");
const assert = require("assert");

const root = path.resolve(__dirname, "..", "..");
const agoCmd = process.env.AGO_COMMAND || `python3 ${path.join(root, "main.py")}`;

class Range { constructor(a, b, c, d) { Object.assign(this, { a, b, c, d }); } }
const handlers = {}; const commands = {}; const providers = {};
const collection = { m: new Map(), set(u, d) { this.m.set(u, d); }, get(u) { return this.m.get(u); }, delete(u) { this.m.delete(u); } };
const vscode = {
  Range,
  Diagnostic: class { constructor(range, message) { Object.assign(this, { range, message }); } },
  DiagnosticSeverity: { Error: 0 },
  Hover: class { constructor(contents) { this.contents = contents; } },
  MarkdownString: class { constructor(v) { this.value = v; } },
  DocumentSymbol: class { constructor(name, detail) { Object.assign(this, { name, detail }); } },
  SymbolKind: { Function: 11, Variable: 12 },
  ViewColumn: { Beside: -2 },
  workspace: {
    getConfiguration: () => ({ get: (k) => ({ command: agoCmd, diagnostics: "onSave" })[k] }),
    onDidOpenTextDocument: (f) => (handlers.open = f), onDidSaveTextDocument: (f) => (handlers.save = f),
    onDidChangeTextDocument: (f) => (handlers.change = f), onDidCloseTextDocument: (f) => (handlers.close = f),
    textDocuments: [],
  },
  window: { showWarningMessage: () => {}, showErrorMessage: () => {}, setStatusBarMessage: () => {} },
  commands: { registerCommand: (n, f) => (commands[n] = f) },
  languages: {
    createDiagnosticCollection: () => collection,
    registerHoverProvider: (_l, p) => (providers.hover = p),
    registerDocumentSymbolProvider: (_l, p) => (providers.symbols = p),
  },
};
const origLoad = Module._load;
Module._load = function (req, ...rest) { return req === "vscode" ? vscode : origLoad.call(this, req, ...rest); };

function doc(file, text) {
  const lines = text.split("\n");
  return {
    languageId: "ago", fileName: file, uri: file, isDirty: false, isUntitled: false,
    getText: () => text, lineCount: lines.length, lineAt: (i) => ({ text: lines[i] }),
    getWordRangeAtPosition: (pos) => { const l = lines[pos.line]; let s = pos.character, e = s;
      while (s > 0 && /\w/.test(l[s - 1])) s--; while (e < l.length && /\w/.test(l[e])) e++; return { s, e, line: pos.line }; },
    getText2: null,
  };
}

(async () => {
  const ext = require(path.join(root, "vscode_ext", "extension.js"));
  ext.activate({ subscriptions: [] });
  assert(commands["ago.run"] && commands["ago.check"] && commands["ago.showRust"]);

  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "ago-ext-"));
  const file = path.join(dir, "bad.ago");
  const src = "xa := 1\nya := zb + 2\n";
  fs.writeFileSync(file, src);
  const d = doc(file, src);
  handlers.save(d);
  await new Promise((r) => setTimeout(r, 3000));
  const diags = collection.get(file);
  assert(diags && diags.length === 1, "expected one diagnostic, got " + JSON.stringify(diags));
  assert.strictEqual(diags[0].range.a, 1); // line 2 (0-based 1)
  assert.strictEqual(diags[0].range.b, 6); // col 7
  assert(/zb/.test(diags[0].message));

  // hover on a typed name
  d.getText = (r) => (r ? src.split("\n")[r.line].slice(r.s, r.e) : src);
  const h = providers.hover.provideHover(d, { line: 0, character: 0 });
  assert(/int/.test(h.contents.value), "hover should say int");

  // outline
  const d2 = doc(file, "des fiba(na) {\n  redeo na\n}\nxes := \"a\"\n");
  const syms = providers.symbols.provideDocumentSymbols(d2);
  assert.deepStrictEqual(syms.map((s) => s.name), ["fiba", "xes"]);
  console.log("extension smoke test: ok");
})().catch((e) => { console.error(e); process.exit(1); });
