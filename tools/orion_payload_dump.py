#!/usr/bin/env python3
"""Static dump of the payload that OrionSetup.exe installs.

The installer unpacks a single 107 MB x64 executable (OrionBootstrapper.exe),
which is a GraalVM native image (SubstrateVM) of a libGDX/LWJGL3 game client.
That executable embeds its native libraries and UI images as plain blobs, so
they can be carved out without running anything.

Usage:
  python3 tools/orion_payload_dump.py <payload.exe> --out analysis/payload

Writes:
  <out>/meta.json            PE facts, resources, manifest, embedded blobs
  <out>/embedded/<name>.dll  carved native libraries
  <out>/images/<name>.png    carved PNG images
  <out>/strings_ascii.txt    ASCII strings >= 5 chars, with file offsets
  <out>/strings_utf16.txt    UTF-16LE strings >= 5 chars
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import struct
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from orion_inno import PE  # noqa: E402  (shared PE reader)


def cstr(data: bytes, off: int, limit: int = 260) -> str:
    end = data.find(b"\x00", off, off + limit)
    return data[off:end if end >= 0 else off + limit].decode("latin-1")


def carve_png(data: bytes, off: int) -> bytes | None:
    p = off + 8
    while p + 8 <= len(data):
        length = struct.unpack(">I", data[p:p + 4])[0]
        if data[p + 4:p + 8] == b"IEND":
            return data[off:p + 12]
        if length > (1 << 26):
            return None
        p += 12 + length
    return None


def carve_pe(data: bytes, off: int, pe: PE) -> tuple[bytes, dict]:
    """Return the file bytes of the PE image starting at `off`."""
    end = 0x400
    for _name, _va, _vs, ptr, raw in pe.sections:
        end = max(end, ptr + raw)
    end = min(end, len(data) - off)
    blob = data[off:off + end]

    info = {
        "offset": off,
        "size": end,
        "sections": [s[0] for s in pe.sections],
        "timestamp": datetime.fromtimestamp(pe.timestamp, timezone.utc).isoformat(),
        "machine": pe.machine,
        "sha256": hashlib.sha256(blob).hexdigest(),
        "dll_name": None,
        "exports": None,
    }
    # Export directory -> DLL name + exported symbol count.
    exp_rva, exp_size = pe.dirs[0]
    if exp_rva:
        try:
            eo = pe.rva2off(exp_rva)
            name_rva = struct.unpack("<I", blob[eo + 12:eo + 16])[0]
            nfuncs = struct.unpack("<I", blob[eo + 20:eo + 24])[0]
            nnames = struct.unpack("<I", blob[eo + 24:eo + 28])[0]
            info["dll_name"] = cstr(blob, pe.rva2off(name_rva))
            info["exports"] = {"functions": nfuncs, "names": nnames}
        except Exception as exc:  # pragma: no cover - defensive
            info["export_error"] = str(exc)
    return blob, info


def find_embedded_pes(data: bytes) -> list[dict]:
    """Locate PE images embedded in the payload (skipped: the payload itself)."""
    found = []
    for m in re.finditer(b"MZ", data):
        off = m.start()
        if off == 0 or off + 0x400 > len(data):
            continue
        lfanew = struct.unpack("<I", data[off + 0x3C:off + 0x40])[0]
        if not (0x40 <= lfanew < 0x400):
            continue
        if data[off + lfanew:off + lfanew + 4] != b"PE\x00\x00":
            continue
        nsec = struct.unpack("<H", data[off + lfanew + 6:off + lfanew + 8])[0]
        optsz = struct.unpack("<H", data[off + lfanew + 20:off + lfanew + 22])[0]
        if not (1 <= nsec <= 96) or optsz not in (224, 240):
            continue
        try:
            pe = PE(data[off:off + (24 << 20)])
        except Exception:
            continue
        size_of_image = struct.unpack("<I", data[off + lfanew + 24 + 56:off + lfanew + 24 + 60])[0]
        if size_of_image < (1 << 20):      # keep only libs big enough to matter
            continue
        found.append({"offset": off, "pe": pe, "size_of_image": size_of_image})
    return found


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("payload")
    ap.add_argument("--out", default="analysis/payload")
    args = ap.parse_args()

    data = open(args.payload, "rb").read()
    pe = PE(data)
    os.makedirs(os.path.join(args.out, "embedded"), exist_ok=True)
    os.makedirs(os.path.join(args.out, "images"), exist_ok=True)

    # --- resources: manifest, icons
    res = pe.resources()
    manifest = None
    if 24 in res:
        rva, size = res[24][1]
        off = pe.rva2off(rva)
        manifest = data[off:off + size].decode("utf-8", "replace").lstrip("\ufeff")

    meta = {
        "file": os.path.basename(args.payload),
        "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "machine": hex(pe.machine),
        "timestamp": datetime.fromtimestamp(pe.timestamp, timezone.utc).isoformat(),
        "sections": [
            {"name": n, "va": hex(va), "vsize": hex(vs), "raw": hex(raw), "ptr": hex(p)}
            for n, va, vs, p, raw in pe.sections
        ],
        "data_directories": {str(i): [hex(a), hex(b)] for i, (a, b) in enumerate(pe.dirs) if a},
        "resource_types": {str(k): len(v) for k, v in res.items()},
        "manifest": manifest,
        "signed": bool(pe.dirs[4][1]),
        "graalvm": {
            "com.oracle.svm": data.count(b"com.oracle.svm"),
            "org.graalvm": data.count(b"org.graalvm"),
            "svm_heap_section": any(s[0] == ".svm_hea" for s in pe.sections),
        },
        "embedded_pe": [],
        "images": [],
    }

    # --- embedded native libraries
    for hit in find_embedded_pes(data):
        blob, info = carve_pe(data, hit["offset"], hit["pe"])
        name = (info["dll_name"] or f"embedded_{hit['offset']:08x}").lower()
        path = os.path.join(args.out, "embedded", name)
        open(path, "wb").write(blob)
        info["path"] = path
        meta["embedded_pe"].append(info)
        print(f"embedded {name}: {info['size']} bytes -> {path}")

    # --- PNG images
    seen = set()
    for m in re.finditer(rb"\x89PNG\r\n\x1a\n", data):
        blob = carve_png(data, m.start())
        if not blob or blob in seen:
            continue
        seen.add(blob)
        w, h = struct.unpack(">II", blob[16:24])
        name = f"img_{m.start():08x}_{w}x{h}.png"
        path = os.path.join(args.out, "images", name)
        open(path, "wb").write(blob)
        meta["images"].append({"offset": m.start(), "width": w, "height": h,
                               "size": len(blob), "path": path,
                               "sha256": hashlib.sha256(blob).hexdigest()})
    print(f"carved {len(meta['embedded_pe'])} libraries, {len(meta['images'])} images")

    # --- strings
    with open(os.path.join(args.out, "strings_ascii.txt"), "w") as fh:
        for m in re.finditer(rb"[\x20-\x7e]{5,}", data):
            fh.write(f"{m.start():08x}\t{m.group().decode('ascii')}\n")
    with open(os.path.join(args.out, "strings_utf16.txt"), "w") as fh:
        for m in re.finditer(rb"(?:[\x20-\x7e]\x00){5,}", data):
            fh.write(f"{m.start():08x}\t{m.group().decode('utf-16-le')}\n")

    with open(os.path.join(args.out, "meta.json"), "w") as fh:
        json.dump(meta, fh, indent=1, ensure_ascii=False)
    print(f"meta -> {os.path.join(args.out, 'meta.json')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
