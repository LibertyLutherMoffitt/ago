"""``ago lsp``: a language server for Ago over standard input and output.

Pure Python, no dependencies. It speaks the Language Server Protocol
(JSON-RPC with Content-Length framing) and offers:

* diagnostics from the real parser and checker, on open and on every change
* go to definition and find references, scoped the way Ago scopes names
  (one variable per stem in a function; ``xes`` and ``xa`` are the same
  variable), with prelude functions resolving into stdlib/prelude.ago
* rename, which keeps each use's own ending (``xa`` -> ``ya``, ``xes`` -> ``yes``)
* completion of names in scope, of every ending of the stems in scope,
  of functions, builtins and keywords
* hover with the type an ending gives, where the name is declared, and a
  function's signature and the ``#`` comments above it
* document symbols (functions and top-level variables)
"""

from __future__ import annotations

import json
import sys
from typing import Any, Optional

from src import AgoIndex as ix
from src.AgoParser import KEYWORDS

KEYWORD_HELP = {
    "des": "Declare a function, or a lambda: `des (xa) { ... }`.",
    "redeo": "Return a value.",
    "si": "If.",
    "aluid": "Else, or `aluid si` for else-if.",
    "pro": "For loop: `pro ia in 0..X { ... }`.",
    "in": "Used in `pro name in ...`, and as a membership test.",
    "dum": "While loop.",
    "frio": "Break out of a loop.",
    "pergo": "Continue with the next loop iteration.",
    "omitto": "Do nothing (an empty statement).",
    "est": "Equality test.",
    "et": "Logical and.",
    "vel": "Logical or.",
    "non": "Logical not.",
    "verum": "True.",
    "falsus": "False.",
    "inanis": "The null value.",
    "id": "The implicit parameter of a lambda written without one.",
    "tunc": "Then.",
    "inporto": "Import another file.",
}


def _uri_to_path(uri: str) -> str:
    from urllib.parse import unquote, urlparse

    return unquote(urlparse(uri).path)


def _path_to_uri(path) -> str:
    from pathlib import Path

    return Path(path).resolve().as_uri()


def _range(line: int, col: int, length: int) -> dict:
    return {
        "start": {"line": line, "character": col},
        "end": {"line": line, "character": col + length},
    }


