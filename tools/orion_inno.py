#!/usr/bin/env python3
"""Pure-Python reader for Inno Setup 6.5/6.6/6.7 installers.

innoextract (1.10-dev, the current release line) stops at Inno Setup 6.4: it
does not know the revision-2 SetupLdr offset table, the SetupEncryptionHeader
that precedes the first compressed block, or the Int64 block/chunk headers.
Everything below is derived from the Inno Setup source (jrsoftware/issrc, tag
is-6_7_0):

  Projects/Src/Shared.Struct.pas             record layouts
  Projects/Src/Compression.Base.pas          compressed block format
  Projects/Src/Compiler.CompressionHandler.pas   chunk format (b"zlb\\x1a")
  Projects/Src/Compiler.SetupCompiler.pas    write order of setup-0.bin
  Projects/Src/Setup.FileExtractor.pas       how files are carved out of chunks
  Projects/Res/SetupLdr.offsettable.*        loader offset table (revision 2)

Usage:
  python3 tools/orion_inno.py <installer.exe> --list
  python3 tools/orion_inno.py <installer.exe> --extract <outdir>
  python3 tools/orion_inno.py <installer.exe> --json <file>
"""
from __future__ import annotations

import argparse
import hashlib
import json
import lzma
import os
import struct
import sys
import zlib
from dataclasses import dataclass, field
from typing import Any

ZLIB_ID = b"zlb\x1a"
SETUPLDR_OFFSET_TABLE_RESID = 11111


class InnoError(Exception):
    pass


# --------------------------------------------------------------------------- #
# primitive reading
# --------------------------------------------------------------------------- #
class Reader:
    def __init__(self, data: bytes, pos: int = 0):
        self.d = data
        self.p = pos

    def remaining(self) -> int:
        return len(self.d) - self.p

    def raw(self, n: int) -> bytes:
        if n < 0 or self.p + n > len(self.d):
            raise InnoError(f"read past end: want {n} at {self.p} of {len(self.d)}")
        b = self.d[self.p:self.p + n]
        self.p += n
        return b

    def u8(self) -> int:
        return self.raw(1)[0]

    def i16(self) -> int:
        return struct.unpack("<h", self.raw(2))[0]

    def u16(self) -> int:
        return struct.unpack("<H", self.raw(2))[0]

    def i32(self) -> int:
        return struct.unpack("<i", self.raw(4))[0]

    def u32(self) -> int:
        return struct.unpack("<I", self.raw(4))[0]

    def i64(self) -> int:
        return struct.unpack("<q", self.raw(8))[0]

    def u64(self) -> int:
        return struct.unpack("<Q", self.raw(8))[0]

    def wstr(self) -> str:
        """Inno Setup `String`: uint32 length + UTF-16LE."""
        n = self.u32()
        if n == 0xFFFFFFFF:
            return ""
        return self.raw(n).decode("utf-16-le", "replace")

    def astr(self) -> bytes:
        """Inno Setup `AnsiString`: uint32 length + bytes."""
        n = self.u32()
        if n == 0xFFFFFFFF:
            return b""
        return self.raw(n)

    def verdata(self) -> dict[str, int]:
        return {"win": self.u32(), "nt": self.u32(), "sp": self.u16()}


