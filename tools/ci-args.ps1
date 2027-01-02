# ci-args.ps1 — ищем у клиента headless/CLI-режим, чтобы скачать игру без окна.
# Из трассировки известно, что бутстраппер запускает сам себя с аргументами
#   --orion-self-update-resume <dir> <pid>
#   --run-library launcher
# значит у него есть разбор командной строки. Перебираем варианты и смотрим,
# что он печатает. Плюс отдельно проверяем вариант с mesa в runtime\<sha>\.

param(
    [string]$OutDir = "capture8",
    [string]$Branch = "arena/fe0cbf64-connect",
    [int]$AlsoSeconds = 45
)

$ErrorActionPreference = 'Continue'
$ProgressPreference = 'SilentlyContinue'
New-Item -ItemType Directory -Force -Path $OutDir, "$OutDir\shots" | Out-Null
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing

function Save-Shot([string]$n) {
    try {
        $b = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds
        $bmp = New-Object System.Drawing.Bitmap $b.Width, $b.Height
        $g = [System.Drawing.Graphics]::FromImage($bmp)
        $g.CopyFromScreen($b.Location, [System.Drawing.Point]::Empty, $b.Size)
        $bmp.Save((Join-Path $OutDir "shots\$n.png"), [System.Drawing.Imaging.ImageFormat]::Png)
        $g.Dispose(); $bmp.Dispose()
    } catch {}
}
function Push([string]$m) {
    try {
        git add -f $OutDir 2>&1 | Out-Null
        git -c user.name="github-actions[bot]" -c user.email="41898282+github-actions[bot]@users.noreply.github.com" commit -q -m "$m [skip ci]" 2>&1 | Out-Null
        git push -q origin "HEAD:$Branch" 2>&1 | Out-Null
        Write-Host "  pushed: $m"
    } catch { Write-Host "  push failed: $_" }
}

$root = Join-Path $env:LOCALAPPDATA "OrionOnline"
$exe = Join-Path $root "OrionBootstrapper.exe"
if (-not (Test-Path -LiteralPath $exe)) {
    Start-Process -FilePath (Resolve-Path ".\OrionSetup.exe") -ArgumentList "/VERYSILENT","/SUPPRESSMSGBOXES","/NORESTART","/SP-","/LOG=$OutDir\install.log" | Out-Null
    for ($w = 0; $w -lt 120 -and -not (Test-Path -LiteralPath $exe); $w += 2) { Start-Sleep -Seconds 2 }
}

$rel = Invoke-RestMethod -Uri "https://api.github.com/repos/pal1000/mesa-dist-win/releases/latest" -Headers @{ 'User-Agent'='ci' }
$asset = ($rel.assets | Where-Object { $_.name -like '*release-msvc.7z' } | Select-Object -First 1)
Invoke-WebRequest -Uri $asset.browser_download_url -OutFile mesa.7z
& 7z e mesa.7z "-omesa_tmp" -y "x64\opengl32.dll" "x64\libgallium_wgl.dll" "x64\dxil.dll" "x64\libEGL.dll" "x64\libGLESv2.dll" 2>&1 | Select-Object -Last 1
$env:GALLIUM_DRIVER = 'llvmpipe'; $env:MESA_LOADER_DRIVER_OVERRIDE = 'llvmpipe'
$env:LIBGL_ALWAYS_SOFTWARE = '1'; $env:MESA_GL_VERSION_OVERRIDE = '4.6'; $env:MESA_GLSL_VERSION_OVERRIDE = '460'

function DeployMesa([string[]]$dirs) {
    foreach ($d in $dirs) {
        if (-not (Test-Path -LiteralPath $d)) { New-Item -ItemType Directory -Force -Path $d | Out-Null }
        Get-ChildItem mesa_tmp -File | ForEach-Object { Copy-Item -LiteralPath $_.FullName -Destination $d -Force }
        Write-Host "  mesa -> $d"
    }
}
$runtimeDirs = @()
if (Test-Path (Join-Path $root "runtime")) {
    $runtimeDirs = Get-ChildItem (Join-Path $root "runtime") -Directory | ForEach-Object { $_.FullName }
}
DeployMesa (@($root, (Join-Path $root "launcher")) + $runtimeDirs)

