# capture-install.ps1 — снимок того, что лаунчер Orion скачивает на диск
#
# Зачем: установщик ставит только загрузчик (107 МБ). Сама игра (7.0.1) приходит
# с сервера релизов при первом запуске. Этот скрипт делает снимок «до», просит
# запустить игру, потом делает снимок «после» и упаковывает изменившееся в zip.
#
# Запуск (PowerShell, обычные права):
#   powershell -ExecutionPolicy Bypass -File capture-install.ps1
#
# Результат: %USERPROFILE%\Desktop\Orion-capture.zip + Orion-capture-report.txt

$ErrorActionPreference = 'Stop'
$roots = @(
    "$env:LOCALAPPDATA\OrionOnline",
    "$env:LOCALAPPDATA\Orion",
    "$env:LOCALAPPDATA\Programs\OrionOnline",
    "$env:APPDATA\OrionOnline",
    "$env:APPDATA\Orion",
    "$env:PROGRAMDATA\OrionOnline",
    "$env:USERPROFILE\Documents\OrionOnline",
    "$env:USERPROFILE\Saved Games\OrionOnline"
)

function Snapshot {
    $map = @{}
    foreach ($root in $roots) {
        if (-not (Test-Path -LiteralPath $root)) { continue }
        Get-ChildItem -LiteralPath $root -Recurse -File -ErrorAction SilentlyContinue | ForEach-Object {
            $map[$_.FullName] = $_.Length
        }
    }
    return $map
}

Write-Host "Снимок «до» ..."
$before = Snapshot
Write-Host ("  найдено файлов: {0}" -f $before.Count)

Write-Host ""
Write-Host "Теперь запусти игру: ярлык «Orion Online» (или %LOCALAPPDATA%\OrionOnline\OrionBootstrapper.exe),"
Write-Host "войди в аккаунт и дождись, пока лаунчер скачает игру (кнопка Play станет активной)."
Write-Host "Игру можно не запускать — достаточно, чтобы она скачалась."
Write-Host ""
Read-Host "Когда всё скачалось — закрой лаунчер и нажми Enter"

Write-Host "Снимок «после» ..."
$after = Snapshot
Write-Host ("  найдено файлов: {0}" -f $after.Count)

$new = $after.Keys | Where-Object { -not $before.ContainsKey($_) -or $before[$_] -ne $after[$_] }
$report = "$env:USERPROFILE\Desktop\Orion-capture-report.txt"
$lines = @()
$lines += "Orion capture report — $(Get-Date -Format o)"
$lines += ""
$lines += "Roots:"
foreach ($root in $roots) {
    if (Test-Path -LiteralPath $root) {
        $files = Get-ChildItem -LiteralPath $root -Recurse -File -ErrorAction SilentlyContinue
        $size = ($files | Measure-Object -Property Length -Sum).Sum
        $lines += ("  {0}  ->  {1} files, {2:N1} MiB" -f $root, $files.Count, ($size / 1MB))
    }
}
$lines += ""
$lines += "New or changed files: $($new.Count)"
$lines += ($new | Sort-Object | Select-Object -First 500)
$lines | Set-Content -LiteralPath $report -Encoding UTF8
Write-Host "Отчёт: $report"

$zip = "$env:USERPROFILE\Desktop\Orion-capture.zip"
if (Test-Path -LiteralPath $zip) { Remove-Item -LiteralPath $zip -Force }
$toZip = $roots | Where-Object { Test-Path -LiteralPath $_ }
if ($toZip.Count -eq 0) {
    Write-Host "Нечего упаковывать: каталоги не найдены."
    return
}
Write-Host "Упаковка в $zip ..."
Compress-Archive -Path $toZip -DestinationPath $zip -CompressionLevel Optimal
$size = (Get-Item -LiteralPath $zip).Length
Write-Host ("Готово: {0} ({1:N1} MiB). Загрузи этот zip на Google Drive." -f $zip, ($size / 1MB))
