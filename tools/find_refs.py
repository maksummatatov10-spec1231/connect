#!/usr/bin/env python3
"""find_refs.py — находит в коде ссылки на строки и дизассемблирует окрестности.

Строки в GraalVM-образе лежат в куче (`.svm_hea`) таблицей: [hash u32][len u32]
[bytes][выравнивание]. Код ссылается на них RIP-относительными `lea`/`mov`.
Значит, найдя смещение строки, можно найти функцию, которая её использует, и
прочитать разбор формата уже по машинному коду.

    python tools/find_refs.py game-raw/game/bin/OrionGame.dll \
        -s "Invalid ORION RESOURCE BUNDLE header." -o game/disasm

capstone нужен только для красивой расшифровки; без него печатается hexdump.
"""
from __future__ import annotations

import argparse
import bisect
import os
import re
import struct
import sys

TARGETS_DEFAULT = [
    "Invalid ORION RESOURCE BUNDLE header.",
    "Invalid ORION BUNDLE metadata.",
    "Unsupported ORION BUNDLE version: ",
    "Unknown bundle compression type: ",
    "Invalid bundle payload sizes.",
    "ORION RESOURCE BUNDLE",
    "Invalid ORMF magic.",
    "Unsupported ORMF envelope version: ",
    "Invalid ORMF payload length: ",
]

# modrm с mod=00, rm=101 — это единственный способ адресовать [rip+disp32]
RIP_MODRM = re.compile(rb"[\x05\x0d\x15\x1d\x25\x2d\x35\x3d]")


def parse_pe_sections(buf: bytes):
    pe = struct.unpack_from("<I", buf, 0x3C)[0]
    if buf[pe:pe + 4] != b"PE\0\0":
        raise SystemExit("not a PE")
    nsec = struct.unpack_from("<H", buf, pe + 6)[0]
    opt_size = struct.unpack_from("<H", buf, pe + 20)[0]
    opt = pe + 24
    image_base = struct.unpack_from("<Q", buf, opt + 24)[0]
    sec = opt + opt_size
    out = []
    for i in range(nsec):
        o = sec + i * 40
        name = buf[o:o + 8].rstrip(b"\0").decode("latin1")
        vsize, vaddr, raw_size, raw_ptr = struct.unpack_from("<IIII", buf, o + 8)
        out.append({"name": name, "vsize": vsize, "vaddr": vaddr,
                    "raw_size": raw_size, "raw_ptr": raw_ptr})
    return image_base, out


def va_of(sections, image_base, off: int) -> int | None:
    for s in sections:
        if s["raw_ptr"] <= off < s["raw_ptr"] + s["raw_size"]:
            return image_base + s["vaddr"] + (off - s["raw_ptr"])
    return None


def off_of(sections, image_base, va: int) -> int | None:
    for s in sections:
        start = image_base + s["vaddr"]
        if start <= va < start + max(s["vsize"], s["raw_size"]):
            return s["raw_ptr"] + (va - start)
    return None


def hexdump(data: bytes, base: int, width: int = 32) -> str:
    lines = []
    for i in range(0, len(data), width):
        chunk = data[i:i + width]
        hexpart = " ".join(f"{b:02x}" for b in chunk)
        txt = "".join(chr(b) if 32 <= b < 127 else "." for b in chunk)
        lines.append(f"{base + i:08x}  {hexpart:<{width * 3}}  {txt}")
    return "\n".join(lines)


