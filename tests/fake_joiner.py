"""A pretend joiner program for the tests. It speaks the same lines as joiner/bin/join.mjs, but it opens no call, no browser and no sound.
The test writes what happens in the call into the file `out`, and it finds what the app said in the file `in`."""

from __future__ import annotations

import json
import os
import select
import signal
import sys
from pathlib import Path


def main(folder: Path) -> int:
    out, sent, buffer = folder / "out", 0, b""
    held = lambda name: (folder / name).exists()

    def say(**message) -> None:
        sys.stdout.write(json.dumps(message) + "\n")
        sys.stdout.flush()

    if held("deaf"):  # a program that hangs. It hears no order and no polite stop
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    (folder / "pid").write_text(str(os.getpid()))
    print("starts https://meet.google.com/abc-defg-hij now", file=sys.stderr, flush=True)
    while True:
        if select.select([0], [], [], 0.01)[0]:
            piece = os.read(0, 65536)
            if not piece and not held("deaf"):
                (folder / "in").open("a").write('{"t": "end"}\n')
                return 0
            buffer += piece
            *lines, buffer = buffer.split(b"\n")
            for line in lines:
                (folder / "in").open("ab").write(line + b"\n")
                m = json.loads(line)
                if held("deaf"):
                    continue
                if m["t"] == "leave":
                    say(t="state", state="left", why="asked")
                    return 0
                if m["t"] == "say" and not held("hold"):  # with `hold` the test says itself when it was spoken
                    say(t="spoken", id=m["id"], whole=True)
        if out.exists():
            new = out.read_bytes()[sent:]
            whole = new[: new.rfind(b"\n") + 1]
            sent += len(whole)
            for line in whole.splitlines():
                if line == b"die":
                    os._exit(3)
                sys.stdout.buffer.write(line + b"\n")
                sys.stdout.buffer.flush()


if __name__ == "__main__":
    raise SystemExit(main(Path(sys.argv[1])))
