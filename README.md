# connect — разбор установщика **Orion Online**

Репозиторий содержит результат полного статического анализа `OrionSetup.exe`
(клиент/лаунчер игры Orion Online) и инструменты, которыми этот разбор сделан.

**Главный документ: [`ANALYSIS.md`](ANALYSIS.md)** — установщик, формат Inno Setup 6.7,
payload, архитектура клиента, сеть, безопасность, ограничения.

## Что внутри установщика

`OrionSetup.exe` (35,7 МБ, Inno Setup 6.7.0) ставит **один** файл —
`%LOCALAPPDATA%\OrionOnline\OrionBootstrapper.exe`, 107,4 МБ.
Это **GraalVM Native Image** (GraalVM 21.0.12 / JDK 21) клиента на
libGDX + LWJGL3 + Skija (Skia) + OpenAL Soft + ONNX Runtime.

```
sha256(OrionSetup.exe)       55f72a92255107ab94b547fe32014f633f67e2be72fc7b7341711266de0effd3
sha256(OrionBootstrapper.exe)7107c630a0f51fef5ad4b2b4c61d2b7c1f939dcb7198abd0d4e7d8dbc54ed232
```

## Быстрый старт

```bash
# список содержимого установщика
python3 tools/orion_inno.py OrionSetup.exe --list

# извлечь payload (SHA-256 сверяется с записанным в установщике)
python3 tools/orion_inno.py OrionSetup.exe --extract out/

# разобрать payload: PE, встроенные DLL, PNG, строки, meta.json
python3 tools/orion_payload_dump.py out/OrionBootstrapper.exe --out analysis/payload

# полный дамп структур установщика в JSON
python3 tools/orion_inno.py OrionSetup.exe --json setup.json
```

Зависимостей нет — только стандартная библиотека Python 3.9+.

## Инструменты

| Файл | Назначение |
|---|---|
| `tools/orion_inno.py` | Ридер Inno Setup 6.5–6.7: таблица смещений rev.2, блоки с CRC и 4-КиБ кадрами, чанки `zlb\x1a` + LZMA2, обратное `TransformCallInstructions`, все записи `Shared.Struct.pas` (6.7) |
| `tools/orion_payload_dump.py` | Разбор GraalVM-образа: PE, манифест, встроенные PE-библиотеки, PNG, дампы строк |

## Артефакты анализа

| Путь | Что это |
|---|---|
| `analysis/payload/meta.json` | машиночитаемая сводка по payload |
| `analysis/payload/strings_ascii.txt.gz` | 344 975 ASCII-строк с офсетами |
| `analysis/payload/strings_utf16.txt.gz` | 107 400 строк UTF-16 |
| `analysis/payload/java_files.txt` | 5019 имён `.java` из метаданных GraalVM |
| `analysis/payload/urls.json` | все URL и хосты |
| `analysis/payload/images/` | 16 извлечённых PNG |

## Сама игра 7.0.1

Каталог `game` из `%LOCALAPPDATA%\OrionOnline` разобран по-настоящему — раздел **13** в
[`ANALYSIS.md`](ANALYSIS.md). Коротко:

* 12 файлов, 114,6 МиБ; всё содержимое — `game\bin\OrionGame.dll` (115 765 248 B,
  sha256 `9a220002…`), GraalVM-образ **shared library с JNI** (рядом `jvm.dll`, `awt.dll`,
  `freetype.dll`, …), секция `.svm_hea` 63,6 МиБ;
* стек: libGDX + LWJGL3 + Skija (Skia) + OkHttp3 (HTTP **и WebSocket**) + Jackson 2.23 +
  Gson + ICU4J + jorbis/jogg + OpenAL; 341 обфусцированный класс `com.orion.*`;
* форматы: `ORION RESOURCE BUNDLE` (версия, тип бандла, тип сжатия, размеры, sprite sheet)
  и конверт `ORMF` (магия + версия + длина, проверка SHA-256 до разбора);
* в образе только 10 PNG (логотип `ORION`, иконка, курсоры), шрифты и **локализация ru+uk**
  (≈520 ключей: интерфейс, квесты, предметы, ошибки) — игровой контент приходит бандлами
  и распаковывается в `Документы\OrionOnline`;
* адресов сервера в клиенте нет: рукопожатие `ORION_BOOTSTRAP_READY_PORT` / `READY_TOKEN`
  с лаунчером, deep links `oriononline://launcher|focus|social/…|profile/…|planet/…`.

Инструменты: `tools/analyze_native.py` (файлы, PE, энтропия, карвинг, строки),
`tools/deep_mine.py` (URL, пакеты, магии форматов, кириллица), `tools/carve_assets.py`.
Всё на stdlib, запускается workflow `.github/workflows/analyze-game7z.yml`.
Как снять архив со своей машины — [`docs/HOWTO-get-game-files.md`](docs/HOWTO-get-game-files.md).

## Крупные бинарники

Сам payload (107 МБ) и извлечённые из него библиотеки (`skija.dll`, `onnxruntime.dll`,
`OpenAL32.dll`, `jemalloc.dll`) в git не хранятся — GitHub не принимает файлы > 100 МБ.
Они публикуются как ассеты релиза **`orion-payload`**, а workflow
`.github/workflows/publish-payload.yml` пересобирает их из `OrionSetup.exe` по кнопке
(`Actions → publish payload → Run workflow`).

## Формат Inno Setup 6.7 — заметки

* Данные — блоки `CRC32(u32) + Size(u64) + Compressed(u8)`, внутри 4-КиБ кадры со своими CRC.
* Файлы — чанки `b"zlb\x1a" + <1 байт свойств LZMA2> + LZMA2`; `ChunkCompressedSize`
  **не включает** 4 байта магии и последний flush, поэтому читать надо чуть дальше и
  резать по `OriginalSize`.
* Словарь LZMA2: `(2 | (prop & 1)) << (prop // 2 + 11)`.
* Флаг `floCallInstructionOptimized` (0x04) требует обратного преобразования
  `E8/E9`-адресов **по всему буферу** блоками по 64 КиБ.
* Наборы флагов у `TSetupHeaderOption` и `TSetupFileEntryOption` дополнены до 57
  (`UnusedPadding = 56`), из-за чего в 32-битной сборке они занимают 8 байт.

Все утверждения сверены с исходниками `jrsoftware/issrc` (тег `is-6_7_0`).
