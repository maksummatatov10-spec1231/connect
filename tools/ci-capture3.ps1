# ci-capture3.ps1 — третий заход: лаунчер на раннере работает, если рядом лежит
# программный OpenGL (mesa opengl32.dll + libgallium_wgl.dll + dxil.dll).
# Первый запуск он тратит на самообновление (подменяет свой exe на 124 МБ и
# выходит с кодом 0), поэтому нужен цикл перезапусков, пока не дойдём до UI.
#
# Что собираем: скриншоты каждые 5 с, stdout/stderr каждого запуска, полное
# дерево файлов лаунчера и игры, все json/ormf/логи, размеры каталогов.

param(
    [int]$TotalMinutes = 20,
    [int]$MaxLaunches = 12,
    [string]$OutDir = "capture3",
    [string]$MesaDir = ""
)

$ErrorActionPreference = 'Continue'
$ProgressPreference = 'SilentlyContinue'
New-Item -ItemType Directory -Force -Path $OutDir, "$OutDir\shots" | Out-Null

Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing

$root = Join-Path $env:LOCALAPPDATA "OrionOnline"
$exe = Join-Path $root "OrionBootstrapper.exe"

function Save-Shot([string]$name) {
    try {
        $b = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds
        $bmp = New-Object System.Drawing.Bitmap $b.Width, $b.Height
        $g = [System.Drawing.Graphics]::FromImage($bmp)
        $g.CopyFromScreen($b.Location, [System.Drawing.Point]::Empty, $b.Size)
        $bmp.Save((Join-Path $OutDir "shots\$name.png"), [System.Drawing.Imaging.ImageFormat]::Png)
        $g.Dispose(); $bmp.Dispose()
    } catch { Write-Host "shot failed: $_" }
}

function Get-Windows { (Get-Process | Where-Object { $_.MainWindowTitle } | ForEach-Object { "$($_.ProcessName)|$($_.MainWindowTitle)" }) -join ' ;; ' }
function Get-DirSize([string]$p) { if (-not (Test-Path -LiteralPath $p)) { return 0 }; (Get-ChildItem -LiteralPath $p -Recurse -File -ErrorAction SilentlyContinue | Measure-Object Length -Sum).Sum }

