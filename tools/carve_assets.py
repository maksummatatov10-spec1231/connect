#!/usr/bin/env python3
"""carve_assets.py — вытаскивает встроенные ресурсы из нативного образа игры.

GraalVM Native Image кладёт ресурсы (картинки, звуки, json, шрифты) прямо в
секцию данных бинарника, без структуры — поэтому режем по сигнатурам:

  PNG   89 50 4E 47 0D 0A 1A 0A ... IEND AE 42 60 82
  JPEG  FF D8 FF ... FF D9
  OGG   OggS ... (длина по последней странице)
  WAV   RIFF....WAVE
  Woff2 wOF2 / wOFF
  ZIP   PK\\x03\\x04 (обычно шрифты/ресурсы, сохраняем как есть)

Каждый найденный объект пишется в -o каталог с именем вида
png/000123_4f2a.png и попадает в отчёт: смещение, размер, sha256.

Пример:
    python3 tools/carve_assets.py OrionGame.dll -o assets
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import struct
import sys


def find_all(buf: bytes, sig: bytes, start: int = 0):
    i = buf.find(sig, start)
    while i != -1:
        yield i
        i = buf.find(sig, i + 1)


def png_end(buf: bytes, off: int) -> int | None:
    # идём по чанкам, а не ищем первое "IEND" в файле: иначе в данных картинки
    # может попасться чужой IEND и размер получится мусорным
    p = off + 8
    n = len(buf)
    while p + 8 <= n:
        length = struct.unpack_from(">I", buf, p)[0]
        ctype = buf[p + 4:p + 8]
        p += 12 + length
        if ctype == b"IEND":
            return p if p <= n else None
        if length > 64 * 1024 * 1024 or p > n:
            return None
    return None


def ogg_end(buf: bytes, off: int) -> int | None:
    # идём по страницам: "OggS", версия, тип, granule(8), serial(4), seq(4),
    # crc(4), nsegs(1), таблица сегментов
    p = off
    while True:
        if buf[p:p + 4] != b"OggS":
            return p if p > off else None
        nsegs = buf[p + 26]
        size = 27 + nsegs + sum(buf[p + 27:p + 27 + nsegs])
        p += size
        if p >= len(buf):
            return None


def riff_end(buf: bytes, off: int) -> int | None:
    if buf[off + 8:off + 12] != b"WAVE":
        return None
    size = struct.unpack_from("<I", buf, off + 4)[0]
    end = off + 8 + size
    return end if end <= len(buf) else None


def jpeg_end(buf: bytes, off: int) -> int | None:
    # полноценный обход маркеров: раньше искали первый FF D9 и получали
    # «картинки» на 6 МиБ из мусора
    n = len(buf)
    i = off + 2
    while i + 1 < n:
        if buf[i] != 0xFF:
            return None
        marker = buf[i + 1]
        if marker == 0xD9:
            return i + 2
        if marker == 0x01 or 0xD0 <= marker <= 0xD7:
            i += 2
            continue
        if i + 4 > n:
            return None
        seglen = struct.unpack_from(">H", buf, i + 2)[0]
        if seglen < 2:
            return None
        if marker != 0xDA:
            i += 2 + seglen
            continue
        # SOS: энтропийные данные до следующего маркера, кроме 00 и RSTn
        j = i + 2 + seglen
        while j + 1 < n:
            if buf[j] == 0xFF and buf[j + 1] not in (0x00,) and not (0xD0 <= buf[j + 1] <= 0xD7):
                break
            j += 1
        else:
            return None
        i = j
    return None


def woff2_end(buf: bytes, off: int) -> int | None:
    if len(buf) < off + 48:
        return None
    return off + struct.unpack_from(">I", buf, off + 8)[0]


def zip_end(buf: bytes, off: int) -> int | None:
    # центральный каталог ищем по EOCD в пределах 4 МиБ
    window = buf[off:off + 4 * 1024 * 1024 + 65536]
    j = window.rfind(b"PK\x05\x06")
    if j == -1 or j + 22 > len(window):
        return None
    cd_size = struct.unpack_from("<I", window, j + 12)[0]
    cd_off = struct.unpack_from("<I", window, j + 16)[0]
    end = off + cd_off + cd_size
    return end if end <= len(buf) else None


CARVERS = [
    ("png", b"\x89PNG\r\n\x1a\n", png_end),
    ("jpg", b"\xff\xd8\xff", jpeg_end),
    ("ogg", b"OggS", ogg_end),
    ("wav", b"RIFF", riff_end),
    ("woff2", b"wOF2", woff2_end),
    ("zip", b"PK\x03\x04", zip_end),
]


def carve(path: str, outdir: str, min_size: int = 64) -> dict:
    buf = open(path, "rb").read()
    report = {"file": os.path.basename(path), "size": len(buf),
              "sha256": hashlib.sha256(buf).hexdigest(), "objects": {}}
    for kind, sig, endfn in CARVERS:
        # все смещения сигнатуры считаем один раз, дальше идём линейно:
        # раньше на каждый найденный объект делался повторный find_all до конца
        # файла, и на 115-МиБ образе это превращалось в O(n^2)
        offsets = list(find_all(buf, sig))
        items = []
        i = 0
        while i < len(offsets):
            off = offsets[i]
            end = endfn(buf, off)
            if end is None or end <= off or end - off < min_size:
                i += 1
                continue
            while i < len(offsets) and offsets[i] < end:
                i += 1
            size = end - off
            digest = hashlib.sha256(buf[off:end]).hexdigest()
            name = f"{off:08x}_{size}.{kind}"
            if kind != "zip":
                d = os.path.join(outdir, kind)
                os.makedirs(d, exist_ok=True)
                with open(os.path.join(d, name), "wb") as fh:
                    fh.write(buf[off:end])
            items.append({"offset": off, "size": size, "sha256": digest[:16],
                          "name": name if kind != "zip" else None})
        if items:
            report["objects"][kind] = items
            total = sum(i["size"] for i in items)
            print(f"  {kind}: {len(items)} objects, {total / 1048576:.1f} MiB")
            sys.stdout.flush()
    return report


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="+")
    ap.add_argument("-o", "--out", default="assets")
    ap.add_argument("-j", "--json", default="carve-report.json")
    args = ap.parse_args()

    os.makedirs(args.out, exist_ok=True)
    reports = [carve(p, args.out) for p in args.files]
    with open(args.json, "w", encoding="utf-8") as fh:
        json.dump(reports, fh, ensure_ascii=False, indent=1)
    print(f"report: {args.json}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
