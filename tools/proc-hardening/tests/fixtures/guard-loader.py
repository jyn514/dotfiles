#!/usr/bin/python3 -I
"""Model the loader's argv contract and pins using files in a private fixture."""

import json
from pathlib import Path
import sys


root = Path(__file__).parent
state = root / "managed-uids"
action, uid = sys.argv[1:]
assert action in {"load", "unload"}, action
assert uid in state.read_text().splitlines(), (action, uid)
with (root / "calls").open("a") as calls:
    calls.write(f"{action} {uid}\n")

failures = json.loads((root / "failures").read_text())
if f"{action} {uid}" in failures:
    raise SystemExit(1)

pin = root / "pins" / uid / "link"
pending = pin.with_name("link-next")
if action == "load":
    pin.parent.mkdir(parents=True, exist_ok=True)
    if f"after load {uid}" in failures:
        pending.write_text("interrupted update\n")
        raise SystemExit(1)
    pin.write_text("loaded\n")
    pending.unlink(missing_ok=True)
else:
    pin.unlink(missing_ok=True)
    pending.unlink(missing_ok=True)
