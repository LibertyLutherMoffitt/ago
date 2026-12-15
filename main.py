#!/usr/bin/env python3
"""
Ago - A Latin-inspired programming language that transpiles to Rust.

Usage:
    ago <file.ago>              Run the program (compile and execute)
    ago <file.ago> --check      Only run semantic checks
    ago <file.ago> --emit=rust  Output generated Rust code to stdout
    ago <file.ago> --emit=bin   Compile to binary (output to ./program or -o path)
    ago <file.ago> --ast        Print the parsed AST (for debugging)
"""

import argparse
import contextlib
import json
import os
import subprocess
import sys
import hashlib
import shutil
from pathlib import Path

from src.AgoParser import AgoParser, FailedParse
from src.AgoSemanticChecker import AgoSemanticChecker
from src.AgoCodeGenerator import generate

# Directory where this script lives
SCRIPT_DIR = Path(__file__).parent.resolve()

# Use AGO_HOME if set (for nix package), otherwise use script dir
AGO_HOME = Path(os.environ.get("AGO_HOME", SCRIPT_DIR))

# Standard library location
STDLIB_DIR = AGO_HOME / "stdlib"
PRELUDE_FILE = STDLIB_DIR / "prelude.ago"

# For output, use XDG_CACHE_HOME or ~/.cache/ago
CACHE_DIR = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "ago"
OUTPUT_DIR = CACHE_DIR / "build"
BIN_CACHE_DIR = CACHE_DIR / "bin"

# Version
VERSION = "0.1.0"


# Colors for terminal output
class Colors:
    HEADER = "\033[95m"
    BLUE = "\033[94m"
    CYAN = "\033[96m"
    GREEN = "\033[92m"
    YELLOW = "\033[93m"
    RED = "\033[91m"
    MAGENTA = "\033[35m"
    WHITE = "\033[97m"
    ENDC = "\033[0m"
    BOLD = "\033[1m"
    DIM = "\033[2m"
    ITALIC = "\033[3m"
    UNDERLINE = "\033[4m"


def color_enabled():
    """Check if colors should be enabled."""
    return sys.stdout.isatty() and sys.stderr.isatty()


def c(text, color):
    """Colorize text if colors are enabled."""
    if color_enabled():
        return f"{color}{text}{Colors.ENDC}"
    return text


def get_banner():
    """Get the Ago banner with colors."""
    if color_enabled():
        return f"""
{Colors.CYAN}{Colors.BOLD}   ___    ____  ____  {Colors.ENDC}
{Colors.CYAN}{Colors.BOLD}  / _ |  / ___// __ \\ {Colors.ENDC}  {Colors.DIM}A Latin-inspired language{Colors.ENDC}
{Colors.CYAN}{Colors.BOLD} / __ | / (_ // /_/ / {Colors.ENDC}  {Colors.DIM}that transpiles to Rust{Colors.ENDC}
{Colors.CYAN}{Colors.BOLD}/_/ |_| \\___/ \\____/  {Colors.ENDC}  {Colors.DIM}v{VERSION}{Colors.ENDC}
"""
    return f"""
   ___    ____  ____
  / _ |  / ___// __ \\   A Latin-inspired language
 / __ | / (_ // /_/ /   that transpiles to Rust
/_/ |_| \\___/ \\____/    v{VERSION}
"""


def print_error(msg):
    """Print an error message."""
    print(c("error:", Colors.RED + Colors.BOLD), msg, file=sys.stderr)


def print_warning(msg):
    """Print a warning message."""
    print(c("warning:", Colors.YELLOW + Colors.BOLD), msg, file=sys.stderr)


def print_info(msg):
    """Print an info message."""
    print(c("info:", Colors.CYAN + Colors.BOLD), msg, file=sys.stderr)


def print_success(msg):
    """Print a success message."""
    print(c("✓", Colors.GREEN + Colors.BOLD), msg, file=sys.stderr)


