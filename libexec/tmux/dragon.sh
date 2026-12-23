#!/usr/bin/env python3
"""Open path arguments in Dragon."""

import os
import shutil
import sys


def expand_home(value):
    return os.path.expanduser(value) if value.startswith("~/") else value


if len(sys.argv) < 2:
    print("usage: dragon.sh PATH...", file=sys.stderr)
    sys.exit(2)

launcher = shutil.which("dragon") or shutil.which("dragon-drop")
if launcher is None:
    print("dragon: neither dragon nor dragon-drop found on PATH", file=sys.stderr)
    sys.exit(127)

paths = []
for value in sys.argv[1:]:
    path = expand_home(value)
    candidate = expand_home(value.strip())
    if candidate != path and not os.path.lexists(path) and os.path.lexists(candidate):
        path = candidate
    paths.append("./" + path if path.startswith("-") else path)
try:
    os.execv(launcher, [launcher, "-x", *paths])
except OSError as error:
    print(f"{launcher}: {error}", file=sys.stderr)
    sys.exit(127)
