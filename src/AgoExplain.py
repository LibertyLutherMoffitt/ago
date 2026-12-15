"""Stable error codes, ``ago explain``, and "did you mean" suggestions.

Each checker message maps to a code (E0001...). The codes never change
meaning: new errors get new numbers. ``ago explain E0101`` prints what an
error means and how to fix it; ``ago explain`` with no code lists them all.
"""

from __future__ import annotations

import difflib
import re
import sys
from typing import Optional

# code, pattern matching the checker's message, title, explanation
ERRORS: list[tuple[str, str, str, str]] = [
    ("E0001", r"^parse error", "Syntax error", """
The file does not follow Ago's grammar at this point. The message lists what
the parser expected next. Common causes: a missing `}` or `)`, `=` where a new
variable needs `:=`, or a keyword used as a name.

    xa := 1      # declare
    xa = 2       # reassign
"""),
    ("E0101", r"^(Use of undeclared identifier|Variable '.*' not defined)", "Unknown name", """
The name is not declared in this scope, nor as a function. Declare a variable
with `:=` before using it. A name with the same stem but another ending reads
the same variable converted, so `xes` works once `xa` exists:

    xa := 5
    dici(xes)    # "5"

Check the spelling and the ending; the error suggests close names it knows.
"""),
    ("E0102", r"does not have a valid type suffix", "Name without a type ending", """
Every Ago name ends in a type ending, and the ending is its type:

    -a int      -ae float     -am bool      -es string
    -aem [int]  -arum [float] -as [bool]    -erum [string]
    -u struct   -uum [any]    -ium any      -e range
    -o function -i null

Struct keys follow the same rule: `{"agea": 3}`.
"""),
    ("E0103", r"^Cannot cast", "Conversion not allowed", """
Reading a variable through another ending converts it, but not every pair of
types converts. Strings, numbers and bools convert to each other; any list
converts to an int (its length); a list converts to another list type element
by element. A function cannot be read as a value of another type, and a
function's result can only be read through endings its type converts to.
See "Conversion rules" in the README.
"""),
    ("E0201", r"^(Type mismatch in|Return type mismatch)", "Type mismatch", """
A value of one type is stored where the name's ending wants another type, and
there is no conversion between the two. Change the ending of the target name,
or convert the value by reading it through a name with the right ending.
"""),
    ("E0202", r"^List element .* expects", "List element of the wrong type", """
A list literal holds an element that does not convert to the element type of
the list's ending. `-aem` holds ints, `-arum` floats, `-as` bools, `-erum`
strings, and `-uum` anything.
"""),
    ("E0203", r"^Struct key '.*' expects type", "Struct field of the wrong type", """
A struct key's ending gives its field's type, and the value does not convert
to it: `{"namees": 1}` converts 1 to "1", but `{"agea": [1, 2]}` is the
length 2, and a function never converts.
"""),
    ("E0204", r"^Argument \d+ of '.*' expects type", "Argument of the wrong type", """
The argument's type does not match the parameter's ending. Parameter names are
typed by their ending like any other name: `des fa(xes)` wants a string. Pass
the value through a name with the right ending (`xes` rather than `xa`).
"""),
    ("E0205", r"expects \d+ argument", "Wrong number of arguments", """
The function is called with more or fewer arguments than it declares.
"""),
    ("E0206", r"(must be bool|requires bool operand)", "Bool expected", """
`si`, `dum`, `et`, `vel`, `non` and the `?:` condition all need a bool. Read
the value through an `-am` name to convert it: a number is true when it is not
zero, a string when it is not empty.
"""),
    ("E0207", r"(numeric|must be int, got)", "Number expected", """
Arithmetic needs ints or floats (and `+` also joins strings and lists). The
bit operators need ints.
"""),
    ("E0208", r"(invalid comparison|Cannot compare)", "Values cannot be compared", """
Ordering comparisons (`<`, `<=`, `>`, `>=`) work on numbers and on strings.
`est` compares any two values.
"""),
    ("E0209", r"('in' operator|membership|Struct key lookup)", "Invalid 'in' test", """
`x in y` needs y to be a string (substring test), a list (element test) or a
struct (key test, with a string key).
"""),
    ("E0210", r"^Index must be an integer|^Cannot index", "Invalid index", """
Lists and strings are indexed by ints; structs by string keys.
"""),
    ("E0211", r"^Cannot iterate|for loop iterator", "Invalid loop", """
`pro` loops over a range (`0..X`, `0.<n`), a list, a string or a struct's
keys. The loop variable's ending must suit the elements.
"""),
    ("E0212", r"(is not callable|Only a lambda)", "Not a function", """
Only names ending in -o hold functions, and only a lambda, or a call to a
function whose name ends in -o, can be called with `(...)` right after it.
"""),
    ("E0213", r"sets a struct\s+field", "Field assignment on a non-struct", """
`x.key = value` sets a field of a struct, so x must be an `-u` name.
"""),
    ("E0301", r"no return statement", "Missing return", """
The function's ending says it returns a value but some path has no `redeo`.
Name it with -i if it returns nothing.
"""),
    ("E0302", r"outside of (function|loop)", "Statement in the wrong place", """
`redeo` belongs in a function; `frio` and `pergo` belong in a loop.
"""),
    ("E0303", r"'id'|id keyword", "Misused 'id'", """
`id` is the parameter of a lambda written without a parameter list, and of a
one-parameter lambda. Outside a lambda, or with two or more parameters, use
the parameter names. `id` takes endings like any name: `ides`, `idaem`.
"""),
]

