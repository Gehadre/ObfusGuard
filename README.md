# 🛡️ Code Obfuscator / De-Obfuscator

A two-part command-line tool that **obfuscates** Python and JavaScript source code (renames identifiers, hides string literals) and can **fully reverse the process** using a generated key file.

Built as a learning/portfolio project to explore AST-based source transformation in Python and reversible code-protection techniques.

---

## ✨ Features

- **Two clear modes**: `obfuscate` and `deobfuscate`, driven from one CLI.
- **Python mode** — AST-based (`ast.parse` / `ast.unparse`), so it's syntax-safe:
  - Renames variables, functions, classes, and parameters to anonymous names (`_v0001`, `_v0002`, ...).
  - Leaves class **method names** and **class attributes** untouched (so `obj.method()` still works after obfuscation).
  - Encodes string literals as Base64, decoded at runtime via an injected helper.
  - Strips comments/docstrings from the obfuscated output.
- **JavaScript mode** — regex/heuristic-based (no JS parser in Python's stdlib):
  - Renames `var` / `let` / `const` / `function` declarations consistently.
  - Encodes string literals the same way as the Python mode.
  - Skips renaming inside string contents (so `"Current total is:"` stays intact).
- **Fully reversible** — every `obfuscate` run produces a JSON **key file**; running `deobfuscate` with that key restores the original names and string values.
- **Verified round-trip** — obfuscated output was tested end-to-end with both `python3` and `node` to confirm identical runtime behavior before/after.

---

## ⚙️ How It Works

| Step | Python mode | JavaScript mode |
|---|---|---|
| 1. Parse | Real AST via `ast.parse` | Regex scan for `var`/`let`/`const`/`function` |
| 2. Identify safe-to-rename names | Skip imports, builtins, dunders, `self`/`cls`, method names & class attributes | Skip JS keywords & common globals (`console`, `Math`, etc.) |
| 3. Rename | `ast.NodeTransformer` rewrites `Name`/`FunctionDef`/`ClassDef` nodes | Word-boundary regex substitution (string contents masked first) |
| 4. Hide strings | Wrap each string literal in `_d("<base64>")` | Same, using `Buffer.from(s, "base64")` as the decoder |
| 5. Output | `ast.unparse()` → clean obfuscated `.py` | Reassembled `.js` text |
| 6. Key file | `{ "language": ..., "identifiers": { alias: original } }` | Same format |

De-obfuscation simply reverses steps 4 → 3 → strips the injected helper function, using the key file to map aliases back to their original names.

---

## 📦 Requirements

- Python **3.9+** (uses `ast.unparse`, added in 3.9)
- No third-party dependencies — standard library only
- Node.js is only needed if you want to *run* obfuscated JavaScript output (the tool itself doesn't require it)

---

## 🚀 Usage

```bash
# --- Python ---
python3 obfuscator.py obfuscate   --lang python -i app.py     -o app.obf.py -k app.key.json
python3 obfuscator.py deobfuscate --lang python -i app.obf.py -o app.restored.py -k app.key.json

# --- JavaScript ---
python3 obfuscator.py obfuscate   --lang js -i app.js     -o app.obf.js -k app.key.json
python3 obfuscator.py deobfuscate --lang js -i app.obf.js -o app.restored.js -k app.key.json
```

### CLI options

```
usage: obfuscator.py [-h] {obfuscate,deobfuscate} ...

  -i, --input    Input source file
  -o, --output   Output source file
  -k, --key      JSON key file (written by obfuscate, read by deobfuscate)
  --lang         python | js
```

> ⚠️ Keep the key file (`-k`) safe and paired with its obfuscated output — without it, de-obfuscation is not possible.

---

## 🧪 Example

**Input (`sample.py`)**
```python
def greet(name):
    message = "Hello, " + name + "!"
    return message
```

**Obfuscated output**
```python
import base64 as _b64
def _d(_s):
    return _b64.b64decode(_s).decode('utf-8')

def _v0000(_v0001):
    _v0002 = _d('SGVsbG8sIA==') + _v0001 + _d('IQ==')
    return _v0002
```

Both versions print the exact same output when run — verified during development.

---

## ⚠️ Limitations & Disclaimer

- This is a **code-protection / learning tool**, not encryption — Base64 is trivially reversible by anyone who looks, and identifier renaming alone won't stop a determined reverse engineer.
- **Python mode** is solid for typical scripts but doesn't yet handle every edge case (e.g. `match` statement patterns and f-strings are intentionally left untouched to avoid breaking syntax).
- **JavaScript mode** is regex-based and best-effort — it handles straightforward `var`/`let`/`const`/`function` code well, but may not correctly handle destructuring, classes, template literals, or arrow-function parameters. Always test obfuscated output before relying on it.
- Renaming is file-global rather than fully scope-aware — always functionally safe, just slightly less aggressive than a true per-scope renamer.

---

## 📄 License

MIT — feel free to use, modify, and learn from this project.

---

## 🙋 Author

Built by Gehad Reda Adel — Cybersecurity Specialist focused on Web, API, and Network Penetration Testing.
