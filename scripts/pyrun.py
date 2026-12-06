"""Portable runner that adds repo root, src/, and .venv site-packages before executing modules or scripts."""
from __future__ import annotations

import os
import runpy
import sys
from pathlib import Path


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    src_dir = root / "src"
    venv_site = root / ".venv" / "Lib" / "site-packages"
    for p in (venv_site, src_dir, root):
        s = str(p)
        if p.exists() and s not in sys.path:
            sys.path.insert(0, s)

    args = sys.argv[1:]
    if not args:
        print("Usage: pyrun.py -m <module> [args...] | -c <code> | <script.py> [args...]", file=sys.stderr)
        return 2

    if args[0] == "-c":
        if len(args) < 2:
            print("Usage: pyrun.py -c <code>", file=sys.stderr)
            return 2
        exec(compile(args[1], "<string>", "exec"), {"__name__": "__main__"})  # noqa: S102
        return 0

    if args[0] == "-m":
        if len(args) < 2:
            print("Usage: pyrun.py -m <module> [args...]", file=sys.stderr)
            return 2
        mod_name = args[1]
        sys.argv = [mod_name, *args[2:]]
        runpy.run_module(mod_name, run_name="__main__", alter_sys=True)
        return 0

    script_path = Path(args[0])
    if not script_path.is_absolute():
        script_path = (Path(os.getcwd()) / script_path).resolve()
    sys.argv = [str(script_path), *args[1:]]
    runpy.run_path(str(script_path), run_name="__main__")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