def print_help():
    """Print custom help message with proper alignment."""
    if color_enabled():
        Y = Colors.YELLOW + Colors.BOLD  # Options
        G = Colors.GREEN  # Args
        C = Colors.CYAN + Colors.BOLD  # Headers
        D = Colors.DIM  # Dim
        E = Colors.ENDC  # End
    else:
        Y = G = C = D = E = ""

    print(f"""{get_banner()}
{C}Usage:{E} ago {G}FILE{E} [{Y}OPTIONS{E}]
       ago {G}vscode{E} [--editor NAME] [--vsix PATH] [--uninstall]
       ago {G}COMMAND{E} [...]

{C}Commands:{E}
  {G}fmt{E} [--check] [PATH...]   Format .ago files (--check: only report)
  {G}test{E} [PATH...]            Run the test_ functions in .ago files
  {G}watch{E} FILE                Re-run a file whenever it changes
  {G}doc{E} [FILE...] [-o DIR]    Reference pages from comments (no FILE: stdlib)
  {G}explain{E} [CODE]            Explain an error code such as E0101
  {G}lsp{E}                       Language server on stdin/stdout (for editors)
  {G}playground{E} [-o DIR]       Build the browser playground (--serve to open it)
  {G}vscode{E}                    Install the VS Code extension

{C}Arguments:{E}
  {G}FILE{E}                   Ago source file (.ago)

{C}Options:{E}
  {Y}-h{E}, {Y}--help{E}             Show this help message and exit
  {Y}-v{E}, {Y}--version{E}          Show version and exit
  {Y}--check{E}                Only run semantic checks
  {Y}--emit{E} {G}TYPE{E}            Emit 'rust' source or 'bin' binary
  {Y}-o{E}, {Y}--output{E} {G}PATH{E}      Output path for binary (default: ./program)
  {Y}--ast{E}                  Print the parsed AST
  {Y}--no-color{E}             Disable colored output
  {Y}-q{E}, {Y}--quiet{E}            Suppress info messages
  {Y}--verbose{E}              Show verbose output
  {Y}--json{E}                 With --check: print diagnostics as JSON (for editors)

{C}Examples:{E}
  {D}${E} ago hello.ago                      {D}# Run the program{E}
  {D}${E} ago hello.ago {Y}--check{E}              {D}# Check for errors{E}
  {D}${E} ago hello.ago {Y}--emit{E}=rust          {D}# Output Rust code{E}
  {D}${E} ago hello.ago {Y}--emit{E}=bin {Y}-o{E} hello  {D}# Compile to binary{E}
  {D}${E} ago vscode                         {D}# Install the VS Code extension{E}

{C}Type Endings:{E}
  {G}-a{E}    int        {G}-ae{E}   float      {G}-es{E}    string     {G}-am{E}   bool
  {G}-aem{E}  int[]      {G}-arum{E} float[]    {G}-erum{E}  string[]   {G}-as{E}   bool[]
  {G}-u{E}    struct     {G}-o{E}    function   {G}-e{E}     range      {G}-i{E}    null
  {G}-ium{E}  any        {G}-uum{E}  any[]

{D}Learn more: https://github.com/libertyluthermoffitt/ago{E}
""")


def parse_args():
    """Parse command line arguments."""
    # Handle --help manually for custom colored output
    if "-h" in sys.argv or "--help" in sys.argv:
        print_help()
        sys.exit(0)

    # Handle --version manually
    if "-v" in sys.argv or "--version" in sys.argv:
        print(f"ago {VERSION} - A Latin-inspired language that transpiles to Rust")
        sys.exit(0)

    parser = argparse.ArgumentParser(
        prog="ago",
        add_help=False,
    )

    parser.add_argument("file", metavar="FILE")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--emit", choices=["rust", "bin"], metavar="TYPE")
    parser.add_argument("-o", "--output", metavar="PATH")
    parser.add_argument("--ast", action="store_true")
    parser.add_argument("--no-color", action="store_true")
    parser.add_argument("--quiet", "-q", action="store_true")
    parser.add_argument("--verbose", action="store_true")
    parser.add_argument("--json", action="store_true")

    return parser.parse_args()


def load_prelude() -> str:
    """Load the standard library prelude if it exists."""
    if PRELUDE_FILE.exists():
        try:
            with open(PRELUDE_FILE, "r") as f:
                return f.read() + "\n"
        except (PermissionError, IOError):
            # Silently skip prelude if we can't read it
            return ""
    return ""


# Number of lines the prelude adds in front of user code (set by read_source)
PRELUDE_LINES = 0


def read_source(file_path: Path) -> str:
    """Read source file with automatic stdlib prelude inclusion."""
    global PRELUDE_LINES
    prelude = load_prelude()
    PRELUDE_LINES = prelude.count("\n")

    try:
        with open(file_path, "r") as f:
            user_code = f.read() + "\n"
    except FileNotFoundError:
        print_error(f"file not found: {file_path}")
        sys.exit(1)
    except PermissionError:
        print_error(f"permission denied: {file_path}")
        sys.exit(1)

    return prelude + user_code


def user_location(line, col):
    """Map a (line, col) in prelude+user source to the user's file.

    Returns (line, col, in_prelude)."""
    if line is None:
        return None, None, False
    if line <= PRELUDE_LINES:
        return line, col, True
    return line - PRELUDE_LINES, col, False


def emit_json_diagnostics(file_path: Path, diags: list[dict]) -> None:
    print(json.dumps({"file": str(file_path), "diagnostics": diags}))


