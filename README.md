# Ago

<div align="center">

<img src="vscode_ext/images/ago.svg" alt="Ago logo: a Roman eagle on an SPQR plaque" width="160">

```
   ___    ____  ____
  / _ |  / ___// __ \
 / __ | / (_ // /_/ /
/_/ |_| \___/ \____/
```

**A Latin-inspired programming language that transpiles to Rust**

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

</div>

## Overview

Ago is an experimental programming language with Latin-inspired syntax that compiles to Rust. Its most distinctive feature is a **type-indicating naming system** where variable and function name endings determine their types.

```go
xa := 42              # Integer (ends in -a)
yam := verum          # Boolean (ends in -am)
zes := "Salvete!"     # String (ends in -es)

dici(zes)             # Print: "Salvete!"
```

## Installation

### Using Nix (Recommended)

```bash
# Run directly
nix run github:libertyluthermoffitt/ago -- hello.ago

# Or install
nix profile install github:libertyluthermoffitt/ago
```

### From Source

Requirements: Python 3.11+ and Rust/Cargo. There are no Python dependencies.

```bash
git clone https://github.com/libertyluthermoffitt/ago
cd ago
python main.py hello.ago
```

### Editor support

```bash
ago vscode                    # install the VS Code extension
ago vscode --editor codium    # or code-insiders / cursor
ago vscode --vsix ago.vsix    # just build the .vsix
```

The extension runs the Ago language server (`ago lsp`): live diagnostics,
go to definition, find references, rename (each use keeps its own ending:
renaming `xa` to `ya` turns `xes` into `yes`), completion of names, endings and
functions, hover with types and doc comments, and an outline. It also adds
syntax highlighting, snippets, formatting with `ago fmt`, and **Ago: Run**
(Ctrl/Cmd+F5), **Ago: Check** and **Ago: Show Generated Rust**. Other editors
can use `ago lsp` as a standard LSP server over stdio.

## Quick Start

Create `hello.ago`:

```go
dici("Salvete Mundi!")
```

Run it:

```bash
ago hello.ago
```

## Language Guide

### Type Endings

In Ago, variable names must end with a suffix that indicates their type:

| Ending | Type | Example |
|--------|------|---------|
| `-a` | Integer | `xa := 42` |
| `-ae` | Float | `xae := 3.14` |
| `-am` | Boolean | `xam := verum` |
| `-es` | String | `xes := "hello"` |
| `-u` | Struct | `personu := {"namees": "Alice"}` |
| `-ium` | Any | `xium := mixuum[0]` |
| `-aem` | Int List | `numaem := [1, 2, 3]` |
| `-arum` | Float List | `valarum := [1.0, 2.0]` |
| `-as` | Bool List | `flagas := [verum, falsus]` |
| `-erum` | String List | `namerum := ["a", "b"]` |
| `-uum` | Any List | `mixuum := [1, "two", 3.0]` |
| `-e` | Range | `re := 1..100` |
| `-o` | Function/Lambda | `addo := des (a, b) { redeo a + b }` |
| `-i` | Null (inanis) | Function returns nothing |

### Implicit Type Casting

One of Ago's most powerful features is **implicit casting through name endings**. If you have a variable and reference it with a different ending, it automatically casts:

```go
xa := 42           # Integer
dici(xes)          # Automatically casts to string, prints "42"

yae := 3.14        # Float  
xa  := ya          # Casts to int: ya = 3
```

This also works with function calls:

```go
des geta() {
    redeo 42       # Returns int
}

xae := getae()     # Calls geta(), casts result to float
```

#### Conversion rules

A name's ending always describes what it holds. Values are converted on the
way into a typed name: declarations, reassignments, function parameters,
return values, loop variables, lambda parameters and list elements.

1. **A mismatch the checker can see is an error.** When the checker knows
   the value's type and it is not the name's type, the program is rejected
   before it runs:

   ```go
   xa := "5"        # error: expected 'int', got 'string'
   xa := 2.7        # error: expected 'int', got 'float'
   xaem := [1]
   xaem[0] = "4"    # error: expected 'int', got 'string'
   ```

   To convert on purpose, read the value through the ending you want
   (`xa := yae`, `xa := yes.a()`).

2. **Values the checker cannot pin down are converted at run time.** An
   `-ium` value, an element of a `-uum` list, a lambda's result or a struct
   field can hold anything; it is converted when it enters a typed name:

   ```go
   yium := "5"
   xa := yium       # 5
   ```

3. **Function arguments are converted to the parameter's ending:**

   ```go
   des dupla(na) {  # na is an int parameter
       redeo na * 2
   }
   dupla(2.7)       # 2.7 becomes 2 on entry: returns 4
   dupla("3")       # returns 6
   pro ja in [1.9, "3"] { dici(jes) }   # ja is 1, then 3
   ```

4. **Lists are converted element by element.** A list that enters a typed
   list name has every element converted, so `-aem` always holds ints:

   ```go
   luum := ["1", 2.5]
   xaem := luum     # [1, 2]
   xaem.inseri(0, "7")   # inserts 7
   ```

