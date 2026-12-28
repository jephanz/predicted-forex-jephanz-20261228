#!/usr/bin/env python3
"""Sandbox entrypoint for the predicted-forex-week-01 make.fun entry.

The live forex bot (bot.py) trades on predicted.gg from our own machine;
make.fun scores the signed performance window it reads from predicted.gg.
All this sandboxed program must do is hand over the bind receipt:
copy PREDICTED.json next to this file to /output/PREDICTED.json,
byte for byte, so repeated runs produce identical output.
"""

import os
import shutil
import sys


def source_path():
    """Locate the PREDICTED.json shipped beside this entrypoint."""
    here = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(here, "PREDICTED.json")


def destination_path():
    """Where the grader expects the bind receipt.

    /output in the sandbox; a local ./output folder when run by hand
    outside it, so a developer test never writes to the filesystem root.
    """
    if os.path.isdir("/output") or os.access("/", os.W_OK):
        return os.path.join("/output", "PREDICTED.json")
    return os.path.join(os.getcwd(), "output", "PREDICTED.json")


def main():
    src = source_path()
    if not os.path.isfile(src):
        print(f"missing bind receipt: {src}", file=sys.stderr)
        return 1
    dst = destination_path()
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    # copyfile moves the bytes unchanged: no re-serialising, no newline
    # games, so the receipt signature covers exactly what we ship.
    shutil.copyfile(src, dst)
    print(f"copied {src} -> {dst} ({os.path.getsize(dst)} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
