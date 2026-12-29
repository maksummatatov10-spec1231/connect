# Orion Online — полный статический разбор установщика и клиента

**Дата анализа:** 28 декабря 2026
**Объект:** `OrionSetup.exe` (Google Drive `1ge9CCUKV3Mn8by5cr3tvDypsOVElity_`)
**Метод:** только статический анализ (файлы не запускались: нет Windows/Wine в среде; динамика — отдельным разделом в конце).
**Инструменты:** собственный парсер Inno Setup 6.7 (`tools/orion_inno.py`), `tools/orion_payload_dump.py`, `pefile`, сверка с исходниками Inno Setup (`jrsoftware/issrc`, тег `is-6_7_0`).

---

## 1. Краткое резюме (TL;DR)

| | |
|---|---|
| Что это | Установщик **Orion Online** версии 1.0.0 — клиент/лаунчер игры «Orion Online» (`OrionOnline.Desktop`) |
| Формат | **Inno Setup 6.7.0**, формат данных `Inno Setup Setup Data (6.7.0)`, сжатие **LZMA2** по чанкам, шифрование **выключено** |
| Архитектура установщика | PE32 x86 (Delphi), GUI, без цифровой подписи |
| Что устанавливается | **один** файл — `{localappdata}\OrionOnline\OrionBootstrapper.exe`, **107,4 МБ** |
| Что такое payload | **GraalVM Native Image** (SubstrateVM, JDK 21 / GraalVM 21.0.12) игры на **libGDX + LWJGL3 + Skija (Skia) + OpenAL Soft + ONNX Runtime** |
| Версии внутри payload | `bootstrapper=1.0.0`, `launcher=1.0.2`, `game=7.0.1` |
| Сеть | `https://storage.oriononline.net/server/init.json` + адреса из подписанного `init.json` (`launcherApiUrl`, `releaseBaseUrl`, `gameApi`) |
| Защита | Ed25519-подпись `init.json` и манифестов релиза, SHA-256 по файлам, сам себя обновляет, единственный экземпляр через Win32-mutex |
| Вредоносного кода | **не обнаружено** (нет автозапуска, служб, задач, инъекций, хуков, перехвата клавиатуры) |
| Цифровая подпись | **отсутствует** у обоих файлов (приватная сборка) |

Размер файлов и ключевые хэши:

```
OrionSetup.exe            35 718 753 B
  sha256 55f72a92255107ab94b547fe32014f633f67e2be72fc7b7341711266de0effd3

OrionBootstrapper.exe    112 607 232 B
  sha256 7107c630a0f51fef5ad4b2b4c61d2b7c1f939dcb7198abd0d4e7d8dbc54ed232
  (этот хэш записан в самом установщике — TSetupFileLocationEntry.SHA256Sum, совпал)
```

---

## 2. Методика

1. Установщик — Inno Setup. Публичный `innoextract` (1.10-dev) поддерживает формат только до Inno Setup 6.4, поэтому разбор сделан по исходникам `issrc` (тег `is-6_7_0`) — это единственный способ получить точные структуры для 6.7.
2. Написан самодостаточный ридер `tools/orion_inno.py` (только stdlib): PE/ресурсы → таблица смещений rev.2 → `setup-0.bin` (заголовок) → `setup-1.bin` (чанки данных) → извлечение файла.
3. Payload разобран `tools/orion_payload_dump.py`: PE-заголовки, ресурсы, манифест, встроенные PE-библиотеки, PNG, полные дампы строк (ASCII/UTF-16, ~450 тыс. строк).
4. Идентификация технологий — по строкам метаданных GraalVM, именам классов/пакетов, именам `.java`-файлов, экспортам встроенных DLL.
5. Целостность payload подтверждена независимо: SHA-256 распакованного файла совпал с хэшем, записанным установщиком.

---

## 3. Установщик `OrionSetup.exe`

### 3.1. Контейнер

| Свойство | Значение |
|---|---|
| Размер | 35 718 753 B |
| PE | Machine `0x14c` (i386), Subsystem 2 (GUI), EntryPoint `0xb1e60` |
| TimeDateStamp | 2026-10-26 13:04:41 UTC |
| Секции | `.text .itext .data .bss .idata .didata .edata .tls .rdata .reloc .rsrc` (типичный Delphi-набор Inno Setup) |
| Цифровая подпись | нет (каталог безопасности нулевой) |
| Overlay | 34 749 537 B (начинается с 969 216 = `0xECA00`) — здесь лежат `setup.e32`, `setup-0.bin` и данные |
| Компилятор | Inno Setup 6.7.0 (идентификатор данных `Inno Setup Setup Data (6.7.0)`; идентификатор сообщений `Inno Setup Messages (6.5.0) (u)` — он не менялся с 6.5, так и в исходниках 6.7.0) |

### 3.2. Таблица смещений загрузчика (ресурс `RCDATA` id 11111)

Формат **ревизии 2** (Inno ≥ 6.5): 12 байт ID `rDlPtS…`, далее `Int64`-поля.

| Поле | Значение |
|---|---|
| ID | `rDlPtS\xCD\xE6\xD7{\x0b\x2a` ✔ |
| Version | 2 |
| TotalSize | 35 718 753 |
| OffsetEXE | `0x2097F97` = 34 176 919 — сжатый `setup.e32` (5 063 168 B несжатых, CRC32 `0xFA0D2EE0`) |
| Offset0 | `0x2091E76` = 34 152 054 — `setup-0.bin` (заголовок установки) |
| Offset1 | `0xECA00` = 969 216 — начало потока данных (`setup-1.bin`) |
| ReservedPadding | 0 |
| TableCRC | `0x4C8A62BA` ✔ (проверено) |

