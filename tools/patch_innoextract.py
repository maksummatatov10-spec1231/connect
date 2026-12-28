#!/usr/bin/env python3
"""Teach innoextract about Inno Setup 6.5/6.6/6.7 setup-data versions.

innoextract keeps a whitelist of known "Inno Setup Setup Data (x.y.z)" magic
strings. 1.10-dev stops at 6.4.0.1, while OrionSetup.exe is compiled with
Inno Setup 6.7.0. The on-disk layout did not change between those releases,
so registering the newer version strings is enough.

Usage: patch_innoextract.py <path-to-src/setup/version.cpp>
"""
import pathlib
import sys

NEW_VERSIONS = [("6.5.0", 6, 5, 0), ("6.6.0", 6, 6, 0), ("6.7.0", 6, 7, 0)]
ANCHOR = "INNO_VERSION_EXT(6, 4,  0, 1), version::Unicode },"


def main() -> int:
    path = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "src/setup/version.cpp")
    src = path.read_text()
    if ANCHOR not in src:
        print("ERROR: anchor entry not found in", path)
        return 1
    if '"6.7.0"' in src or "6, 7,  0, 0" in src:
        print("already patched")
        return 0
    extra = "".join(
        '\n\t{ "Inno Setup Setup Data (%s)", INNO_VERSION_EXT(%d, %d, %d, 0), version::Unicode },'
        % (v, a, b, c)
        for (v, a, b, c) in NEW_VERSIONS
    )
    path.write_text(src.replace(ANCHOR, ANCHOR + extra))
    print("patched", path, "with", [v for v, *_ in NEW_VERSIONS])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
