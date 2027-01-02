#!/usr/bin/env python3
"""Static, read-only audit of an Android APK.

Usage:  python3 apk/analyze_apk.py <file.apk> [-o apk/report]

Writes <out>.json and <out>.md. Never modifies the input file: the point is to
answer "why doesn't this APK install / run / look right" and "is it the real
build from the publisher" without repackaging anything.
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import json
import re
import zipfile
from pathlib import Path

from loguru import logger

from androguard.core.apk import APK

# androguard logs every AXML token at DEBUG level; the audit prints its own report.
logger.remove()

# --- indicators -------------------------------------------------------------

# Two buckets: "high" = rarely legitimate in a chat client, "info" = worth
# listing but common in ordinary apps (anti-tamper checks, self-update, telephony).
INDICATORS = {
    "high": {
        "DexClassLoader": "код подгружается из отдельного dex во время работы",
        "InMemoryDexClassLoader": "dex собирается в памяти — обход проверок",
        "loadDex": "динамическая загрузка кода",
        "PackageInstaller": "приложение умеет ставить другие APK",
        "Landroid/app/admin/DeviceAdminReceiver;": "запрос прав администратора устройства",
        "sendTextMessage": "отправка SMS",
        "abortBroadcast": "перехват SMS-уведомлений",
    },
    "info": {
        "PathClassLoader": "обычная загрузка классов",
        "Runtime;->exec": "запуск shell-команд",
        "frida": "детект хукинга (часто анти-тампер)",
        "xposed": "детект хукинга (часто анти-тампер)",
        "magisk": "детект рута",
        "getDeviceId": "доступ к идентификатору устройства",
        "getSubscriberId": "доступ к IMEI/IMSI",
    },
}
HIGH_KEYS = tuple(INDICATORS["high"])
ALL_KEYS = tuple(INDICATORS["high"]) + tuple(INDICATORS["info"])

URL_RE = re.compile(rb"https?://[A-Za-z0-9._~:/?#\[\]@!$&'()*+,;=%-]{4,120}")
# An address only counts when it is used as an endpoint (port or path follows,
# or it sits after a scheme) -- otherwise "2.12.9.2" style version strings match.
IPV4_RE = re.compile(rb"(?:\d{1,3}\.){3}\d{1,3}(?=[:/])|(?<=//)(?:\d{1,3}\.){3}\d{1,3}")

NATIVE_ABIS = ("arm64-v8a", "armeabi-v7a", "armeabi", "x86", "x86_64", "mips", "mips64")

# Certificate SHA-256 of the official Anthropic Play signing key is not shipped
# here; the audit reports the fingerprint so it can be compared by hand.
KNOWN_DEBUG_MARKERS = ("Android Debug", "CN=Android Debug")


def sha256_file(path: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(chunk), b""):
            h.update(block)
    return h.hexdigest()


def md5_file(path: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.md5()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(chunk), b""):
            h.update(block)
    return h.hexdigest()


def scan_zip(path: Path) -> dict:
    out = {"entries": 0, "bad_entries": [], "traversal": [], "duplicates": [],
           "dex": [], "native": {}, "assets_payloads": [], "uncompressed_size": 0}
    with zipfile.ZipFile(path) as zf:
        names = zf.namelist()
        out["entries"] = len(names)
        dupes = [n for n, c in collections.Counter(names).items() if c > 1]
        out["duplicates"] = dupes[:20]
        bad = zf.testzip()
        if bad:
            out["bad_entries"].append(bad)
        for info in zf.infolist():
            name = info.filename
            out["uncompressed_size"] += info.file_size
            if name.startswith("/") or ".." in name.split("/"):
                out["traversal"].append(name)
            if name.startswith("classes") and name.endswith(".dex"):
                out["dex"].append({"name": name, "size": info.file_size})
            if name.startswith("lib/"):
                parts = name.split("/")
                if len(parts) > 2:
                    out["native"].setdefault(parts[1], []).append(parts[2])
            if name.startswith("assets/") and name.lower().endswith(
                (".dex", ".jar", ".apk", ".so", ".zip")
            ):
                out["assets_payloads"].append(name)
    out["native"] = {abi: sorted(set(files)) for abi, files in out["native"].items()}
    out["abis"] = sorted(out["native"].keys())
    return out


def scan_dex_strings(path: Path, limit_per_dex: int = 1 << 28) -> dict:
    urls: collections.Counter = collections.Counter()
    ips: collections.Counter = collections.Counter()
    apis: collections.Counter = collections.Counter()
    with zipfile.ZipFile(path) as zf:
        for name in zf.namelist():
            if not (name.startswith("classes") and name.endswith(".dex")):
                continue
            with zf.open(name) as fh:
                blob = fh.read(limit_per_dex)
            for m in URL_RE.findall(blob):
                try:
                    host = m.split(b"://", 1)[1].split(b"/", 1)[0]
                except IndexError:
                    continue
                urls[host.decode("latin-1")] += 1
            for m in IPV4_RE.findall(blob):
                octets = m.split(b".")
                if len(octets) != 4 or not all(o.isdigit() and int(o) < 256 for o in octets):
                    continue
                first = int(octets[0])
                if first in (0, 10, 127) or first >= 224:
                    continue
                ips[m.decode()] += 1
            for api in ALL_KEYS:
                if api.encode() in blob:
                    apis[api] += 1
    return {
        "high_indicators": [a for a, _ in apis.most_common() if a in HIGH_KEYS],
        "hosts": urls.most_common(60),
        "raw_ips": ips.most_common(20),
        "indicator_apis": apis.most_common(),
    }


def manifest_info(apk: APK) -> dict:
    info: dict = {}
    for key, fn in (
        ("package", apk.get_package),
        ("version_name", apk.get_androidversion_name),
        ("version_code", apk.get_androidversion_code),
        ("min_sdk", apk.get_min_sdk_version),
        ("target_sdk", apk.get_target_sdk_version),
        ("max_sdk", apk.get_max_sdk_version),
        ("effective_target_sdk", apk.get_effective_target_sdk_version),
    ):
        try:
            info[key] = fn()
        except Exception as exc:  # noqa: BLE001 - report, never crash the audit
            info[key] = f"<error: {exc}>"
    try:
        info["permissions"] = sorted(apk.get_permissions())
    except Exception:  # noqa: BLE001
        info["permissions"] = []
    for kind, fn in (
        ("activities", apk.get_activities),
        ("services", apk.get_services),
        ("receivers", apk.get_receivers),
        ("providers", apk.get_providers),
    ):
        try:
            info[kind] = sorted(fn())
        except Exception:  # noqa: BLE001
            info[kind] = []

    xml = apk.get_android_manifest_xml()
    app_attrs = {}
    if xml is not None:
        android = "{http://schemas.android.com/apk/res/android}"
        app = xml.find("application")
        if app is not None:
            for attr in ("debuggable", "allowBackup", "usesCleartextTraffic",
                         "extractNativeLibs", "networkSecurityConfig", "name"):
                val = app.get(android + attr) or app.get(attr)
                if val is not None:
                    app_attrs[attr] = val
        info["split"] = xml.get("split")
        info["is_feature_split"] = xml.get("isFeatureSplit")
        info["meta_data"] = [
            (m.get(android + "name"), m.get(android + "value") or (m.get(android + "resource") or ""))
            for m in xml.findall(".//meta-data")
        ][:40]
    info["application_attrs"] = app_attrs
    return info


def signature_info(apk: APK, path: Path) -> dict:
    info = {"schemes": {}, "certs": [], "v1_files": [], "debug_signed": False}
    for scheme, fn in (("v1", apk.is_signed_v1), ("v2", apk.is_signed_v2), ("v3", apk.is_signed_v3)):
        try:
            info["schemes"][scheme] = fn()
        except Exception as exc:  # noqa: BLE001
            info["schemes"][scheme] = f"<error: {exc}>"
    with zipfile.ZipFile(path) as zf:
        info["v1_files"] = [n for n in zf.namelist()
                            if n.upper().startswith("META-INF/") and n.upper().endswith((".RSA", ".DSA", ".EC"))]
    certs = []
    for scheme, fn in (("v1", apk.get_certificates_v1), ("v2", apk.get_certificates_v2),
                       ("v3", apk.get_certificates_v3)):
        try:
            for cert in fn() or []:
                der = cert.dump() if hasattr(cert, "dump") else bytes(cert)
                subject = getattr(getattr(cert, "subject", None), "human_friendly", "?")
                issuer = getattr(getattr(cert, "issuer", None), "human_friendly", "?")
                certs.append({
                    "scheme": scheme,
                    "subject": subject,
                    "issuer": issuer,
                    "sha256": hashlib.sha256(der).hexdigest(),
                    "self_signed": subject == issuer,
                    "not_before": str(getattr(cert, "not_valid_before", "")),
                    "not_after": str(getattr(cert, "not_valid_after", "")),
                })
        except Exception as exc:  # noqa: BLE001
            certs.append({"scheme": scheme, "error": str(exc)})
    info["certs"] = certs
    info["debug_signed"] = any(m in c.get("subject", "") for c in certs for m in KNOWN_DEBUG_MARKERS)
    unique = {(c.get("sha256"), c.get("subject")) for c in certs if c.get("sha256")}
    info["distinct_signers"] = len(unique)
    return info


def verdict(report: dict) -> list[str]:
    """Plain-language findings, most actionable first."""
    notes: list[str] = []
    m, z, s = report["manifest"], report["archive"], report["signature"]

    if s["distinct_signers"] > 1:
        notes.append(
            f"APK подписан {s['distinct_signers']} разными ключами — файл пересобирали "
            "(признак мода/репака), а не скачали напрямую из Google Play."
        )
    if s["debug_signed"]:
        notes.append("Подпись отладочная (Android Debug) — это не сборка издателя.")
    if not any(v is True for v in s["schemes"].values()):
        notes.append("Нет валидной подписи ни в одной схеме (v1/v2/v3) — Android откажется устанавливать такой APK.")
    if m.get("split"):
        notes.append(f"Это split-APK (split='{m['split']}'), а не полный пакет: без base-модуля не установится.")
    if m.get("min_sdk") and str(m["min_sdk"]).isdigit() and int(m["min_sdk"]) > 33:
        notes.append(f"minSdk={m['min_sdk']} — на более старых Android установка невозможна.")
    if z["abis"] and not any(a in ("arm64-v8a", "armeabi-v7a") for a in z["abis"]):
        notes.append(f"Нативные библиотеки только под {', '.join(z['abis'])} — на обычном ARM-телефоне приложение упадёт при старте.")
    if z["assets_payloads"]:
        notes.append("В assets лежат исполняемые файлы (" + ", ".join(z["assets_payloads"][:5]) + ") — типичная маскировка дроппера.")
    if z["bad_entries"]:
        notes.append(f"Zip повреждён: не читается {z['bad_entries'][0]}. Скорее всего скачивание оборвалось.")
    if z["traversal"]:
        notes.append("В архиве есть пути с '..' — попытка записи за пределы каталога установки.")
    if z["duplicates"]:
        notes.append(f"Дублирующиеся записи в архиве ({len(z['duplicates'])}): признак пересборки.")
    for api in report["dex"]["high_indicators"]:
        notes.append(f"DEX содержит {api} — {INDICATORS['high'][api]}.")
    if report["dex"]["raw_ips"]:
        notes.append("В DEX есть прямые IP-адреса: " + ", ".join(ip for ip, _ in report["dex"]["raw_ips"][:5]))
    if m.get("application_attrs", {}).get("debuggable") == "true":
        notes.append("Флаг debuggable=true — так издатели релизы не собирают.")
    if not notes:
        notes.append("Явных признаков пересборки или повреждения не найдено.")
    return notes


def render_markdown(report: dict) -> str:
    m, z, s, d = report["manifest"], report["archive"], report["signature"], report["dex"]
    lines = [
        "# Аудит APK",
        "",
        f"- Файл: `{report['file']['name']}`",
        f"- Размер: {report['file']['size']:,} байт".replace(",", " "),
        f"- SHA-256: `{report['file']['sha256']}`",
        f"- MD5: `{report['file']['md5']}`",
        f"- Package: `{m.get('package')}`  Версия: {m.get('version_name')} ({m.get('version_code')})",
        f"- minSdk {m.get('min_sdk')} / targetSdk {m.get('target_sdk')} / maxSdk {m.get('max_sdk')}",
        f"- Split: {m.get('split')!r}",
        "",
        "## Архив",
        f"- Записей: {z['entries']}, распакованный объём {z['uncompressed_size']:,} байт".replace(",", " "),
        f"- DEX: {', '.join(f['name'] for f in z['dex']) or '—'}",
        f"- ABI: {', '.join(z['abis']) or '— (нет нативных библиотек)'}",
        "",
        "## Подпись",
        f"- Схемы: {s['schemes']}",
        f"- Отпечатки сертификатов:",
    ]
    for c in s["certs"]:
        if "error" in c:
            lines.append(f"  - {c['scheme']}: ошибка {c['error']}")
        else:
            lines.append(f"  - {c['scheme']}: {c['subject']} | sha256 `{c['sha256']}` | self-signed={c['self_signed']}")
    lines += ["", "## Разрешения", ""]
    lines += [f"- `{p}`" for p in m.get("permissions", [])] or ["- —"]
    lines += ["", "## Компоненты", ""]
    for kind in ("activities", "services", "receivers", "providers"):
        lines.append(f"- {kind}: {len(m.get(kind, []))}")
    lines += ["", "## Хосты в DEX (топ)", ""]
    lines += [f"- {h} ×{c}" for h, c in d["hosts"][:25]] or ["- —"]
    lines += ["", "## Индикаторы в DEX", ""]
    lines += [f"- {a} ×{c}" for a, c in d["indicator_apis"]] or ["- —"]
    lines += ["", "## Выводы", ""]
    lines += [f"- {n}" for n in report["findings"]]
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("apk")
    parser.add_argument("-o", "--out", default=None)
    args = parser.parse_args()

    path = Path(args.apk)
    out_base = Path(args.out) if args.out else path.with_suffix("")

    apk = APK(str(path))
    report = {
        "file": {
            "name": path.name,
            "size": path.stat().st_size,
            "sha256": sha256_file(path),
            "md5": md5_file(path),
        },
        "archive": scan_zip(path),
        "manifest": manifest_info(apk),
        "signature": signature_info(apk, path),
        "dex": scan_dex_strings(path),
    }
    report["findings"] = verdict(report)

    out_base.parent.mkdir(parents=True, exist_ok=True)
    out_base.with_suffix(".json").write_text(json.dumps(report, indent=2, ensure_ascii=False))
    md = render_markdown(report)
    out_base.with_suffix(".md").write_text(md)
    print(md)


if __name__ == "__main__":
    main()
