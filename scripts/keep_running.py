"""Starts a command again whenever it dies.

Use: python -m scripts.keep_running python -m market.week --name graded
"""

import subprocess
import sys
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

LOG = Path(__file__).resolve().parent.parent / "state" / "restarts.log"
WAITS_S = (1, 2, 5, 10, 30, 60)
# Longer than a message that ends the process needs to be set aside (MAX_CRASHES in the engine).
QUICK_DEATHS = 10
QUICK_S = 60
REFUSED = 2


def say(line: str):
    line = f"{datetime.now():%Y-%m-%d %H:%M:%S} {line}"
    print(line, flush=True)
    LOG.parent.mkdir(exist_ok=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def keep_running(
    command: list[str],
    *,
    waits: tuple = WAITS_S,
    quick_s: float = QUICK_S,
    tell: Callable[[str], None] = say,
) -> int:
    """0 when the command came to its end. Its other codes come back only when starting again can't help."""
    quick = 0
    while True:
        started = time.monotonic()
        code = subprocess.run(command).returncode
        if code == 0:
            tell("finished")
            return 0
        if code == REFUSED:
            tell("it refused to start, so starting it again can't help")
            return code
        quick = quick + 1 if time.monotonic() - started < quick_s else 1
        if quick >= QUICK_DEATHS:
            tell(f"stopped with code {code}, {quick} times in a row; giving up")
            return code
        wait = waits[min(quick, len(waits)) - 1]
        tell(f"stopped with code {code}; starting again in {wait} s")
        time.sleep(wait)


if __name__ == "__main__":
    if not sys.argv[1:]:
        raise SystemExit(__doc__)
    try:
        sys.exit(keep_running([sys.executable if a == "python" else a for a in sys.argv[1:]]))
    except KeyboardInterrupt:
        say("stopped by you")
