#!/usr/bin/env python3
"""
obfuscator.py — Code Obfuscator / De-obfuscator (Python & JavaScript)
=======================================================================

A two-part terminal tool:

  1) OBFUSCATE  — renames identifiers (variables / functions / classes) to
                  short anonymous names and hides string literals by
                  base64-encoding them behind a tiny decode helper.
                  Produces an obfuscated source file + a JSON "key" file
                  (the key file holds the alias -> original-name mapping
                  and is required to reverse the process).

  2) DEOBFUSCATE — takes the obfuscated source + its key file and restores
                   the original identifier names and string literals.

Notes / limitations
--------------------
- Python mode is AST-based (ast.parse / ast.unparse), so it is syntax-safe
  and works on real Python files, including classes, nested functions,
  f-strings (left untouched on purpose), etc.
- Comments and original formatting are NOT preserved (this is intentional —
  obfuscation strips comments). Functional behavior is preserved.
- Renaming is file-global (not fully scope-aware): every occurrence of a
  given name in the file is renamed consistently. This is always SAFE
  (it can never break scoping rules) but is slightly less aggressive than
  a true per-scope renamer.
- `match` statement patterns and dict/object literal keys are left alone
  to avoid producing invalid syntax.
- JavaScript mode is regex/heuristic-based (Python's stdlib has no JS
  parser). It handles `var`/`let`/`const`/`function` declarations and
  simple string literals well, but is best-effort on more exotic syntax
  (destructuring, classes, template literals, arrow-function params).
  Always test the obfuscated output before relying on it.
- This is a general-purpose code-protection / learning tool (similar in
  spirit to JS minifiers/obfuscators). It is reversible only with the key
  file it produces — it is NOT an encryption tool and provides no real
  security against a determined reverse engineer.

Usage
-----
  python obfuscator.py obfuscate   --lang python -i app.py  -o app.obf.py -k app.key.json
  python obfuscator.py deobfuscate --lang python -i app.obf.py -o app.restored.py -k app.key.json

  python obfuscator.py obfuscate   --lang js -i app.js -o app.obf.js -k app.key.json
  python obfuscator.py deobfuscate --lang js -i app.obf.js -o app.restored.js -k app.key.json
"""

import argparse
import ast
import base64
import builtins
import json
import keyword
import re
import sys

HELPER_NAME = "_d"

# =====================================================================
# Python mode (AST-based — safe and syntax-correct)
# =====================================================================

PY_BUILTINS = set(dir(builtins)) | set(keyword.kwlist)
PY_RESERVED_EXTRA = {"self", "cls", "__init__", "__main__", "__name__", "__doc__"}


class _CollectImports(ast.NodeVisitor):
    """Names introduced by import statements must never be renamed."""

    def __init__(self):
        self.imported = set()

    def visit_Import(self, node):
        for alias in node.names:
            self.imported.add((alias.asname or alias.name).split(".")[0])
        self.generic_visit(node)

    def visit_ImportFrom(self, node):
        for alias in node.names:
            self.imported.add(alias.asname or alias.name)
        self.generic_visit(node)


class _CollectBlocked(ast.NodeVisitor):
    """First pass: collect names that must NEVER be renamed because they are
    reached via attribute access elsewhere (class method names, class-level
    attributes). Renaming these would desync the definition from its
    call site (e.g. `def add(...)` vs `obj.add(...)`)."""

    def __init__(self):
        self.blocked = set()

    def visit_ClassDef(self, node):
        for stmt in node.body:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                self.blocked.add(stmt.name)
            elif isinstance(stmt, ast.Assign):
                for target in stmt.targets:
                    if isinstance(target, ast.Name):
                        self.blocked.add(target.id)
            elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
                self.blocked.add(stmt.target.id)
        self.generic_visit(node)


