# Аудит APK

- Файл: `download.apk`
- Размер: 64 707 439 байт
- SHA-256: `a4b543e6c137dd599dfc512fde9642fdac0c47906c764420c59fe803a06b2a75`
- MD5: `81bb79f8bcc13df59ad48ae23d4d3050`
- Package: `com.anthropic.claude`  Версия: 1.261124.19 (26112419)
- minSdk 32 / targetSdk 37 / maxSdk None
- Split: None

## Архив
- Записей: 1241  распакованный объём 67 151 360 байт
- DEX: classes.dex, classes2.dex, classes3.dex, classes4.dex, classes5.dex, classes6.dex
- ABI: — (нет нативных библиотек)

## Подпись
- Схемы: {'v1': False, 'v2': True, 'v3': True}
- Отпечатки сертификатов:
  - v2: Common Name: Android, Organizational Unit: Android, Organization: Google Inc., Locality: Mountain View, State/Province: California, Country: US | sha256 `305a1e8a432e5ec0c612b2465359c3b88e3c95d6253599ac6088562b818b64a0` | self-signed=True
  - v3: Common Name: Android, Organizational Unit: Android, Organization: Google Inc., Locality: Mountain View, State/Province: California, Country: US | sha256 `305a1e8a432e5ec0c612b2465359c3b88e3c95d6253599ac6088562b818b64a0` | self-signed=True

## Разрешения

- `android.permission.ACCESS_COARSE_LOCATION`
- `android.permission.ACCESS_FINE_LOCATION`
- `android.permission.ACCESS_NETWORK_STATE`
- `android.permission.CHANGE_NETWORK_STATE`
- `android.permission.DETECT_SCREEN_CAPTURE`
- `android.permission.FOREGROUND_SERVICE`
- `android.permission.FOREGROUND_SERVICE_MEDIA_PLAYBACK`
- `android.permission.FOREGROUND_SERVICE_MICROPHONE`
- `android.permission.HIDE_OVERLAY_WINDOWS`
- `android.permission.INTERNET`
- `android.permission.MODIFY_AUDIO_SETTINGS`
- `android.permission.POST_NOTIFICATIONS`
- `android.permission.READ_CALENDAR`
- `android.permission.RECEIVE_BOOT_COMPLETED`
- `android.permission.RECORD_AUDIO`
- `android.permission.USE_BIOMETRIC`
- `android.permission.VIBRATE`
- `android.permission.WAKE_LOCK`
- `android.permission.WRITE_CALENDAR`
- `android.permission.WRITE_EXTERNAL_STORAGE`
- `android.permission.health.READ_ACTIVE_CALORIES_BURNED`
- `android.permission.health.READ_BASAL_BODY_TEMPERATURE`
- `android.permission.health.READ_BASAL_METABOLIC_RATE`
- `android.permission.health.READ_BLOOD_GLUCOSE`
- `android.permission.health.READ_BLOOD_PRESSURE`
- `android.permission.health.READ_BODY_FAT`
- `android.permission.health.READ_BODY_TEMPERATURE`
- `android.permission.health.READ_BODY_WATER_MASS`
- `android.permission.health.READ_BONE_MASS`
- `android.permission.health.READ_CERVICAL_MUCUS`
- `android.permission.health.READ_CYCLING_PEDALING_CADENCE`
- `android.permission.health.READ_DISTANCE`
- `android.permission.health.READ_ELEVATION_GAINED`
- `android.permission.health.READ_EXERCISE`
- `android.permission.health.READ_FLOORS_CLIMBED`
- `android.permission.health.READ_HEALTH_DATA_HISTORY`
- `android.permission.health.READ_HEART_RATE`
- `android.permission.health.READ_HEART_RATE_VARIABILITY`
- `android.permission.health.READ_HEIGHT`
- `android.permission.health.READ_HYDRATION`
- `android.permission.health.READ_INTERMENSTRUAL_BLEEDING`
- `android.permission.health.READ_LEAN_BODY_MASS`
- `android.permission.health.READ_MENSTRUATION`
- `android.permission.health.READ_MINDFULNESS`
- `android.permission.health.READ_NUTRITION`
- `android.permission.health.READ_OVULATION_TEST`
- `android.permission.health.READ_OXYGEN_SATURATION`
- `android.permission.health.READ_PLANNED_EXERCISE`
- `android.permission.health.READ_POWER`
- `android.permission.health.READ_RESPIRATORY_RATE`
- `android.permission.health.READ_RESTING_HEART_RATE`
- `android.permission.health.READ_SEXUAL_ACTIVITY`
- `android.permission.health.READ_SKIN_TEMPERATURE`
- `android.permission.health.READ_SLEEP`
- `android.permission.health.READ_SPEED`
- `android.permission.health.READ_STEPS`
- `android.permission.health.READ_STEPS_CADENCE`
- `android.permission.health.READ_TOTAL_CALORIES_BURNED`
- `android.permission.health.READ_VO2_MAX`
- `android.permission.health.READ_WEIGHT`
- `android.permission.health.READ_WHEELCHAIR_PUSHES`
- `com.android.alarm.permission.SET_ALARM`
- `com.android.vending.BILLING`
- `com.anthropic.claude.DYNAMIC_RECEIVER_NOT_EXPORTED_PERMISSION`
- `com.google.android.c2dm.permission.RECEIVE`
- `com.google.android.finsky.permission.BIND_GET_INSTALL_REFERRER_SERVICE`

## Компоненты

- activities: 26
- services: 23
- receivers: 19
- providers: 9

## Хосты в DEX (топ)

- claude.ai ×10
- github.com ×9
- www.google.com ×9
- developer.android.com ×8
- www.anthropic.com ×8
- example.com ×8
- cdn.jsdelivr.net ×8
- example.org ×7
- officeproxy.local ×7
- assets.claude.ai ×6
- privacy.claude.com ×5
- www.w3.org ×5
- issuetracker.google.com ×4
- api.anthropic.com ×4
- privacy.anthropic.com ×4
- support.claude.com ×4
- firebase.google.com ×3
- claude.com ×3
- docs.google.com ×3
- code.claude.com ×3
- mcp.example.com ×3
- picsum.photos ×3
- xml.org ×3
- support.google.com ×3
- goo.gle ×2

## Индикаторы в DEX

- xposed ×4
- getDeviceId ×3
- PackageInstaller ×1
- PathClassLoader ×1

## Выводы

- DEX содержит PackageInstaller — приложение умеет ставить другие APK.
