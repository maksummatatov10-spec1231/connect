# Installed game — inventory

* files: **3**
* total size: **112.2 MiB**

## By kind

| kind | files | size |
|---|---|---|
| PE | 2 | 112.25 MiB |
| BIN | 1 | 0.00 MiB |

## By extension (top 25 by size)

| ext | size |
|---|---|
| `.exe` | 112.25 MiB |
| `.dat` | 0.00 MiB |

## 30 largest files

| size | path |
|---|---|
| 107.39 MiB | `OrionOnline/OrionBootstrapper.exe` |
| 4.85 MiB | `OrionOnline/unins000.exe` |
| 0.00 MiB | `OrionOnline/unins000.dat` |

## Framework fingerprints (raw byte counts across the tree)

| framework | hits |
|---|---|

## Executables

* `work/game/OrionOnline/OrionBootstrapper.exe` — 0x8664, signed=False, dotnet=False, dll=`OrionBootstrapper.exe`, exports=54
* `work/game/OrionOnline/unins000.exe` — 0x14c, signed=False, dotnet=False, dll=`SetupCustomStyle.e32`, exports=2
  * version: {'FileDescription': 'Setup/Uninstall', 'FileVersion': '51.1054.0.0', 'CompanyName': '                                                            ', 'ProductName': 'Orion Online                                                '}

## Замечание по этому прогону

В `OrionOnline.zip` лежит **только то, что создал установщик**: сам загрузчик
(`OrionBootstrapper.exe`, sha256 `7107c630…ed232` — совпадает с payload из
`OrionSetup.exe`), деинсталлятор Inno `unins000.exe` (+ `unins000.dat`).
Файлов игры (7.0.1) нет — лаунчер ещё не скачивал сборку. Нужен повторный дамп
после первого запуска: `tools/capture-install.ps1`.
