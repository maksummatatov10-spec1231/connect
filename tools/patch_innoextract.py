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


def patch_loader_offsets(root: pathlib.Path) -> bool:
    """Teach innoextract the SetupLdr offset table revision 2 (Inno Setup 6.5+).

    Revision 1 stored 32-bit offsets. Revision 2 (see issrc
    Projects/Src/Shared.Struct.pas: TSetupLdrOffsetTable) is a 64-byte record:

        ID[12] Version:u32 TotalSize:u64 OffsetEXE:u64 UncompressedSizeEXE:u32
        CRCEXE:u32 Offset0:i64 Offset1:i64 ReservedPadding:u32 TableCRC:u32

    Offset0 = setup-0.bin (setup headers, i.e. header_offset)
    Offset1 = setup-1.bin (compressed file data, i.e. data_offset)
    """
    path = root / "src" / "loader" / "offsets.cpp"
    src = path.read_text()
    if "revision == 2" in src:
        print("offsets: already patched")
        return True
    old = """\t\t} else if(revision != 1) {
\t\t\tlog_warning << "Unexpected setup loader revision: " << revision;
\t\t}
\t}"""
    if old not in src:
        print("offsets: ERROR anchor not found in", path)
        return False
    new = """\t\t} else if(revision != 1 && revision != 2) {
\t\t\tlog_warning << "Unexpected setup loader revision: " << revision;
\t\t}
\t\tif(revision == 2) {
\t\t\t/* Inno Setup 6.5+ offset table, see Shared.Struct.pas:TSetupLdrOffsetTable */
\t\t\tif(is.seekg(std::streamoff(pos) + 16).fail()) {
\t\t\t\tis.clear();
\t\t\t\treturn false;
\t\t\t}
\t\t\tboost::uint64_t total_size = util::load<boost::uint64_t>(is);
\t\t\tboost::uint64_t exe_off = util::load<boost::uint64_t>(is);
\t\t\tboost::uint32_t exe_unc = util::load<boost::uint32_t>(is);
\t\t\tboost::uint32_t exe_crc = util::load<boost::uint32_t>(is);
\t\t\tboost::uint64_t hdr_off = util::load<boost::uint64_t>(is);
\t\t\tboost::uint64_t dat_off = util::load<boost::uint64_t>(is);
\t\t\tif(is.fail()) {
\t\t\t\tis.clear();
\t\t\t\tdebug("could not read revision 2 offset table");
\t\t\t\treturn false;
\t\t\t}
\t\t\texe_offset = static_cast<boost::uint32_t>(exe_off);
\t\t\texe_uncompressed_size = exe_unc;
\t\t\texe_compressed_size = 0;
\t\t\texe_checksum.type = crypto::CRC32;
\t\t\texe_checksum.crc32 = exe_crc;
\t\t\theader_offset = static_cast<boost::uint32_t>(hdr_off);
\t\t\tdata_offset = static_cast<boost::uint32_t>(dat_off);
\t\t\tmessage_offset = 0;
\t\t\tdebug("revision 2 offset table: total=" << total_size
\t\t\t      << " exe=" << print_hex(exe_offset)
\t\t\t      << " header=" << print_hex(header_offset)
\t\t\t      << " data=" << print_hex(data_offset));
\t\t\treturn true;
\t\t}
\t}"""
    path.write_text(src.replace(old, new))
    print("offsets: patched for SetupLdr offset table revision 2")
    return True


def main() -> int:
    root = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else ".")
    ok = patch_versions(root)
    patch_cmake(root)
    ok = patch_loader_offsets(root) and ok
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
