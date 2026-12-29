# ci-sysgl.ps1 — System32\opengl32.dll принадлежит TrustedInstaller, поэтому даже
# поднятый админ не может его просто перезаписать. Берём владение (takeown),
# выдаём права, подменяем на mesa, проверяем хеш, затем запускаем клиент.
# Внутри процесса тогда остаётся РОВНО ОДНА копия opengl32.dll — и LWJGL с GLFW
# видят один и тот же контекст.

param(
    [string]$OutDir = "capture10",
    [string]$Branch = "arena/fe0cbf64-connect",
    [int]$Launches = 3,
    [int]$PerLaunch = 90
)

$ErrorActionPreference = 'Continue'
$ProgressPreference = 'SilentlyContinue'
New-Item -ItemType Directory -Force -Path $OutDir, "$OutDir\shots" | Out-Null
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
try { Add-Type -AssemblyName UIAutomationClient; Add-Type -AssemblyName UIAutomationTypes } catch {}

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
$sys = "C:\Windows\System32\opengl32.dll"
$log = @()

if (-not (Test-Path -LiteralPath $exe)) {
    Start-Process -FilePath (Resolve-Path ".\OrionSetup.exe") -ArgumentList "/VERYSILENT","/SUPPRESSMSGBOXES","/NORESTART","/SP-","/LOG=$OutDir\install.log" | Out-Null
    for ($w = 0; $w -lt 120 -and -not (Test-Path -LiteralPath $exe); $w += 2) { Start-Sleep -Seconds 2 }
}

$rel = Invoke-RestMethod -Uri "https://api.github.com/repos/pal1000/mesa-dist-win/releases/latest" -Headers @{ 'User-Agent'='ci' }
$asset = ($rel.assets | Where-Object { $_.name -like '*release-msvc.7z' } | Select-Object -First 1)
Invoke-WebRequest -Uri $asset.browser_download_url -OutFile mesa.7z
& 7z e mesa.7z "-omesa_tmp" -y "x64\opengl32.dll" "x64\libgallium_wgl.dll" "x64\dxil.dll" 2>&1 | Select-Object -Last 1
$mesaFull = (Resolve-Path mesa_tmp).Path
$mesaHash = (Get-FileHash "$mesaFull\opengl32.dll" -Algorithm SHA256).Hash

$log += "sys opengl32 before: $((Get-FileHash $sys -Algorithm SHA256).Hash)"
$log += "owner: $((& cmd /c "dir /q `"$sys`"" 2>&1) -join ' | ')"

$log += "takeown: $((& takeown /f $sys 2>&1) -join ' | ')"
$log += "icacls:  $((& icacls $sys /grant "*S-1-5-32-544:(F)" 2>&1) -join ' | ')"
try {
    Copy-Item -LiteralPath "$mesaFull\opengl32.dll" -Destination $sys -Force -ErrorAction Stop
    Copy-Item -LiteralPath "$mesaFull\libgallium_wgl.dll" -Destination "C:\Windows\System32\libgallium_wgl.dll" -Force -ErrorAction Stop
    Copy-Item -LiteralPath "$mesaFull\dxil.dll" -Destination "C:\Windows\System32\dxil.dll" -Force -ErrorAction Stop
    $log += "copy: ok"
} catch { $log += "copy failed: $_" }
Start-Sleep -Seconds 3
$after = (Get-FileHash $sys -Algorithm SHA256).Hash
$log += "sys opengl32 after:  $after"
$log += "replaced: $($after -eq $mesaHash)"
$log | Set-Content -LiteralPath "$OutDir\sysgl.txt" -Encoding UTF8
$log | ForEach-Object { Write-Host $_ }
Push "capture10: system opengl32 = mesa"

$env:GALLIUM_DRIVER = 'llvmpipe'; $env:MESA_LOADER_DRIVER_OVERRIDE = 'llvmpipe'
$env:LIBGL_ALWAYS_SOFTWARE = '1'; $env:MESA_GL_VERSION_OVERRIDE = '4.6'; $env:MESA_GLSL_VERSION_OVERRIDE = '460'

$last = ''
for ($i = 1; $i -le $Launches; $i++) {
    Write-Host "== launch $i"
    $p = Start-Process -FilePath $exe -WorkingDirectory $root -PassThru `
        -RedirectStandardOutput "$OutDir\run$i.out.txt" -RedirectStandardError "$OutDir\run$i.err.txt"
    $t = 0
    while ($t -lt $PerLaunch -and -not $p.HasExited) {
        Start-Sleep -Seconds 5; $t += 5
        $w = (Get-Process | Where-Object { $_.MainWindowTitle } | ForEach-Object { "$($_.ProcessName)|$($_.MainWindowTitle)" }) -join ' ;; '
        if ($w -ne $last) { Save-Shot ("l{0}_t{1:d3}" -f $i, $t); $last = $w }
        $size = ((Get-ChildItem -LiteralPath $root -Recurse -File -ErrorAction SilentlyContinue | Measure-Object Length -Sum).Sum) / 1MB
        Write-Host ("  t={0} alive={1} size={2:N0}MiB win=[{3}]" -f $t, (-not $p.HasExited), $size, $w)
    }
    Get-Content "$OutDir\run$i.err.txt" -ErrorAction SilentlyContinue | Select-Object -First 12 | ForEach-Object { Write-Host "  err| $_" }
    Stop-Process -Name "OrionBootstrapper" -Force -ErrorAction SilentlyContinue
    Start-Sleep -Seconds 3
    Get-ChildItem -LiteralPath $root -Recurse -File -ErrorAction SilentlyContinue |
        ForEach-Object { "{0}`t{1}" -f $_.FullName, $_.Length } | Set-Content -LiteralPath "$OutDir\files$i.txt" -Encoding UTF8
    Push "capture10: launch $i"
}
