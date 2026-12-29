# ci-capture2.ps1 — второй заход: выяснить, почему лаунчер падает на раннере,
# и попробовать обойти это программным OpenGL (Mesa llvmpipe).
#
# Что делает:
#   1. ставит Orion Online молча;
#   2. снимает состояние профиля до запуска;
#   3. запускает OrionBootstrapper.exe с перехватом stdout/stderr, часто снимает
#      скриншоты в первые 60 секунд;
#   4. после выхода/падения собирает: журнал событий Windows, WER, новые файлы в
#      профиле и %TEMP%, окна процессов;
#   5. скачивает Mesa (opengl32.dll llvmpipe) и пробует запустить ещё раз;
#   6. пишет всё в -OutDir.

param(
    [int]$FirstRunSeconds = 60,
    [int]$SecondRunSeconds = 90,
    [string]$OutDir = "capture2",
    [switch]$SkipMesa
)

$ErrorActionPreference = 'Continue'
$ProgressPreference = 'SilentlyContinue'
New-Item -ItemType Directory -Force -Path $OutDir, "$OutDir\shots" | Out-Null

Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing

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

function Get-Windows {
    (Get-Process | Where-Object { $_.MainWindowTitle } |
        ForEach-Object { "$($_.ProcessName)|$($_.Id)|$($_.MainWindowTitle)" }) -join ' ;; '
}

function Get-ProfileFiles {
    $roots = @($env:USERPROFILE, $env:TEMP, (Join-Path $env:LOCALAPPDATA 'CrashDumps'))
    $map = @{}
    foreach ($r in $roots) {
        Get-ChildItem -LiteralPath $r -Recurse -File -Force -ErrorAction SilentlyContinue |
            ForEach-Object { $map[$_.FullName] = $_.Length }
    }
    return $map
}

function Dump-Aftermath([string]$tag, $before) {
    $lines = @()
    $lines += "== new/changed files under profile and TEMP ($tag) =="
    $after = Get-ProfileFiles
    foreach ($k in $after.Keys) {
        if (-not $before.ContainsKey($k)) { $lines += "NEW`t$($after[$k])`t$k" }
        elseif ($before[$k] -ne $after[$k]) { $lines += "CHG`t$($after[$k])`t$k" }
    }

    $lines += ""
    $lines += "== application event log (errors/warnings) =="
    $lines += (Get-WinEvent -FilterHashtable @{ LogName = 'Application'; Level = 1, 2, 3 } -MaxEvents 40 -ErrorAction SilentlyContinue |
        ForEach-Object { "{0} [{1}] {2} :: {3}" -f $_.TimeCreated, $_.LevelDisplayName, $_.ProviderName, (($_.Message -split "`n")[0..3] -join ' / ') })

    $lines += ""
    $lines += "== WER report archives =="
    $wer = @("$env:PROGRAMDATA\Microsoft\Windows\WER\ReportArchive", "$env:LOCALAPPDATA\Microsoft\Windows\WER\ReportArchive")
    foreach ($w in $wer) {
        Get-ChildItem -LiteralPath $w -Directory -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending |
            Select-Object -First 5 | ForEach-Object {
                $lines += "DIR $($_.FullName)"
                Get-ChildItem -LiteralPath $_.FullName -File -ErrorAction SilentlyContinue | ForEach-Object {
                    $lines += "  $($_.Name) $($_.Length)"
                    if ($_.Name -like '*.txt' -or $_.Name -like '*.wer') {
                        $lines += (Get-Content -LiteralPath $_.FullName -ErrorAction SilentlyContinue | Select-Object -First 60)
                    }
                }
                Copy-Item -LiteralPath $_.FullName -Destination "$OutDir\wer-$tag-$($_.Name)" -Recurse -Force -ErrorAction SilentlyContinue
            }
    }

    $lines += ""
    $lines += "== processes with windows =="
    $lines += (Get-Windows)
    $lines | Set-Content -LiteralPath "$OutDir\aftermath-$tag.txt" -Encoding UTF8
}

# ---------- установка ----------
Write-Host "== session =="
query session 2>&1 | Write-Host
$root = Join-Path $env:LOCALAPPDATA "OrionOnline"
$exe = Join-Path $root "OrionBootstrapper.exe"

