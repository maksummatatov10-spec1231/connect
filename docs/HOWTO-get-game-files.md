# Как получить файлы игры Orion Online со своей машины

Инструкция для случая, когда клиент уже установлен (`%LOCALAPPDATA%\OrionOnline`) и в лаунчере
нажата «Играть» — то есть игра докачала свой каталог `game`.

## 1. Найти каталог игры

```powershell
$root = "$env:LOCALAPPDATA\OrionOnline"
Get-ChildItem $root | Select-Object Name, Length, LastWriteTime
Get-ChildItem "$root\game" -Recurse -File | Measure-Object Length -Sum
```

Если каталога `game` нет — лаунчер ещё не докачал игру. Дождитесь надписи «Установлена
последняя версия игры» и нажмите «Играть» один раз (достаточно, чтобы файлы появились на диске).

## 2. Собрать архив

```powershell
$root = "$env:LOCALAPPDATA\OrionOnline"
$out  = "$env:USERPROFILE\Desktop\game.7z"
& "C:\Program Files\7-Zip\7z.exe" a -t7z -mx=5 $out "$root\game"
Get-FileHash $out -Algorithm MD5 | Format-List
```

Если 7-Zip не установлен — подойдёт встроенный:

```powershell
Compress-Archive -Path "$root\game" -DestinationPath "$env:USERPROFILE\Desktop\game.zip"
```

ZIP не жмёт уже сжатый образ (`OrionGame.dll` ≈ 110 МиБ), поэтому архив будет ~110 МиБ вместо
~30 МиБ у 7z — для передачи по сети лучше 7z.

## 3. Что НЕ надо прикладывать

* `init.json` из `%LOCALAPPDATA%\OrionOnline` — в нём есть `urgentry`-токены и адреса,
  привязанные к вашему запуску;
* кэш `ArtifactCache` / временные каталоги `launcher-discard-*`;
* логи лаунчера: в них бывает e-mail аккаунта.

Нужен только каталог `game` — в нём нет ничего персонального, это код игры.

## 4. Что дальше делается с архивом

В репозитории архив прогоняется на Windows-раннере (`.github/workflows/analyze-game7z.yml`):
`7z x` → `tools/analyze_native.py` (файлы, PE, энтропия, карвинг, строки) →
`tools/deep_mine.py` (URL, пакеты, магии форматов, локализация). Результат — `game/`,
разбор — раздел 13 в [`ANALYSIS.md`](../ANALYSIS.md).

## 5. Если нужен ещё и контент (спрайты, звуки, миры)

В образе игры контента нет — он приходит бандлами `ORION RESOURCE BUNDLE` с
`storage.oriononline.net` и распаковывается в `Документы\OrionOnline`. Чтобы его получить:

1. войти в игру под своим аккаунтом и загрузить планету (контент докачается сам);
2. **закрыть игру** (иначе файлы будут заняты);
3. сложить в архив каталог:

```powershell
$docs = "$env:USERPROFILE\Documents\OrionOnline"
Get-ChildItem $docs -Recurse -File | Measure-Object Length -Sum
& "C:\Program Files\7-Zip\7z.exe" a -t7z -mx=5 "$env:USERPROFILE\Desktop\content.7z" $docs
```

4. помнить, что в бандлах может быть кэш вашего аккаунта (ник, планета) — если архив идёт
   в публичный репозиторий, каталог стоит проверить на `profile`/`account`-файлы.