# --------------------------------------------------------------------------- #
# PE helpers
# --------------------------------------------------------------------------- #
class PE:
    def __init__(self, data: bytes):
        self.data = data
        e = struct.unpack("<I", data[0x3C:0x40])[0]
        if data[e:e + 4] != b"PE\0\0":
            raise InnoError("not a PE file")
        coff = e + 4
        self.machine = struct.unpack("<H", data[coff:coff + 2])[0]
        nsec = struct.unpack("<H", data[coff + 2:coff + 4])[0]
        opt_size = struct.unpack("<H", data[coff + 16:coff + 18])[0]
        opt = coff + 20
        magic = struct.unpack("<H", data[opt:opt + 2])[0]
        dd = opt + (96 if magic == 0x10B else 112)
        self.dirs = [struct.unpack("<II", data[dd + i * 8:dd + i * 8 + 8]) for i in range(16)]
        sec = opt + opt_size
        self.sections = []
        for i in range(nsec):
            s = sec + i * 40
            name = data[s:s + 8].rstrip(b"\0").decode("ascii", "replace")
            vs, va, raw, ptr = struct.unpack("<IIII", data[s + 8:s + 24])
            self.sections.append((name, va, vs, ptr, raw))
        self.timestamp = struct.unpack("<I", data[coff + 4:coff + 8])[0]

    def rva2off(self, rva: int) -> int:
        for _n, va, vs, ptr, raw in self.sections:
            if va <= rva < va + max(vs, raw):
                return ptr + (rva - va)
        raise InnoError(f"rva {rva:#x} is not mapped")

    def resources(self) -> dict[Any, dict[Any, tuple[int, int]]]:
        rsrc_rva, _ = self.dirs[2]
        if not rsrc_rva:
            return {}
        base = self.rva2off(rsrc_rva)
        d = self.data
        out: dict[Any, dict[Any, tuple[int, int]]] = {}
        n_named, n_id = struct.unpack("<HH", d[base + 12:base + 16])
        for i in range(n_named + n_id):
            ent = base + 16 + i * 8
            name, off = struct.unpack("<II", d[ent:ent + 8])
            if not off & 0x80000000:
                continue
            key = ("str", name) if name & 0x80000000 else name
            d1 = base + (off & 0x7FFFFFFF)
            n1, i1 = struct.unpack("<HH", d[d1 + 12:d1 + 16])
            out[key] = {}
            for j in range(n1 + i1):
                e1 = d1 + 16 + j * 8
                nm, o1 = struct.unpack("<II", d[e1:e1 + 8])
                if not o1 & 0x80000000:
                    continue
                k1 = ("str", nm) if nm & 0x80000000 else nm
                d2 = base + (o1 & 0x7FFFFFFF)
                n2, i2 = struct.unpack("<HH", d[d2 + 12:d2 + 16])
                for k in range(n2 + i2):
                    e2 = d2 + 16 + k * 8
                    _lang, o2 = struct.unpack("<II", d[e2:e2 + 8])
                    leaf = base + (o2 & 0x7FFFFFFF)
                    rva, size = struct.unpack("<II", d[leaf:leaf + 8])
                    out[key][k1] = (rva, size)
        return out


# --------------------------------------------------------------------------- #
# SetupLdr offset table (revision 2, Inno Setup 6.5+)
# --------------------------------------------------------------------------- #
@dataclass
class Offsets:
    total_size: int = 0
    exe_offset: int = 0
    exe_uncompressed_size: int = 0
    exe_crc: int = 0
    header_offset: int = 0      # setup-0.bin: setup headers
    data_offset: int = 0        # setup-1.bin: compressed file data


def parse_offsets(data: bytes, pe: PE, info: dict[str, Any]) -> Offsets:
    res = pe.resources()
    rva, size = res[10][SETUPLDR_OFFSET_TABLE_RESID]
    off = pe.rva2off(rva)
    r = Reader(data, off)
    ident = r.raw(12)
    info["offset_table_id_ok"] = ident == b"rDlPtS\xcd\xe6\xd7{\x0b*"
    revision = r.u32()
    info["offset_table_revision"] = revision
    o = Offsets()
    o.total_size = r.u64()
    o.exe_offset = r.u64()
    o.exe_uncompressed_size = r.u32()
    o.exe_crc = r.u32()
    o.header_offset = r.u64()
    o.data_offset = r.u64()
    _padding = r.u32()
    table_crc = r.u32()
    raw = data[off:off + 60]
    info["offset_table_crc_ok"] = (zlib.crc32(raw) & 0xFFFFFFFF) == table_crc
    return o


# --------------------------------------------------------------------------- #
# compressed blocks (TCompressedBlockReader) and chunks (TCompressionHandler)
# --------------------------------------------------------------------------- #
def dechunk_4k(body: bytes) -> bytes:
    """Compressed payload is stored in 4 KiB frames, each preceded by a CRC32."""
    out = bytearray()
    p = 0
    n = len(body)
    while p < n:
        if p + 4 > n:
            raise InnoError("truncated 4 KiB frame CRC")
        crc = struct.unpack("<I", body[p:p + 4])[0]
        p += 4
        frame = body[p:p + 4096]
        p += len(frame)
        if zlib.crc32(frame) & 0xFFFFFFFF != crc:
            raise InnoError("4 KiB frame CRC32 mismatch")
        out += frame
    return bytes(out)