class Server:
    def __init__(self, out=None):
        self.out = out or sys.stdout.buffer
        self.docs: dict[str, str] = {}
        self._indexes: dict[str, tuple[str, ix.Index]] = {}
        self.shutdown = False

    # ----------------------------------------------------------- plumbing
    def send(self, msg: dict) -> None:
        body = json.dumps(msg).encode()
        self.out.write(b"Content-Length: %d\r\n\r\n" % len(body) + body)
        self.out.flush()

    def notify(self, method: str, params: Any) -> None:
        self.send({"jsonrpc": "2.0", "method": method, "params": params})

    def index(self, uri: str) -> ix.Index:
        text = self.docs.get(uri, "")
        cached = self._indexes.get(uri)
        if cached and cached[0] is text:
            return cached[1]
        built = ix.build(text)
        self._indexes[uri] = (text, built)
        return built

    def handle(self, msg: dict) -> None:
        method = msg.get("method")
        params = msg.get("params") or {}
        if "id" in msg and method is None:
            return  # a response to something we never send
        handler = getattr(self, "on_" + (method or "").replace("/", "_").replace("$", "S"), None)
        if "id" in msg:
            if handler is None:
                self.send({"jsonrpc": "2.0", "id": msg["id"],
                           "error": {"code": -32601, "message": f"unknown method {method}"}})
                return
            try:
                result = handler(params)
            except Exception as e:  # keep the server alive whatever happens
                self.send({"jsonrpc": "2.0", "id": msg["id"],
                           "error": {"code": -32603, "message": f"{type(e).__name__}: {e}"}})
                return
            self.send({"jsonrpc": "2.0", "id": msg["id"], "result": result})
        elif handler is not None:
            try:
                handler(params)
            except Exception as e:
                self.notify("window/logMessage", {"type": 1, "message": f"ago lsp: {e}"})

    # ----------------------------------------------------------- lifecycle
    def on_initialize(self, params):
        return {
            "capabilities": {
                "textDocumentSync": 1,  # full text on every change
                "definitionProvider": True,
                "referencesProvider": True,
                "renameProvider": {"prepareProvider": True},
                "hoverProvider": True,
                "completionProvider": {"triggerCharacters": []},
                "documentSymbolProvider": True,
                "documentHighlightProvider": True,
            },
            "serverInfo": {"name": "ago-lsp", "version": "0.1.0"},
        }

    def on_initialized(self, params):
        pass

    def on_shutdown(self, params):
        self.shutdown = True
        return None

    def on_exit(self, params):
        raise SystemExit(0 if self.shutdown else 1)

    # ------------------------------------------------------------ documents
    def on_textDocument_didOpen(self, params):
        doc = params["textDocument"]
        self.docs[doc["uri"]] = doc["text"]
        self.publish(doc["uri"])

    def on_textDocument_didChange(self, params):
        uri = params["textDocument"]["uri"]
        changes = params.get("contentChanges") or []
        if changes:
            self.docs[uri] = changes[-1]["text"]
        self.publish(uri)

    def on_textDocument_didSave(self, params):
        pass

    def on_textDocument_didClose(self, params):
        uri = params["textDocument"]["uri"]
        self.docs.pop(uri, None)
        self._indexes.pop(uri, None)
        self.notify("textDocument/publishDiagnostics", {"uri": uri, "diagnostics": []})

    def publish(self, uri: str) -> None:
        text = self.docs.get(uri, "")
        lines = text.split("\n")
        diags = []
        for d in ix.check(text):
            line = max(d["line"] - 1, 0)
            col = max(d["col"] - 1, 0)
            src = lines[line] if line < len(lines) else ""
            word = 1
            while col + word < len(src) and (src[col + word].isalnum() or src[col + word] == "_"):
                word += 1
            from src.AgoExplain import code_for, suggest

            code = code_for(d["message"])
            hint = suggest(d["message"], text)
            message = d["message"] + (f" ({hint})" if hint else "")
            diag = {"range": _range(line, col, word), "severity": 1,
                    "source": "ago", "message": message}
            if code:
                diag["code"] = code
            diags.append(diag)
        self.notify("textDocument/publishDiagnostics", {"uri": uri, "diagnostics": diags})

    # ------------------------------------------------------------- helpers
    def _at(self, params) -> tuple[str, ix.Index, Optional[ix.Token]]:
        uri = params["textDocument"]["uri"]
        pos = params["position"]
        index = self.index(uri)
        return uri, index, index.token_at(pos["line"], pos["character"])

    def _prelude_fn(self, name: str) -> Optional[ix.Function]:
        return ix.prelude()[1].function_by_stem(name)

    def _is_function_use(self, index: ix.Index, tok: ix.Token) -> bool:
        return not tok.after_dot and not index.is_variable(tok)

    # ---------------------------------------------------------- navigation
    def on_textDocument_definition(self, params):
        uri, index, tok = self._at(params)
        if tok is None or tok.after_dot:
            return None
        stem = ix.split_name(tok.name)[0]
        if index.is_variable(tok):
            d = index.decls[(tok.scope, stem)]
            return {"uri": uri, "range": _range(d.line, d.col, len(d.name))}
        fn = index.function_by_stem(tok.name)
        if fn:
            return {"uri": uri, "range": _range(fn.line, fn.col, len(fn.name))}
        fn = self._prelude_fn(tok.name)
        if fn:
            return {"uri": _path_to_uri(ix.PRELUDE_FILE),
                    "range": _range(fn.line, fn.col, len(fn.name))}
        return None

    def on_textDocument_references(self, params):
        uri, index, tok = self._at(params)
        if tok is None:
            return []
        return [{"uri": uri, "range": _range(t.line, t.col, len(t.name))}
                for t in index.same_symbol(tok)]

    def on_textDocument_documentHighlight(self, params):
        uri, index, tok = self._at(params)
        if tok is None:
            return []
        return [{"range": _range(t.line, t.col, len(t.name))} for t in index.same_symbol(tok)]

    def on_textDocument_prepareRename(self, params):
        uri, index, tok = self._at(params)
        if tok is None or tok.after_dot or ix.split_name(tok.name)[0] is None:
            return None
        return _range(tok.line, tok.col, len(tok.name))

    def on_textDocument_rename(self, params):
        uri, index, tok = self._at(params)
        if tok is None:
            return None
        new_name = params["newName"]
        new_stem, new_ending = ix.split_name(new_name)
        old_stem, old_ending = ix.split_name(tok.name)
        if old_stem is None:
            raise ValueError(f"'{tok.name}' has no type ending, so it cannot be renamed")
        if new_stem is None:
            raise ValueError(f"'{new_name}' has no type ending")
        if new_name in KEYWORDS:
            raise ValueError(f"'{new_name}' is a keyword")
        # A new name may change the stem, the ending, or both. Other uses
        # keep their own ending and take the new stem.
        if new_ending != old_ending:
            # the user retyped this one use; give every use the new stem
            # (changing the declared type is done by editing the declaration)
            pass
        edits = []
        for t in index.same_symbol(tok):
            stem, ending = ix.split_name(t.name)
            text = new_name if t is tok else new_stem + (ending or "")
            edits.append({"range": _range(t.line, t.col, len(t.name)), "newText": text})
        return {"changes": {uri: edits}}

    # ---------------------------------------------------------------- hover
    def on_textDocument_hover(self, params):
        uri, index, tok = self._at(params)
        if tok is None:
            return None
        md = self._describe(index, tok)
        if not md:
            return None
        return {"contents": {"kind": "markdown", "value": md},
                "range": _range(tok.line, tok.col, len(tok.name))}

    def _describe(self, index: ix.Index, tok: ix.Token) -> Optional[str]:
        name = tok.name
        if name in KEYWORDS:
            return f"**{name}** (keyword): {KEYWORD_HELP.get(name, '')}"
        if tok.after_dot:
            t = ix.type_of(name)
            return f"struct field `{name}`" + (f": {t}" if t else "")
        if index.is_variable(tok):
            stem, ending = ix.split_name(name)
            d = index.decls[(tok.scope, stem)]
            kind = ix.ENDING_TYPES[ending]
            lines = [f"```ago\n{name}: {kind}\n```"]
            if d.name != name:
                dk = ix.ENDING_TYPES[ix.split_name(d.name)[1]]
                lines.append(f"Reads `{d.name}` ({dk}) as {kind}.")
            lines.append(f"Declared on line {d.line + 1}"
                         + (f" in `{d.scope}`." if d.scope else " at top level."))
            return "\n\n".join(lines)
        fn = index.function_by_stem(name) or self._prelude_fn(name)
        if fn:
            ret = ix.type_of(name) or "?"
            where = "" if index.function_by_stem(name) else " (stdlib prelude)"
            out = f"```ago\n{fn.signature}\n```\nReturns {ret}{where}."
            if fn.name != name:
                out += f" Called as `{name}`, its result is read as {ret}."
            if fn.doc:
                out += "\n\n" + fn.doc
            return out
        if name in ix.BUILTINS:
            sig, desc = ix.BUILTINS[name]
            return f"```ago\n{sig}\n```\n{desc} (builtin)"
        t = ix.type_of(name)
        if t:
            return f"`{name}`: {t} (from the ending)"
        return None

    # ----------------------------------------------------------- completion
    def on_textDocument_completion(self, params):
        uri = params["textDocument"]["uri"]
        line = params["position"]["line"]
        index = self.index(uri)
        scope = index.scope_at(line)
        items: dict[str, dict] = {}

        def add(label, kind, detail, doc=None):
            if label not in items:
                item = {"label": label, "kind": kind, "detail": detail}
                if doc:
                    item["documentation"] = {"kind": "markdown", "value": doc}
                items[label] = item

        # variables in scope (top-level names are visible to the top level only)
        for d in index.scope_names(scope):
            stem = ix.split_name(d.name)[0]
            add(d.name, 6, ix.type_of(d.name))
            # the same variable read through every other ending
            for ending, t in ix.ENDING_TYPES.items():
                if ending in ("o", "e"):
                    continue
                add(stem + ending, 6, f"{t}: {d.name} read as {t}")
        for fn in list(index.functions.values()) + list(ix.prelude()[1].functions.values()):
            add(fn.name, 3, fn.signature, fn.doc or None)
        for name, (sig, desc) in ix.BUILTINS.items():
            add(name, 3, sig, desc)
        for kw in sorted(KEYWORDS):
            add(kw, 14, "keyword", KEYWORD_HELP.get(kw))
        return {"isIncomplete": False, "items": list(items.values())}

    # -------------------------------------------------------------- symbols
    def on_textDocument_documentSymbol(self, params):
        uri = params["textDocument"]["uri"]
        index = self.index(uri)
        out = []
        for fn in index.functions.values():
            r = {"start": {"line": fn.line, "character": 0},
                 "end": {"line": max(fn.end_line, fn.line), "character": 0}}
            out.append({"name": fn.name, "detail": fn.signature, "kind": 12,
                        "range": r, "selectionRange": _range(fn.line, fn.col, len(fn.name))})
        for d in index.scope_names(""):
            r = _range(d.line, d.col, len(d.name))
            out.append({"name": d.name, "detail": ix.type_of(d.name) or "", "kind": 13,
                        "range": r, "selectionRange": r})
        out.sort(key=lambda s: s["range"]["start"]["line"])
        return out


def read_message(stream) -> Optional[dict]:
    length = None
    while True:
        line = stream.readline()
        if not line:
            return None
        line = line.strip()
        if not line:
            break
        if line.lower().startswith(b"content-length:"):
            length = int(line.split(b":", 1)[1])
    if length is None:
        return None
    return json.loads(stream.read(length))


def main(argv=None) -> int:
    server = Server()
    stdin = sys.stdin.buffer
    while True:
        msg = read_message(stdin)
        if msg is None:
            return 0
        try:
            server.handle(msg)
        except SystemExit as e:
            return int(e.code or 0)


if __name__ == "__main__":
    sys.exit(main())