def parse_source(source: str, file_path: Path, as_json: bool = False):
    """Parse source and run semantic checks."""
    parser = AgoParser()
    semantics = AgoSemanticChecker()

    try:
        ast = parser.parse(source, semantics=semantics)
    except FailedParse as e:
        line, col, in_prelude = user_location(e.line, e.col)
        detail = str(e).split("\n", 1)
        msg = detail[0].split(": ", 1)[-1]
        if as_json:
            emit_json_diagnostics(file_path, [
                {"line": line, "col": col, "severity": "error",
                 "message": f"parse error: {msg}", "prelude": in_prelude,
                 "code": "E0001"}
            ])
            sys.exit(1)
        where = f"{'prelude' if in_prelude else file_path}:{line}:{col}"
        print_error(f"parse error at {where}: {msg} [E0001]")
        if len(detail) > 1:
            print(detail[1], file=sys.stderr)
        sys.exit(1)

    return ast, semantics


def report_semantic_errors(file_path: Path, errors, as_json: bool) -> None:
    from src.AgoExplain import code_for, suggest

    try:
        user_text = file_path.read_text()
    except OSError:
        user_text = ""
    diags = []
    for err in errors:
        line, col, in_prelude = user_location(err.line, err.col)
        message = err.message
        hint = suggest(message, user_text)
        if hint:
            message += f" ({hint})"
        diags.append({"line": line, "col": col, "severity": "error",
                      "message": message, "prelude": in_prelude,
                      "code": code_for(message)})
    if as_json:
        emit_json_diagnostics(file_path, diags)
        return
    print_error(f"found {len(errors)} error(s) in {file_path}")
    for d in diags:
        where = ""
        if d["line"] is not None:
            where = f"{'prelude' if d['prelude'] else file_path}:{d['line']}:{d['col']}: "
        code = f" [{d['code']}]" if d["code"] else ""
        print(f"  {c('→', Colors.RED)} {where}{d['message']}{code}", file=sys.stderr)
    if any(d["code"] for d in diags):
        first = next(d["code"] for d in diags if d["code"])
        print(c(f"  run 'ago explain {first}' for more about an error", Colors.DIM),
              file=sys.stderr)


def _write_if_changed(path: Path, content: str) -> None:
    """Write a file only when its content changes (keeps cargo's mtimes stable)."""
    try:
        if path.read_text() == content:
            return
    except OSError:
        pass
    path.write_text(content)


def stdlib_fingerprint() -> str:
    """Hash of the Rust runtime sources, so cached binaries track runtime edits."""
    h = hashlib.sha256()
    rust_dir = AGO_HOME / "src" / "rust"
    for f in sorted((rust_dir / "src").glob("*.rs")) + [rust_dir / "Cargo.toml"]:
        try:
            h.update(f.read_bytes())
        except OSError:
            pass
    return h.hexdigest()


def setup_build_dir():
    """Set up the build directory with Cargo.toml."""
    (OUTPUT_DIR / "src").mkdir(parents=True, exist_ok=True)

    # Path to the stdlib - either in AGO_HOME (nix) or relative to script
    stdlib_path = AGO_HOME / "src" / "rust"

    _write_if_changed(OUTPUT_DIR / "Cargo.toml", CARGO_TOML.format(stdlib=stdlib_path))


# Cargo manifest for generated programs.  The release profile is tuned for
# the build/run loop (fast incremental builds of small programs).
CARGO_TOML = """[package]
name = "ago_program"
version = "0.1.0"
edition = "2021"

[dependencies]
ago_stdlib = {{ path = "{stdlib}" }}

# Line tables only: runtime errors can name the Ago line (via the backtrace)
# without full debug info, and the optimised code is unchanged.
[profile.release]
debug = "line-tables-only"
"""


def compile_rust(
    rust_code: str, output_path: Path, quiet: bool = False, verbose: bool = False
) -> Path:
    """Compile Rust code to a binary at output_path.

    Binaries are cached by a hash of the generated Rust and the runtime
    sources, so re-running an unchanged program skips cargo entirely.
    """
    key = hashlib.sha256(
        (rust_code + "\0" + stdlib_fingerprint() + "\0" + VERSION).encode()
    ).hexdigest()[:32]
    cached = BIN_CACHE_DIR / key

    if not cached.exists():
        with _build_lock():
            if not cached.exists():  # another run may have built it meanwhile
                _build(rust_code, cached, quiet, verbose)
    elif verbose:
        print_info(f"using cached binary {cached}")

    if output_path is None:
        return cached
    shutil.copy2(cached, output_path)
    return output_path


@contextlib.contextmanager
def _build_lock():
    """One build at a time in the shared build directory.

    Concurrent `ago` runs would otherwise overwrite each other's main.rs
    while cargo is building it (and cache the wrong binary).
    """
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    try:
        import fcntl
    except ImportError:  # Windows: no advisory locks; builds are not shared safely
        yield
        return
    with open(OUTPUT_DIR / ".lock", "w") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