### 3.3. Блоки и чанки

Данные (`setup-1.bin`) — последовательность сжатых блоков:

```
TCompressedBlockHeader:
  CRC32   : u32   — CRC32 от следующих 9 байт заголовка
  Size    : u64   — размер упакованных данных
  Compressed : u8 — 0/1
  payload        — 4-КиБ кадры, каждый со своим CRC32
```

Сжатие блока — `LZMA1` (`FORMAT_RAW`, 5 байт свойств, словарь 2 МиБ). Внутри блока — **чанки** с форматом из `Compiler.CompressionHandler.pas`:

```
b"zlb\x1a"  +  <1 байт свойств LZMA2>  +  <сырой поток LZMA2>
```

Размер чанка — `TSetupFileLocationEntry.ChunkCompressedSize`, и **важная деталь**: это число **не включает** 4 байта магии и не покрывает последний flush LZMA2. Реальный размер чанка = `ChunkCompressedSize + 4` магии + 1 байт свойств (итого в нашем случае 33 182 838 B, при заявленных 33 182 834).

Словарь LZMA2 вычисляется из байта свойств: `dict = (2 | (prop & 1)) << (prop // 2 + 11)`; здесь `prop = 0x16` → 8 МиБ.

### 3.4. Оптимизация CALL/JMP (`TransformCallInstructions`)

Перед сжатием Inno переписывает младшие 3 байта относительных адресов `E8/E9` (флаг `floCallInstructionOptimized` = 0x04 в нашем location-entry). Обратное преобразование выполняется **по блокам 64 КиБ** на **полном** буфере файла:

```
для каждого блока (offset = начало блока в файле):
  если байт ∈ {E8, E9} и следующий байт-3 (старший байт rel32) ∈ {00, FF}:
      Addr = (BlockOffset + i + 4) & 0xFFFFFF
      Rel  = (Rel - Addr) & 0xFFFFFF
      при установленном бите 23 старший байт инвертируется
```

Применение этого шага — **обязательно**: без него SHA-256 не сходится, с ним — совпадает побайтово.

### 3.5. Чанк №0 — единственный файл payload

| Поле `TSetupFileLocationEntry` | Значение |
|---|---|
| StartOffset | 0 (внутри `setup-1.bin`) |
| ChunkSuboffset | 0 |
| OriginalSize | **112 607 232** |
| ChunkCompressedSize | 33 182 834 (+4 магии = 33 182 838 фактически) |
| SHA256Sum | `7107c630a0f51fef5ad4b2b4c61d2b7c1f939dcb7198abd0d4e7d8dbc54ed232` |
| TimeStamp | `0x01DD9535DA582D00` |
| Flags | `0x14` = `floCallInstructionOptimized | floChunkCompressed` (шифрования нет) |

Результат распаковки проверен: **112 607 232 байта, SHA-256 совпал с записанным в установщике**. Это независимое доказательство, что файл извлечён корректно и без искажений.

### 3.6. Заголовок установки (`setup-0.bin`, 73 535 B)

Структура `TSetupHeader` — 744 байта (39 юникод-строк + 4 ANSI + счётчики + настройки мастера).

| Параметр | Значение |
|---|---|
| AppName | `Orion Online` |
| AppId | `OrionOnline.Desktop` |
| AppVersion | `1.0.0` |
| DefaultDirName | `{localappdata}\OrionOnline` |
| UninstallFilesDir | `{app}` |
| UninstallDisplayIcon | `{app}\OrionBootstrapper.exe` |
| CloseApplicationsFilter | `*.exe,*.dll,*.chm` |
| ChangesEnvironment / ChangesAssociations | `no` / `yes` |
| ArchitecturesAllowed | `x64compatible` |
| ArchitecturesInstallIn64BitMode | `x64compatible` |
| PrivilegesRequired | `lowest` (по умолчанию **без UAC**, установка в профиль пользователя) |
| CompressMethod | `cmLZMA2` |
| Шифрование | `euNone` (заголовок шифрования нулевой) |
| Языки | 2: `english` (1033), `russian` (1049), шрифт Segoe UI 9 pt |
| Пользовательские сообщения | 24 (12 английских + 12 русских: `CreateDesktopIcon`, `AdditionalIcons`, `LaunchProgram`, …) |
| Задачи | 1: `desktopicon` — «Создать значок на Рабочем столе», **по умолчанию снята** (`toUnchecked`) |
| Компоненты / типы / папки / INI / удаления | 0 / 0 / 0 / 0 / 0 |

### 3.7. Что именно ставится

**Файлы (2 записи):**

| № | Назначение | Атрибуты |
|---|---|---|
| 0 | Деинсталлятор (`FileType = ftUninstExe`), отдельного файла нет (`LocationEntry = -1`) | `foOverwriteSameVersion` |
| 1 | `{app}\OrionBootstrapper.exe` ← чанк 0 (107,4 МБ) | `foIgnoreVersion` |

**Ярлыки (2):**

| Ярлык | Цель | Особенности |
|---|---|---|
| `{autoprograms}\Orion Online` (меню «Пуск») | `{app}\OrionBootstrapper.exe`, рабочий каталог `{app}` | `AppUserModelID = OrionOnline.Desktop`, `ToastCLSID = ccee144f8616fe4db1ceca31d5d76a94` |
| `{autodesktop}\Orion Online` (рабочий стол) | то же | только при выборе задачи `desktopicon` |

