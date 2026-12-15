// Smoke test for extension.js with a mocked `vscode` module.
//   node vscode_ext/test/extension.test.js   (needs the ago compiler; uses AGO_COMMAND or `python3 main.py`)
// Runs the extension twice: with the `ago lsp` language server, and with
// "ago.languageServer": false (diagnostics from the CLI, hover from endings).
"use strict";
const Module = require("module");
const path = require("path");
const fs = require("fs");
const os = require("os");
const assert = require("assert");

const root = path.resolve(__dirname, "..", "..");
const agoCmd = process.env.AGO_COMMAND || `python3 ${path.join(root, "main.py")}`;

class Position { constructor(line, character) { Object.assign(this, { line, character }); } }
class Range {
  constructor(a, b, c, d) {
    Object.assign(this, { a, b, c, d });
    this.start = new Position(a, b); this.end = new Position(c, d);
  }
}
class Uri {
  constructor(s) { this.s = s; }
  static parse(s) { return new Uri(s); }
  static file(p) { return new Uri("file://" + p); }
  toString() { return this.s; }
}

function makeVscode(settings) {
  const state = { handlers: {}, commands: {}, providers: {}, docs: [] };
  const collection = { m: new Map(), set(u, d) { this.m.set(String(u), d); }, get(u) { return this.m.get(String(u)); }, delete(u) { this.m.delete(String(u)); } };
  state.collection = collection;
  const reg = (name) => (_l, p) => (state.providers[name] = p, { dispose() {} });
  const on = (name) => (f) => (state.handlers[name] = f, { dispose() {} });
  state.vscode = {
    Position, Range, Uri,
    Location: class { constructor(uri, range) { Object.assign(this, { uri, range }); } },
    Diagnostic: class { constructor(range, message) { Object.assign(this, { range, message }); } },
    DiagnosticSeverity: { Error: 0 },
    Hover: class { constructor(contents, range) { Object.assign(this, { contents, range }); } },
    MarkdownString: class { constructor(v) { this.value = v; } },
    DocumentSymbol: class { constructor(name, detail) { Object.assign(this, { name, detail }); } },
    DocumentHighlight: class { constructor(range) { this.range = range; } },
    CompletionItem: class { constructor(label, kind) { Object.assign(this, { label, kind }); } },
    WorkspaceEdit: class { constructor() { this.edits = []; } replace(uri, range, text) { this.edits.push({ uri, range, text }); } },
    TextEdit: { replace: (range, newText) => ({ range, newText }) },
    SymbolKind: { Function: 11, Variable: 12 },
    ViewColumn: { Beside: -2 },
    workspace: {
      getConfiguration: () => ({ get: (k) => Object.assign({ command: agoCmd, diagnostics: "onSave" }, settings)[k] }),
      onDidOpenTextDocument: on("open"), onDidSaveTextDocument: on("save"),
      onDidChangeTextDocument: on("change"), onDidCloseTextDocument: on("close"),
      textDocuments: state.docs,
    },
    window: { showWarningMessage: () => {}, showErrorMessage: (m) => { state.error = m; }, setStatusBarMessage: () => {} },
    commands: { registerCommand: (n, f) => (state.commands[n] = f, { dispose() {} }), executeCommand: () => {} },
    languages: {
      createDiagnosticCollection: () => collection,
      registerHoverProvider: reg("hover"),
      registerDocumentSymbolProvider: reg("symbols"),
      registerDefinitionProvider: reg("definition"),
      registerReferenceProvider: reg("references"),
      registerRenameProvider: reg("rename"),
      registerCompletionItemProvider: reg("completion"),
      registerDocumentHighlightProvider: reg("highlight"),
      registerDocumentFormattingEditProvider: reg("format"),
    },
  };
  return state;
}

let current = null;
const origLoad = Module._load;
Module._load = function (req, ...rest) { return req === "vscode" ? current.vscode : origLoad.call(this, req, ...rest); };

