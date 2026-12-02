"""Check the source of tmux's selected client for the current pane."""

import os
import subprocess
import sys

from attachment import Tmux, native_tmux


def main() -> bool:
    pane = os.environ.get("TMUX_PANE")
    connection = os.environ.get("TMUX", "")
    if not pane or not connection:
        return False
    socket = connection.rsplit(",", 2)[0]
    tmux = Tmux(native_tmux(), socket)
    client = tmux.run("display-message", "-p", "-t", pane, "#{client_name}\t#{client_pid}")
    return tmux.sources().get(tuple(client.split("\t"))) == "local"


if __name__ == "__main__":
    try:
        sys.exit(0 if main() else 1)
    except (OSError, RuntimeError, subprocess.SubprocessError):
        sys.exit(1)