_COMPILED = [(code, re.compile(pat)) for code, pat, _, _ in ERRORS]


def code_for(message: str) -> Optional[str]:
    for code, rx in _COMPILED:
        if rx.search(message):
            return code
    return None


_UNDECLARED = re.compile(r"(?:undeclared identifier|Variable) '([A-Za-z_0-9]+)'")


def suggest(message: str, user_text: str) -> Optional[str]:
    """A "did you mean" hint for an unknown name, or None."""
    m = _UNDECLARED.search(message)
    if not m:
        return None
    from src import AgoIndex as ix

    name = m.group(1)
    user = ix.build(user_text)
    known: set[str] = set(ix.BUILTINS) | set(user.functions) | set(ix.prelude()[1].functions)
    # every ending of every variable declared in the file reads that variable
    for (_, stem) in user.decls:
        known.update(stem + e for e in ix.ENDING_TYPES if e not in ("o", "e"))
    known.discard(name)
    pool = sorted(known)
    hits = difflib.get_close_matches(name, pool, n=3, cutoff=0.6)
    if ix.split_name(name)[0] is None:
        # no ending at all: offer the name with the endings of a known stem
        declared = {tok.name for tok in user.decls.values()}
        same = sorted((k for k in pool if ix.split_name(k)[0] == name),
                      key=lambda k: (k not in declared, k))
        if same:
            hits = [h for h in hits if h in same] + [s for s in same if s not in hits]
        hits = sorted(hits, key=lambda k: k not in declared)[:3]
    if not hits:
        return None
    return "did you mean " + " or ".join(f"'{h}'" for h in hits) + "?"


def annotate(message: str, user_text: str) -> str:
    """The message with its code and any suggestion appended."""
    code = code_for(message)
    hint = suggest(message, user_text)
    out = message
    if hint:
        out += f" ({hint})"
    if code:
        out += f" [{code}]"
    return out


def main(argv: list[str]) -> int:
    if not argv or argv[0] in ("-h", "--help", "list"):
        print("usage: ago explain CODE\n")
        for code, _, title, _ in ERRORS:
            print(f"  {code}  {title}")
        return 0
    code = "E" + argv[0].upper().lstrip("E").zfill(4)
    for c, _, title, text in ERRORS:
        if c == code:
            print(f"{c}: {title}\n{text.rstrip()}")
            return 0
    print(f"error: unknown code {argv[0]} (run 'ago explain' for the list)", file=sys.stderr)
    return 1
