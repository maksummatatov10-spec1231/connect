#!/usr/bin/env python3
"""Inventory an extracted game tree.

Usage: python3 tools/game_inventory.py <tree> <report-dir>

Writes:
  <report>/inventory.tsv      path, size, sha256, kind, detail
  <report>/summary.md         human readable overview
  <report>/images.csv         PNG/JPEG dimensions
  <report>/pe/*.json          PE metadata (needs pefile, skipped otherwise)
  <report>/jar-classes.txt    class counts and top packages per archive
  <report>/strings-*.txt.gz   string dump for executables (if any)

Only the Python standard library is required; pefile is used when available.
"""
from __future__ import annotations

import collections
import gzip
import hashlib
import io
import json
import os
import re
import struct
import sys
import zipfile
from pathlib import Path

try:
    import pefile  # type: ignore
except Exception:  # pragma: no cover
    pefile = None

TEXT_EXT = {".json", ".xml", ".properties", ".txt", ".yml", ".yaml", ".ini", ".cfg", ".conf",
            ".csv", ".md", ".html", ".js", ".css", ".glsl", ".frag", ".vert", ".toml"}
FRAMEWORK_HINTS = {
    "libGDX": [rb"com/badlogic/gdx", b"Lcom/badlogic/gdx"],
    "LWJGL3": [b"org/lwjgl", b"lwjgl3"],
    "GraalVM native-image": [b"com.oracle.svm", b"org.graalvm.nativeimage"],
    "Skija/Skia": [b"io/github/humbleui/skija", b"skija"],
    "ONNX Runtime": [b"ai/onnxruntime", b"onnxruntime"],
    "Netty": [b"io/netty"],
    "Jackson": [b"com/fasterxml/jackson"],
    "Kryo": [b"com/esotericsoftware/kryo"],
    "JNA": [b"com/sun/jna"],
    "OpenAL": [b"OpenAL", b"org/lwjgl/openal"],
    "Box2D": [b"com/badlogic/gdx/physics/box2d"],
    "Freetype": [b"org/lwjgl/freetype", b"com/badlogic/gdx/graphics/g2d/freetype"],
    "gdx-freetype/TTF": [b"freetype"],
    "AWT/Swing": [b"javax/swing", b"java/awt"],
    "JavaFX": [b"javafx"],
    "Coroutines/Kotlin": [b"kotlin/", b"kotlin."],
}


def kind_of(path: Path, head: bytes) -> tuple[str, str]:
    ext = path.suffix.lower()
    if head[:2] == b"MZ":
        return "PE", ""
    if head[:4] in (b"PK\x03\x04", b"PK\x05\x06"):
        if ext == ".jar":
            return "JAR", ""
        return "ZIP", ""
    if head[:8] == b"\x89PNG\r\n\x1a\n":
        return "PNG", ""
    if head[:3] == b"\xff\xd8\xff":
        return "JPEG", ""
    if head[:4] == b"OggS":
        return "OGG", ""
    if head[:4] == b"RIFF":
        return "RIFF", head[8:12].decode("latin-1", "replace")
    if head[:4] == b"\xca\xfe\xba\xbe":
        return "CLASS", ""
    if head[:4] == b"\x1f\x8b\x08":
        return "GZIP", ""
    if ext in TEXT_EXT:
        return "TEXT", ext
    return "BIN", ext


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def png_size(path: Path) -> tuple[int, int] | None:
    try:
        with open(path, "rb") as fh:
            head = fh.read(24)
        if head[:8] != b"\x89PNG\r\n\x1a\n":
            return None
        return struct.unpack(">II", head[16:24])
    except Exception:
        return None