if (-not (Test-Path -LiteralPath $exe)) {
    Write-Host "== installing =="
    Start-Process -FilePath (Resolve-Path ".\OrionSetup.exe") `
        -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/SP-", "/LOG=$OutDir\install.log" | Out-Null
    for ($w = 0; $w -lt 120 -and -not (Test-Path -LiteralPath $exe); $w += 2) { Start-Sleep -Seconds 2 }
}
Write-Host "exe present: $(Test-Path -LiteralPath $exe)"
Start-Sleep -Seconds 5

# ---------- попытка 1: как есть ----------
$before = Get-ProfileFiles
Write-Host "profile files before: $($before.Count)"

function Invoke-Attempt([string]$tag, [int]$seconds, [hashtable]$envs) {
    Write-Host "== attempt $tag ($seconds s) =="
    Get-Process -Name "OrionBootstrapper" -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
    Start-Sleep -Seconds 2
    foreach ($k in $envs.Keys) { Set-Item -Path "env:$k" -Value $envs[$k]; Write-Host "  env $k=$($envs[$k])" }

    $so = Join-Path $OutDir "$tag.stdout.txt"
    $se = Join-Path $OutDir "$tag.stderr.txt"
    $proc = Start-Process -FilePath $exe -WorkingDirectory $root -PassThru `
        -RedirectStandardOutput $so -RedirectStandardError $se
    Write-Host "pid $($proc.Id)"

    $step = 3
    for ($t = $step; $t -le $seconds; $t += $step) {
        Start-Sleep -Seconds $step
        Save-Shot ("{0}_{1:d3}s" -f $tag, $t)
        $alive = -not $proc.HasExited
        Write-Host ("  {0} t={1,3}s alive={2} size={3:N1} MiB windows=[{4}]" -f $tag, $t, $alive,
            (((Get-ChildItem -LiteralPath $root -Recurse -File -ErrorAction SilentlyContinue | Measure-Object Length -Sum).Sum) / 1MB),
            (Get-Windows))
        if (-not $alive) { Write-Host "  exited at t=$t code=$($proc.ExitCode)"; break }
    }
    if (-not $proc.HasExited) {
        Write-Host "  still running, capture a last shot and stop it"
        Save-Shot ("{0}_end" -f $tag)
        Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
    }
    Write-Host "--- stdout ---"; Get-Content -LiteralPath $so -ErrorAction SilentlyContinue | Select-Object -First 80 | Write-Host
    Write-Host "--- stderr ---"; Get-Content -LiteralPath $se -ErrorAction SilentlyContinue | Select-Object -First 80 | Write-Host
    Dump-Aftermath $tag $before
    # копируем мелкие логи, которые могли появиться у лаунчера
    Get-ChildItem -LiteralPath $root -Recurse -File -Include *.log, *.txt, *.json -ErrorAction SilentlyContinue |
        Where-Object { $_.Length -lt 2000000 } | ForEach-Object {
            $safe = ($_.FullName -replace '[\\/:*?"<>|]', '_')
            Copy-Item -LiteralPath $_.FullName -Destination "$OutDir\applog-$safe" -Force -ErrorAction SilentlyContinue
        }
}

Invoke-Attempt "run1" $FirstRunSeconds @{}

# ---------- Mesa llvmpipe (программный OpenGL) ----------
if (-not $SkipMesa) {
    try {
        Write-Host "== downloading mesa llvmpipe =="
        $rel = Invoke-RestMethod -Uri "https://api.github.com/repos/pal1000/mesa-dist-win/releases/latest" -Headers @{ 'User-Agent' = 'ci' }
        $asset = $rel.assets | Where-Object { $_.name -like '*release-msvc.7z' } | Select-Object -First 1
        if (-not $asset) { $asset = $rel.assets | Where-Object { $_.name -like '*.7z' } | Select-Object -First 1 }
        Write-Host "asset: $($asset.name) $($asset.size)"
        Invoke-WebRequest -Uri $asset.browser_download_url -OutFile mesa.7z
        & 7z x mesa.7z -omesa -y | Select-Object -Last 3
        $x64 = Join-Path (Resolve-Path mesa) "x64"
        if (-not (Test-Path $x64)) { $x64 = (Get-ChildItem mesa -Directory | Select-Object -First 1).FullName }
        Get-ChildItem -LiteralPath $x64 -File | Where-Object { $_.Extension -eq '.dll' } |
            ForEach-Object { Copy-Item -LiteralPath $_.FullName -Destination $root -Force; Write-Host "  mesa -> $($_.Name)" }
        $envs = @{ GALLIUM_DRIVER = 'llvmpipe'; LIBGL_ALWAYS_SOFTWARE = '1'; MESA_GL_VERSION_OVERRIDE = '4.6'; MESA_GLSL_VERSION_OVERRIDE = '460' }
        Invoke-Attempt "run2" $SecondRunSeconds $envs
    } catch {
        Write-Host "mesa step failed: $_"
    }
}

Write-Host "== done =="
Get-ChildItem -LiteralPath $OutDir | ForEach-Object { Write-Host ("  {0} {1}" -f $_.Name, $_.Length) }