function doc(file, text) {
  const lines = text.split("\n");
  return {
    languageId: "ago", fileName: file, uri: Uri.file(file), isDirty: false, isUntitled: false,
    getText: (r) => (r ? lines[r.line].slice(r.s, r.e) : text), lineCount: lines.length,
    lineAt: (i) => ({ text: lines[i] }),
    getWordRangeAtPosition: (pos) => { const l = lines[pos.line]; let s = pos.character, e = s;
      while (s > 0 && /\w/.test(l[s - 1])) s--; while (e < l.length && /\w/.test(l[e])) e++; return { s, e, line: pos.line }; },
  };
}

const wait = (ms) => new Promise((r) => setTimeout(r, ms));
async function until(f, ms = 15000) {
  const t0 = Date.now();
  while (!f()) { if (Date.now() - t0 > ms) return false; await wait(50); }
  return true;
}

function freshExtension() {
  delete require.cache[path.join(root, "vscode_ext", "extension.js")];
  return require(path.join(root, "vscode_ext", "extension.js"));
}

const dir = fs.mkdtempSync(path.join(os.tmpdir(), "ago-ext-"));
const file = path.join(dir, "bad.ago");
const src = "xa := 1\nya := zb + 2\ndici(xes)\n";
fs.writeFileSync(file, src);

async function withServer() {
  current = makeVscode({});
  const d = doc(file, src);
  const ctx = { subscriptions: [] };
  await freshExtension().activate(ctx);
  const { providers, handlers, commands, collection } = current;
  assert(commands["ago.run"] && commands["ago.check"] && commands["ago.showRust"] && commands["ago.format"]);
  assert(providers.definition && providers.rename && providers.completion, "language server providers");

  handlers.open(d);
  assert(await until(() => collection.get(d.uri)), "diagnostics from the server");
  const diags = collection.get(d.uri);
  assert.strictEqual(diags.length, 1, JSON.stringify(diags));
  assert.strictEqual(diags[0].range.a, 1);
  assert.strictEqual(diags[0].range.b, 6);
  assert(/zb/.test(diags[0].message) && diags[0].code === "E0101");

  const def = await providers.definition.provideDefinition(d, new Position(2, 6));
  assert.strictEqual(def.range.a, 0, "xes is declared as xa on line 1");
  const edit = await providers.rename.provideRenameEdits(d, new Position(0, 0), "va");
  assert.deepStrictEqual(edit.edits.map((e) => e.text), ["va", "ves"]);
  const items = await providers.completion.provideCompletionItems(d, new Position(2, 0));
  const labels = items.map((i) => i.label);
  assert(labels.includes("xes") && labels.includes("powa") && labels.includes("dici"));
  const hover = await providers.hover.provideHover(d, new Position(2, 6));
  assert(/string/.test(hover.contents.value) && /xa/.test(hover.contents.value));
  const syms = await providers.symbols.provideDocumentSymbols(d);
  assert.deepStrictEqual(syms.map((s) => s.name), ["xa", "ya"]);

  const messy = doc(file, "xa:=1\nsi xa>0 {\ndici(xes)\n}\n");
  const fmt = await providers.format.provideDocumentFormattingEdits(messy);
  assert.strictEqual(fmt[0].newText, "xa := 1\nsi xa > 0 {\n    dici(xes)\n}\n");

  ctx.subscriptions.forEach((s) => s.dispose && s.dispose());
}

async function withoutServer() {
  current = makeVscode({ languageServer: false });
  const d = doc(file, src);
  await freshExtension().activate({ subscriptions: [] });
  const { providers, handlers, collection } = current;
  assert(!providers.definition, "no server providers in fallback mode");
  handlers.save(d);
  assert(await until(() => collection.get(d.uri)), "diagnostics from the CLI");
  const diags = collection.get(d.uri);
  assert(diags.length === 1 && diags[0].range.a === 1 && diags[0].range.b === 6);
  const h = providers.hover.provideHover(d, { line: 0, character: 0 });
  assert(/int/.test(h.contents.value), "hover should say int");
  const d2 = doc(file, "des fiba(na) {\n  redeo na\n}\nxes := \"a\"\n");
  assert.deepStrictEqual(providers.symbols.provideDocumentSymbols(d2).map((s) => s.name), ["fiba", "xes"]);
}

(async () => {
  await withServer();
  await withoutServer();
  console.log("extension smoke test: ok");
  setTimeout(() => process.exit(0), 100);
})().catch((e) => { console.error(e); process.exit(1); });
