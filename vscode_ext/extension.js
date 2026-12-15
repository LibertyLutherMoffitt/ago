// Ago language support for VS Code.
//
// No dependencies and no build step: this file is the whole extension.
//  * the `ago lsp` language server: diagnostics, go to definition, find
//    references, rename, completion, hover, highlights and outline
//  * commands: Run File (Ctrl/Cmd+F5), Check File, Show Generated Rust,
//    Format File (`ago fmt`)
//  * if the language server cannot start (an older compiler), diagnostics
//    come from `ago FILE --check --json` and hover/outline from the endings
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

/** Run `ago [sub] <file> <args>` through the shell (ago.command may be multi-word). */
function runAgo(file, args, cwd, sub = "") {
  return new Promise((resolve) => {
    const cmd = `${agoCommand()} ${sub} ${quote(file)} ${args.join(" ")}`;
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

// -------------------------------------------------------------- language server

/** A minimal LSP client: Content-Length framed JSON-RPC over `ago lsp`. */
class LspClient {
  constructor(command, onNotify) {
    this.nextId = 1;
    this.pending = new Map();
    this.buf = Buffer.alloc(0);
    this.onNotify = onNotify;
    this.dead = false;
    this.proc = cp.spawn(command, { shell: true, stdio: ["pipe", "pipe", "ignore"] });
    this.proc.on("error", () => this.fail());
    this.proc.on("exit", () => this.fail());
    this.proc.stdout.on("data", (chunk) => this.read(chunk));
  }

  fail() {
    this.dead = true;
    for (const { reject } of this.pending.values()) reject(new Error("ago lsp stopped"));
    this.pending.clear();
  }

  read(chunk) {
    this.buf = Buffer.concat([this.buf, chunk]);
    for (;;) {
      const sep = this.buf.indexOf("\r\n\r\n");
      if (sep < 0) return;
      const m = /Content-Length:\s*(\d+)/i.exec(this.buf.slice(0, sep).toString());
      const len = m ? Number(m[1]) : 0;
      if (this.buf.length < sep + 4 + len) return;
      const body = this.buf.slice(sep + 4, sep + 4 + len).toString("utf8");
      this.buf = this.buf.slice(sep + 4 + len);
      let msg;
      try { msg = JSON.parse(body); } catch (_) { continue; }
      if (msg.id !== undefined && this.pending.has(msg.id)) {
        const { resolve, reject } = this.pending.get(msg.id);
        this.pending.delete(msg.id);
        if (msg.error) reject(new Error(msg.error.message)); else resolve(msg.result);
      } else if (msg.method) {
        this.onNotify(msg.method, msg.params);
      }
    }
  }

  write(msg) {
    if (this.dead) return;
    const body = Buffer.from(JSON.stringify(Object.assign({ jsonrpc: "2.0" }, msg)), "utf8");
    this.proc.stdin.write(`Content-Length: ${body.length}\r\n\r\n`);
    this.proc.stdin.write(body);
  }

  request(method, params, timeout = 10000) {
    if (this.dead) return Promise.reject(new Error("ago lsp stopped"));
    const id = this.nextId++;
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        this.pending.delete(id);
        reject(new Error(`ago lsp: ${method} timed out`));
      }, timeout);
      this.pending.set(id, {
        resolve: (v) => { clearTimeout(timer); resolve(v); },
        reject: (e) => { clearTimeout(timer); reject(e); },
      });
      this.write({ id, method, params });
    });
  }

  notify(method, params) { this.write({ method, params }); }

  stop() {
    if (this.dead) return;
    this.request("shutdown", null, 2000).catch(() => {}).then(() => {
      this.notify("exit", null);
      setTimeout(() => this.proc.kill(), 500);
    });
  }
}

const toPos = (p) => new vscode.Position(p.line, p.character);
const toRange = (r) => new vscode.Range(r.start.line, r.start.character, r.end.line, r.end.character);
const fromPos = (p) => ({ line: p.line, character: p.character });
const docId = (doc) => ({ uri: doc.uri.toString() });
const toLocation = (l) => new vscode.Location(vscode.Uri.parse(l.uri), toRange(l.range));