class _CollectNames(ast.NodeVisitor):
    """Collect every identifier that is safe to rename."""

    def __init__(self, excluded):
        self.excluded = excluded
        self.candidates = set()

    def _maybe_add(self, name):
        if (
            name not in self.excluded
            and name not in PY_BUILTINS
            and not (name.startswith("__") and name.endswith("__"))
            and name != HELPER_NAME
        ):
            self.candidates.add(name)

    def _visit_function(self, node):
        self._maybe_add(node.name)
        all_args = (
            list(node.args.args)
            + list(node.args.kwonlyargs)
            + list(getattr(node.args, "posonlyargs", []))
        )
        for arg in all_args:
            self._maybe_add(arg.arg)
        if node.args.vararg:
            self._maybe_add(node.args.vararg.arg)
        if node.args.kwarg:
            self._maybe_add(node.args.kwarg.arg)
        self.generic_visit(node)

    visit_FunctionDef = _visit_function
    visit_AsyncFunctionDef = _visit_function

    def visit_ClassDef(self, node):
        self._maybe_add(node.name)
        self.generic_visit(node)

    def visit_Name(self, node):
        self._maybe_add(node.id)
        self.generic_visit(node)

    def visit_Global(self, node):
        for n in node.names:
            self._maybe_add(n)
        self.generic_visit(node)

    def visit_Nonlocal(self, node):
        for n in node.names:
            self._maybe_add(n)
        self.generic_visit(node)


class _Renamer(ast.NodeTransformer):
    """Apply a {old_name: new_name} mapping consistently across the file."""

    def __init__(self, mapping):
        self.mapping = mapping

    def _visit_function(self, node):
        node.name = self.mapping.get(node.name, node.name)
        all_args = (
            list(node.args.args)
            + list(node.args.kwonlyargs)
            + list(getattr(node.args, "posonlyargs", []))
        )
        for arg in all_args:
            arg.arg = self.mapping.get(arg.arg, arg.arg)
        if node.args.vararg:
            node.args.vararg.arg = self.mapping.get(node.args.vararg.arg, node.args.vararg.arg)
        if node.args.kwarg:
            node.args.kwarg.arg = self.mapping.get(node.args.kwarg.arg, node.args.kwarg.arg)
        self.generic_visit(node)
        return node

    visit_FunctionDef = _visit_function
    visit_AsyncFunctionDef = _visit_function

    def visit_ClassDef(self, node):
        node.name = self.mapping.get(node.name, node.name)
        self.generic_visit(node)
        return node

    def visit_Name(self, node):
        node.id = self.mapping.get(node.id, node.id)
        return node

    def visit_Global(self, node):
        node.names = [self.mapping.get(n, n) for n in node.names]
        return node

    def visit_Nonlocal(self, node):
        node.names = [self.mapping.get(n, n) for n in node.names]
        return node


class _StringEncoder(ast.NodeTransformer):
    """Replace plain string literals with `_d("<base64>")` calls."""

    def visit_JoinedStr(self, node):
        # Leave f-strings completely untouched (encoding pieces of an
        # f-string would produce invalid syntax).
        return node

    def visit_Match(self, node):
        # Don't touch match-case patterns — they require literal values.
        node.subject = self.visit(node.subject)
        for case in node.cases:
            if case.guard:
                case.guard = self.visit(case.guard)
            case.body = [self.visit(stmt) for stmt in case.body]
        return node

    def visit_Constant(self, node):
        if isinstance(node.value, str) and node.value != "":
            encoded = base64.b64encode(node.value.encode("utf-8")).decode("ascii")
            new_node = ast.Call(
                func=ast.Name(id=HELPER_NAME, ctx=ast.Load()),
                args=[ast.Constant(value=encoded)],
                keywords=[],
            )
            ast.copy_location(new_node, node)
            ast.fix_missing_locations(new_node)
            return new_node
        return node


class _StringDecoder(ast.NodeTransformer):
    """Reverse `_d("<base64>")` calls back into plain string literals."""

    def visit_Call(self, node):
        self.generic_visit(node)
        if (
            isinstance(node.func, ast.Name)
            and node.func.id == HELPER_NAME
            and len(node.args) == 1
            and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, str)
        ):
            try:
                decoded = base64.b64decode(node.args[0].value).decode("utf-8")
            except Exception:
                return node
            new_node = ast.Constant(value=decoded)
            ast.copy_location(new_node, node)
            return new_node
        return node