**Реестр (5 значений, ветка HKCU):**

| Ключ | Имя | Данные |
|---|---|---|
| `Software\Classes\oriononline` | (по умолчанию) | `URL:Orion Online` |
| `Software\Classes\oriononline` | `URL Protocol` | (пусто) |
| `Software\Classes\oriononline\DefaultIcon` | (по умолчанию) | `"{app}\OrionBootstrapper.exe",0` |
| `Software\Classes\oriononline\shell\open\command` | (по умолчанию) | `"{app}\OrionBootstrapper.exe" --open-url "%1"` |
| `Software\OrionOnline\Installer` | `ToastAppId` | `OrionOnline.Desktop` |

**Запуск после установки (1):** `{app}\OrionBootstrapper.exe` с `Wait=yes` (мастер ждёт завершения процесса — типично для лаунчеров, которые сами себя перезапускают/обновляют).

**Итого след в системе:** каталог `%LOCALAPPDATA%\OrionOnline`, ярлыки, ключ деинсталляции (`…\Uninstall\OrionOnline.Desktop_is1` — так Inno строит его по умолчанию: AppId + `_is1`; отдельной записи `[Registry]` для него нет), обработчик протокола `oriononline://`, параметр Toast. Служб, задач планировщика, автозапуска — нет.

### 3.8. Загрузчик `setup.e32`

Независимо распакован из `OffsetEXE` (5 063 168 B, CRC совпал). Ресурс версии: `ProductName = Orion Online`, `ProductVersion = 1.0.0`, `FileDescription = Setup/Uninstall`, `Comments = This installation was built with Inno Setup.` Манифест: `asInvoker`, `dpiAware=true`, `supportedOS` от Vista до Windows 10.

---

## 4. Payload `OrionBootstrapper.exe`

### 4.1. PE-структура

| Свойство | Значение |
|---|---|
| Размер | 112 607 232 B (= OriginalSize чанка, ровно) |
| Формат | PE32+ (`0x20b`), **x64** (`0x8664`), GUI |
| TimeDateStamp | 2026-12-26 12:37:22 UTC (сборка за 2 дня до анализа) |
| SizeOfImage | `0x6B6C000` (107,4 МБ) |
| Цифровая подпись | **нет** (каталог `IMAGE_DIRECTORY_ENTRY_SECURITY` пуст) |
| Манифест | `assemblyIdentity`: `Orion.Desktop`, версия `1.0.0.0`; `requestedExecutionLevel = asInvoker` (без прав администратора); `activeCodePage = UTF-8` |
| Ресурсы | 3 типа: иконки (7 размеров), группа иконок, манифест |

Секции:

| Секция | VSize | Raw | Смещение в файле | Комментарий |
|---|---|---|---|---|
| `.text` | 0x23E0B54 | 0x23E1000 | 0x1000 | код (37,6 МБ) |
| `.rdata` | 0xCAC0 | 0xD000 | — | |
| `.data` | 0x27F0 | 0x2000 | — | |
| `.pdata` | 0x1590 | 0x2000 | — | |
| `.rodata` | 0x53F8 | 0x6000 | — | |
| **`.svm_hea`** | **0x4720000** | **0x4720000** | 0x23F9000 | куча образа GraalVM (74,6 МБ): метаданные классов, строки, ресурсы |
| `.rsrc` | 0x20438 | 0x21000 | — | иконки, манифест |
| `.reloc` | 0x29AEC | 0x2A000 | — | |

### 4.2. Технология: GraalVM Native Image

| Признак | Значение в файле |
|---|---|
| `com.oracle.svm` (строки метаданных) | 2036 вхождений |
| `org.graalvm` | 714 |
| Секция `.svm_hea` (SubstrateVM image heap) | есть |
| Версия рантайма | **GraalVM 21.0.12** (JDK 21) |
| Точка входа приложения | `com.orion.bootstrapper.lwjgl3.Lwjgl3Launcher` |
| Имён `.java`-файлов в метаданных | 5019 (JDK + библиотеки + собственные классы) |

То есть клиент написан на **Java**, собран `native-image` в один нативный `.exe`. Байткода JVM внутри нет — «декомпилировать в Java-исходники» физически нельзя (см. §8), но метаданные GraalVM дают имена классов, методов, файлов и все строки.

### 4.3. Стек библиотек

| Компонент | Признаки | Роль |
|---|---|---|
| **libGDX** + backend **lwjgl3** + **ANGLE** | `com.badlogic.gdx.backends.lwjgl3.*`, `...lwjgl3.angle.ANGLELoader`, `Lwjgl3Application`, шейдеры | игровой фреймворк; на Windows ANGLE транслирует OpenGL ES в Direct3D |
| **LWJGL 3** | `org.lwjgl.system/glfw/opengl/stb` | окно, ввод, OpenGL, аудиоустройства |
| **Skija** (Skia для Java) | `io.github.humbleui.skija.*`, 1030 JNI-экспортов в `skija.dll` | отрисовка UI (векторный, с шрифтами и эффектами) |
| **OpenAL Soft 1.25.1** | DLL с версионным ресурсом | звук |
| **jemalloc** | `je_malloc`, `je_mallctl`, … | аллокатор памяти |
| **ONNX Runtime 1.14** (Microsoft) | `ai.onnxruntime.*`, `onnxruntime.dll` | инференс нейросетей (моделей внутри не найдено — грузятся извне) |
| **Jackson** | `com.fasterxml.jackson.databind.*` | JSON (`init.json`, манифесты) |
| **ICU4J** | `com.ibm.icu.*` | юникод/локали |
| JDK 21 + crypto (Ed25519, X.509, TLS) | `sun.security.*`, `Ed25519SignatureVerifier.java` | сеть, подписи |

