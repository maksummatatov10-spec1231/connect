#!/usr/bin/env python3
"""orion_dump.py — читаемый дамп того, что игра держит на диске.

Игра серверно-авторитетная: числа баланса (скорость, прыжок, HP, эффекты) не
вшиты в клиент, они приезжают с сервера и складываются в `Документы\\OrionOnline`.
Этот инструмент проходит по каталогу, определяет формат каждого файла
(JSON / gzip / zlib / ORION BUNDLE / ORMF / картинка / текст) и печатает
содержимое в читаемом виде: JSON — с отступами, сжатое — распаковывает и
разбирает вложенное, неизвестное — hexdump'ом.

Только чтение: файлы не изменяются, игра не запускается.

    orion-dump.exe                     # сам найдёт Документы\\OrionOnline
    orion-dump.exe "D:\\OrionOnline"    # или явный каталог
    orion-dump.exe --json report.json  # ещё и машиночитаемый отчёт
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import os
import struct
import sys
import zlib
from datetime import datetime

MAGICS = [
    (b"\x89PNG\r\n\x1a\n", "png"),
    (b"\xff\xd8\xff", "jpeg"),
    (b"OggS", "ogg"),
    (b"RIFF", "riff"),
    (b"OTTO", "ttf"),
    (b"\x00\x01\x00\x00\x00", "ttf"),
    (b"wOF2", "woff2"),
    (b"PK\x03\x04", "zip"),
    (b"ORMF", "ormf"),
    (b"ORION RESOURCE BUNDLE", "orion-bundle"),
    (b"ORION BUNDLE", "orion-bundle"),
    (b"CSRZ", "csr"),
    (b"\x28\xb5\x2f\xfd", "zstd"),
]

TEXT_EXT = {".json", ".txt", ".properties", ".xml", ".yml", ".yaml", ".csv", ".log", ".cfg", ".ini"}


def sniff(data: bytes) -> str:
    for magic, kind in MAGICS:
        if data.startswith(magic):
            return kind
    if data[:2] == b"\x1f\x8b":
        return "gzip"
    if data[:1] == b"\x78" and len(data) > 2 and data[1] in (0x01, 0x5E, 0x9C, 0xDA):
        return "zlib"
    head = data[:4096].lstrip()
    if head[:1] in (b"{", b"["):
        return "json?"
    return "binary"


def hexdump(data: bytes, base: int = 0, width: int = 32, limit: int = 1024) -> str:
    out = []
    for i in range(0, min(len(data), limit), width):
        chunk = data[i:i + width]
        hexpart = " ".join(f"{b:02x}" for b in chunk)
        txt = "".join(chr(b) if 32 <= b < 127 else "." for b in chunk)
        out.append(f"  {base + i:08x}  {hexpart:<{width * 3}}  {txt}")
    if len(data) > limit:
        out.append(f"  ... ещё {len(data) - limit} байт")
    return "\n".join(out)


def try_text(data: bytes) -> str | None:
    for enc in ("utf-8", "utf-16le"):
        try:
            text = data.decode(enc)
        except UnicodeDecodeError:
            continue
        if not text:
            continue
        printable = sum(1 for ch in text[:20000] if ch.isprintable() or ch in "\r\n\t")
        if printable / max(1, len(text[:20000])) > 0.92:
            return text
    return None


def describe_json(text: str) -> str | None:
    try:
        obj = json.loads(text)
    except Exception:
        return None
    return json.dumps(obj, ensure_ascii=False, indent=1)[:200000]


def flatten_json(obj, prefix: str = "", out: list[tuple[str, str]] | None = None):
    """Плоский список «путь = значение» — чтобы числа было видно сразу."""
    if out is None:
        out = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            flatten_json(v, f"{prefix}.{k}" if prefix else str(k), out)
    elif isinstance(obj, list):
        for i, v in enumerate(obj[:200]):
            flatten_json(v, f"{prefix}[{i}]", out)
    elif isinstance(obj, (int, float, str, bool)) or obj is None:
        out.append((prefix, obj))
    return out


def walk_payload(data: bytes, depth: int, notes: list[str]) -> list[tuple[str, str]]:
    """Распаковывает gzip/zlib и рекурсивно разбирает вложенное."""
    rows: list[tuple[str, str]] = []
    if depth > 4:
        return rows
    kind = sniff(data)
    if kind in ("gzip", "zlib"):
        try:
            raw = gzip.decompress(data) if kind == "gzip" else zlib.decompress(data)
        except Exception as exc:  # noqa: BLE001
            notes.append(f"не распаковалось ({kind}): {exc}")
            return rows
        notes.append(f"{kind}: распаковано {len(data)} -> {len(raw)} B, внутри {sniff(raw)}")
        return rows + walk_payload(raw, depth + 1, notes)
    if kind in ("json?", "binary") or kind not in ("png", "jpeg", "ogg", "riff", "ttf", "woff2", "zip", "zstd"):
        text = try_text(data)
        if text:
            pretty = describe_json(text)
            if pretty:
                notes.append("JSON")
                for path, value in flatten_json(json.loads(text)):
                    rows.append((path, value))
            else:
                notes.append(f"текст, {len(text)} символов")
                for line in text.splitlines()[:400]:
                    if "=" in line or ":" in line:
                        k, _, v = line.partition("=" if "=" in line else ":")
                        rows.append((k.strip(), v.strip()))
        else:
            notes.append("двоичные данные")
    return rows


def main() -> int:
    # консоль Windows по умолчанию cp1252 и падает на кириллице
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    ap = argparse.ArgumentParser(description="читаемый дамп файлов Orion Online")
    ap.add_argument("path", nargs="?", default="")
    ap.add_argument("-o", "--out", default="")
    ap.add_argument("--json", default="")
    ap.add_argument("--max-mb", type=float, default=64.0)
    args = ap.parse_args()

    root = args.path or os.path.join(os.path.expanduser("~"), "Documents", "OrionOnline")
    if not args.path:
        for candidate in ("Документы", "Documents", "Мои документы"):
            p = os.path.join(os.path.expanduser("~"), candidate, "OrionOnline")
            if os.path.isdir(p):
                root = p
                break
    if not os.path.isdir(root):
        print(f"каталог не найден: {root}")
        print("укажи путь явно: orion-dump.exe \"C:\\Users\\<ты>\\Documents\\OrionOnline\"")
        return 2

    print(f"каталог: {root}")
    print("=" * 78)

    report = {"root": root, "date": datetime.now().isoformat(timespec="seconds"),
              "files": [], "values": []}
    limit = args.max_mb * 1024 * 1024

    for dirpath, _dirnames, filenames in os.walk(root):
        for name in sorted(filenames):
            full = os.path.join(dirpath, name)
            rel = os.path.relpath(full, root)
            try:
                size = os.path.getsize(full)
            except OSError:
                continue
            entry = {"path": rel, "size": size}
            print(f"\n## {rel}  ({size / 1024:.1f} КиБ)")
            if size > limit:
                print(f"   пропущен: больше {args.max_mb} МБ")
                entry["kind"] = "skipped"
                report["files"].append(entry)
                continue
            try:
                data = open(full, "rb").read()
            except OSError as exc:
                print(f"   не прочитан: {exc}")
                continue
            entry["sha256"] = hashlib.sha256(data).hexdigest()
            kind = sniff(data)
            entry["kind"] = kind
            notes: list[str] = []
            rows = walk_payload(data, 0, notes)
            print(f"   формат: {kind}" + ("; " + "; ".join(notes) if notes else ""))

            if kind in ("png", "jpeg", "ogg", "riff", "ttf", "woff2", "zstd", "zip") and not rows:
                print(f"   ресурс, {len(data)} B")
            elif rows:
                for path, value in rows[:400]:
                    print(f"   {path} = {value}")
                    report["values"].append({"file": rel, "key": path, "value": value})
                if len(rows) > 400:
                    print(f"   ... ещё {len(rows) - 400} значений")
            elif kind not in ("png", "jpeg", "ogg", "riff", "ttf", "woff2", "zstd", "zip"):
                print(hexdump(data))
            report["files"].append(entry)

    print("\n" + "=" * 78)
    kinds: dict[str, int] = {}
    for f in report["files"]:
        kinds[f.get("kind", "?")] = kinds.get(f.get("kind", "?"), 0) + 1
    print("итого: " + ", ".join(f"{k}: {v}" for k, v in sorted(kinds.items())))
    print(f"значений извлечено: {len(report['values'])}")

    if args.json:
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump(report, fh, ensure_ascii=False, indent=1)
        print(f"отчёт: {args.json}")
    if args.out:
        # повторный вывод в файл — на случай, если консоль обрезает
        with io.open(args.out, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(report, ensure_ascii=False, indent=1))
        print(f"дамп: {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