def disasm(buf: bytes, start: int, end: int, image_base: int, sections) -> str:
    data = buf[start:end]
    va = va_of(sections, image_base, start) or 0
    try:
        from capstone import Cs, CS_ARCH_X86, CS_MODE_64  # type: ignore
    except Exception:
        return hexdump(data, va)
    cs = Cs(CS_ARCH_X86, CS_MODE_64)
    cs.detail = False
    rows = []
    for ins in cs.disasm(data, va):
        rows.append(f"{ins.address:08x}  {ins.mnemonic:<7} {ins.op_str}")
    return "\n".join(rows) if rows else hexdump(data, va)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("dll")
    ap.add_argument("-s", "--string", action="append", default=[])
    ap.add_argument("-o", "--out", default="disasm")
    ap.add_argument("--window", type=int, default=320)
    args = ap.parse_args()

    os.makedirs(args.out, exist_ok=True)
    buf = open(args.dll, "rb").read()
    image_base, sections = parse_pe_sections(buf)
    text = next((s for s in sections if s["name"] == ".text"), None)
    if text is None:
        raise SystemExit("no .text")
    print(f"image_base 0x{image_base:x}, sections: "
          + ", ".join(f"{s['name']}({s['raw_size']})" for s in sections), flush=True)

    strings = args.string or TARGETS_DEFAULT
    targets: dict[int, str] = {}
    for s in strings:
        needle = s.encode("latin1")
        pos = 0
        while True:
            i = buf.find(needle, pos)
            if i == -1:
                break
            pos = i + 1
            # берём только «табличные» вхождения: перед строкой 4-байтовая длина
            if i >= 4 and struct.unpack_from("<I", buf, i - 4)[0] == len(needle):
                va = va_of(sections, image_base, i)
                if va:
                    targets[va] = s
    print(f"строк найдено: {len(targets)}", flush=True)

    # окна вокруг каждой строки: ссылка может указывать на заголовок объекта
    # (String или byte[]), а не на первый байт текста
    spans = []
    for va, s in targets.items():
        off = off_of(sections, image_base, va)
        if off:
            spans.append((va - 0x80, va + len(s) + 16, va))
    spans.sort()
    starts = [s[0] for s in spans]

    def which_string(target: int):
        i = bisect.bisect_right(starts, target) - 1
        while i >= 0 and i < len(spans):
            lo, hi, va = spans[i]
            if lo <= target <= hi:
                return va
            i -= 1
            if i >= 0 and spans[i][1] < target - 0x400:
                break
        return None

    # ссылки ищем только в .text: байт modrm, следом disp32, конец = modrm+5
    t_lo, t_hi = text["raw_ptr"], text["raw_ptr"] + text["raw_size"]
    hits: dict[int, list[int]] = {}
    for m in RIP_MODRM.finditer(buf, t_lo, t_hi):
        pos = m.start()
        if pos + 5 > t_hi:
            continue
        disp = struct.unpack_from("<i", buf, pos + 1)[0]
        end_va = va_of(sections, image_base, pos + 5)
        if end_va is None:
            continue
        va = which_string(end_va + disp)
        if va is not None:
            hits.setdefault(va, []).append(pos - 3)
    print(f"ссылок: {sum(len(v) for v in hits.values())} на {len(hits)} строк", flush=True)

    index = ["# Ссылки на строки форматов в коде `OrionGame.dll`", ""]
    for n, (va, s) in enumerate(sorted(targets.items())):
        if va not in hits:
            index.append(f"* `{s}` — ссылок в коде не найдено")
            continue
        slug = re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:50]
        body = [f"# `{s}` @ VA 0x{va:x}\n"]
        off = off_of(sections, image_base, va)
        if off:
            body.append("## таблица строки\n")
            body.append("```\n" + hexdump(buf[max(0, off - 32):off + len(s) + 32], va - 32) + "\n```\n")
        for h in hits[va][:4]:
            hva = va_of(sections, image_base, h) or 0
            body.append(f"## ссылка @ 0x{hva:x}\n")
            lo = max(t_lo, h - args.window)
            hi = min(t_hi, h + args.window)
            body.append("```asm\n" + disasm(buf, lo, hi, image_base, sections) + "\n```\n")
        path = os.path.join(args.out, f"{n:02d}-{slug}.md")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("\n".join(body))
        index.append(f"* [`{s}`]({os.path.basename(path)}) — {len(hits[va])} ссылок")
        print(f"{s}: {len(hits[va])} refs -> {path}", flush=True)

    with open(os.path.join(args.out, "index.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(index) + "\n")
    print("done", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