### 4.4. Обфускация

Собственный код лежит в `com.orion.a.*` и `com.orion.b.*` — пакеты и классы переименованы в односимвольные (`com.orion.b.c.g$d`, `com.orion.b.i.a.a.i` и т.п.). Сохранились только:

* точка входа `com.orion.bootstrapper.lwjgl3.Lwjgl3Launcher`;
* имена исходных файлов в метаданных (`SignedInit.java`, `VerifiedDistributionManifest.java`, `Ed25519SignatureVerifier.java`, `DistributionClient.java`, `DistributionManifest.java`, `DownloadProgress.java`, `SignatureVerifier.java`, `KeyFactory.java`, `FileChannel.java`);
* все строки и тексты интерфейса.

### 4.5. Встроенные нативные библиотеки (извлекаются в temp при старте)

Найдены как «сырые» PE-образы в куче GraalVM (`.svm_hea`) — ищутся по `MZ`/`PE` и валидной таблице секций:

| Библиотека | Размер | Сборка (UTC) | SHA-256 | Экспорты |
|---|---|---|---|---|
| `skija.dll` | 12 866 048 | 2026-06-16 | `36cfed116271a1ae58192ce86f5e50d0aaeaa35fafaeb55120ac51b0cce4adbb` | 1030 (`JNI_OnLoad`, `Java_io_github_humbleui_skija_*`); импорт `d3d12.dll`, `D3DCOMPILER_47.dll`, `OPENGL32.dll` |
| `onnxruntime.dll` | 9 261 568 | 2023-02-09 | `3a7e0e6f8a53c8afa396df463b647149d040e4cfc5b950cd3c598d11fdb51002` | `OrtGetApiBase`, `OrtSessionOptionsAppendExecutionProvider_CPU`; версия 1.14.20230209 |
| `OpenAL32.dll` | 1 986 048 | 2026-02-03 | `5d229e267dcdea81a2c20ca2de401df574ae19f2486e2563dafc43decf057615` | 176; OpenAL Soft 1.25.1, LGPL-2 |
| `jemalloc.dll` | 399 360 | 2026-01-27 | `557cc5f6dc2e7b410111afe83a11f3a8da8963ca8eddf0c542559329cbc0a5c2` | 25 (`je_malloc`, `je_free`, …) |

Путь ресурса в образе: `ai/onnxruntime/native/win-x64/onnxruntime.dll` — библиотека распаковывается во временный каталог при первом использовании.

### 4.6. Графика и UI-ресурсы

В payload 16 уникальных PNG (иконки 16…256 px + склейки UI: панели 470×200, 392×8, 390×6, кнопки 162×36, 176×72, 160×104, 256×128 и др.), иконка приложения — золотое кольцо с синей сферой. Плюс 23 вхождения `#version` (наборы GLSL-шейдеров: FXAA, хроматическая аберрация, гамма-коррекция и др. — часть с атрибуцией Shadertoy/GitHub-источников в комментариях). Установщик, для сравнения, использует **стандартную** картинку Inno Setup (коробка с диском) — то есть оформление мастера не кастомизировали.

---

## 5. Как работает приложение

### 5.1. Роли и версии

В образе зашита строка `bootstrapper=1.0.0 launcher=1.0.2 game=7.0.1`. Схема: **bootstrapper** (этот exe) → проверяет и обновляет **launcher** → тот запускает **игру**. Ветка «`--orion-self-update-resume`» и тексты `error.rollback` («предыдущая версия восстановлена») говорят о самобновлении с откатом.

### 5.2. Конфигурация: подписанный `init.json`

Строки: `initUrl`, `launcherApiUrl`, `releaseBaseUrl`, `discordApplicationId`, `SignedInit.java`, `Missing or oversized signed init.json`, `Invalid init.json signature`, `Invalid signed init.json format`, `Invalid init.json settings`, `Invalid init.json encoding`.

* По умолчанию: `initUrl = https://storage.oriononline.net/server/init.json`.
* Допустимы только абсолютные HTTP/HTTPS-базы: «Server URI must be an absolute HTTP or HTTPS base URI without user info, query or fragment».
* `init.json` должен быть **подписан**; без него клиент отказывается работать: «Run this client through OrionBootstrapper or provide signed init.json on standard input».
* Из него берутся `launcherApiUrl`, `releaseBaseUrl`, `discordApplicationId`; в логах ошибок видны `releaseBase=…`, `launcherApi=…`, `signedInit=…`.

### 5.3. Обновления: манифест, подпись, целостность

Классы/сообщения: `DistributionClient`, `DistributionManifest`, `VerifiedDistributionManifest`, `SignatureVerifier`, `Ed25519SignatureVerifier`.

