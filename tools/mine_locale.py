#!/usr/bin/env python3
"""mine_locale.py — вытаскивает полную локализацию игры из нативного образа.

GraalVM хранит строки Java как компактные байтовые массивы: латиница — Latin-1,
кириллица — UTF-16LE. Поэтому `.properties`-файлы локализации лежат в куче
образа как обычные текстовые строки в двух кодировках, без заголовков и имён
файлов. Здесь мы ищем строки вида `ключ=значение`, разбираем язык по алфавиту
и складываем всё в `locale/ru.properties`, `locale/uk.properties`, ...

    python tools/mine_locale.py game-raw/game/bin/OrionGame.dll -o game/locale
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter, defaultdict

KEY = r"[a-z][a-z0-9_.]{1,60}"
LINE_RX = re.compile(rf"^\s*({KEY})\s*=\s*(.{{0,600}}?)\s*$", re.M)
SECTION_RX = re.compile(r"^\s*#\s+([А-ЯЁA-Z][^\n]{1,60})\s*$", re.M)

UK = set("іїєґІЇЄҐ")
RU = set("ыэъёЫЭЪЁ")


def decode_streams(buf: bytes):
    """Два прохода: UTF-16LE (кириллица в компактных строках) и Latin-1/UTF-8."""
    yield "utf-16le", buf.decode("utf-16le", "ignore")
    yield "utf-8", buf.decode("utf-8", "ignore")


def lang_of(value: str) -> str:
    if not value:
        return "empty"
    if any(ch in UK for ch in value):
        return "uk"
    if any(ch in RU for ch in value):
        return "ru"
    if re.search(r"[А-Яа-яЁё]", value):
        # без маркеров: чаще русский, отмечаем отдельно
        return "ru?"
    return "other"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("dll")
    ap.add_argument("-o", "--out", default="locale")
    ap.add_argument("--min-keys", type=int, default=20)
    args = ap.parse_args()

    os.makedirs(args.out, exist_ok=True)
    buf = open(args.dll, "rb").read()
    print(f"loaded {len(buf)} bytes", flush=True)

    pairs: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    sections: Counter[str] = Counter()

    for enc, text in decode_streams(buf):
        found = 0
        for m in LINE_RX.finditer(text):
            key, value = m.group(1), m.group(2).rstrip()
            if not value or len(value) < 2:
                continue
            if value.startswith(("http", "java", "com.", "org.")):
                continue
            lang = lang_of(value)
            if lang in ("other", "empty"):
                continue
            pairs[key][lang].add(value)
            found += 1
        for m in SECTION_RX.finditer(text):
            sections[m.group(1).strip()] += 1
        print(f"{enc}: {found} строк свойств", flush=True)

    # чистим мусор: ключ должен встречаться хотя бы в одной языковой группе
    clean = {k: v for k, v in pairs.items() if any(len(x) for x in v.values())}
    print(f"ключей: {len(clean)}", flush=True)

    by_lang: dict[str, dict[str, str]] = defaultdict(dict)
    multi = {}
    for key, langs in clean.items():
        ru = sorted(langs.get("ru") or langs.get("ru?") or [])
        uk = sorted(langs.get("uk") or [])
        if ru:
            by_lang["ru"][key] = ru[0]
        if uk:
            by_lang["uk"][key] = uk[0]
        if len(ru) > 1:
            multi[key] = ru

    for lang, table in by_lang.items():
        path = os.path.join(args.out, f"{lang}.properties")
        with open(path, "w", encoding="utf-8") as fh:
            for k in sorted(table):
                v = table[k].replace("\\", "\\\\")
                fh.write(f"{k}={v}\n")
        print(f"{lang}: {len(table)} ключей -> {path}", flush=True)

    groups = Counter(k.split("_")[0] for k in clean)
    md = ["# Локализация из `OrionGame.dll`", ""]
    md.append(f"* ключей всего: **{len(clean)}**")
    for lang, table in sorted(by_lang.items()):
        md.append(f"* `{lang}`: {len(table)} значений")
    md.append("")
    md.append("## Группы ключей")
    md.append("")
    md.append("| группа | ключей | пример |")
    md.append("|---|---|---|")
    for g, n in groups.most_common(40):
        example = next((k for k in clean if k.startswith(g + "_")), "")
        md.append(f"| `{g}_` | {n} | `{example}` |")
    md.append("")
    md.append("## Разделы в файле (по комментариям `# ...`)")
    md.append("")
    for s, n in sections.most_common(60):
        if len(s) > 2:
            md.append(f"* {s}")
    md.append("")
    md.append("## Ключи, у которых несколько вариантов (модификаторы/формы)")
    md.append("")
    for k in sorted(multi)[:40]:
        md.append(f"* `{k}`: " + " / ".join(multi[k][:3]))
    md.append("")
    with open(os.path.join(args.out, "index.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(md))
    with open(os.path.join(args.out, "keys.json"), "w", encoding="utf-8") as fh:
        json.dump({k: {l: sorted(v) for l, v in langs.items()} for k, langs in sorted(clean.items())},
                  fh, ensure_ascii=False, indent=1)
    print("done", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
