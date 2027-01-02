# ci-capture.ps1 — ставит Orion Online на windows-latest раннере, запускает
# лаунчер, снимает скриншоты и дамп дерева файлов, чтобы забрать то, что он
# скачивает. У раннера GitHub есть интерактивный десктоп (сессия "console"),
# поэтому GUI-приложение реально работает и видно на скриншотах.
#
# Параметры:
#   -Minutes   сколько наблюдать после запуска (по умолчанию 10)
#   -Clicks    список "x,y:delay" — куда кликать по ходу наблюдения
#   -OutDir    куда складывать скриншоты и отчёты

param(
    [int]$Minutes = 10,
    [string[]]$Clicks = @(),
    [string]$OutDir = "capture"
)

# пустые элементы (например, "" из разбора строки) ломают разбор координат
$Clicks = @($Clicks | Where-Object { $_ -match '^\s*\d+\s*,\s*\d+' })

$ErrorActionPreference = 'Continue'
$ProgressPreference = 'SilentlyContinue'

New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
New-Item -ItemType Directory -Force -Path "$OutDir\shots" | Out-Null

Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
Add-Type @"
using System;
using System.Runtime.InteropServices;
public class Win32 {
    [DllImport("user32.dll")] public static extern bool SetCursorPos(int x, int y);
    [DllImport("user32.dll")] public static extern void mouse_event(uint flags, uint dx, uint dy, uint data, UIntPtr extra);
    [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);
    public const uint LEFTDOWN = 0x0002;
    public const uint LEFTUP = 0x0004;
}
"@

function Save-Shot([string]$name) {
    $bounds = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds
    $bmp = New-Object System.Drawing.Bitmap $bounds.Width, $bounds.Height
    $gfx = [System.Drawing.Graphics]::FromImage($bmp)
    try {
        $gfx.CopyFromScreen($bounds.Location, [System.Drawing.Point]::Empty, $bounds.Size)
        $bmp.Save((Join-Path $OutDir "shots\$name.png"), [System.Drawing.Imaging.ImageFormat]::Png)
    } catch {
        Write-Host "screenshot failed: $_"
    } finally {
        $gfx.Dispose(); $bmp.Dispose()
    }
}

function Get-Tree([string]$root) {
    if (-not (Test-Path -LiteralPath $root)) { return @() }
    Get-ChildItem -LiteralPath $root -Recurse -File -ErrorAction SilentlyContinue |
        ForEach-Object { [pscustomobject]@{ Path = $_.FullName; Size = $_.Length; Modified = $_.LastWriteTimeUtc } }
}

function Click-At([int]$x, [int]$y) {
    [Win32]::SetCursorPos($x, $y) | Out-Null
    Start-Sleep -Milliseconds 200
    [Win32]::mouse_event([Win32]::LEFTDOWN, 0, 0, 0, [UIntPtr]::Zero)
    Start-Sleep -Milliseconds 80
    [Win32]::mouse_event([Win32]::LEFTUP, 0, 0, 0, [UIntPtr]::Zero)
}

Write-Host "== session info =="
query session 2>&1 | ForEach-Object { Write-Host $_ }
Write-Host "user: $env:USERNAME  localappdata: $env:LOCALAPPDATA"

Write-Host "== installing silently =="
$installer = Resolve-Path ".\OrionSetup.exe"
# Без -Wait: у установщика в [Run] стоит Wait=yes, то есть он останется висеть,
# пока не закроют само приложение. Ждём появления exe, а не выхода установщика.
$proc = Start-Process -FilePath $installer -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES",
    "/NORESTART", "/SP-", "/LOG=$OutDir\install.log" -PassThru
$root = Join-Path $env:LOCALAPPDATA "OrionOnline"
$exe = Join-Path $root "OrionBootstrapper.exe"
for ($w = 0; $w -lt 120 -and -not (Test-Path -LiteralPath $exe); $w += 2) { Start-Sleep -Seconds 2 }
Write-Host "installer pid $($proc.Id); exe present: $(Test-Path -LiteralPath $exe)"
Start-Sleep -Seconds 5
Get-ChildItem -LiteralPath $env:LOCALAPPDATA -Directory | ForEach-Object { Write-Host "  localappdata: $($_.Name)" }

