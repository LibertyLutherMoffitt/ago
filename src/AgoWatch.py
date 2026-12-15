"""``ago watch``: run a file again whenever it, or an .ago file next to it, changes.

    ago watch FILE [OPTIONS...]     options are passed to ``ago FILE`` (e.g. --check)
    ago watch --test [PATH...]      run ``ago test`` on every change instead

Polls modification times (no dependencies), clears the screen before each run,
and keeps going after errors. Stop with Ctrl+C.
"""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

MAIN = Path(__file__).resolve().parent.parent / "main.py"


def _snapshot(dirs: list[Path]) -> dict[Path, float]:
    out = {}
    for d in dirs:
        files = [d] if d.is_file() else d.rglob("*.ago")
        for f in files:
            try:
                out[f] = f.stat().st_mtime
            except OSError:
                pass
    return out


def main(argv: list[str], interval: float = 0.3, runs: int = 0) -> int:
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__.strip())
        return 0 if argv else 2
    if argv[0] == "--test":
        cmd = [sys.executable, str(MAIN), "test", *argv[1:]]
        watched = [Path(p) for p in argv[1:] if not p.startswith("-")] or [Path(".")]
    else:
        target = Path(argv[0])
        if not target.exists():
            print(f"error: {target}: no such file", file=sys.stderr)
            return 1
        cmd = [sys.executable, str(MAIN), *argv]
        watched = [target.resolve().parent]
    last = None
    done = 0
    try:
        while True:
            snap = _snapshot(watched)
            if snap != last:
                last = snap
                if sys.stdout.isatty():
                    print("\033[2J\033[H", end="")
                stamp = time.strftime("%H:%M:%S")
                print(f"[{stamp}] {' '.join(['ago', *cmd[2:]])}", flush=True)
                code = subprocess.call(cmd)
                print(f"[{time.strftime('%H:%M:%S')}] exit {code}; watching for changes (Ctrl+C to stop)",
                      flush=True)
                done += 1
                if runs and done >= runs:
                    return 0
            time.sleep(interval)
    except KeyboardInterrupt:
        print()
        return 0
