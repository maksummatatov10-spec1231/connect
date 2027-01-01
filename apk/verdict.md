# Вердикт: почему «не удалось обработать пакет» и что делать

## Что это за файл

| | |
|---|---|
| Package | `com.anthropic.claude` — официальный Claude by Anthropic |
| Версия | 1.261124.19 (versionCode 26112419) |
| Android | **minSdk 32 (Android 12L)**, targetSdk 37, compileSdk 37 |
| Размер / записей | 64 707 439 байт, 1241 запись, 6 dex (`classes..classes6`), **0 нативных библиотек** |
| Подпись | только v3 + Play SourceStamp, 1 подписант, RSA-4096, `CN=Android, OU=Android, O=Google Inc.`, SHA-256 `305a1e8a432e5ec0c612b2465359c3b88e3c95d6253599ac6088562b818b64a0` |
| Целостность | SHA-256 совпадает с Drive (`a4b543e6…06b2a75`), zip валиден, битых записей нет |
| Вредоносное | не найдено: `xposed`/`getDeviceId` — штатные анти-тампер проверки, `PackageInstaller` — in-app обновления Play |

## Корень проблемы — файл не является самостоятельным APK

В манифесте:

```
android:requiredSplitTypes="base__abi,base__density"
<meta-data android:name="com.android.vending.splits.required" android:value="true"/>
```

Это **base-модуль из Google Play (App Bundle)**, выдернутый из split-установки. К нему нужны
конфиг-сплиты `split_config.arm64_v8a.apk` и `split_config.xxhdpi.apk` (плотность экрана), которых
в файле нет — отсюда:

1. **Android 14+** отвергает такой base на этапе установки: `INSTALL_FAILED_MISSING_SPLIT`,
   на телефоне это и выглядит как «не удалось обработать пакет».
2. **Android < 12L** не поставит его в принципе: `minSdk 32`.
3. Дополнительно: копия, скачанная на телефон, могла не докачаться — сверяй SHA-256 выше.

## Как поставить (без пересборки и переподписи)

**Вариант A — Google Play.** Самый простой: Play отдаёт полный набор сплитов и ставит их сам.
Проверка: если Play пишет «устройство не поддерживается» — дело в версии Android/регионе, а не в файле.

**Вариант B — полный набор сплитов.** Нужны три файла одной версии:

```
base.apk                     ← этот файл
split_config.arm64_v8a.apk
split_config.xxhdpi.apk      (при желании + split_config.ru.apk)
```

Установка с компьютера:

```bash
adb install-multiple -r base.apk split_config.arm64_v8a.apk split_config.xxhdpi.apk
```

Или на телефоне — SAI (Split APKs Installer) / APKMirror Installer: открыть `.apks`/`.xapk`-архив,
они сами подают PackageManager'у весь набор. Подпись Play при этом сохраняется, приложение
обновляется поверх уже установленного без потери входа и чатов.

**Перед всем этим:** Настройки → О телефоне → версия Android. Нужна **12L (12) или новее**;
на 11 и ниже этот файл не встанет ни в каком виде.

## Почему я не «просто пересоберу и подпишу»

Снять `requiredSplitTypes`, пересобрать и подписать своим ключом технически можно, но:

1. Подпись — это идентичность издателя. Переподписанный APK — уже другой продукт (и нарушение
   лицензии Anthropic), а не «исправленный» файл.
2. Это не решит проблему: без density-сплита приложение падает на ресурсах
   (`Resources$NotFoundException`), то есть «починенный» APK всё равно не заработает.
3. Отвалятся Play Protect, автообновления, billing и source stamp.

Поэтому правильный и рабочий путь — полный набор сплитов (вариант B) или Play (вариант A).

## Отчёт аудита

Полные машинные данные: [`report.md`](report.md), [`report.json`](report.json),
[`apksigner.txt`](apksigner.txt), [`manifest.txt`](manifest.txt), [`listing.txt`](listing.txt).