5. **`inanis` is never converted.** It is Ago's "no value" for every type,
   so `xa := [1, 2].invena(9)` is `inanis`, not 0.

6. **An impossible conversion stops the program** with a runtime error that
   names the file and line:

   ```
   error: Cannot cast string 's' to Int
     --> main.ago:2
   ```

   When the error happens inside a function, the lines of the calls that led
   there follow (`called from main.ago:9`).

### Variables

```go
# Declaration (creates new variable)
xa := 10

# Reassignment (modifies existing)
xa = 20

# Stem-based shadowing: only one variable per "stem" in scope
xa := 5
xes := xes    # Replaces xa with xes (string version)
```

### Control Flow

```go
# If/else (si/aluid)
si xa > 10 {
    dici("big")
} aluid xa > 5 {
    dici("medium")
} aluid {
    dici("small")
}

# While loop (dum)
dum xa > 0 {
    dici(xes)
    xa = xa - 1
}

# For loop (pro)
pro ia in 1..10 {
    dici(ies)
}

pro itemes in ["a", "b", "c"] {
    dici(itemes)
}
```

### Functions

```go
# Function that returns int (name ends in -a)
des adda(xa, ya) {
    redeo xa + ya
}

# Function that returns nothing (name ends in -i)
des greeti(namees) {
    dici("Hello, ")
    dici(namees)
}

# Recursive example
des factoriala(na) {
    si na <= 1 {
        redeo 1
    }
    redeo na * factoriala(na - 1)
}
```

### Lambdas

```go
# Lambda with explicit parameter
des makeo() {
    redeo des (xes) {
        dici(xes)
    }
}

# Lambda with implicit "id" parameter
des printo() {
    redeo des {
        dici(ides)    # "id" is the implicit parameter, "ides" casts it to string
    }
}

fo := makeo()
fo("Hello!")
makeo()("Hello again!")   # call what a call returns
```

A lambda shares the variables it uses with the scope it was made in, as in
Python or JavaScript: an assignment on either side is seen by the other.

```go
numa := 0
incremento := des { numa = numa + 1 }
incremento()
incremento()
dici(numes)      # 2

des faciesco() {
    summa := 0
    redeo des (xa) {
        summa = summa + xa
        summa
    }
}
addo := faciesco()
addo(5)
dici(addo(7).es())   # 12: each faciesco() call has its own summa
```

Only a lambda, or a call to a function whose name ends in `-o`, can be
called with `(...)` directly after it. The call result of a lambda is a
value, not a function, so `fo(1)(2)` is an error when `fo` is a lambda.

### Structs

```go
personu := {
    "namees": "Alice",
    "agea": 30
}

dici(personu.namees)    # Access field
personu.agea = 31       # Set a field (same as personu["agea"] = 31)
personu.citees = "Roma" # Add one
```

A field's ending gives the checker its type, as for variables, but field
names are keys: `personu.agees` looks up the key `"agees"`, it does not
convert `agea`.

### Operators

```go
# Arithmetic
xa := 2 + 3 * 4    # 14

# Comparison
xam := 5 > 3       # verum
yam := 5 == 5      # verum

# Boolean (et = and, vel = or, non = not)
zam := verum et falsus    # falsus
wam := verum vel falsus   # verum
vam := non verum          # falsus

# Ranges
pro ia in 1..5 { }     # Inclusive: 1, 2, 3, 4, 5
pro ia in 1.<5 { }     # Exclusive: 1, 2, 3, 4
```

### Keywords Reference

| Ago | English | Usage |
|-----|---------|-------|
| `des` | define | Function definition |
| `redeo` | return | Return from function |
| `si` | if | Conditional |
| `aluid` | else | Else branch |
| `dum` | while | While loop |
| `pro` | for | For loop |
| `in` | in | Iterator/range |
| `et` | and | Logical AND |
| `vel` | or | Logical OR |
| `non` | not | Logical NOT |
| `verum` | true | Boolean true |
| `falsus` | false | Boolean false |
| `inanis` | null | Null value |

## CLI Usage

```bash
ago <file.ago>              # Compile and run
ago <file.ago> --check      # Check for errors only
ago <file.ago> --check --json  # Machine-readable diagnostics
ago <file.ago> --emit=rust  # Output generated Rust code
ago <file.ago> --emit=bin -o prog  # Compile to binary
ago <file.ago> --ast        # Print AST (debugging)
ago vscode                  # Install the VS Code extension
```

### Tools

```bash
ago fmt [PATH...]           # Format files in place (directories: every .ago file)
ago fmt --check [PATH...]   # Report unformatted files; exit 1 if any
ago test [PATH...] [-k TEXT]  # Run test functions
ago watch <file.ago>        # Re-run whenever the file changes (--test PATH: re-run tests)
ago doc [FILE...] [-o DIR] [--html]  # Reference pages (no FILE: the standard library)
ago explain [CODE]          # What an error code means, e.g. ago explain E0101
ago lsp                     # Language server on stdin/stdout
ago playground --serve      # Build and open the browser playground
```