# наблюдать имеет смысл за несколькими каталогами: лаунчер может ставить игру рядом
$watch = @(
    $root,
    (Join-Path $env:LOCALAPPDATA "Orion"),
    (Join-Path $env:LOCALAPPDATA "Programs\OrionOnline"),
    (Join-Path $env:APPDATA "OrionOnline"),
    (Join-Path $env:APPDATA "Orion"),
    (Join-Path $env:PROGRAMDATA "OrionOnline")
) | Where-Object { $_ }

$before = @{}
foreach ($dir in $watch) { foreach ($f in Get-Tree $dir) { $before[$f.Path] = $f.Size } }
Write-Host "files before launch: $($before.Count)"

Write-Host "== launching launcher =="
Get-ChildItem -LiteralPath $root -ErrorAction SilentlyContinue |
    ForEach-Object { Write-Host ("  {0,-45} {1}" -f $_.Name, $_.Length) }
# установщик уже мог запустить приложение сам (запись [Run])
$launcher = Get-Process -Name "OrionBootstrapper" -ErrorAction SilentlyContinue | Select-Object -First 1
if ($launcher) {
    Write-Host "reusing the instance started by the installer: pid $($launcher.Id)"
} else {
    $launcher = Start-Process -FilePath $exe -PassThru
    Write-Host "started: pid $($launcher.Id)"
}

$clickIndex = 0
$steps = [math]::Max(1, $Minutes * 4)   # шаг 15 секунд
for ($i = 0; $i -lt $steps; $i++) {
    Start-Sleep -Seconds 15
    $elapsed = ($i + 1) * 15

    # фокус на окно лаунчера, если оно есть
    $p = Get-Process -Id $launcher.Id -ErrorAction SilentlyContinue
    if ($p -and $p.MainWindowHandle -ne 0) {
        [Win32]::ShowWindow($p.MainWindowHandle, 5) | Out-Null
        [Win32]::SetForegroundWindow($p.MainWindowHandle) | Out-Null
    }

    if ($clickIndex -lt $Clicks.Count -and ($elapsed % 60) -eq 0) {
        $spec = $Clicks[$clickIndex]
        $coords = $spec.Split(':')[0].Split(',')
        Write-Host "click #$($clickIndex + 1) at $($coords[0]),$($coords[1]) (t=$elapsed s)"
        try { Click-At ([int]$coords[0]) ([int]$coords[1]) } catch { Write-Host "click failed: $_" }
        Start-Sleep -Seconds 2
        $clickIndex++
    }

    Save-Shot ("{0:d3}_t{1:d3}s" -f $i, $elapsed)

    $titles = (Get-Process | Where-Object { $_.MainWindowTitle } |
               ForEach-Object { "$($_.ProcessName):$($_.MainWindowTitle)" }) -join " | "
    $bytes = 0
    foreach ($dir in $watch) { $bytes += (Get-Tree $dir | Measure-Object -Property Size -Sum).Sum }
    Write-Host ("t={0,3}s  size={1,8:N1} MiB  windows=[{2}]" -f $elapsed, ($bytes / 1MB), $titles)

    if (-not (Get-Process -Id $launcher.Id -ErrorAction SilentlyContinue)) {
        Write-Host "launcher process exited at t=$elapsed"
        break
    }
}

Write-Host "== stopping everything =="
Get-Process -Name "OrionBootstrapper", "OrionLauncher", "javaw", "java" -ErrorAction SilentlyContinue |
    ForEach-Object { Write-Host "  kill $($_.ProcessName) $($_.Id)"; Stop-Process -Id $_.Id -Force -ErrorAction SilentlyContinue }

Start-Sleep -Seconds 3
Save-Shot "999_final"

Write-Host "== dumping trees =="
$lines = @()
foreach ($dir in $watch) {
    if (Test-Path -LiteralPath $dir) {
        $files = Get-Tree $dir
        $sum = ($files | Measure-Object -Property Size -Sum).Sum
        $lines += "== $dir  ($($files.Count) files, $([math]::Round($sum / 1MB, 1)) MiB)"
    } else {
        $lines += "== $dir  (missing)"
    }
}
$lines += ""
$lines += "== files (path<TAB>size<TAB>new?) =="
$seen = @{}
foreach ($dir in $watch) {
    foreach ($f in Get-Tree $dir) {
        if ($seen.ContainsKey($f.Path)) { continue }
        $seen[$f.Path] = $true
        $isNew = if ($before.ContainsKey($f.Path)) { "changed" } else { "new" }
        $lines += ("{0}`t{1}`t{2}" -f $f.Path, $f.Size, $isNew)
    }
}
$lines += ""
$lines += "== DNS cache =="
$lines += (Get-DnsClientCache -ErrorAction SilentlyContinue |
           Where-Object { $_.Entry -notmatch 'microsoft|windows|github|akamai|trafficmanager' } |
           ForEach-Object { "$($_.Entry) -> $($_.Data)" })