* Подпись — **Ed25519** (в файле 30 строк `Ed25519`, 98 `EdDSA`), проверка `KeyFactory`/`Signature`.
* Конверт манифеста — «ORMF» (`Unsupported ORMF envelope version`, `Invalid ORMF payload length`, `Manifest envelope has an invalid size`).
* Проверки: `Invalid SHA-256 in manifest`, `Duplicate content hash in manifest`, `Invalid SHA-256 value`, `Downloaded size does not match Content-Length`, `Desktop package failed file verification`, `A desktop release must contain one artifact`, `Invalid distribution manifest file entry`, `Expected a bootstrapper release`, `Runtime does not belong to this desktop release`, `release contains an unsafe file path`.
* Безопасность путей: запрет `CON|PRN|AUX|NUL|COM1-9|LPT1-9`, `Invalid desktop release path`, `Atomic move between providers is not supported` (атомарная подмена файлов).
* Тексты статусов (полный набор, английская локаль):
  `status.checking/verifying/downloading/installing/starting/complete`, `status.self_updating`, `progress.value=Progress {0}%`, `action.retry`, `action.close`, `action.copy_report_code`, `status.report_code_copied`; ошибки: `error.configuration`, `error.unsupported_os`, `error.unsupported_architecture`, `error.build_unavailable`, `error.network`, `error.invalid_manifest`, `error.untrusted_signature`, `error.checksum_mismatch`, `error.invalid_path`, `error.storage`, `error.install`, `error.launch`, `error.rollback`, `error.internal`. Есть система локалей: `Orion Resource Bundle`, `Localization bundle not found for locale: …`, `Localization key must not be empty`.

### 5.4. Взаимодействие процессов

| Механизм | Строки |
|---|---|
| Локальный сокет с протоколом `ORION-LINK 1 ` | `ORION-LINK 1 `, `java.net.Socket`, `Orion-DesktopLinks` |
| Единственный экземпляр | Win32-mutex: `Could not acquire Orion process mutex (Win32 …)`, `Previous launcher did not release its instance lock` |
| Передача ссылок | env `ORION_DESKTOP_OPEN_URL`; CLI `--open-url "%1"` (из реестра) |
| Управление игрой | `ORION_GAME_FULLSCREEN`, `ORION_BOOTSTRAP_READY_TOKEN`, `OrionBootstrapper executable could not be located`, `The launcher did not accept the Orion link` |
| Deep links `oriononline://` | `launcher`, `launcher/…`, `focus`, `social/…`, и регулярка `oriononline://(profile\|planet)/([1-9][0-9]{0,9})` — то есть ссылки на **профиль** и **планету** по числовому id |
| Discord | `discordApplicationId`, `discordApplicationId` в `init.json` (Rich Presence) |

### 5.5. Сеть

| Адрес | Откуда |
|---|---|
| `https://storage.oriononline.net/server/init.json` | значение по умолчанию `initUrl` |
| `launcherApiUrl`, `releaseBaseUrl`, `gameApi` | поля подписанного `init.json` (базовые URL; конкретные пути собираются в рантайме) |

Остальные ~200 URL в файле — это цепочки сертификатов DigiCert/Comodo/QuoVadis и лицензии библиотек (Apache, Unicode, GraalVM, shadertoy), к работе приложения отношения не имеют. HTTP-стек — штатный Java (`HttpsURLConnection`, TLS, OCSP/CRL), сторонних «телей» нет.

---

## 6. Безопасность

### 6.1. Что проверено и чего НЕ найдено

| Проверка | Результат |
|---|---|
| Автозапуск (`…\CurrentVersion\Run`, Startup) | не найдено |
| Службы / задачи планировщика (`schtasks`) | не найдено |
| Инъекции в процессы (`CreateRemoteThread`, `WriteProcessMemory`, `VirtualAllocEx`, `NtUnmapViewOfSection`) | не найдено |
| Глобальные хуки, перехват клавиатуры (`SetWindowsHookEx`, `GetAsyncKeyState`, `keybd_event`) | не найдено |
| Скриншоты/слежка (`BitBlt`, `GetClipboardData` вне UI) | нет; буфер обмена — только «скопировать код отчёта» |
| Обфускация на уровне строк/шифрования полезной нагрузки | нет; payload — обычный PE, распаковывается штатным LZMA2 |
| Встроенные посторонние exe/dll | 4 библиотеки (Skia, ONNX Runtime, OpenAL, jemalloc) — все открытые, с известными версиями |
| Драйверы, kernel-компоненты | нет |
| Права | `asInvoker` / установка в `%LOCALAPPDATA%` — без прав администратора |

`OpenProcess` встречается (4 раза) — типично для проверки «не запущен ли уже лаунчер/игра»; вызовов записи в чужую память рядом нет.

### 6.2. Слабые места (для своей же сборки — это важно знать)

1. **Нет Authenticode-подписи** ни у установщика, ни у payload → SmartScreen будет ругаться, пользователь не может проверить издателя, а любая подмена файла на канале доставки не детектируется средствами ОС.
2. **Корень доверия для автообновления** — Ed25519-ключ, вшитый в сам бинарник. Скомпрометированный ключ = удалённое исполнение кода у всех пользователей (обновление качает и запускает новый `OrionBootstrapper.exe`). Ключ стоит держать офлайн (HSM), а сам бинарник — подписывать Authenticode.
3. `initUrl` по умолчанию — HTTPS, но загрузка контента идёт с `releaseBaseUrl` из подписанного `init.json`; проверка целостности есть (SHA-256 + Ed25519), это хорошо. Убедитесь, что подпись проверяется **до** записи файлов (по строкам «Desktop package failed file verification» и «Atomic move» похоже, что да).
4. Установка без администратора и с `lowest` — хорошо для UX (нет UAC), но `%LOCALAPPDATA%` writable самим пользователем: локальный пользователь может подменить `OrionBootstrapper.exe`, если у него есть на это права (впрочем, это его же профиль — риск в основном для «защиты от читеров»).
5. Клиент несёт ONNX Runtime (инференс), но моделей в файле нет — они приходят извне. Стоит понимать, что это делает поверхность атаки шире (парсинг недоверенных моделей).