# ---------- установка ----------
if (-not (Test-Path -LiteralPath $exe)) {
    Write-Host "== installing =="
    Start-Process -FilePath (Resolve-Path ".\OrionSetup.exe") `
        -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/SP-", "/LOG=$OutDir\install.log" | Out-Null
    for ($w = 0; $w -lt 120 -and -not (Test-Path -LiteralPath $exe); $w += 2) { Start-Sleep -Seconds 2 }
}
Write-Host "exe: $(Test-Path -LiteralPath $exe)"

# ---------- mesa без лишнего мусора ----------
$need = @('opengl32.dll', 'libgallium_wgl.dll', 'dxil.dll', 'libglapi.dll')
if ($MesaDir -and (Test-Path -LiteralPath $MesaDir)) {
    foreach ($n in $need) {
        $src = Join-Path $MesaDir $n
        if (Test-Path -LiteralPath $src) { Copy-Item -LiteralPath $src -Destination $root -Force; Write-Host "  mesa: $n" }
    }
} else {
    Write-Host "== mesa =="
    $rel = Invoke-RestMethod -Uri "https://api.github.com/repos/pal1000/mesa-dist-win/releases/latest" -Headers @{ 'User-Agent' = 'ci' }
    $asset = ($rel.assets | Where-Object { $_.name -like '*release-msvc.7z' } | Select-Object -First 1)
    Invoke-WebRequest -Uri $asset.browser_download_url -OutFile mesa.7z
    & 7z e mesa.7z "-omesa_tmp" -y "x64\opengl32.dll" "x64\libgallium_wgl.dll" "x64\dxil.dll" "x64\libglapi.dll" 2>&1 | Select-Object -Last 2
    Get-ChildItem -LiteralPath mesa_tmp -File -ErrorAction SilentlyContinue | ForEach-Object {
        Copy-Item -LiteralPath $_.FullName -Destination $root -Force; Write-Host "  mesa: $($_.Name) $($_.Length)"
    }
}
$env:GALLIUM_DRIVER = 'llvmpipe'
$env:LIBGL_ALWAYS_SOFTWARE = '1'
$env:MESA_GL_VERSION_OVERRIDE = '4.6'
$env:MESA_GLSL_VERSION_OVERRIDE = '460'

# ---------- цикл запусков ----------
$deadline = (Get-Date).AddMinutes($TotalMinutes)
$launch = 0
$logLines = @()
while ($launch -lt $MaxLaunches -and (Get-Date) -lt $deadline) {
    $launch++
    $so = Join-Path $OutDir ("run{0:d2}.stdout.txt" -f $launch)
    $se = Join-Path $OutDir ("run{0:d2}.stderr.txt" -f $launch)
    $hashBefore = (Get-FileHash -LiteralPath $exe -Algorithm SHA256).Hash
    Write-Host "== launch $launch  exe sha256=$($hashBefore.Substring(0,12)) size=$((Get-Item $exe).Length)"
    $proc = Start-Process -FilePath $exe -WorkingDirectory $root -PassThru -RedirectStandardOutput $so -RedirectStandardError $se
    $t = 0
    while ($t -lt 180 -and (Get-Date) -lt $deadline) {
        Start-Sleep -Seconds 5
        $t += 5
        Save-Shot ("l{0:d2}_t{1:d3}s" -f $launch, $t)
        $alive = -not $proc.HasExited
        $size = Get-DirSize $root
        $line = ("launch={0} t={1,3}s alive={2} root={3:N0} MiB windows=[{4}]" -f $launch, $t, $alive, ($size / 1MB), (Get-Windows))
        Write-Host "  $line"
        $logLines += $line
        if (-not $alive) { break }
    }
    if (-not $proc.HasExited) {
        Write-Host "  still alive after $t s -> leaving it running for the remaining time"
    } else {
        Write-Host "  exit code $($proc.ExitCode)"
        Write-Host "  --- stdout ---"; Get-Content -LiteralPath $so -ErrorAction SilentlyContinue | Select-Object -First 40 | Write-Host
        Write-Host "  --- stderr ---"; Get-Content -LiteralPath $se -ErrorAction SilentlyContinue | Select-Object -First 40 | Write-Host
        Start-Sleep -Seconds 3
    }
    Stop-Process -Name "OrionBootstrapper" -Force -ErrorAction SilentlyContinue
    Start-Sleep -Seconds 2
}
Save-Shot "zz_final"

# ---------- дерево ----------
Stop-Process -Name "OrionBootstrapper" -Force -ErrorAction SilentlyContinue
Start-Sleep -Seconds 2
$lines = @("== run log ==") + $logLines + @("")

$candidates = @($root, (Join-Path $env:LOCALAPPDATA "Orion"), (Join-Path $env:LOCALAPPDATA "Programs\OrionOnline"),
                (Join-Path $env:APPDATA "OrionOnline"), (Join-Path $env:PROGRAMDATA "OrionOnline"))
$lines += "== candidate dirs =="
foreach ($d in $candidates) { $lines += ("{0}`t{1:N1} MiB`t{2}" -f $d, ((Get-DirSize $d) / 1MB), (Test-Path -LiteralPath $d)) }

$lines += ""
$lines += "== top level of C:\ =="
Get-ChildItem "C:\" -Directory -ErrorAction SilentlyContinue | ForEach-Object {
    $lines += ("{0}`t{1:N1} MiB`t{2}" -f $_.Name, ((Get-DirSize $_.FullName) / 1MB), $_.LastWriteTimeUtc)
}
$lines += ""
$lines += "== top of LOCALAPPDATA (by date) =="
Get-ChildItem -LiteralPath $env:LOCALAPPDATA -Directory -ErrorAction SilentlyContinue | Sort-Object LastWriteTimeUtc -Descending |
    Select-Object -First 12 | ForEach-Object { $lines += ("{0}`t{1:N1} MiB`t{2}" -f $_.Name, ((Get-DirSize $_.FullName) / 1MB), $_.LastWriteTimeUtc) }

$lines += ""
$lines += "== files under OrionOnline (and game dir if found) =="
foreach ($d in $candidates) {
    Get-ChildItem -LiteralPath $d -Recurse -File -ErrorAction SilentlyContinue |
        ForEach-Object { $lines += ("{0}`t{1}`t{2}" -f $_.FullName, $_.Length, $_.LastWriteTimeUtc) }
}
$lines | Set-Content -LiteralPath "$OutDir\tree.txt" -Encoding UTF8

# манифесты, конфиги, логи — они маленькие и самые важные
foreach ($d in $candidates) {
    Get-ChildItem -LiteralPath $d -Recurse -File -ErrorAction SilentlyContinue |
        Where-Object { $_.Length -lt 4000000 -and ($_.Extension -in '.json', '.ormf', '.log', '.txt', '.yml', '.yaml', '.cfg', '.properties', '.xml') -and $_.Name -notlike '*.bak' } |
        ForEach-Object {
            $safe = ($_.FullName -replace '[\\/:*?"<>|]', '_')
            Copy-Item -LiteralPath $_.FullName -Destination "$OutDir\f-$safe" -Force -ErrorAction SilentlyContinue
        }
}
Write-Host "== done =="
Get-ChildItem -LiteralPath $OutDir | Sort-Object Length -Descending | Select-Object -First 15 | ForEach-Object { Write-Host ("  {0} {1:N0}" -f $_.Name, $_.Length) }
