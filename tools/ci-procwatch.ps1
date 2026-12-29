# ci-procwatch.ps1 — узкий вопрос: кто именно запускает OrionLauncher и почему у
# него нет GL-контекста. Ставим mesa, стартуем, и первые 20 секунд каждую
# секунду снимаем ВСЕ процессы (pid, ppid, имя, командная строка, размер) и
# модули всех процессов OrionBootstrapper. Результат сразу пушится в git.

param(
    [string]$OutDir = "capture7",
    [string]$Branch = "arena/fe0cbf64-connect",
    [int]$Samples = 20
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
function Push([string]$msg) {
    try {
        git add -f $OutDir 2>&1 | Out-Null
        git -c user.name="github-actions[bot]" -c user.email="41898282+github-actions[bot]@users.noreply.github.com" commit -q -m "$msg [skip ci]" 2>&1 | Out-Null
        git push -q origin "HEAD:$Branch" 2>&1 | Out-Null
        Write-Host "  pushed: $msg"
    } catch { Write-Host "  push failed: $_" }
}

$root = Join-Path $env:LOCALAPPDATA "OrionOnline"
$exe = Join-Path $root "OrionBootstrapper.exe"
if (-not (Test-Path -LiteralPath $exe)) {
    Start-Process -FilePath (Resolve-Path ".\OrionSetup.exe") -ArgumentList "/VERYSILENT","/SUPPRESSMSGBOXES","/NORESTART","/SP-","/LOG=$OutDir\install.log" | Out-Null
    for ($w = 0; $w -lt 120 -and -not (Test-Path -LiteralPath $exe); $w += 2) { Start-Sleep -Seconds 2 }
}

# mesa: полный набор, включая EGL/GLES (на случай ANGLE-эмуляции в libGDX)
$rel = Invoke-RestMethod -Uri "https://api.github.com/repos/pal1000/mesa-dist-win/releases/latest" -Headers @{ 'User-Agent'='ci' }
$asset = ($rel.assets | Where-Object { $_.name -like '*release-msvc.7z' } | Select-Object -First 1)
Invoke-WebRequest -Uri $asset.browser_download_url -OutFile mesa.7z
& 7z e mesa.7z "-omesa_tmp" -y "x64\opengl32.dll" "x64\libgallium_wgl.dll" "x64\dxil.dll" "x64\libEGL.dll" "x64\libGLESv2.dll" 2>&1 | Select-Object -Last 2
Get-ChildItem mesa_tmp -File | ForEach-Object { Write-Host "  mesa: $($_.Name) $($_.Length)" }
foreach ($t in @($root, (Join-Path $root "launcher"))) {
    New-Item -ItemType Directory -Force -Path $t | Out-Null
    Get-ChildItem mesa_tmp -File | ForEach-Object { Copy-Item -LiteralPath $_.FullName -Destination $t -Force }
}

$env:GALLIUM_DRIVER = 'llvmpipe'
$env:MESA_LOADER_DRIVER_OVERRIDE = 'llvmpipe'
$env:LIBGL_ALWAYS_SOFTWARE = '1'
$env:MESA_GL_VERSION_OVERRIDE = '4.6'
$env:MESA_GLSL_VERSION_OVERRIDE = '460'
# LWJGL: подробный лог и явный путь к нативным библиотекам
$env:LWJGL_DEBUG = 'true'

$proc = Start-Process -FilePath $exe -WorkingDirectory $root -PassThru `
    -RedirectStandardOutput "$OutDir\run.stdout.txt" -RedirectStandardError "$OutDir\run.stderr.txt"

$trace = @()
for ($i = 1; $i -le $Samples; $i++) {
    Start-Sleep -Seconds 1
    $procs = Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -match 'Orion|java|jvm' -or $_.ParentProcessId -eq $proc.Id -or $_.ProcessId -eq $proc.Id }
    $trace += "--- t=$i s ---"
    foreach ($p in $procs) {
        $trace += ("pid={0} ppid={1} name={2} ws={3} cmd={4}" -f $p.ProcessId, $p.ParentProcessId, $p.Name, $p.WorkingSetSize, $p.CommandLine)
        if ($p.Name -match 'Orion') {
            try {
                $mods = (Get-Process -Id $p.ProcessId).Modules |
                    Where-Object { $_.ModuleName -match 'opengl|glfw|lwjgl|gallium|dxil|d3d|egl|gles|OrionLauncher|jvm|skija' } |
                    ForEach-Object { "$($_.ModuleName)=$($_.FileName)" }
                $trace += "    modules: " + ($mods -join ' ; ')
            } catch { $trace += "    modules: $($_.Exception.Message)" }
        }
    }
    Save-Shot ("t{0:d2}" -f $i)
}
$trace | Set-Content -LiteralPath "$OutDir\trace.txt" -Encoding UTF8
$trace | Where-Object { $_ -match 'modules:' } | Select-Object -First 6 | ForEach-Object { Write-Host $_ }

Write-Host "== stderr =="
Get-Content "$OutDir\run.stderr.txt" -ErrorAction SilentlyContinue | Select-Object -First 40 | Write-Host
Write-Host "== stdout =="
Get-Content "$OutDir\run.stdout.txt" -ErrorAction SilentlyContinue | Select-Object -First 40 | Write-Host
Stop-Process -Name "OrionBootstrapper" -Force -ErrorAction SilentlyContinue
Get-ChildItem -LiteralPath $root -Recurse -File -ErrorAction SilentlyContinue |
    ForEach-Object { "{0}`t{1}" -f $_.FullName, $_.Length } | Set-Content -LiteralPath "$OutDir\files.txt" -Encoding UTF8
Push "capture7: process trace"