# ---------- 1. перебор аргументов ----------
$variants = @(
    @{ n = "noargs"; a = @() },
    @{ n = "help"; a = @("--help") },
    @{ n = "h"; a = @("-h") },
    @{ n = "version"; a = @("--version") },
    @{ n = "print-manifest"; a = @("--print-manifest") },
    @{ n = "manifest"; a = @("--manifest") },
    @{ n = "headless"; a = @("--headless") },
    @{ n = "download-only"; a = @("--download-only") },
    @{ n = "cli"; a = @("--cli") },
    @{ n = "status"; a = @("--status") },
    @{ n = "runlib-help"; a = @("--run-library", "launcher", "--help") },
    @{ n = "runlib"; a = @("--run-library", "launcher") }
)
$i = 0
foreach ($v in $variants) {
    $i++
    $so = Join-Path $OutDir ("args{0:d2}-{1}.out.txt" -f $i, $v.n)
    $se = Join-Path $OutDir ("args{0:d2}-{1}.err.txt" -f $i, $v.n)
    Write-Host "== [$i] $($v.n): $($v.a -join ' ')"
    $p = Start-Process -FilePath $exe -WorkingDirectory $root -ArgumentList $v.a -PassThru -RedirectStandardOutput $so -RedirectStandardError $se
    $t = 0
    while ($t -lt 8 -and -not $p.HasExited) { Start-Sleep -Milliseconds 500; $t += 0.5 }
    $exited = $p.HasExited
    $code = if ($exited) { $p.ExitCode } else { "running" }
    Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue
    Stop-Process -Name "OrionBootstrapper" -Force -ErrorAction SilentlyContinue
    Start-Sleep -Milliseconds 800
    $o = (Get-Content $so -ErrorAction SilentlyContinue) -join "`n"
    $e = (Get-Content $se -ErrorAction SilentlyContinue) -join "`n"
    Write-Host "   exit=$code out=[$($o.Substring(0, [Math]::Min(300, $o.Length)))] err=[$($e.Substring(0, [Math]::Min(300, $e.Length)))]"
}
Push "capture8: argument probing"

# ---------- 2. обычный запуск подольше, с mesa в runtime ----------
Write-Host "== normal run $AlsoSeconds s =="
$p = Start-Process -FilePath $exe -WorkingDirectory $root -PassThru `
    -RedirectStandardOutput "$OutDir\normal.out.txt" -RedirectStandardError "$OutDir\normal.err.txt"
$t = 0
while ($t -lt $AlsoSeconds -and -not $p.HasExited) {
    Start-Sleep -Seconds 5; $t += 5
    Save-Shot ("normal_t{0:d2}" -f $t)
    $procs = Get-CimInstance Win32_Process -Filter "Name='OrionBootstrapper.exe'" -ErrorAction SilentlyContinue
    foreach ($pr in $procs) {
        try {
            $m = (Get-Process -Id $pr.ProcessId).Modules | Where-Object { $_.ModuleName -match 'opengl32|lwjgl_opengl' } |
                ForEach-Object { "$($_.ModuleName)=$($_.FileName)" }
            Write-Host ("  t={0} pid={1} cmd={2} gl=[{3}]" -f $t, $pr.ProcessId, $pr.CommandLine, ($m -join ';'))
        } catch {}
    }
}
Get-Content "$OutDir\normal.err.txt" -ErrorAction SilentlyContinue | Select-Object -First 20 | ForEach-Object { Write-Host "  err| $_" }
Stop-Process -Name "OrionBootstrapper" -Force -ErrorAction SilentlyContinue
Get-ChildItem -LiteralPath $root -Recurse -File -ErrorAction SilentlyContinue |
    ForEach-Object { "{0}`t{1}" -f $_.FullName, $_.Length } | Set-Content -LiteralPath "$OutDir\files.txt" -Encoding UTF8
Push "capture8: normal run with mesa in runtime dir"
