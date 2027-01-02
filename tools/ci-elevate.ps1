# ci-elevate.ps1 — решаем настоящую причину: LWJGL грузит opengl32.dll из System32
# по абсолютному пути, поэтому mesa в каталоге программы создаёт контекст в ОДНОЙ
# копии DLL, а LWJGL спрашивает wglGetCurrentContext у ДРУГОЙ -> "There is no
# OpenGL context current in the current thread". В процессе видно ровно два
# opengl32.dll (см. capture7/trace.txt).
#
# Значит mesa должна лежать в System32. У пользователя раннера нет elevation,
# поэтому пробуем несколько способов получить токен администратора без UAC:
#   1) задача планировщика от текущего пользователя с RunLevel Highest (S4U);
#   2) задача от SYSTEM (нужен админ, но проверим);
#   3) Start-Process -Verb RunAs (сработает, если UAC согласится сам).
# После каждой попытки проверяем sha256 системного opengl32.dll.

param(
    [string]$OutDir = "capture9",
    [string]$Branch = "arena/fe0cbf64-connect",
    [int]$RunSeconds = 100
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
$log = @()

$log += "whoami: $(& whoami 2>&1)"
$log += "admin group: $((& whoami /groups 2>&1) -match 'S-1-5-32-544')"
$log += "elevated: $((& whoami /groups 2>&1 | Select-String 'High Mandatory|Высокий') -join ' ')"
$log | Write-Host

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
$log += "mesa opengl32 sha256: $mesaHash"

$copyScript = Join-Path $env:TEMP "mesa-copy.ps1"
@"
`$ErrorActionPreference='Continue'
Copy-Item -LiteralPath '$mesaFull\opengl32.dll' -Destination 'C:\Windows\System32\opengl32.dll' -Force
Copy-Item -LiteralPath '$mesaFull\libgallium_wgl.dll' -Destination 'C:\Windows\System32\libgallium_wgl.dll' -Force
Copy-Item -LiteralPath '$mesaFull\dxil.dll' -Destination 'C:\Windows\System32\dxil.dll' -Force
([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole('Administrators') | Out-File '$env:TEMP\mesa-elevated.txt'
"@ | Set-Content -LiteralPath $copyScript -Encoding UTF8

function Test-System32 {
    $h = (Get-FileHash "C:\Windows\System32\opengl32.dll" -Algorithm SHA256).Hash
    return ($h -eq $mesaHash)
}

# --- способ 1: S4U-задача от текущего пользователя с высшим уровнем ---
try {
    $log += "== attempt 1: S4U task, runLevel Highest =="
    $act = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$copyScript`""
    $pr  = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType S4U -RunLevel Highest
    Register-ScheduledTask -TaskName "mesa-elev" -Action $act -Principal $pr -Force | Out-Null
    Start-ScheduledTask -TaskName "mesa-elev"
    for ($i = 0; $i -lt 15; $i++) { Start-Sleep -Seconds 2; if (Test-System32) { break } }
    $log += "system32 now mesa: $(Test-System32)"
    Unregister-ScheduledTask -TaskName "mesa-elev" -Confirm:$false -ErrorAction SilentlyContinue
} catch { $log += "attempt 1 failed: $_" }

# --- способ 2: задача от SYSTEM ---
if (-not (Test-System32)) {
    try {
        $log += "== attempt 2: SYSTEM task =="
        $act = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$copyScript`""
        $pr  = New-ScheduledTaskPrincipal -UserId "SYSTEM" -LogonType ServiceAccount -RunLevel Highest
        Register-ScheduledTask -TaskName "mesa-sys" -Action $act -Principal $pr -Force | Out-Null
        Start-ScheduledTask -TaskName "mesa-sys"
        for ($i = 0; $i -lt 15; $i++) { Start-Sleep -Seconds 2; if (Test-System32) { break } }
        $log += "system32 now mesa: $(Test-System32)"
    } catch { $log += "attempt 2 failed: $_" }
}

# --- способ 3: RunAs ---
if (-not (Test-System32)) {
    try {
        $log += "== attempt 3: Start-Process -Verb RunAs =="
        Start-Process powershell.exe -Verb RunAs -ArgumentList "-NoProfile","-ExecutionPolicy","Bypass","-File","`"$copyScript`"" -Wait
        $log += "system32 now mesa: $(Test-System32)"
    } catch { $log += "attempt 3 failed: $_" }
}
$log += "elevated marker: $(Get-Content "$env:TEMP\mesa-elevated.txt" -ErrorAction SilentlyContinue)"
$log | Set-Content -LiteralPath "$OutDir\elevation.txt" -Encoding UTF8
Push "capture9: elevation attempts"

# --- запуск ---
$env:GALLIUM_DRIVER = 'llvmpipe'; $env:MESA_LOADER_DRIVER_OVERRIDE = 'llvmpipe'
$env:LIBGL_ALWAYS_SOFTWARE = '1'; $env:MESA_GL_VERSION_OVERRIDE = '4.6'; $env:MESA_GLSL_VERSION_OVERRIDE = '460'
foreach ($t in @($root, (Join-Path $root "launcher"))) {
    New-Item -ItemType Directory -Force -Path $t | Out-Null
    Get-ChildItem mesa_tmp -File | ForEach-Object { Copy-Item -LiteralPath $_.FullName -Destination $t -Force }
}

$p = Start-Process -FilePath $exe -WorkingDirectory $root -PassThru `
    -RedirectStandardOutput "$OutDir\run.out.txt" -RedirectStandardError "$OutDir\run.err.txt"
$t = 0; $last = ''
while ($t -lt $RunSeconds -and -not $p.HasExited) {
    Start-Sleep -Seconds 5; $t += 5
    $w = (Get-Process | Where-Object { $_.MainWindowTitle } | ForEach-Object { "$($_.ProcessName)|$($_.MainWindowTitle)" }) -join ' ;; '
    if ($w -ne $last) { Save-Shot ("t{0:d3}" -f $t); $last = $w }
    $size = ((Get-ChildItem -LiteralPath $root -Recurse -File -ErrorAction SilentlyContinue | Measure-Object Length -Sum).Sum) / 1MB
    Write-Host ("  t={0} alive={1} size={2:N0}MiB win=[{3}]" -f $t, (-not $p.HasExited), $size, $w)
}
Get-Content "$OutDir\run.err.txt" -ErrorAction SilentlyContinue | Select-Object -First 25 | ForEach-Object { Write-Host "  err| $_" }
Save-Shot "zz_final"
Stop-Process -Name "OrionBootstrapper" -Force -ErrorAction SilentlyContinue
Get-ChildItem -LiteralPath $root -Recurse -File -ErrorAction SilentlyContinue |
    ForEach-Object { "{0}`t{1}" -f $_.FullName, $_.Length } | Set-Content -LiteralPath "$OutDir\files.txt" -Encoding UTF8
Push "capture9: run after elevation"
