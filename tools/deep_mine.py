#!/usr/bin/env python3
"""deep_mine.py — углублённая добыча данных из нативного образа OrionGame.dll.

Первый проход (tools/analyze_native.py) дал: 12 файлов, образ GraalVM на 110 МиБ,
10 PNG и 11 JPG, и несколько очень интересных строк — `ORION RESOURCE BUNDLE`,
`OrionBundleFormat.java`, `oriononline://` deep links. Этот скрипт вытаскивает
остальное: все URL, все магии форматов с контекстом (чтобы понять заголовок
бандла), список Java-пакетов игры и строки про сетевой протокол.

    python tools/deep_mine.py game-raw/game/bin/OrionGame.dll -o game/mine
"""
from __future__ import annotations

import argparse
import gzip
import json
import os
import re
import sys
from collections import Counter

MAGICS = [
    b"ORION RESOURCE BUNDLE",
    b"ORION BUNDLE",
    b"ORION_DESKTOP_APP_MANIFEST",
    b"ORION_DESKTOP_RUNTIME_MANIFEST",
    b"orion-bundle",
    b"ORMF",
]

URL_RX = re.compile(
    rb"(?:https?|wss?|tcp|udp|oriononline)://[ -~]{0,200}"
    rb"|(?:[a-z0-9-]+\.)+(?:oriononline|oriongame|orion)[a-z.]*[ -~]{0,120}"
    rb"|/[a-z0-9_.-]+/[a-z0-9_.{}$-]+(?:/[a-z0-9_.{}$-]+){0,4}",
    re.I,
)
PKG_RX = re.compile(rb"\b(?:io|com|org|net|ru|su|de)\.[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*){1,4}\b")
CLASS_RX = re.compile(rb"L(?:ru|io|com|org|net)/[A-Za-z0-9_/$]{3,120};")
TOKEN_RX = re.compile(
    rb"[ -~]{5,}",
)

NET_WORDS = re.compile(
    rb"netty|socket|tcp|udp|websocket|opcode|packet|protocol|handshake|packetid|"
    rb"channel|session|auth|token|realm|planet|sector|region|spawn|snapshot|"
    rb"auction|clan|guild|market|shop|inventory|quest|mission|battle|damage",
    re.I,
)
ASSET_EXT = re.compile(rb"\.(?:orb|ormf|pak|bundle|dat|bin|json|xml|fnt|atlas|ttf|ogg|mp3|wav|png|jpg|kryo|ser)\b", re.I)