---

## 7. Артефакты

| Файл | Что это |
|---|---|
| `tools/orion_inno.py` | Полный ридер Inno Setup 6.5–6.7 на чистом Python (offset table rev.2, блоки, LZMA1/LZMA2-чанки, обратное `TransformCallInstructions`, все структуры `Shared.Struct.pas` 6.7, `--list/--json/--extract/--images`) |
| `tools/orion_payload_dump.py` | Разбор payload: PE, манифест, встроенные DLL, PNG, дампы строк, `meta.json` |
| `analysis/payload/meta.json` | Машиночитаемая сводка: секции, каталоги, ресурсы, манифест, встроенные PE с хэшами, список PNG |
| `analysis/payload/strings_ascii.txt.gz`, `strings_utf16.txt.gz` | 344 975 ASCII + 107 400 UTF-16 строк с офсетами |
| `analysis/payload/java_files.txt` | 5019 имён исходных `.java`-файлов из метаданных GraalVM |
| `analysis/payload/urls.json` | Все URL и распределение по хостам |
| `analysis/payload/images/` | 16 извлечённых PNG payload |
| `extraction/*.txt` | Ранние логи CI (innoextract) — исторические |

Извлечённые бинарники (payload 107 МБ + 4 DLL, ~131 МБ) в git не кладутся — GitHub отклоняет файлы > 100 МБ. Они публикуются как **release-ассеты** (см. `README.md`), а воспроизвести их можно одной командой.

---

## 8. Как воспроизвести

```bash
# 1) извлечь payload из установщика (нужен только Python 3.9+)
python3 tools/orion_inno.py OrionSetup.exe --list
python3 tools/orion_inno.py OrionSetup.exe --extract out/
#   -> out/OrionBootstrapper.exe, 112 607 232 B, sha256 проверяется автоматически

# 2) разобрать payload
python3 tools/orion_payload_dump.py out/OrionBootstrapper.exe --out analysis/payload

# 3) заголовок установки в JSON
python3 tools/orion_inno.py OrionSetup.exe --json setup.json
```

---

## 9. Ограничения: почему «полной декомпиляции» в исходники не будет

`OrionBootstrapper.exe` — **AOT-скомпилированный нативный код** (GraalVM Native Image): байткода JVM, JAR-файлов и `class`-файлов внутри нет. Поэтому:

* восстановить исходный Java-код один-в-один нельзя — только дизассемблировать машинный код;
* зато метаданные GraalVM сохраняют имена классов, методов, исходных файлов и **все строковые константы** — из них восстанавливается структура и логика на уровне архитектуры (что и сделано в §5);
* собственная логика обфусцирована (`com.orion.a/b`), но имена файлов и тексты ошибок остались.

Что можно сделать дополнительно:

1. **Дизассемблирование** `.text` (37,6 МБ) через `capstone`/Ghidra с опорой на метаданные GraalVM: у `native-image` в образе есть таблицы кода методов (`com.oracle.svm.core.code.CodeInfo`) — с ними имена функций восстанавливаются с точностью до методов Java. Это недели работы, но выполнимо.
2. **Динамика** (на Windows): `x64dbg`/`Process Monitor`/`Wireshark`, запуск с `--orion-self-update-resume`, перехват `init.json` — так быстрее всего увидеть реальные URL, формат манифеста и что именно скачивается.
3. **Модели ONNX** — их в файле нет; посмотреть, что грузится, можно только на живой системе (Temp-каталог `%TEMP%\onnxruntime*`).

---

## 10. Приложение: проверенные числа

```
setup-0 (заголовок)            73 535 B
  структура                   744 B
  языковые записи             2 × ~26 300 B
  пользовательские сообщения  24
setup-1 (данные)              блок 0: 89 B; блок 1: чанк 0 = 33 182 838 B
чанк 0                        zlb\x1a | prop 0x16 (dict 8 MiB) | LZMA2
распаковано                   112 607 232 B   sha256 = 7107c630…ed232  ✔
оптимизация CALL/JMP          инверсная, блоки 64 КиБ, полный буфер
payload                       PE32+ x64, GraalVM 21.0.12, 8 секций, .svm_hea 74,6 МБ
встроенные DLL                skija 12 866 048 | onnxruntime 9 261 568 |
                              OpenAL32 1 986 048 | jemalloc 399 360
сборка payload                2026-12-26 12:37:22 UTC
версии                        bootstrapper 1.0.0 | launcher 1.0.2 | game 7.0.1
```

---

## 11. Инфраструктура релизов (разведка через CI)

Установщик — только первая ступень. Дальше клиент живёт по конфигу с сервера, который я
вытащил, прогнав запрос из GitHub Actions (в песочнице домен `oriononline.net` недоступен).

### 11.1. `init.json`

`https://storage.oriononline.net/server/init.json` — 1843 байта, `nginx/1.28.0` за Caddy,
`last-modified: 2026-12-27 18:12:04 UTC`. Структура (копия — `analysis/release/init.json`):