def lzma1_decompress(payload: bytes) -> bytes:
    """Inno writes LZMA1 as 5 properties bytes + a raw LZMA1 stream."""
    if len(payload) < 5:
        raise InnoError("LZMA1 payload too short")
    prop = payload[0]
    lc = prop % 9
    rest = prop // 9
    lp = rest % 5
    pb = rest // 5
    dict_size = struct.unpack("<I", payload[1:5])[0]
    filters = [{"id": lzma.FILTER_LZMA1, "lc": lc, "lp": lp, "pb": pb,
                "dict_size": max(dict_size, 4096)}]
    return lzma.LZMADecompressor(format=lzma.FORMAT_RAW, filters=filters).decompress(payload[5:])


def lzma2_decompress(payload: bytes, dict_size: int = 1 << 24) -> bytes:
    filters = [{"id": lzma.FILTER_LZMA2, "dict_size": dict_size}]
    return lzma.LZMADecompressor(format=lzma.FORMAT_RAW, filters=filters).decompress(payload)


def read_block(r: Reader, stats: dict[str, Any]) -> bytes:
    """TCompressedBlockHeader = CRC32 of the following bytes, Int64 size, Boolean."""
    crc = r.u32()
    body_crc = r.d[r.p:r.p + 9]
    stored_size = r.u64()
    compressed = r.u8()
    if zlib.crc32(body_crc) & 0xFFFFFFFF != crc:
        raise InnoError("compressed block header CRC32 mismatch")
    body = dechunk_4k(r.raw(stored_size))
    stats.setdefault("blocks", []).append(
        {"stored_size": stored_size, "compressed": bool(compressed), "dechunked": len(body)})
    return lzma1_decompress(body) if compressed else body


# --------------------------------------------------------------------------- #
# setup header + entries (issrc is-6_7_0 Shared.Struct.pas)
# --------------------------------------------------------------------------- #
HEADER_STRINGS = [
    "AppName", "AppVerName", "AppId", "AppCopyright", "AppPublisher",
    "AppPublisherURL", "AppSupportPhone", "AppSupportURL", "AppUpdatesURL",
    "AppVersion", "DefaultDirName", "DefaultGroupName", "BaseFilename",
    "UninstallFilesDir", "UninstallDisplayName", "UninstallDisplayIcon",
    "AppMutex", "DefaultUserInfoName", "DefaultUserInfoOrg",
    "DefaultUserInfoSerial", "AppReadmeFile", "AppContact", "AppComments",
    "AppModifyPath", "CreateUninstallRegKey", "Uninstallable",
    "CloseApplicationsFilter", "SetupMutex", "ChangesEnvironment",
    "ChangesAssociations", "ArchitecturesAllowed",
    "ArchitecturesInstallIn64BitMode", "CloseApplicationsFilterExcludes",
    "SevenZipLibraryName", "UsePreviousAppDir", "UsePreviousGroup",
    "UsePreviousSetupType", "UsePreviousTasks", "UsePreviousUserInfo",
]
HEADER_ANSI_STRINGS = ["LicenseText", "InfoBeforeText", "InfoAfterText", "CompiledCodeText"]
HEADER_COUNTS = [
    "NumLanguageEntries", "NumCustomMessageEntries", "NumPermissionEntries",
    "NumTypeEntries", "NumComponentEntries", "NumTaskEntries", "NumDirEntries",
    "NumISSigKeyEntries", "NumFileEntries", "NumFileLocationEntries",
    "NumIconEntries", "NumIniEntries", "NumRegistryEntries",
    "NumInstallDeleteEntries", "NumUninstallDeleteEntries", "NumRunEntries",
    "NumUninstallRunEntries",
]
FILE_STRINGS = [
    "SourceFilename", "DestName", "InstallFontName", "StrongAssemblyName",
    "Components", "Tasks", "Languages", "Check", "AfterInstall",
    "BeforeInstall", "Excludes", "DownloadISSigSource", "DownloadUserName",
    "DownloadPassword", "ExtractArchivePassword",
]
COMPRESS_METHODS = ["stored", "zip", "bzip", "lzma", "lzma2"]