def pe_report(path: Path, out: Path) -> dict:
    info: dict = {"file": str(path), "size": path.stat().st_size}
    if pefile is None:
        return info | {"error": "pefile not installed"}
    try:
        pe = pefile.PE(str(path), fast_load=True)
        pe.parse_data_directories(directories=[
            pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_EXPORT"],
            pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_IMPORT"],
            pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_RESOURCE"],
        ])
        info.update({
            "machine": hex(pe.FILE_HEADER.Machine),
            "timestamp": pe.FILE_HEADER.TimeDateStamp,
            "subsystem": pe.OPTIONAL_HEADER.Subsystem,
            "entrypoint": hex(pe.OPTIONAL_HEADER.AddressOfEntryPoint),
            "sections": [[s.Name.rstrip(b"\0").decode("latin-1", "replace"),
                          hex(s.PointerToRawData), hex(s.SizeOfRawData)] for s in pe.sections],
            "signed": bool(pe.OPTIONAL_HEADER.DATA_DIRECTORY[4].Size),
            "is_dotnet": bool(pe.OPTIONAL_HEADER.DATA_DIRECTORY[14].Size),
        })
        if hasattr(pe, "DIRECTORY_ENTRY_IMPORT"):
            info["imports"] = sorted({imp.dll.decode("latin-1", "replace")
                                      for imp in pe.DIRECTORY_ENTRY_IMPORT})
        if hasattr(pe, "DIRECTORY_ENTRY_EXPORT"):
            names = [e.name.decode("latin-1", "replace") if e.name else str(e.ordinal)
                     for e in pe.DIRECTORY_ENTRY_EXPORT.symbols]
            info["dll_name"] = (pe.DIRECTORY_ENTRY_EXPORT.name or b"").decode("latin-1", "replace")
            info["exports"] = len(names)
            info["export_sample"] = names[:20]
        for fi in getattr(pe, "FileInfo", []) or []:
            for ent in fi:
                if hasattr(ent, "StringTable"):
                    for st in ent.StringTable:
                        info["version_info"] = {k.decode(): v.decode()
                                                for k, v in st.entries.items()
                                                if k.decode() in ("ProductName", "FileVersion",
                                                                  "CompanyName", "FileDescription",
                                                                  "OriginalFilename")}
    except Exception as exc:
        info["error"] = str(exc)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(info, indent=1))
    return info


def jar_report(path: Path) -> dict:
    out = {"classes": 0, "packages": collections.Counter(), "entries": 0,
           "has_manifest": False, "manifest": ""}
    try:
        with zipfile.ZipFile(path) as zf:
            for name in zf.namelist():
                out["entries"] += 1
                if name.endswith(".class"):
                    out["classes"] += 1
                    pkg = name.rsplit("/", 1)[0].replace("/", ".") if "/" in name else "(default)"
                    root = ".".join(pkg.split(".")[:3])
                    out["packages"][root] += 1
                if name == "META-INF/MANIFEST.MF":
                    out["has_manifest"] = True
                    try:
                        out["manifest"] = zf.read(name).decode("utf-8", "replace")[:1200]
                    except Exception:
                        pass
    except Exception as exc:
        out["error"] = str(exc)
    return out


def dump_strings(path: Path, out: Path, limit: int = 400_000) -> None:
    data = path.read_bytes()
    with gzip.open(out, "wt", encoding="ascii", errors="replace") as fh:
        count = 0
        for m in re.finditer(rb"[\x20-\x7e]{6,}", data):
            fh.write(f"{m.start():08x}\t{m.group().decode('ascii', 'replace')}\n")
            count += 1
            if count >= limit:
                break


