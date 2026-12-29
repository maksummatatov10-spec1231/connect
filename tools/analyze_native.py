#!/usr/bin/env python3
"""analyze_native.py — разбор нативного образа игры Orion Online 7.0.1.

На вход — каталог с распакованной папкой `game` (game/bin/*.dll). На выход:
  * game/files.txt      — размеры и sha256 всех файлов
  * game/pe.json        — разобранные PE-заголовки и секции
  * game/summary.md     — человекочитаемый отчёт
  * game/assets/*       — вырезанные встроенные ресурсы
  * game/carve-report.json, game/strings.txt.gz

Зависимостей нет: PE разбирается struct'ом, ресурсы режутся по сигнатурам.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import math
import os
import re
import struct
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from carve_assets import carve  # noqa: E402

MINER = re.compile(
    r"oriononline|/server/|/api/|\.ormf|manifest|bundle|artifact|sha-?256|ed25519|"
    r"https?://|libgdx|skija|onnx|opengl|discord|planet|profile|world|chunk|asset",
    re.I,
)


def entropy(data: bytes) -> float:
    if not data:
        return 0.0
    counts = Counter(data)
    n = len(data)
    return -sum((c / n) * math.log2(c / n) for c in counts.values())


def parse_pe(path: str) -> dict:
    buf = open(path, "rb").read()
    out: dict = {"file": os.path.basename(path), "size": len(buf),
                 "sha256": hashlib.sha256(buf).hexdigest()}
    if buf[:2] != b"MZ":
        out["error"] = "not a PE"
        return out
    e_lfanew = struct.unpack_from("<I", buf, 0x3C)[0]
    if buf[e_lfanew:e_lfanew + 4] != b"PE\0\0":
        out["error"] = "no PE signature"
        return out
    coff = e_lfanew + 4
    machine, nsec, ts, _, _, opt_size, chars = struct.unpack_from("<HHIIIHH", buf, coff)
    out.update({
        "machine": hex(machine),
        "machine_name": {0x8664: "x64", 0x14C: "x86", 0xAA64: "arm64"}.get(machine, "?"),
        "sections": nsec,
        "timestamp": ts,
        "characteristics": hex(chars),
    })
    opt = coff + 20
    magic = struct.unpack_from("<H", buf, opt)[0]
    out["optional_magic"] = hex(magic)
    out["subsystem"] = struct.unpack_from("<H", buf, opt + 68)[0]
    out["size_of_image"] = struct.unpack_from("<I", buf, opt + 56)[0]
    sec = opt + opt_size
    sections = []
    for i in range(nsec):
        base = sec + i * 40
        name = buf[base:base + 8].rstrip(b"\0").decode("latin1")
        vsize, vaddr, rawsize, rawptr = struct.unpack_from("<IIII", buf, base + 8)
        chunk = buf[rawptr:rawptr + rawsize]
        sections.append({"name": name, "vaddr": hex(vaddr), "raw_size": rawsize,
                         "entropy": round(entropy(chunk), 3)})
    out["sections"] = sections
    return out


def main() -> int:
    root = sys.argv[1] if len(sys.argv) > 1 else "game-raw"
    outdir = sys.argv[2] if len(sys.argv) > 2 else "game"
    os.makedirs(os.path.join(outdir, "assets"), exist_ok=True)

    files = []
    for dirpath, _dirs, names in os.walk(root):
        for name in names:
            p = os.path.join(dirpath, name)
            files.append(p)
    files.sort()

    rows = []
    for p in files:
        size = os.path.getsize(p)
        with open(p, "rb") as fh:
            digest = hashlib.sha256(fh.read()).hexdigest()
        rows.append((os.path.relpath(p, root), size, digest))
    with open(os.path.join(outdir, "files.txt"), "w", encoding="utf-8") as fh:
        for rel, size, digest in rows:
            fh.write(f"{size}\t{digest}\t{rel}\n")

    pe_reports = [parse_pe(p) for p in files if p.lower().endswith((".dll", ".exe"))]
    with open(os.path.join(outdir, "pe.json"), "w", encoding="utf-8") as fh:
        json.dump(pe_reports, fh, ensure_ascii=False, indent=1)

    main_dll = next((p for p in files if os.path.basename(p).lower() == "oriongGame.dll".lower()), None)
    if main_dll is None:
        main_dll = next((p for p in files if "oriong" in os.path.basename(p).lower()), None)

    carve_report = {}
    strings_total = 0
    if main_dll:
        carve_report = carve(main_dll, os.path.join(outdir, "assets"), min_size=48)
        with open(os.path.join(outdir, "carve-report.json"), "w", encoding="utf-8") as fh:
            json.dump(carve_report, fh, ensure_ascii=False, indent=1)

        buf = open(main_dll, "rb").read()
        rx = re.compile(rb"[ -~]{6,}")
        hits: set[str] = set()
        for m in rx.finditer(buf):
            s = m.group()
            if MINER.search(s.decode("latin1", "ignore")):
                hits.add(s.decode("latin1", "ignore"))
        with gzip.open(os.path.join(outdir, "strings.txt.gz"), "wt", encoding="utf-8") as fh:
            for h in sorted(hits):
                fh.write(h + "\n")
        strings_total = len(hits)

    total = sum(r[1] for r in rows)
    md = ["# Игра Orion Online 7.0.1 — разбор файлов", ""]
    md.append(f"* файлов: **{len(rows)}**")
    md.append(f"* суммарно: **{total / 1048576:.1f} МиБ**")
    md.append("")
    md.append("## Файлы")
    md.append("")
    md.append("| размер | sha256 (16) | путь |")
    md.append("|---|---|---|")
    for rel, size, digest in rows:
        md.append(f"| {size / 1048576:.2f} МиБ | `{digest[:16]}` | `{rel}` |")
    md.append("")
    if main_dll:
        pe = next((r for r in pe_reports if r["file"] == os.path.basename(main_dll)), {})
        md.append("## Основной образ `%s`" % os.path.basename(main_dll))
        md.append("")
        md.append(f"* размер: **{pe.get('size', 0) / 1048576:.1f} МиБ**")
        md.append(f"* sha256: `{pe.get('sha256', '')}`")
        md.append(f"* архитектура: {pe.get('machine_name')} (`{pe.get('machine')}`), "
                  f"секций {pe.get('sections')}, размер образа {pe.get('size_of_image')} B")
        md.append("")
        if pe.get("sections"):
            md.append("| секция | raw size | энтропия |")
            md.append("|---|---|---|")
            for s in pe["sections"]:
                md.append(f"| `{s['name']}` | {s['raw_size']} | {s['entropy']} |")
            md.append("")
        md.append("## Вырезанные ресурсы")
        md.append("")
        if carve_report.get("objects"):
            for kind, items in carve_report["objects"].items():
                md.append(f"* **{kind}**: {len(items)} шт, "
                          f"{sum(i['size'] for i in items) / 1024:.0f} КиБ")
        else:
            md.append("* по сигнатурам ничего не найдено")
        md.append("")
        md.append(f"## Строки\n\nсовпадений после фильтра: **{strings_total}** (см. `game/strings.txt.gz`)")
        md.append("")

    with open(os.path.join(outdir, "summary.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(md))
    print("\n".join(md[:12]).encode("ascii", "ignore").decode())
    return 0


if __name__ == "__main__":
    sys.exit(main())