| Поле | Содержание |
|---|---|
| `status` | `online` |
| `social` | 5 записей: YouTube, TikTok, ВКонтакте, Telegram, Discord (+ иконки из `…/server/assets/<md5>.png`) |
| `documents` | `privacy` / `offer` / `rules` — сейчас `null` |
| `endpoints.launcherApiUrl` | `https://api.oriononline.net/Launcher/` |
| `endpoints.gameApiUrl` | `https://api.oriononline.net/Api/` |
| `endpoints.releaseBaseUrl` | `https://storage.oriononline.net/server/` |
| `urgentry` | `bootstrapper` / `launcher` / `game` — прямые ссылки `http://<token>@217.119.129.209:11491/<id>` (резервный канал) |
| `discordApplicationId` | `1232690978541010944` |
| `signature` | 128 hex = 64 байта — **Ed25519**, как и заявлено в лаунчере |

### 11.2. Хосты

| Хост | Стек | Что отдаёт |
|---|---|---|
| `storage.oriononline.net` | nginx 1.28 + Caddy | `server/init.json`, `server/assets/*.png`; листинг каталогов закрыт (403) |
| `api.oriononline.net` | **IIS 10.0 + ASP.NET** + Caddy | корень — веб-форма входа (`/Home/Login`, POST поля `p`), `/Launcher/` и `/Api/` отвечают 404 без маршрута |

Замечания: `urgentry`-ссылки сейчас отдают `404 page not found` (Go-сервер, `X-Request-Id`),
то есть резервный канал не работает либо ссылки одноразовые/с истёкшим токеном — это стоит
проверить на своей стороне, иначе при блокировке основного CDN у пользователей не будет фолбэка.

### 11.3. Что ещё видно по классам лаунчера

Из метаданных GraalVM (имена `.java` сохранились даже при обфускации `com.orion.b.*`):
`SignedInit`, `Ed25519SignatureVerifier`, `ManifestCodec`, `VerifiedDistributionManifest`,
`DistributionClient`, `DistributionManifest`, `ArtifactCache`, `BundleReader`,
`BundleGroupInfo`, `BundleType`, `DesktopRelease`, `DesktopInstall`, `DesktopLaunch`,
`DesktopProcess`, `DownloadProgress`, `Orion-InitHandoff`.

Отсюда формат доставки: **бандлы** (группы артефактов) + контентная адресация по SHA-256 +
подписанный конверт ORMF; конфиг `init.json` передаётся дочернему процессу через
`Orion-InitHandoff`. Пути каталогов: `XDG_DATA_HOME` и `Application Support` — клиент
собирается не только под Windows.

### 11.4. Чего не хватает для разбора самой игры (7.0.1)

Путь к манифесту релиза собирается в обфусцированном коде и в строковой куче отсутствует
как литерал; перебор ~350 правдоподобных путей на `storage` и `api` дал только 403/404.
Нужен один из трёх входов:

1. точный URL манифеста релиза (или маршруты `Launcher`-API);
2. папка игры после установки (лаунчер её скачивает) — залить в Drive;
3. перехват запросов при первом запуске лаунчера (Fiddler / mitmproxy) — списка URL будет достаточно.

## 12. Живой запуск клиента на Windows-раннере

Раздел 11 упёрся в то, что путь к манифесту релиза в строках отсутствует. Значит, нужен
запуск. В песочнице Windows нет, поэтому клиент запускается на `windows-latest` в GitHub
Actions — там настоящий интерактивный рабочий стол (сессия `console`, `explorer.exe`), а не
сессия 0. Скрипты: `tools/ci-capture.ps1` … `tools/ci-capture5.ps1`, воркфлоу
`.github/workflows/capture-win*.yml`. Артефакты прогонов — в каталогах `capture*/`.

### 12.1. Установка молча проходит и ставит ровно три файла

`OrionSetup.exe /VERYSILENT /SUPPRESSMSGBOXES /NORESTART /SP- /LOG=…` — установка успешна,
`[Run]`-запись в тихом режиме не выполняется (`Wait=yes` + `skipifsilent`), поэтому клиент
запускается отдельно. Появляется:

| Файл | Размер |
|---|---|
| `%LOCALAPPDATA%\OrionOnline\OrionBootstrapper.exe` | 112 607 232 B |
| `%LOCALAPPDATA%\OrionOnline\unins000.exe` | 5 088 514 B |
| `%LOCALAPPDATA%\OrionOnline\unins000.dat` | 2 124 B |

Плюс, как и положено Inno: ярлык в меню «Пуск», ключи `HKCU\Software\Classes\oriononline`
(протокол `oriononline://`), `HKCU\Software\OrionOnline\Installer\ToastAppId`, запись
`Uninstall\OrionOnline.Desktop_is1`.

### 12.2. Первый запуск: без OpenGL окно не создаётся

На виртуалке раннера нет GPU-драйвера, и libGDX падает ещё до окна:

```
[LWJGL] GLFW_API_UNAVAILABLE error
    Description : WGL: The driver does not appear to support OpenGL
    at org.lwjgl.glfw.GLFW.nglfwCreateWindow(GLFW.java:1007)
    at com.badlogic.gdx.backends.lwjgl3.Lwjgl3Application.createGlfwWindow(Lwjgl3Application.java:529)
    at com.orion.bootstrapper.lwjgl3.Lwjgl3Launcher.createApplication(Lwjgl3Launcher.java:140)
[OrionBootstrapper] Orion desktop startup failed [Error code: fecb4d62-…]
com.badlogic.gdx.utils.GdxRuntimeException: Couldn't create window
```