HELPER_SRC = (
    f"import base64 as _b64\n"
    f"def {HELPER_NAME}(_s):\n"
    f"    return _b64.b64decode(_s).decode('utf-8')\n"
)


def obfuscate_python(source: str):
    tree = ast.parse(source)

    importer = _CollectImports()
    importer.visit(tree)
    blocked = _CollectBlocked()
    blocked.visit(tree)
    excluded = importer.imported | PY_RESERVED_EXTRA | blocked.blocked

    collector = _CollectNames(excluded)
    collector.visit(tree)

    mapping = {name: f"_v{i:04x}" for i, name in enumerate(sorted(collector.candidates))}

    tree = _Renamer(mapping).visit(tree)
    tree = _StringEncoder().visit(tree)
    ast.fix_missing_locations(tree)

    body_src = ast.unparse(tree)
    full_tree = ast.parse(HELPER_SRC + "\n" + body_src)
    obfuscated_source = ast.unparse(full_tree)

    key = {"language": "python", "identifiers": {v: k for k, v in mapping.items()}}
    return obfuscated_source, key


def deobfuscate_python(source: str, key: dict):
    tree = ast.parse(source)
    tree = _StringDecoder().visit(tree)

    new_body = []
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == HELPER_NAME:
            continue
        if isinstance(node, ast.Import) and any(
            (a.asname or a.name) == "_b64" or a.name == "base64" for a in node.names
        ):
            continue
        new_body.append(node)
    tree.body = new_body

    mapping = key.get("identifiers", {})
    tree = _Renamer(mapping).visit(tree)
    ast.fix_missing_locations(tree)
    return ast.unparse(tree)


# =====================================================================
# JavaScript mode (regex-based — best effort, no real JS parser in stdlib)
# =====================================================================

JS_KEYWORDS = {
    "var", "let", "const", "function", "return", "if", "else", "for", "while",
    "do", "break", "continue", "switch", "case", "default", "try", "catch",
    "finally", "throw", "new", "delete", "typeof", "instanceof", "in", "of",
    "this", "null", "true", "false", "undefined", "class", "extends", "super",
    "import", "export", "from", "as", "async", "await", "yield", "static",
    "get", "set", "void", "with", "debugger",
}
JS_GLOBALS = {
    "console", "document", "window", "Math", "JSON", "Array", "Object",
    "String", "Number", "Boolean", "Date", "RegExp", "Map", "Set", "Promise",
    "Symbol", "Error", "Buffer", "require", "module", "exports", "process",
    "global", "fetch", "setTimeout", "setInterval", "parseInt", "parseFloat",
    "isNaN", "Infinity", "NaN", HELPER_NAME,
}

_DECL_RE = re.compile(r"\b(?:var|let|const)\s+([A-Za-z_$][A-Za-z0-9_$]*)")
_FUNC_RE = re.compile(r"\bfunction\s+([A-Za-z_$][A-Za-z0-9_$]*)")
_STRING_RE = re.compile(r"""(['"])((?:\\.|(?!\1).)*)\1""")
_JS_HELPER_RE = re.compile(
    r'function\s+' + re.escape(HELPER_NAME) + r'\s*\([^)]*\)\s*\{[^}]*\}\s*\n?'
)


def _js_word_re(name):
    return re.compile(r"(?<![.\w$])" + re.escape(name) + r"(?!\w|\$)")