def main() -> int:
    if len(sys.argv) != 3:
        print(__doc__)
        return 2
    root = Path(sys.argv[1])
    report = Path(sys.argv[2])
    report.mkdir(parents=True, exist_ok=True)
    (report / "pe").mkdir(exist_ok=True)

    files = sorted(p for p in root.rglob("*") if p.is_file())
    rows = []
    kinds = collections.Counter()
    kind_bytes = collections.Counter()
    ext_bytes = collections.Counter()
    images = []
    jars = []
    pes = []
    blob = bytearray()

    for p in files:
        size = p.stat().st_size
        with open(p, "rb") as fh:
            head = fh.read(64)
        kind, detail = kind_of(p, head)
        kinds[kind] += 1
        kind_bytes[kind] += size
        ext_bytes[p.suffix.lower() or "(none)"] += size
        rel = str(p.relative_to(root))
        rows.append((rel, size, sha256(p), kind, detail))

        if kind == "PNG":
            dim = png_size(p)
            images.append((rel, size, dim))
        elif kind == "PE":
            pes.append(p)
        elif kind == "JAR":
            jars.append(p)
        if size <= 64 << 20:
            with open(p, "rb") as fh:
                blob += fh.read()

    with open(report / "inventory.tsv", "w") as fh:
        fh.write("path\tsize\tsha256\tkind\tdetail\n")
        for rel, size, digest, kind, detail in rows:
            fh.write(f"{rel}\t{size}\t{digest}\t{kind}\t{detail}\n")

    with open(report / "images.csv", "w") as fh:
        fh.write("path,size,width,height\n")
        for rel, size, dim in images:
            fh.write(f"{rel},{size},{dim[0] if dim else ''},{dim[1] if dim else ''}\n")

    pe_infos = [pe_report(p, report / "pe" / (str(p.relative_to(root)).replace("/", "__") + ".json"))
                for p in pes]

    jar_infos = {}
    with open(report / "jar-classes.txt", "w") as fh:
        for p in jars:
            info = jar_report(p)
            jar_infos[str(p.relative_to(root))] = info
            fh.write(f"== {p.relative_to(root)}  ({p.stat().st_size} bytes)\n")
            fh.write(f"   entries={info['entries']} classes={info['classes']} "
                     f"manifest={info['has_manifest']}\n")
            for pkg, count in info["packages"].most_common(25):
                fh.write(f"   {count:5d}  {pkg}\n")
            if info.get("manifest"):
                fh.write("   --- MANIFEST ---\n")
                for line in info["manifest"].splitlines():
                    fh.write(f"   | {line}\n")
            fh.write("\n")

    # string dumps for executables and for the biggest non-PE binaries
    for p in pes:
        dump_strings(p, report / (str(p.relative_to(root)).replace("/", "__") + ".strings.txt.gz"))

    frameworks = {}
    for name, needles in FRAMEWORK_HINTS.items():
        frameworks[name] = sum(blob.count(n) for n in needles)

    total = sum(kind_bytes.values())
    lines = ["# Installed game — inventory", ""]
    lines.append(f"* files: **{len(files)}**")
    lines.append(f"* total size: **{total / 1048576:.1f} MiB**")
    lines.append("")
    lines.append("## By kind")
    lines.append("")
    lines.append("| kind | files | size |")
    lines.append("|---|---|---|")
    for kind, count in kinds.most_common():
        lines.append(f"| {kind} | {count} | {kind_bytes[kind] / 1048576:.2f} MiB |")
    lines.append("")
    lines.append("## By extension (top 25 by size)")
    lines.append("")
    lines.append("| ext | size |")
    lines.append("|---|---|")
    for ext, size in ext_bytes.most_common(25):
        lines.append(f"| `{ext}` | {size / 1048576:.2f} MiB |")
    lines.append("")
    lines.append("## 30 largest files")
    lines.append("")
    lines.append("| size | path |")
    lines.append("|---|---|")
    for rel, size, _digest, _kind, _d in sorted(rows, key=lambda r: -r[1])[:30]:
        lines.append(f"| {size / 1048576:.2f} MiB | `{rel}` |")
    lines.append("")
    lines.append("## Framework fingerprints (raw byte counts across the tree)")
    lines.append("")
    lines.append("| framework | hits |")
    lines.append("|---|---|")
    for name, hits in sorted(frameworks.items(), key=lambda kv: -kv[1]):
        if hits:
            lines.append(f"| {name} | {hits} |")
    lines.append("")
    if pe_infos:
        lines.append("## Executables")
        lines.append("")
        for info in pe_infos:
            lines.append(f"* `{info['file']}` — {info.get('machine')}, "
                         f"signed={info.get('signed')}, dotnet={info.get('is_dotnet')}, "
                         f"dll=`{info.get('dll_name')}`, exports={info.get('exports')}")
            if info.get("version_info"):
                lines.append(f"  * version: {info['version_info']}")
        lines.append("")
    if jar_infos:
        lines.append("## Java archives")
        lines.append("")
        for name, info in jar_infos.items():
            lines.append(f"* `{name}` — {info['classes']} classes, {info['entries']} entries")
        lines.append("")
    (report / "summary.md").write_text("\n".join(lines))
    print("\n".join(lines[:80]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