def ctx(buf: bytes, off: int, before: int = 64, after: int = 320) -> str:
    chunk = buf[max(0, off - before): off + after]
    return "".join(chr(b) if 32 <= b < 127 else ("\\x%02x" % b) for b in chunk)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("dll")
    ap.add_argument("-o", "--out", default="mine")
    args = ap.parse_args()

    os.makedirs(args.out, exist_ok=True)
    buf = open(args.dll, "rb").read()
    print(f"loaded {len(buf)} bytes", flush=True)

    # 1. магии форматов с контекстом ---------------------------------------
    lines = []
    for magic in MAGICS:
        positions = [m.start() for m in re.finditer(re.escape(magic), buf)]
        print(f"magic {magic!r}: {len(positions)} hits", flush=True)
        for pos in positions[:40]:
            lines.append(f"--- {magic.decode('latin1')} @ {pos} (0x{pos:x})")
            lines.append(ctx(buf, pos))
    open(os.path.join(args.out, "magics.txt"), "w", encoding="utf-8").write("\n".join(lines) + "\n")

    # 2. URL / схемы / пути -------------------------------------------------
    urls: Counter[str] = Counter()
    for m in URL_RX.finditer(buf):
        urls[m.group().decode("latin1", "ignore").strip()] += 1
    with open(os.path.join(args.out, "urls.txt"), "w", encoding="utf-8") as fh:
        for u, n in sorted(urls.items()):
            fh.write(f"{n}\t{u}\n")
    print(f"urls: {len(urls)}", flush=True)

    # 3. пакеты и классы ----------------------------------------------------
    pkgs: Counter[str] = Counter()
    classes: Counter[str] = Counter()
    for m in PKG_RX.finditer(buf):
        pkgs[m.group().decode("latin1", "ignore")] += 1
    for m in CLASS_RX.finditer(buf):
        classes[m.group()[1:-1].decode("latin1", "ignore")] += 1
    with open(os.path.join(args.out, "packages.txt"), "w", encoding="utf-8") as fh:
        for p, n in pkgs.most_common():
            fh.write(f"{n}\t{p}\n")
    with open(os.path.join(args.out, "classes.txt"), "w", encoding="utf-8") as fh:
        for c, n in classes.most_common(4000):
            fh.write(f"{n}\t{c}\n")
    print(f"packages: {len(pkgs)}, classes: {len(classes)}", flush=True)

    # 4. сетевые/игровые строки --------------------------------------------
    net = set()
    for m in TOKEN_RX.finditer(buf):
        s = m.group()
        if NET_WORDS.search(s):
            net.add(s.decode("latin1", "ignore"))
    with gzip.open(os.path.join(args.out, "net.txt.gz"), "wt", encoding="utf-8") as fh:
        for s in sorted(net):
            fh.write(s + "\n")
    print(f"net strings: {len(net)}", flush=True)

    # 5. имена ресурсов по расширениям --------------------------------------
    assets = set()
    for m in TOKEN_RX.finditer(buf):
        s = m.group()
        if ASSET_EXT.search(s) and len(s) < 200:
            assets.add(s.decode("latin1", "ignore"))
    with open(os.path.join(args.out, "asset-names.txt"), "w", encoding="utf-8") as fh:
        for s in sorted(assets):
            fh.write(s + "\n")
    print(f"asset names: {len(assets)}", flush=True)

    # 6. кириллица (UTF-8 и UTF-16LE) — это тексты интерфейса и сообщений боя
    cyr: set[str] = set()
    cyr8 = re.compile(
        "(?:[\x20-\x7e]|[\u0400-\u04ff]){5,}"
    )
    text = buf.decode("utf-8", "ignore")
    for m in cyr8.finditer(text):
        run = m.group()
        if sum(1 for ch in run if "\u0400" <= ch <= "\u04ff") >= 3:
            cyr.add(run.strip())
    u16 = buf.decode("utf-16le", "ignore")
    for m in cyr8.finditer(u16):
        run = m.group()
        if sum(1 for ch in run if "\u0400" <= ch <= "\u04ff") >= 3:
            cyr.add(run.strip())
    with open(os.path.join(args.out, "cyrillic.txt"), "w", encoding="utf-8") as fh:
        for s in sorted(cyr):
            fh.write(s + "\n")
    print(f"cyrillic: {len(cyr)}", flush=True)

    # 7. краткий отчёт ------------------------------------------------------
    app_pkgs = [(p, n) for p, n in pkgs.most_common() if not p.startswith(("com.oracle", "jdk.", "sun."))]
    md = ["# Deep mine: `OrionGame.dll` 7.0.1", ""]
    md.append(f"* размер: {len(buf):,} B")
    md.append(f"* URL/путей: {len(urls)}, пакетов: {len(pkgs)}, классов: {len(classes)}, "
              f"сетевых строк: {len(net)}, имён ресурсов: {len(assets)}")
    md.append("")
    md.append("## Верхние пакеты (без JDK)")
    md.append("")
    md.append("| строк | пакет |")
    md.append("|---|---|")
    for p, n in app_pkgs[:60]:
        md.append(f"| {n} | `{p}` |")
    md.append("")
    hosts = sorted({u.split("\t")[1] for u in (f"{n}\t{u}" for u, n in urls.items()) if "//" in u})[:1]
    md.append("## URL, где встречается oriononline/бандлы")
    md.append("")
    md.append("```")
    for u, n in sorted(urls.items()):
        if "orion" in u.lower() or "bundle" in u.lower() or u.startswith(("oriononline://", "ws")):
            md.append(f"{n}\t{u}")
    md.append("```")
    md.append("")
    md.append("## Русские строки (первые 120)")
    md.append("")
    md.append("```")
    md.extend(sorted(cyr)[:120])
    md.append("```")
    md.append("")
    md.append("## Магии")
    md.append("")
    md.append("```")
    md.extend(lines[:60])
    md.append("```")
    open(os.path.join(args.out, "summary.md"), "w", encoding="utf-8").write("\n".join(md) + "\n")
    print("done -> " + args.out, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