def parse_header(r: Reader) -> dict[str, Any]:
    h: dict[str, Any] = {}
    for name in HEADER_STRINGS:
        v = r.wstr()
        if v:
            h[name] = v
    h["_ansi"] = {name: len(r.astr()) for name in HEADER_ANSI_STRINGS}
    for name in HEADER_COUNTS:
        h[name] = r.i32()

    h["MinVersion"] = r.verdata()
    h["OnlyBelowVersion"] = r.verdata()
    h["WizardSizePercent"] = [r.i32(), r.i32()]
    h["WizardDarkStyle"] = r.u8()
    h["WizardImageAlphaFormat"] = r.u8()
    h["WizardImageBackColor"] = r.i32()
    h["WizardSmallImageBackColor"] = r.i32()
    h["WizardBackColor"] = r.i32()
    h["WizardImageBackColorDynamicDark"] = r.i32()
    h["WizardSmallImageBackColorDynamicDark"] = r.i32()
    h["WizardBackColorDynamicDark"] = r.i32()
    h["WizardImageOpacity"] = r.u8()
    h["WizardBackImageOpacity"] = r.u8()
    h["WizardLightControlStyling"] = r.u8()
    h["ExtraDiskSpaceRequired"] = r.i64()
    h["SlicesPerDisk"] = r.i32()
    h["UninstallLogMode"] = r.u8()
    h["DirExistsWarning"] = r.u8()
    h["PrivilegesRequired"] = r.u8()
    h["PrivilegesRequiredOverridesAllowed"] = r.u8()
    h["ShowLanguageDialog"] = r.u8()
    h["LanguageDetectionMethod"] = r.u8()
    h["CompressMethod"] = r.u8()
    h["DisableDirPage"] = r.u8()
    h["DisableProgramGroupPage"] = r.u8()
    h["UninstallDisplaySize"] = r.i64()
    h["Options"] = int.from_bytes(r.raw(8), "little")   # packed set of 57 flags (shUnusedPadding = 56)
    return h


def parse_language_entry(r: Reader) -> dict[str, Any]:
    e = {
        "Name": r.wstr(),
        "LanguageName": r.wstr(),
        "DialogFontName": r.wstr(),
        "WelcomeFontName": r.wstr(),
        "DataLen": len(r.astr()),
        "LicenseTextLen": len(r.astr()),
        "InfoBeforeTextLen": len(r.astr()),
        "InfoAfterTextLen": len(r.astr()),
        "LanguageID": r.u16(),
        "DialogFontSize": r.i32(),
        "DialogFontBaseScaleHeight": r.i32(),
        "DialogFontBaseScaleWidth": r.i32(),
        "WelcomeFontSize": r.i32(),
        "RightToLeft": r.u8(),
    }
    return e


def parse_custom_message(r: Reader) -> dict[str, Any]:
    return {"Name": r.wstr(), "Value": r.wstr(), "LangIndex": r.i32()}


def parse_permission(r: Reader) -> dict[str, Any]:
    return {"PermissionsLen": len(r.astr())}


def parse_type(r: Reader) -> dict[str, Any]:
    return {
        "Name": r.wstr(), "Description": r.wstr(), "Languages": r.wstr(),
        "CheckOnce": r.wstr(), "MinVersion": r.verdata(),
        "OnlyBelowVersion": r.verdata(), "Options": r.u8(), "Typ": r.u8(),
        "Size": r.i64(),
    }


def parse_component(r: Reader) -> dict[str, Any]:
    return {
        "Name": r.wstr(), "Description": r.wstr(), "Types": r.wstr(),
        "Languages": r.wstr(), "CheckOnce": r.wstr(),
        "ExtraDiskSpaceRequired": r.i64(), "Level": r.u8(), "Used": r.u8(),
        "MinVersion": r.verdata(), "OnlyBelowVersion": r.verdata(),
        "Options": r.u8(), "Size": r.i64(),
    }


def parse_task(r: Reader) -> dict[str, Any]:
    return {
        "Name": r.wstr(), "Description": r.wstr(), "GroupDescription": r.wstr(),
        "Components": r.wstr(), "Languages": r.wstr(), "Check": r.wstr(),
        "Level": r.u8(), "Used": r.u8(), "MinVersion": r.verdata(),
        "OnlyBelowVersion": r.verdata(), "Options": r.u8(),
    }


def parse_dir(r: Reader) -> dict[str, Any]:
    return {
        "DirName": r.wstr(), "Components": r.wstr(), "Tasks": r.wstr(),
        "Languages": r.wstr(), "Check": r.wstr(), "AfterInstall": r.wstr(),
        "BeforeInstall": r.wstr(), "Attribs": r.i32(),
        "MinVersion": r.verdata(), "OnlyBelowVersion": r.verdata(),
        "PermissionsEntry": r.i16(), "Options": r.u8(),
    }