/** Start `ago lsp` and register its providers; resolves false if it cannot start. */
async function startLanguageServer(context, collection) {
  const docs = new Map(); // uri string -> TextDocument
  const client = new LspClient(`${agoCommand()} lsp`, (method, params) => {
    if (method !== "textDocument/publishDiagnostics" || config().get("diagnostics") === "off") return;
    const doc = docs.get(params.uri);
    if (!doc) return;
    collection.set(doc.uri, params.diagnostics.map((d) => {
      const diag = new vscode.Diagnostic(toRange(d.range), d.message, vscode.DiagnosticSeverity.Error);
      diag.source = "ago";
      if (d.code) diag.code = d.code;
      return diag;
    }));
  });
  try {
    await client.request("initialize", { processId: process.pid, rootUri: null, capabilities: {} }, 15000);
  } catch (_) {
    client.stop();
    return false;
  }
  client.notify("initialized", {});

  const versions = new Map();
  const open = (doc) => {
    if (doc.languageId !== "ago") return;
    const uri = doc.uri.toString();
    docs.set(uri, doc);
    versions.set(uri, 1);
    client.notify("textDocument/didOpen",
      { textDocument: { uri, languageId: "ago", version: 1, text: doc.getText() } });
  };
  const change = (doc) => {
    const uri = doc.uri.toString();
    if (!docs.has(uri)) return open(doc);
    const v = (versions.get(uri) || 1) + 1;
    versions.set(uri, v);
    client.notify("textDocument/didChange",
      { textDocument: { uri, version: v }, contentChanges: [{ text: doc.getText() }] });
  };
  const mode = () => config().get("diagnostics");
  // Requests carry the latest text: send it first if it was held back.
  const sync = (doc) => { if (mode() !== "onType") change(doc); };
  const at = (doc, pos) => { sync(doc); return { textDocument: docId(doc), position: fromPos(pos) }; };
  const quiet = (p) => p.catch(() => null);

  context.subscriptions.push(
    { dispose: () => client.stop() },
    vscode.workspace.onDidOpenTextDocument(open),
    vscode.workspace.onDidChangeTextDocument((e) => {
      if (e.document.languageId === "ago" && mode() === "onType") change(e.document);
    }),
    vscode.workspace.onDidSaveTextDocument((d) => d.languageId === "ago" && change(d)),
    vscode.workspace.onDidCloseTextDocument((d) => {
      const uri = d.uri.toString();
      if (!docs.has(uri)) return;
      docs.delete(uri);
      client.notify("textDocument/didClose", { textDocument: { uri } });
      collection.delete(d.uri);
    }),
    vscode.languages.registerDefinitionProvider("ago", {
      provideDefinition: async (doc, pos) => {
        const r = await quiet(client.request("textDocument/definition", at(doc, pos)));
        return r ? toLocation(r) : null;
      },
    }),
    vscode.languages.registerReferenceProvider("ago", {
      provideReferences: async (doc, pos) => {
        const r = await quiet(client.request("textDocument/references",
          Object.assign(at(doc, pos), { context: { includeDeclaration: true } })));
        return (r || []).map(toLocation);
      },
    }),
    vscode.languages.registerDocumentHighlightProvider("ago", {
      provideDocumentHighlights: async (doc, pos) => {
        const r = await quiet(client.request("textDocument/documentHighlight", at(doc, pos)));
        return (r || []).map((h) => new vscode.DocumentHighlight(toRange(h.range)));
      },
    }),
    vscode.languages.registerRenameProvider("ago", {
      prepareRename: async (doc, pos) => {
        const r = await client.request("textDocument/prepareRename", at(doc, pos));
        if (!r) throw new Error("This name cannot be renamed.");
        return toRange(r);
      },
      provideRenameEdits: async (doc, pos, newName) => {
        const r = await client.request("textDocument/rename", Object.assign(at(doc, pos), { newName }));
        const edit = new vscode.WorkspaceEdit();
        for (const [uri, edits] of Object.entries((r && r.changes) || {})) {
          for (const e of edits) edit.replace(vscode.Uri.parse(uri), toRange(e.range), e.newText);
        }
        return edit;
      },
    }),
    vscode.languages.registerCompletionItemProvider("ago", {
      provideCompletionItems: async (doc, pos) => {
        const r = await quiet(client.request("textDocument/completion", at(doc, pos)));
        return ((r && r.items) || []).map((i) => {
          // LSP kinds are 1 more than vscode.CompletionItemKind values
          const item = new vscode.CompletionItem(i.label, (i.kind || 1) - 1);
          item.detail = i.detail;
          if (i.documentation) item.documentation = new vscode.MarkdownString(i.documentation.value);
          return item;
        });
      },
    }),
    vscode.languages.registerHoverProvider("ago", {
      provideHover: async (doc, pos) => {
        const r = await quiet(client.request("textDocument/hover", at(doc, pos)));
        if (!r) return null;
        return new vscode.Hover(new vscode.MarkdownString(r.contents.value), r.range && toRange(r.range));
      },
    }),
    vscode.languages.registerDocumentSymbolProvider("ago", {
      provideDocumentSymbols: async (doc) => {
        sync(doc);
        const r = await quiet(client.request("textDocument/documentSymbol", { textDocument: docId(doc) }));
        // LSP SymbolKind values are 1 more than vscode.SymbolKind values
        return (r || []).map((s) => new vscode.DocumentSymbol(
          s.name, s.detail || "", s.kind - 1, toRange(s.range), toRange(s.selectionRange)));
      },
    }),
  );
  vscode.workspace.textDocuments.forEach(open);
  return true;
}