def _build(rust_code: str, cached: Path, quiet: bool, verbose: bool) -> None:
    """Build `rust_code` in the shared build directory into the cache."""
    setup_build_dir()
    main_rs = OUTPUT_DIR / "src" / "main.rs"
    _write_if_changed(main_rs, rust_code)

    if verbose:
        print_info(f"generated Rust: {main_rs}")
    if not quiet:
        print_info("compiling...")

    result = subprocess.run(
        ["cargo", "build", "--release", "--quiet"],
        cwd=OUTPUT_DIR,
        capture_output=True,
        text=True,
    )

    if result.returncode != 0:
        # The checker accepted the program, so this is an Ago bug.
        print_error(
            "compilation failed: the generated Rust did not build. This is a "
            "bug in the Ago compiler, not in your program; please report it "
            "with this .ago file (rerun with --verbose for the full rustc output)."
        )
        # Filter out common warnings for cleaner output
        stderr = result.stderr
        if not verbose:
            lines = stderr.split("\n")
            error_lines = [
                line for line in lines if "error" in line.lower() or "->" in line
            ]
            if error_lines:
                stderr = "\n".join(error_lines[:20])  # Limit output
        print(stderr, file=sys.stderr)
        sys.exit(1)

    BIN_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = cached.with_suffix(f".{os.getpid()}.tmp")
    shutil.copy2(OUTPUT_DIR / "target" / "release" / "ago_program", tmp)
    os.replace(tmp, cached)  # atomic: concurrent runs never see half a file
    _prune_cache()


def _prune_cache(keep: int = 64) -> None:
    """Keep the binary cache bounded (least recently built first out)."""
    try:
        entries = sorted(BIN_CACHE_DIR.iterdir(), key=lambda p: p.stat().st_mtime)
    except OSError:
        return
    for old in entries[:-keep]:
        try:
            old.unlink()
        except OSError:
            pass


def run_binary(exe_path: Path) -> int:
    """Run the compiled binary."""
    result = subprocess.run([exe_path])
    return result.returncode


# ago <subcommand>: module in src/ and its entry point (argv -> exit code)
SUBCOMMANDS = {
    "lsp": ("AgoLSP", "main"),
    "explain": ("AgoExplain", "main"),
    "fmt": ("AgoFormat", "main"),
    "test": ("AgoTest", "main"),
    "watch": ("AgoWatch", "main"),
    "doc": ("AgoDoc", "main"),
    "playground": ("AgoPlayground", "main"),
}


def main():
    # Subcommands (a source file is never named like these)
    if len(sys.argv) > 1 and sys.argv[1] == "vscode":
        from src.AgoVSCode import main as vscode_main

        sys.exit(vscode_main(sys.argv[2:], AGO_HOME, CACHE_DIR))
    if len(sys.argv) > 1 and sys.argv[1] in SUBCOMMANDS:
        module, func = SUBCOMMANDS[sys.argv[1]]
        mod = __import__(f"src.{module}", fromlist=[func])
        sys.exit(getattr(mod, func)(sys.argv[2:]))

    args = parse_args()

    # Handle --no-color
    if args.no_color:

        def _no_color():
            return False

        global color_enabled
        color_enabled = _no_color

    file_path = Path(args.file)

    # Validate file extension
    if not file_path.suffix == ".ago":
        print_warning(f"file does not have .ago extension: {file_path}")

    # Read source
    source = read_source(file_path)

    # Parse and semantic check
    ast, semantics = parse_source(source, file_path, args.json)

    # Handle --ast
    if args.ast:
        print(json.dumps(ast, indent=2))
        sys.exit(0)

    # Report semantic errors
    if semantics.errors:
        report_semantic_errors(file_path, semantics.errors, args.json)
        sys.exit(1)

    # Handle --check
    if args.check:
        if args.json:
            emit_json_diagnostics(file_path, [])
        else:
            print_success(f"no errors in {file_path}")
        sys.exit(0)

    # Generate Rust code
    rust_code = generate(ast, source_name=file_path.name, prelude_lines=PRELUDE_LINES)

    # Handle --emit=rust
    if args.emit == "rust":
        if args.output:
            Path(args.output).write_text(rust_code + "\n")
        else:
            print(rust_code)
        sys.exit(0)

    # Handle --emit=bin
    if args.emit == "bin":
        output_path = Path(args.output) if args.output else Path("program")
        exe_path = compile_rust(rust_code, output_path, args.quiet, args.verbose)
        print_success(f"compiled to {exe_path}")
        sys.exit(0)

    # Default: compile and run
    exe_path = compile_rust(rust_code, None, args.quiet, args.verbose)

    if not args.quiet:
        print(c("─" * 40, Colors.DIM), file=sys.stderr)

    sys.exit(run_binary(exe_path))


if __name__ == "__main__":
    main()