def parse_issig_key(r: Reader) -> dict[str, Any]:
    return {"PublicX": r.wstr(), "PublicY": r.wstr(), "RuntimeID": r.wstr()}


def parse_file(r: Reader) -> dict[str, Any]:
    f: dict[str, Any] = {}
    for name in FILE_STRINGS:
        v = r.wstr()
        if v:
            f[name] = v
    f["ISSigAllowedKeys"] = r.astr().decode("ascii", "replace")
    f["SHA256"] = r.raw(32).hex()
    f["VerificationType"] = r.u8()          # fvNone / fvHash / fvISSig
    f["MinVersion"] = r.verdata()
    f["OnlyBelowVersion"] = r.verdata()
    f["LocationEntry"] = r.i32()
    f["Attribs"] = r.i32()
    f["ExternalSize"] = r.i64()
    f["PermissionsEntry"] = r.i16()
    f["Options"] = int.from_bytes(r.raw(8), "little")   # packed set, 57 flags (foUnusedPadding = 56)
    f["FileType"] = r.u8()                  # ftUserFile / ftUninstExe
    return f


def parse_icon(r: Reader) -> dict[str, Any]:
    e = {}
    for name in ["IconName", "Filename", "Parameters", "WorkingDir", "IconFilename",
                 "Comment", "Components", "Tasks", "Languages", "Check",
                 "AfterInstall", "BeforeInstall", "AppUserModelID"]:
        v = r.wstr()
        if v:
            e[name] = v
    e["ToastCLSID"] = r.raw(16).hex()
    e["MinVersion"] = r.verdata()
    e["OnlyBelowVersion"] = r.verdata()
    e["IconIndex"] = r.i32()
    e["ShowCmd"] = r.i32()
    e["CloseOnExit"] = r.u8()
    e["HotKey"] = r.u16()
    e["Options"] = r.u8()
    return e


def parse_ini(r: Reader) -> dict[str, Any]:
    e = {}
    for name in ["Filename", "Section", "Entry", "Value"]:
        v = r.wstr()
        if v:
            e[name] = v
    for name in ["Components", "Tasks", "Languages", "Check", "AfterInstall",
                 "BeforeInstall"]:
        r.wstr()
        e[name] = ""
    e["MinVersion"] = r.verdata()
    e["OnlyBelowVersion"] = r.verdata()
    e["Options"] = r.u8()
    return e


def parse_registry(r: Reader) -> dict[str, Any]:
    e = {}
    for name in ["Subkey", "ValueName", "ValueData"]:
        v = r.wstr()
        if v:
            e[name] = v
    for _ in ["Components", "Tasks", "Languages", "Check", "AfterInstall",
              "BeforeInstall"]:
        r.wstr()
    e["MinVersion"] = r.verdata()
    e["OnlyBelowVersion"] = r.verdata()
    e["RootKey"] = r.u32()
    e["PermissionsEntry"] = r.i16()
    e["Typ"] = r.u8()
    e["Options"] = int.from_bytes(r.raw(2), "little")   # 12 flags
    return e


def parse_delete(r: Reader) -> dict[str, Any]:
    e = {"Name": r.wstr()}
    for _ in ["Components", "Tasks", "Languages", "Check", "AfterInstall",
              "BeforeInstall"]:
        r.wstr()
    e["MinVersion"] = r.verdata()
    e["OnlyBelowVersion"] = r.verdata()
    e["DeleteType"] = r.u8()
    return e


def parse_run(r: Reader) -> dict[str, Any]:
    e = {}
    for name in ["Name", "Parameters", "WorkingDir", "RunOnceId", "StatusMsg", "Verb",
                 "Description", "Components", "Tasks", "Languages", "Check",
                 "AfterInstall", "BeforeInstall"]:
        v = r.wstr()
        if v:
            e[name] = v
    e["MinVersion"] = r.verdata()
    e["OnlyBelowVersion"] = r.verdata()
    e["ShowCmd"] = r.i32()
    e["Wait"] = r.u8()
    e["Options"] = int.from_bytes(r.raw(2), "little")   # 12 flags (rg: see issrc)
    return e


def parse_wizard_images(r: Reader, prev: list[bytes] | None = None) -> list[bytes]:
    count = r.i32()
    if count == -1:          # identical to the previous image set
        return list(prev or [])
    images = []
    for _ in range(count):
        size = r.i32()
        images.append(r.raw(size))
    return images