/** Whole-document formatting through `ago fmt --stdout` (on a temp copy). */
const formattingProvider = {
  async provideDocumentFormattingEdits(doc) {
    const tmp = path.join(os.tmpdir(), `ago-fmt-${process.pid}-${path.basename(doc.fileName)}`);
    fs.writeFileSync(tmp, doc.getText());
    const res = await runAgo(tmp, ["--stdout"], path.dirname(tmp), "fmt");
    fs.rmSync(tmp, { force: true });
    if (res.code !== 0) {
      vscode.window.showErrorMessage(`Ago: ${(res.stderr || "fmt failed").trim().split("\n")[0]}`);
      return [];
    }
    if (res.stdout === doc.getText()) return [];
    const last = doc.lineAt(doc.lineCount - 1);
    return [vscode.TextEdit.replace(new vscode.Range(0, 0, doc.lineCount - 1, last.text.length), res.stdout)];
  },
};

// ------------------------------------------------------------------ lifecycle

async function activate(context) {
  const collection = vscode.languages.createDiagnosticCollection("ago");
  context.subscriptions.push(
    collection,
    vscode.commands.registerCommand("ago.run", runFile),
    vscode.commands.registerCommand("ago.check", () => checkFile(collection)),
    vscode.commands.registerCommand("ago.showRust", showRust),
    vscode.commands.registerCommand("ago.format",
      () => vscode.commands.executeCommand("editor.action.formatDocument")),
    vscode.languages.registerDocumentFormattingEditProvider("ago", formattingProvider),
  );
  if (config().get("languageServer") !== false && await startLanguageServer(context, collection)) {
    return;
  }
  // Fallback without the language server: the CLI and the endings.
  const mode = () => config().get("diagnostics");
  context.subscriptions.push(
    vscode.workspace.onDidOpenTextDocument((d) => mode() !== "off" && schedule(d, collection, 0)),
    vscode.workspace.onDidSaveTextDocument((d) => mode() !== "off" && schedule(d, collection, 0)),
    vscode.workspace.onDidChangeTextDocument((e) => mode() === "onType" && schedule(e.document, collection, 400)),
    vscode.workspace.onDidCloseTextDocument((d) => collection.delete(d.uri)),
    vscode.languages.registerHoverProvider("ago", hoverProvider),
    vscode.languages.registerDocumentSymbolProvider("ago", symbolProvider),
  );
  if (mode() !== "off") {
    vscode.workspace.textDocuments.forEach((d) => schedule(d, collection, 0));
  }
}

function deactivate() {}

module.exports = { activate, deactivate };
