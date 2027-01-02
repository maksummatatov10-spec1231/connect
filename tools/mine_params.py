#!/usr/bin/env python3
"""mine_params.py — какие вообще параметры игрока/мира знает клиент.

Точных чисел баланса (скорость, прыжок, HP) в клиенте нет: образ — это
рендерер, значения приходят с сервера в конфиге мира. Но клиент обязан знать
**имена** этих параметров (он их десериализует), поэтому здесь собираются:

* `json-keys.txt` — ключи вида `"speed":` из Gson/Jackson-моделей;
* `fields.txt`    — идентификаторы с игровой лексикой (jump/health/effect/…);
* `summary.md`    — сводка + все локализованные утверждения с числами.

    python tools/mine_params.py game-raw/game/bin/OrionGame.dll -o game/params \\
        --locale game/locale/ru.properties
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from collections import Counter

JSON_KEY = re.compile(rb'"([a-z][a-zA-Z0-9_]{2,32})"\s*:', re.S)
IDENT = re.compile(rb"[a-zA-Z][a-zA-Z0-9]{2,40}")

# лексика, по которой отличаем игровые параметры от библиотечных
GAME_WORDS = (
    "speed", "walk", "run", "jump", "gravity", "fall", "health", "hp", "hitpoint",
    "damage", "attack", "defen", "armor", "armour", "mana", "energy", "stamina",
    "oxygen", "breath", "effect", "buff", "debuff", "duration", "cooldown",
    "level", "exp", "experience", "crit", "dodge", "blockchance", "resist",
    "teleport", "fly", "flight", "swim", "climb", "drop", "loot", "spawn",
    "planet", "world", "chunk", "sector", "biome", "tile", "mob", "monster",
    "npc", "item", "inventory", "slot", "stack", "craft", "recipe", "stat",
    "ability", "skill", "perk", "potion", "burn", "freez", "poison", "stun",
    "invisib", "levitat", "telekines", "heal", "regeneration", "hunger",
)
NOISE = ("java", "javax", "sun", "jdk", "graal", "oracle", "lwjgl", "gdx",
         "skija", "jackson", "gson", "okhttp", "log4j", "xerces", "icu",
         "apache", "w3c", "xml", "crypto", "ssl", "tls", "sha", "utf")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("dll")
    ap.add_argument("-o", "--out", default="params")
    ap.add_argument("--locale", default="")
    args = ap.parse_args()

    os.makedirs(args.out, exist_ok=True)
    buf = open(args.dll, "rb").read()
    print(f"loaded {len(buf)} bytes", flush=True)

    keys: Counter[str] = Counter()
    for m in JSON_KEY.finditer(buf):
        keys[m.group(1).decode("latin1")] += 1
    print(f"json-ключей: {len(keys)}", flush=True)

    idents: Counter[str] = Counter()
    for m in IDENT.finditer(buf):
        s = m.group().decode("latin1")
        low = s.lower()
        if not any(w in low for w in GAME_WORDS):
            continue
        if any(n in low for n in NOISE):
            continue
        idents[s] += 1
    print(f"игровых идентификаторов: {len(idents)}", flush=True)

    with open(os.path.join(args.out, "json-keys.txt"), "w", encoding="utf-8") as fh:
        for k, n in keys.most_common():
            fh.write(f"{n}\t{k}\n")
    with open(os.path.join(args.out, "fields.txt"), "w", encoding="utf-8") as fh:
        for k, n in idents.most_common():
            fh.write(f"{n}\t{k}\n")

    game_keys = [(k, n) for k, n in keys.most_common() if any(w in k.lower() for w in GAME_WORDS)]
    numeric = []
    if args.locale and os.path.exists(args.locale):
        for line in open(args.locale, encoding="utf-8"):
            if re.search(r"\d", line) and "=" in line:
                numeric.append(line.strip())

    md = ["# Параметры игры, которые знает клиент", ""]
    md.append(f"* JSON-ключей в образе: **{len(keys)}**, из них игровых: **{len(game_keys)}**")
    md.append(f"* игровых идентификаторов: **{len(idents)}**")
    md.append("")
    md.append("## Игровые JSON-ключи (топ-120)")
    md.append("")
    md.append("| ключ | раз |")
    md.append("|---|---|")
    for k, n in game_keys[:120]:
        md.append(f"| `{k}` | {n} |")
    md.append("")
    md.append("## Идентификаторы параметров (топ-120)")
    md.append("")
    md.append("| идентификатор | раз |")
    md.append("|---|---|")
    for k, n in idents.most_common(120):
        md.append(f"| `{k}` | {n} |")
    md.append("")
    if numeric:
        md.append("## Локализованные утверждения с числами")
        md.append("")
        md.append("```")
        md.extend(numeric[:80])
        md.append("```")
        md.append("")
    with open(os.path.join(args.out, "summary.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(md))
    print("done", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
