"""Light entry point: ``python3 -m clipsync.cli ignore-next|send|status|subscribe|rules|pause``.

The ``clipsync`` console script (``clipsync.daemon:main``) takes the same commands,
but importing the daemon costs about 0.1 s.  This module imports the control-socket
client only, which matters to a caller that runs ``ignore-next`` before every paste.
Any other command line runs the daemon.
"""

from __future__ import annotations

import sys
from typing import Sequence


def main(argv: Sequence[str] | None = None) -> int:
    """Run a control command if argv names one, else the daemon; return the exit code."""
    args = list(sys.argv[1:] if argv is None else argv)
    from .control import COMMANDS, run_cli

    if args and args[0] in COMMANDS:
        return run_cli(args)
    from .daemon import main as daemon_main

    return daemon_main(args)


if __name__ == "__main__":
    sys.exit(main())