def parse_location_entry(r: Reader) -> dict[str, Any]:
    e = {
        "FirstSlice": r.i32(),
        "LastSlice": r.i32(),
        "StartOffset": r.i64(),
        "ChunkSuboffset": r.i64(),
        "OriginalSize": r.i64(),
        "ChunkCompressedSize": r.i64(),
        "SHA256": r.raw(32).hex(),
        "TimeStamp": r.raw(8).hex(),
        "FileVersionMS": r.u32(),
        "FileVersionLS": r.u32(),
        "Flags": r.u8(),     # packed set: VersionInfoValid, TimeStampInUTC,
                             # CallInstructionOptimized, ChunkEncrypted, ChunkCompressed
    }
    return e


# --------------------------------------------------------------------------- #
# top level
# --------------------------------------------------------------------------- #
def parse_installer(path: str, want_entries: bool = True) -> dict[str, Any]:
    data = open(path, "rb").read()
    pe = PE(data)
    info: dict[str, Any] = {"file": os.path.basename(path), "size": len(data),
                            "sha256": hashlib.sha256(data).hexdigest(),
                            "machine": f"{pe.machine:#x}", "entries": {}}
    off = parse_offsets(data, pe, info)
    info["offsets"] = off.__dict__

    r = Reader(data, off.header_offset)
    setup_id = r.raw(64).split(b"\0")[0].decode("ascii", "replace")
    info["setup_id"] = setup_id
    enc_crc = r.u32()
    enc = r.raw(49)
    info["encryption_header"] = {
        "crc_ok": (zlib.crc32(enc) & 0xFFFFFFFF) == enc_crc,
        "EncryptionUse": enc[0],
        "KDFSalt": enc[1:17].hex(),
        "KDFIterations": struct.unpack("<I", enc[17:21])[0],
        "BaseNonce": enc[21:45].hex(),
        "PasswordTest": struct.unpack("<I", enc[45:49])[0],
    }

    stats: dict[str, Any] = {}
    block1 = read_block(r, stats)
    r1 = Reader(block1)
    header = parse_header(r1)
    info["header"] = header

    entries: dict[str, list[dict[str, Any]]] = {}
    parsers = [
        ("languages", header["NumLanguageEntries"], parse_language_entry),
        ("custom_messages", header["NumCustomMessageEntries"], parse_custom_message),
        ("permissions", header["NumPermissionEntries"], parse_permission),
        ("types", header["NumTypeEntries"], parse_type),
        ("components", header["NumComponentEntries"], parse_component),
        ("tasks", header["NumTaskEntries"], parse_task),
        ("dirs", header["NumDirEntries"], parse_dir),
        ("issig_keys", header["NumISSigKeyEntries"], parse_issig_key),
        ("files", header["NumFileEntries"], parse_file),
        ("icons", header["NumIconEntries"], parse_icon),
        ("ini", header["NumIniEntries"], parse_ini),
        ("registry", header["NumRegistryEntries"], parse_registry),
        ("install_delete", header["NumInstallDeleteEntries"], parse_delete),
        ("uninstall_delete", header["NumUninstallDeleteEntries"], parse_delete),
        ("run", header["NumRunEntries"], parse_run),
        ("uninstall_run", header["NumUninstallRunEntries"], parse_run),
    ]
    if want_entries:
        for key, count, fn in parsers:
            entries[key] = [fn(r1) for _ in range(count)]

    wizard = {}
    wizard["wizard_images"] = parse_wizard_images(r1)
    wizard["wizard_small_images"] = parse_wizard_images(r1)
    wizard["wizard_back_images"] = parse_wizard_images(r1)
    wizard["wizard_images_dark"] = parse_wizard_images(r1, wizard["wizard_images"])
    wizard["wizard_small_images_dark"] = parse_wizard_images(r1, wizard["wizard_small_images"])
    wizard["wizard_back_images_dark"] = parse_wizard_images(r1, wizard["wizard_back_images"])
    info["images"] = {
        k: [{"size": len(b), "sha256": hashlib.sha256(b).hexdigest(),
             "magic": b[:8].hex()} for b in v] for k, v in wizard.items()
    }
    info["params"] = {"header_stream_remaining": r1.remaining()}
    if header["CompressMethod"] in (1, 2):
        info["decompressor_dll_len"] = len(r1.astr())
    if header.get("SevenZipLibraryName"):
        info["sevenzip_dll_len"] = len(r1.astr())
    info["params"]["header_stream_remaining_after_images"] = r1.remaining()

    block2 = read_block(r, stats)
    r2 = Reader(block2)
    locations = [parse_location_entry(r2) for _ in range(header["NumFileLocationEntries"])]
    info["file_locations"] = locations
    info["params"]["location_stream_remaining"] = r2.remaining()
    info["blocks"] = stats.get("blocks", [])
    info["entries"] = entries
    info["_raw_images"] = wizard
    return info