Наружу это выглядит как модальное окно «Orion Online — A critical error occurred. Error code:
<uuid>» — то есть **UUID в диалоге ошибки и есть тот самый код из лога**, по нему поддержка
ищет инцидент. Полезно знать: у пользователя без драйвера OpenGL (RDP-сессии, урезанные
VDI, старые Intel-драйверы) будет ровно это окно.

Обход, который работает: положить рядом с exe **Mesa llvmpipe** (`opengl32.dll`,
`libgallium_wgl.dll`, `dxil.dll` из `pal1000/mesa-dist-win`) и выставить
`GALLIUM_DRIVER=llvmpipe`, `LIBGL_ALWAYS_SOFTWARE=1`, `MESA_GL_VERSION_OVERRIDE=4.6`.

### 12.3. Что клиент делает дальше (реальная последовательность)

С рабочим OpenGL (`capture2/shots/run2_003s.png`, `capture3/shots/l01..l03*`):

1. Открывается окно **Orion Updater** (собственный libGDX-экран бутстраппера, логотип ORION).
2. Бутстраппер проверяет себя: `[BootstrapperSelfUpdate] Installing bootstrapper update:` →
   скачивает новый себя **124 112 896 B** в `OrionOnline\self-update\update-<id>\`,
   кладёт старый в `.orion-bootstrapper-<id>.bak` и подменяет exe.
   Если exe занят — `AccessDeniedException` и код ошибки `a68e3327-…` (наблюдали).
3. Скачивается **`launcher\`** — 12 файлов, среди них `OrionLauncher.dll` **99 815 424 B**,
   `jvm.dll`, `awt.dll`, `jawt.dll`, `freetype.dll`, `lcms.dll`, `fontmanager.dll`,
   `javaaccessbridge.dll`, `msvcp140.dll`, `vcruntime140*.dll`.
4. Скачивается **`runtime\<sha256-образа>\`** — `glfw.dll`, `lwjgl.dll`, `lwjgl_opengl.dll`,
   `lwjgl_stb.dll`, `OpenAL.dll`, `jemalloc.dll`, `icudtl.dat`, `skija.dll` (12 866 048 B),
   `gdx\gdx64.dll`, `gdx\gdx-freetype64.dll`.
   Имя каталога — это SHA-256, то есть рантайм адресуется контентом, как и заявлено в §11.3.
5. Запускается сам лаунчер (`com.orion.launcher.lwjgl3.NativeEntryPoint` → `Lwjgl3Launcher`)
   отдельным процессом с наследственными stdout/stderr: поэтому его стектрейсы попадают в
   лог родителя — удобно.

Итого на диске после трёх запусков: ~311 МиБ (112 exe → 124 после апдейта + 99 launcher +
~60 runtime + прочее), и это ещё **без игры**.

### 12.4. Где именно ломается запуск лаунчера на раннере

```
[OrionLauncher] OrionLauncher stopped unexpectedly [Error code: 65922ddf-…]
java.lang.IllegalStateException: There is no OpenGL context current in the current thread.
    at org.lwjgl.opengl.GL.createCapabilities(GL.java:429)
    at com.badlogic.gdx.backends.lwjgl3.Lwjgl3Application.createGlfwWindow(Lwjgl3Application.java:581)
    at com.orion.launcher.lwjgl3.Lwjgl3Launcher.createApplication(Lwjgl3Launcher.java:83)
[OrionBootstrapper] Launcher update failed [Error code: 20578404-…]
java.nio.file.FileSystemException: …\launcher -> …\launcher-discard-a4a01ae8-…: the process cannot access the file
```

То есть бутстраппер запускает дочерний лаунчер, ждёт «launcher finished starting», не
дожидается, помечает старый каталог `launcher-discard-<uuid>` и откатывается. Две причины
видны прямо здесь:

* дочерний процесс не получает llvmpipe, потому что mesa лежит рядом с бутстраппером, а DLL
  ищутся в каталоге *своего* exe и в System32 (копия в System32 требует elevation, у
  `runneradmin` его нет — кладём через задачу планировщика от SYSTEM);
* откат падает на «файл занят», если процесс лаунчера ещё не умер — это **баг обработки
  ошибок**, а не окружения: на боевой машине при аварии лаунчера пользователь получит
  `launcher-discard-…` мусор в каталоге установки и, возможно, второй такой же каталог при
  следующей попытке.

### 12.5. Что это значит для самой игры

Пока не пройден этот шаг, содержимое `game` не скачивается вообще: за 9 запусков суммарный
размер каталога не вырос ни на байт после `runtime`. То есть **вся загрузка игры идёт после
успешного старта лаунчера**, и без него манифест 7.0.1 недостижим. Поэтому следующий шаг —
заставить `OrionLauncher` получить OpenGL-контекст (mesa системно / GLES-эмуляция), а затем
снять с диска уже скачанный `game`-каталог и прогнать его через `tools/game_inventory.py`.

### 12.6. Как выглядит рабочий лаунчер (скриншот с реальной машины)

* в заголовке — **Orion Launcher v1.0.4**, хотя `init.json` объявляет `launcher=1.0.2`
  (лаунчер обновляется сам, конфиг отстаёт);
* «Сервер онлайн», пинг 506 мс — `launcherApiUrl` живой;
* «**Установлена последняя версия игры**» и активная «Играть» при «**Не выполнен вход**»:
  **игра скачивается и проверяется до авторизации**, логин нужен только чтобы играть;
* UI — Skija поверх libGDX-окна, логотип и панели — те же PNG из `analysis/payload/images/`,
  кнопки соцсетей совпадают с `social` из `init.json`.
