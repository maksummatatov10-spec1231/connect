#!/usr/bin/env python3
"""mine_strings.py — ASCII-строки из нативного образа с фильтром по интересному.

    python3 tools/mine_strings.py OrionGame.dll -o game/strings.txt.gz
"""
from __future__ import annotations

import argparse
import gzip
import re
import sys

DEFAULT_PATTERN = (
    r"oriononline|/server/|/api/|\.ormf|manifest|bundle|artifact|sha-?256|ed25519|"
    r"https?://|libgdx|skija|onnx|opengl|discord|planet|profile|world|chunk|asset"
)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("file")
    ap.add_argument("-o", "--out", default="strings.txt.gz")
    ap.add_argument("-p", "--pattern", default=DEFAULT_PATTERN)
    ap.add_argument("--min-length", type=int, default=6)
    args = ap.parse_args()

    buf = open(args.file, "rb").read()
    rx = re.compile(rb"[ -~]{%d,}" % args.min_length)
    keep = re.compile(args.pattern.encode(), re.I)

    hits: set[str] = set()
    for m in rx.finditer(buf):
        s = m.group()
        if keep.search(s):
            hits.add(s.decode("latin1"))

    with gzip.open(args.out, "wt", encoding="utf-8") as fh:
        for h in sorted(hits):
            fh.write(h + "\n")

    print(f"строк-совпадений: {len(hits)} -> {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