$lines += ""
$lines += "== tcp connections =="
$lines += (Get-NetTCPConnection -ErrorAction SilentlyContinue |
           Where-Object { $_.RemoteAddress -notmatch '^(127\.|::1|0\.0\.0\.0|10\.|172\.1[6-9]\.|172\.2|172\.3|192\.168)' } |
           ForEach-Object { "$($_.State) $($_.RemoteAddress):$($_.RemotePort)" } | Sort-Object -Unique)
$lines | Set-Content -LiteralPath "$OutDir\tree.txt" -Encoding UTF8

# где вообще появились данные: верхние каталоги профиля и корня диска
$lines += ""
$lines += "== top-level dirs of C:\ =="
Get-ChildItem "C:\" -Directory -ErrorAction SilentlyContinue | ForEach-Object {
    $sz = (Get-ChildItem -LiteralPath $_.FullName -Recurse -File -ErrorAction SilentlyContinue |
           Measure-Object -Property Length -Sum).Sum
    $lines += ("{0}`t{1:N1} MiB`t{2}" -f $_.Name, ($sz / 1MB), $_.LastWriteTimeUtc)
}
$lines += ""
$lines += "== top-level dirs of LOCALAPPDATA / APPDATA (newest first) =="
foreach ($base in @($env:LOCALAPPDATA, $env:APPDATA, $env:PROGRAMDATA)) {
    Get-ChildItem -LiteralPath $base -Directory -ErrorAction SilentlyContinue |
        Sort-Object LastWriteTimeUtc -Descending | Select-Object -First 15 |
        ForEach-Object {
            $sz = (Get-ChildItem -LiteralPath $_.FullName -Recurse -File -ErrorAction SilentlyContinue |
                   Measure-Object -Property Length -Sum).Sum
            $lines += ("{0} | {1}`t{2:N1} MiB`t{3}" -f (Split-Path $base -Leaf), $_.Name, ($sz / 1MB), $_.LastWriteTimeUtc)
        }
}
$lines | Set-Content -LiteralPath "$OutDir\tree2.txt" -Encoding UTF8

# манифест релиза: он и есть карта всей игры
Get-ChildItem -Path $env:LOCALAPPDATA, $env:APPDATA -Recurse -File -ErrorAction SilentlyContinue |
    Where-Object { $_.Length -lt 2MB -and ($_.Extension -in '.ormf', '.json', '.yml', '.yaml') } |
    ForEach-Object {
        $safe = ($_.FullName -replace '[\\/:*?"<>|]', '_')
        Copy-Item -LiteralPath $_.FullName -Destination "$OutDir\mfst-$safe" -Force -ErrorAction SilentlyContinue
    }

# логи, которые мог написать лаунчер
foreach ($dir in $watch) {
    Get-ChildItem -LiteralPath $dir -Recurse -File -Include *.log, *.txt, *.json -ErrorAction SilentlyContinue |
        Where-Object { $_.Length -lt 500000 } |
        ForEach-Object {
            $safe = ($_.FullName -replace '[\\/:*?"<>|]', '_')
            Copy-Item -LiteralPath $_.FullName -Destination "$OutDir\logs-$safe" -Force -ErrorAction SilentlyContinue
        }
}

$zip = "$OutDir\orion-tree.zip"
if (Test-Path -LiteralPath $zip) { Remove-Item -LiteralPath $zip -Force }
$existing = $watch | Where-Object { Test-Path -LiteralPath $_ }
if ($existing.Count -gt 0) {
    try {
        Compress-Archive -Path $existing -DestinationPath $zip -CompressionLevel Optimal -ErrorAction Stop
        Write-Host ("zip: {0:N1} MiB" -f ((Get-Item $zip).Length / 1MB))
    } catch {
        Write-Host "zip failed: $_"
    }
}

Write-Host "== done =="
Get-ChildItem -LiteralPath $OutDir | ForEach-Object { Write-Host ("  {0} {1}" -f $_.Name, $_.Length) }