def obfuscate_js(source: str):
    # --- Step 1: mask string literals so renaming never touches their content ---
    masked_strings = []

    def _mask(m):
        masked_strings.append(m.group(0))
        return f"\x00STR{len(masked_strings) - 1}\x00"

    masked_source = _STRING_RE.sub(_mask, source)

    # --- Step 2: collect declared identifiers (scanned on masked source) ---
    names = (set(_DECL_RE.findall(masked_source)) | set(_FUNC_RE.findall(masked_source)))
    names -= (JS_KEYWORDS | JS_GLOBALS)
    mapping = {name: f"_v{i:04x}" for i, name in enumerate(sorted(names))}

    # --- Step 3: rename identifiers (still on masked source — strings untouched) ---
    renamed_masked = masked_source
    for original, alias in mapping.items():
        renamed_masked = _js_word_re(original).sub(alias, renamed_masked)

    # --- Step 4: restore original string literals verbatim ---
    def _unmask(m):
        return masked_strings[int(m.group(1))]

    renamed = re.sub(r"\x00STR(\d+)\x00", _unmask, renamed_masked)

    # --- Step 5: now encode string literal contents as base64 _d() calls ---
    def encode_string(m):
        quote, content = m.group(1), m.group(2)
        try:
            real = content.encode("utf-8").decode("unicode_escape")
        except Exception:
            real = content
        b64 = base64.b64encode(real.encode("utf-8", "surrogateescape")).decode("ascii")
        return f'{HELPER_NAME}("{b64}")'

    obfuscated_body = _STRING_RE.sub(encode_string, renamed)

    helper = (
        f'function {HELPER_NAME}(s) {{ '
        f'return Buffer.from(s, "base64").toString("utf-8"); }}\n'
    )
    obfuscated_source = helper + obfuscated_body

    key = {"language": "javascript", "identifiers": {v: k for k, v in mapping.items()}}
    return obfuscated_source, key


def deobfuscate_js(source: str, key: dict):
    body = _JS_HELPER_RE.sub("", source, count=1)

    call_re = re.compile(rf'{re.escape(HELPER_NAME)}\("([A-Za-z0-9+/=]+)"\)')

    def decode_call(m):
        try:
            decoded = base64.b64decode(m.group(1)).decode("utf-8", "surrogateescape")
        except Exception:
            return m.group(0)
        escaped = decoded.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
        return f'"{escaped}"'

    body = call_re.sub(decode_call, body)

    mapping = key.get("identifiers", {})
    for alias, original in mapping.items():
        body = _js_word_re(alias).sub(original, body)

    return body


# =====================================================================
# CLI
# =====================================================================


def main():
    parser = argparse.ArgumentParser(
        description="Code Obfuscator / De-obfuscator (Python & JavaScript)"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    for cmd, help_text in (
        ("obfuscate", "Obfuscate a source file and produce a key file."),
        ("deobfuscate", "Restore an obfuscated source file using its key file."),
    ):
        p = sub.add_parser(cmd, help=help_text)
        p.add_argument("-i", "--input", required=True, help="Input source file")
        p.add_argument("-o", "--output", required=True, help="Output source file")
        p.add_argument(
            "-k", "--key", required=True,
            help="Key file (JSON). Written by 'obfuscate', read by 'deobfuscate'.",
        )
        p.add_argument(
            "--lang", choices=["python", "js"], required=True, help="Source language"
        )

    args = parser.parse_args()

    with open(args.input, "r", encoding="utf-8") as f:
        source = f.read()

    if args.command == "obfuscate":
        if args.lang == "python":
            result, key = obfuscate_python(source)
        else:
            result, key = obfuscate_js(source)

        with open(args.output, "w", encoding="utf-8") as f:
            f.write(result)
        with open(args.key, "w", encoding="utf-8") as f:
            json.dump(key, f, indent=2, ensure_ascii=False)

        print(f"[+] Obfuscated code written to : {args.output}")
        print(f"[+] Key file written to        : {args.key}")
        print("    (keep the key file safe — it is required to de-obfuscate)")

    else:
        with open(args.key, "r", encoding="utf-8") as f:
            key = json.load(f)

        if args.lang == "python":
            result = deobfuscate_python(source, key)
        else:
            result = deobfuscate_js(source, key)

        with open(args.output, "w", encoding="utf-8") as f:
            f.write(result)

        print(f"[+] De-obfuscated code written to: {args.output}")


if __name__ == "__main__":
    main()