def transform_call_instructions(buf: bytearray, encode: bool) -> None:
    """Inverse of issrc Compression.Base.pas TransformCallInstructions.

    Inno rewrites the low 3 bytes of relative x86/x64 CALL/JMP targets before
    compression (flag floCallInstructionOptimized). Extraction has to undo it.
    The transform is applied per 64 KiB buffer, with the buffer's file offset
    mixed into the address, so it must be reversed the same way.
    """
    BLOCK = 65536
    for start in range(0, len(buf), BLOCK):
        size = min(BLOCK, len(buf) - start)
        if size < 5:
            continue
        limit = size - 4
        i = 0
        while i < limit:
            if buf[start + i] in (0xE8, 0xE9):
                i += 1
                if buf[start + i + 3] in (0x00, 0xFF):
                    addr = (start + i + 4) & 0xFFFFFF
                    rel = buf[start + i] | (buf[start + i + 1] << 8) | (buf[start + i + 2] << 16)
                    if not encode:
                        rel = (rel - addr) & 0xFFFFFF
                    if rel & 0x800000:
                        buf[start + i + 3] = (~buf[start + i + 3]) & 0xFF
                    if encode:
                        rel = (rel + addr) & 0xFFFFFF
                    buf[start + i] = rel & 0xFF
                    buf[start + i + 1] = (rel >> 8) & 0xFF
                    buf[start + i + 2] = (rel >> 16) & 0xFF
                i += 4
            else:
                i += 1


