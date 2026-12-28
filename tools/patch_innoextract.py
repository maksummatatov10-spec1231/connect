#!/usr/bin/env python3
"""Patch innoextract so it can open Inno Setup 6.5/6.6/6.7 installers.

Two independent fixes:

1. src/setup/version.cpp keeps a whitelist of known
   "Inno Setup Setup Data (x.y.z)" magic strings. 1.10-dev stops at 6.4.0.1,
   while OrionSetup.exe is built with Inno Setup 6.7.0. The on-disk layout did
   not change between those releases, so registering the newer strings is
   enough.

2. CMakeLists.txt lists boost_system as a required Boost component. Since
   Boost 1.69 boost::system is header-only, so the component has no CMake
   package config to find and configuration fails on modern runners.

Usage: patch_innoextract.py <innoextract-source-root>
"""
import pathlib
import sys

NEW_VERSIONS = [("6.5.0", 6, 5, 0), ("6.6.0", 6, 6, 0), ("6.7.0", 6, 7, 0)]
ANCHOR = "INNO_VERSION_EXT(6, 4,  0, 1), version::Unicode },"


def patch_versions(root: pathlib.Path) -> bool:
    path = root / "src" / "setup" / "version.cpp"
    src = path.read_text()
    if "Inno Setup Setup Data (6.7.0)" in src:
        print("versions: already patched")
        return True
    if ANCHOR not in src:
        print("versions: ERROR anchor not found in", path)
        return False
    extra = "".join(
        '\n\t{ "Inno Setup Setup Data (%s)", INNO_VERSION_EXT(%d, %d, %d, 0), version::Unicode },'
        % (v, a, b, c)
        for (v, a, b, c) in NEW_VERSIONS
    )
    path.write_text(src.replace(ANCHOR, ANCHOR + extra))
    print("versions: patched with", [v for v, *_ in NEW_VERSIONS])
    return True


def patch_cmake(root: pathlib.Path) -> bool:
    path = root / "CMakeLists.txt"
    src = path.read_text()
    old = """find_package(Boost REQUIRED COMPONENTS
\tiostreams
\tfilesystem
\tdate_time
\tsystem
\tprogram_options
)"""
    new = """find_package(Boost REQUIRED COMPONENTS
\tiostreams
\tfilesystem
\tdate_time
\tprogram_options
)"""
    if old not in src:
        print("cmake: component list not found, leaving untouched")
        return False
    path.write_text(src.replace(old, new))
    print("cmake: dropped header-only boost_system component")
    return True


def main() -> int:
    root = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else ".")
    ok = patch_versions(root)
    patch_cmake(root)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