**Formatting.** `ago fmt` indents by braces (4 spaces), trims trailing space,
limits blank lines, and spaces commas, `:=`, binary operators and braces
(`xa = ya - 1`, `} aluid {`) while calls, indexes, unary minus and ranges stay
tight (`fa(-1)`, `xaem[0]`, `0..X`). It never touches strings or
comments, and it compiles the file before and after and refuses to write a
result that would compile to different Rust.

**Tests.** A test is a top-level function with no parameters whose name starts
with `test`. Each one is built from the file's functions (top-level statements
are left out) and passes if it runs to the end; one ending in `-am` must also
return `verum`. The prelude has two assertions:

```go
des duploa(xa) {
    redeo xa * 2
}

des test_duploi() {
    aequalitasi(duploa(21), 42)        # fails unless the values are equal
    affirmi(duploa(0) est 0, "zero")   # fails unless the condition is true
}
```

**Errors** carry a stable code (`[E0101]`), and an unknown name gets a
suggestion: `Variable 'xbs' not defined. (did you mean 'xes' or 'xas'?)`.
`ago explain E0101` says what the error means and how to fix it.

**Docs.** `ago doc` turns the `#` comment lines directly above each `des` into
reference pages; parameter and return types come from the endings.

**Playground.** `ago playground` writes a static site that runs this
compiler's parser, checker and code generator in the browser with Pyodide
(loaded from cdn.jsdelivr.net): it shows errors as you type and the generated
Rust, but does not run programs. `--serve [PORT]` serves it locally; any static
host works.

Compiled binaries are cached in `~/.cache/ago/bin`, keyed by the hash of the
generated Rust, so re-running an unchanged program skips cargo entirely.

## Performance

Compared with hand-written CPython, Ago programs run 1.8–12× faster. Against
hand-written Rust they range from on par (struct updates) to about 17× slower
(the sieve), because every value is a dynamically typed `AgoType`. See
[docs/tooling.md](docs/tooling.md) for planned tooling.

## How It Works

Ago is a **transpiler** that converts Ago source code to Rust:

```
┌─────────────┐     ┌──────────────┐     ┌─────────────┐     ┌──────────────┐
│  Ago Source │ ──▶ │    Parser    │ ──▶ │  Semantic   │ ──▶ │     Code     │
│   (.ago)    │     │(hand-written)│     │   Checker   │     │  Generator   │
└─────────────┘     └──────────────┘     └─────────────┘     └──────────────┘
                                                                     │
                                                                     ▼
┌─────────────┐     ┌──────────────┐     ┌─────────────────────────────────┐
│   Execute   │ ◀── │ Rust Compiler│ ◀── │  Generated Rust + Ago Stdlib    │
└─────────────┘     │    (cargo)   │     └─────────────────────────────────┘
                    └──────────────┘
```

The Ago standard library (`ago_stdlib`) provides:
- Type system (`AgoType` enum with Int, Float, String, Bool, etc.)
- Runtime type casting (`as_type()`)
- Built-in functions (`dici`, `apertu`, etc.)
- Operators and collections

## Development

```bash
# Enter development shell
nix develop

# Run tests
pytest test/

# Format code
nix run .#fmt

# Check formatting
nix run .#check-fmt
```

## Project Structure

```
ago/
├── main.py              # CLI entry point
├── src/
│   ├── Ago.g4           # Grammar specification (PEG)
│   ├── AgoParser.py     # Hand-written recursive-descent parser
│   ├── AgoFastPath.py   # Native-int fast paths for generated Rust
│   ├── AgoVSCode.py     # `ago vscode` installer
│   ├── AgoIndex.py      # Name/scope index shared by the tools below
│   ├── AgoLSP.py        # `ago lsp` language server
│   ├── AgoFormat.py     # `ago fmt`
│   ├── AgoTest.py       # `ago test`
│   ├── AgoWatch.py      # `ago watch`
│   ├── AgoDoc.py        # `ago doc`
│   ├── AgoExplain.py    # Error codes, `ago explain`, suggestions
│   ├── AgoPlayground.py # `ago playground`
│   ├── AgoSemanticChecker.py  # Type checking & validation
│   ├── AgoCodeGenerator.py    # Rust code generation
│   └── rust/            # Ago standard library (Rust)
│       └── src/
│           ├── types.rs
│           ├── operators.rs
│           ├── functions.rs
│           └── casting.rs
├── test/                # Test suite
├── vscode_ext/          # VS Code extension
├── playground/          # Browser playground page
└── flake.nix           # Nix package definition
```

## License

MIT License - see [LICENSE](LICENSE) for details.

## Links

- [GitHub Repository](https://github.com/libertyluthermoffitt/ago)
- [Standard Library Documentation](docs/stdlib.md)