def load_chunk(data: bytes, off: Offsets, loc: dict[str, Any],
               compress_method: int, extra_input: int = 1 << 16) -> bytes:
    """Decompress one chunk of setup-1.bin.

    Layout (issrc Compiler.CompressionHandler.pas): b"zlb\x1a", then - for
    LZMA2 - a dictionary-size property byte, then the raw compressed stream.
    Note that ChunkCompressedSize excludes the 4 magic bytes, so the stream is
    read slightly past the declared end and cut at OriginalSize.
    """
    start = off.data_offset + loc["StartOffset"]
    blob = data[start:start + loc["ChunkCompressedSize"] + 4 + extra_input]
    if blob[:4] != ZLIB_ID:
        raise InnoError(f"missing chunk magic at {start:#x}")
    end = loc["ChunkCompressedSize"] + 4
    if not loc["Flags"] & 0x10:            # floChunkCompressed
        return blob[4:end]
    payload = blob[4:]
    if compress_method == 4:              # cmLZMA2: 1 dictionary property byte
        prop = payload[0]
        dict_size = (2 | (prop & 1)) << (prop // 2 + 11)
        stream = payload[1:]
        dec = lzma.LZMADecompressor(
            format=lzma.FORMAT_RAW,
            filters=[{"id": lzma.FILTER_LZMA2, "dict_size": dict_size}])
        out = bytearray()
        for i in range(0, len(stream), 1 << 20):
            out += dec.decompress(stream[i:i + (1 << 20)])
            if len(out) >= loc["OriginalSize"] or dec.eof:
                break
        raw = bytes(out[:loc["OriginalSize"]])
    elif compress_method == 3:            # cmLZMA1: 5 property bytes
        raw = lzma1_decompress(payload)[:loc["OriginalSize"]]
    elif compress_method == 1:
        raw = zlib.decompress(payload, -15)[:loc["OriginalSize"]]
    elif compress_method == 2:
        import bz2
        raw = bz2.decompress(payload)[:loc["OriginalSize"]]
    else:
        raw = payload[:loc["OriginalSize"]]
    if len(raw) != loc["OriginalSize"]:
        raise InnoError(f"chunk decompressed to {len(raw)}, expected {loc['OriginalSize']}")
    if loc["Flags"] & 0x04:               # floCallInstructionOptimized
        buf = bytearray(raw)
        transform_call_instructions(buf, encode=False)
        raw = bytes(buf)
    return raw


def extract(path: str, outdir: str) -> list[dict[str, Any]]:
    data = open(path, "rb").read()
    info = parse_installer(path)
    off = Offsets(**info["offsets"])
    header = info["header"]
    locations = info["file_locations"]
    written = []
    for f in info["entries"]["files"]:
        idx = f["LocationEntry"]
        if idx < 0 or idx >= len(locations):
            continue
        loc = locations[idx]
        chunk = load_chunk(data, off, loc, header["CompressMethod"])
        blob = chunk[loc["ChunkSuboffset"]:loc["ChunkSuboffset"] + loc["OriginalSize"]]
        dest = (f.get("DestName") or f.get("SourceFilename") or f"file{idx}").replace("\\", "/")
        dest = dest.lstrip("/").split("/")[-1]
        target = os.path.join(outdir, dest)
        os.makedirs(os.path.dirname(target) or outdir, exist_ok=True)
        with open(target, "wb") as fh:
            fh.write(blob)
        record = {
            "path": target, "size": len(blob),
            "sha256": hashlib.sha256(blob).hexdigest(),
            "sha256_expected": loc["SHA256"],
            "sha256_match": hashlib.sha256(blob).hexdigest() == loc["SHA256"],
        }
        written.append(record)
        print(f"  {dest}: {len(blob)} bytes  sha256 ok={record['sha256_match']}")
    return written


def summarize(info: dict[str, Any]) -> None:
    h = info["header"]
    print(f"installer      : {info['file']} ({info['size']} bytes)")
    print(f"sha256         : {info['sha256']}")
    print(f"setup data id  : {info['setup_id']}")
    print(f"offset table   : rev {info['offsets'] and ''}", end="")
    print(f"{info.get('offset_table_revision')} crc_ok={info.get('offset_table_crc_ok')} "
          f"id_ok={info.get('offset_table_id_ok')}")
    print(f"header offset  : {info['offsets']['header_offset']:#x}   "
          f"data offset: {info['offsets']['data_offset']:#x}")
    print(f"encryption     : {info['encryption_header']['EncryptionUse']} "
          f"(0=none) kdf_iters={info['encryption_header']['KDFIterations']}")
    print(f"app            : {h.get('AppName')} {h.get('AppVersion')}  id={h.get('AppId')}")
    print(f"default dir    : {h.get('DefaultDirName')}")
    print(f"compression    : {COMPRESS_METHODS[h['CompressMethod']]}")
    print(f"architectures  : {h.get('ArchitecturesAllowed')}")
    for key, rows in info["entries"].items():
        if rows:
            print(f"{key:16}: {len(rows)}")
    for f in info["entries"].get("files", []):
        print(f"   file -> {f.get('DestName') or f.get('SourceFilename')} "
              f"(source {f.get('SourceFilename')}, location {f['LocationEntry']}, "
              f"external {f['ExternalSize']}, verification {f['VerificationType']})")
    for i, loc in enumerate(info["file_locations"]):
        print(f"   chunk[{i}]: offset {loc['StartOffset']} size {loc['OriginalSize']} "
              f"compressed {loc['ChunkCompressedSize']} suboffset {loc['ChunkSuboffset']} "
              f"flags {loc['Flags']:#04x}")


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("installer")
    ap.add_argument("--list", action="store_true", help="print a summary")
    ap.add_argument("--json", help="dump the parsed structures to this file")
    ap.add_argument("--extract", metavar="DIR", help="extract embedded files")
    ap.add_argument("--images", metavar="DIR", help="extract embedded wizard images")
    args = ap.parse_args(argv)

    info = parse_installer(args.installer)
    if args.list or not (args.json or args.extract or args.images):
        summarize(info)

    if args.images:
        os.makedirs(args.images, exist_ok=True)
        for key, blobs in info["_raw_images"].items():
            for i, b in enumerate(blobs):
                ext = "png" if b[:8] == b"\x89PNG\r\n\x1a\n" else "bin"
                with open(os.path.join(args.images, f"{key}_{i}.{ext}"), "wb") as fh:
                    fh.write(b)
        print(f"images: wrote to {args.images}")

    if args.extract:
        os.makedirs(args.extract, exist_ok=True)
        print("extracting embedded files:")
        extract(args.installer, args.extract)

    if args.json:
        info.pop("_raw_images", None)
        with open(args.json, "w") as fh:
            json.dump(info, fh, indent=2)
        print(f"json: wrote {args.json}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
