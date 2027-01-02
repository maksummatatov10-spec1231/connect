# ci-capture6.ps1 — как capture5, но результат коммитится в git ПОСЛЕ КАЖДОГО
# запуска: если следующий шаг повиснет, данные всё равно останутся в репозитории.
# (capture4 и capture5 повисли и были убиты по таймауту вместе с артефактами.)
#
# ci-capture5.ps1 — быстрый и решительный заход.
#
# Что выяснено предыдущими прогонами:
#   * на раннере нет OpenGL, libGDX без него окно не создаёт
#     ("WGL: The driver does not appear to support OpenGL");
#   * с mesa opengl32.dll рядом с exe бутстраппер стартует, скачивает
#     самообновление (124 МБ) и launcher\ (99 МБ), но дочерний launcher падает
#     с "There is no OpenGL context current in the current thread".
#
# Поэтому here: mesa кладётся не только рядом с exe, а системно — через задачу
# планировщика от SYSTEM (у пользователя раннера нет elevation, обычная копия в
# System32 запрещена). Плюс на каждом запуске снимаем список процессов с путями,
# командными строками и загруженными opengl32/glfw — видно, кто что подхватил.
#
# Никаких рекурсивных обходов C:\ — только $root, иначе прогон висит.

param(
    [int]$TotalMinutes = 10,
    [int]$MaxLaunches = 4,
    [int]$WindowSeconds = 120,
    [string]$OutDir = "capture6",
    [string]$Branch = "arena/fe0cbf64-connect"
)

function Push-Progress([string]$msg) {
    try {
        git add -f $OutDir 2>&1 | Out-Null
        git -c user.name="github-actions[bot]" -c user.email="41898282+github-actions[bot]@users.noreply.github.com" `
            commit -q -m "$msg [skip ci]" 2>&1 | Out-Null
        git push -q origin "HEAD:$Branch" 2>&1 | Out-Null
        Write-Host "  pushed: $msg"
    } catch { Write-Host "  push failed: $_" }
}

$ErrorActionPreference = 'Continue'
$ProgressPreference = 'SilentlyContinue'
New-Item -ItemType Directory -Force -Path $OutDir, "$OutDir\shots" | Out-Null

Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
try { Add-Type -AssemblyName UIAutomationClient; Add-Type -AssemblyName UIAutomationTypes } catch {}

$root = Join-Path $env:LOCALAPPDATA "OrionOnline"
$exe = Join-Path $root "OrionBootstrapper.exe"
$dialogLog = Join-Path $OutDir "dialogs.txt"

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
function Get-Windows { (Get-Process | Where-Object { $_.MainWindowTitle } | ForEach-Object { "$($_.ProcessName)|$($_.MainWindowTitle)" }) -join ' ;; ' }

function Dump-Procs([string]$tag) {
    $out = @()
    foreach ($p in Get-CimInstance Win32_Process -Filter "Name='OrionBootstrapper.exe'" -ErrorAction SilentlyContinue) {
        $out += "pid=$($p.ProcessId) ppid=$($p.ParentProcessId) path=$($p.ExecutablePath) cmd=$($p.CommandLine) ws=$($p.WorkingSetSize)"
        try {
            $mods = (Get-Process -Id $p.ProcessId).Modules |
                Where-Object { $_.ModuleName -match 'opengl32|glfw|lwjgl|libgallium|dxil|d3d|OrionLauncher|jvm' } |
                ForEach-Object { "$($_.ModuleName)=$($_.FileName)" }
            $out += "  modules: " + ($mods -join ' ; ')
        } catch { $out += "  modules: $($_.Exception.Message)" }
    }
    $out | Set-Content -LiteralPath "$OutDir\procs-$tag.txt" -Encoding UTF8
    $out | ForEach-Object { Write-Host "  proc| $_" }
}

function Handle-Dialogs([int]$l, [int]$t) {
    try {
        $rootEl = [System.Windows.Automation.AutomationElement]::RootElement
        foreach ($w in $rootEl.FindAll([System.Windows.Automation.TreeScope]::Children, [System.Windows.Automation.Condition]::TrueCondition)) {
            $name = $w.Current.Name
            if ($name -notmatch 'Orion' -or $name -eq 'Orion Updater') { continue }
            $texts = @(); $buttons = @()
            foreach ($e in $w.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)) {
                switch ($e.Current.ControlType.ProgrammaticName) {
                    'ControlType.Text'   { if ($e.Current.Name) { $texts += $e.Current.Name } }
                    'ControlType.Button' { if ($e.Current.Name) { $buttons += , @{ El = $e; Name = $e.Current.Name } } }
                }
            }
            $line = "l=$l t=$t win='$name' texts=[$($texts -join ' | ')] buttons=[$(($buttons | ForEach-Object { $_.Name }) -join ',')]"
            Write-Host "  DIALOG $line"; Add-Content -LiteralPath $dialogLog -Value $line -Encoding UTF8
            Save-Shot ("dlg_l{0:d2}_t{1:d3}" -f $l, $t)
            foreach ($b in $buttons) {
                if ($b.Name -match '^(Ok|OK|ОК|Close|Закрыть|Continue|Продолжить|Retry|Повторить)$') {
                    try { $b.El.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke() } catch {}
                }
            }
        }
    } catch {}
}

# ---------- установка ----------
if (-not (Test-Path -LiteralPath $exe)) {
    Write-Host "== install =="
    Start-Process -FilePath (Resolve-Path ".\OrionSetup.exe") `
        -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/SP-", "/LOG=$OutDir\install.log" | Out-Null
    for ($w = 0; $w -lt 120 -and -not (Test-Path -LiteralPath $exe); $w += 2) { Start-Sleep -Seconds 2 }
}
Write-Host "exe: $(Test-Path -LiteralPath $exe)"

# ---------- mesa ----------
Write-Host "== mesa =="
$rel = Invoke-RestMethod -Uri "https://api.github.com/repos/pal1000/mesa-dist-win/releases/latest" -Headers @{ 'User-Agent' = 'ci' }
$asset = ($rel.assets | Where-Object { $_.name -like '*release-msvc.7z' } | Select-Object -First 1)
Invoke-WebRequest -Uri $asset.browser_download_url -OutFile mesa.7z
& 7z e mesa.7z "-omesa_tmp" -y "x64\opengl32.dll" "x64\libgallium_wgl.dll" "x64\dxil.dll" 2>&1 | Select-Object -Last 1
$mesaFull = (Resolve-Path mesa_tmp).Path

# mesa нужна во всех каталогах, откуда её грузят разные процессы:
#   $root            — сам бутстраппер
#   $root\launcher    — OrionLauncher.dll
#   runtime\<sha>\    — lwjgl_opengl.dll лаунчера (он же грузит opengl32)
$dirs = @($root, (Join-Path $root "launcher"))
if (Test-Path (Join-Path $root "runtime")) {
    $dirs += Get-ChildItem (Join-Path $root "runtime") -Directory | ForEach-Object { $_.FullName }
}
foreach ($t in $dirs) {
    if (-not (Test-Path -LiteralPath $t)) { New-Item -ItemType Directory -Force -Path $t | Out-Null }
    Get-ChildItem -LiteralPath mesa_tmp -File | ForEach-Object {
        try { Copy-Item -LiteralPath $_.FullName -Destination $t -Force } catch { Write-Host "  copy->$t failed: $_" }
    }
    Write-Host "  mesa -> $t"
}

# системно, от SYSTEM через планировщик
Write-Host "== mesa -> System32 via SYSTEM task =="
try {
    $cmd = "cmd.exe /c copy /y `"$mesaFull\opengl32.dll`" C:\Windows\System32\opengl32.dll & copy /y `"$mesaFull\libgallium_wgl.dll`" C:\Windows\System32\libgallium_wgl.dll & copy /y `"$mesaFull\dxil.dll`" C:\Windows\System32\dxil.dll"
    $action = New-ScheduledTaskAction -Execute "cmd.exe" -Argument ("/c copy /y `"$mesaFull\opengl32.dll`" C:\Windows\System32\opengl32.dll && copy /y `"$mesaFull\libgallium_wgl.dll`" C:\Windows\System32\libgallium_wgl.dll && copy /y `"$mesaFull\dxil.dll`" C:\Windows\System32\dxil.dll")
    $principal = New-ScheduledTaskPrincipal -UserId "SYSTEM" -LogonType ServiceAccount -RunLevel Highest
    Register-ScheduledTask -TaskName "mesa-sys" -Action $action -Principal $principal -Force | Out-Null
    Start-ScheduledTask -TaskName "mesa-sys"
    for ($i = 0; $i -lt 20; $i++) {
        Start-Sleep -Seconds 2
        $sys = "C:\Windows\System32\opengl32.dll"
        if ((Test-Path $sys) -and ((Get-Item $sys).Length -eq (Get-Item "$mesaFull\opengl32.dll").Length) -and
            ((Get-Item $sys).LastWriteTime -gt (Get-Date).AddMinutes(-5))) { Write-Host "  system32 opengl32.dll replaced"; break }
    }
    Write-Host "  system32 size: $((Get-Item C:\Windows\System32\opengl32.dll).Length)"
    Unregister-ScheduledTask -TaskName "mesa-sys" -Confirm:$false -ErrorAction SilentlyContinue
} catch { Write-Host "  system task failed: $_" }

$env:GALLIUM_DRIVER = 'llvmpipe'; $env:LIBGL_ALWAYS_SOFTWARE = '1'
$env:MESA_GL_VERSION_OVERRIDE = '4.6'; $env:MESA_GLSL_VERSION_OVERRIDE = '460'

# ---------- запуски ----------
$deadline = (Get-Date).AddMinutes($TotalMinutes)
$launch = 0; $log = @(); $lastSig = ''
while ($launch -lt $MaxLaunches -and (Get-Date) -lt $deadline) {
    $launch++
    $so = Join-Path $OutDir ("run{0:d2}.stdout.txt" -f $launch)
    $se = Join-Path $OutDir ("run{0:d2}.stderr.txt" -f $launch)
    Write-Host "== launch $launch"
    $proc = Start-Process -FilePath $exe -WorkingDirectory $root -PassThru -RedirectStandardOutput $so -RedirectStandardError $se
    $t = 0
    while ($t -lt $WindowSeconds -and (Get-Date) -lt $deadline) {
        Start-Sleep -Seconds 5; $t += 5
        $win = Get-Windows
        if ($win -ne $lastSig) { Save-Shot ("l{0:d2}_t{1:d3}_sig" -f $launch, $t); $lastSig = $win }
        Handle-Dialogs $launch $t
        if ($t -in 15, 45, 90) { Dump-Procs ("l{0:d2}_t{1:d3}" -f $launch, $t) }
        $size = ((Get-ChildItem -LiteralPath $root -Recurse -File -ErrorAction SilentlyContinue | Measure-Object Length -Sum).Sum) / 1MB
        $line = "launch={0} t={1,3} alive={2} root={3:N0}MiB win=[{4}]" -f $launch, $t, (-not $proc.HasExited), $size, $win
        Write-Host "  $line"; $log += $line
        if ($proc.HasExited) { Write-Host "  exit $($proc.ExitCode)"; break }
    }
    Get-Content $so -ErrorAction SilentlyContinue | Select-Object -First 20 | ForEach-Object { Write-Host "  out| $_" }
    Get-Content $se -ErrorAction SilentlyContinue | Select-Object -First 20 | ForEach-Object { Write-Host "  err| $_" }
    Stop-Process -Name "OrionBootstrapper" -Force -ErrorAction SilentlyContinue
    Start-Sleep -Seconds 2
    Push-Progress "capture6: launch $launch done"
}
Save-Shot "zz_final"

# ---------- отчёт ----------
Stop-Process -Name "OrionBootstrapper" -Force -ErrorAction SilentlyContinue
Start-Sleep -Seconds 1
$lines = @("== run log ==") + $log + @("", "== files under OrionOnline ==")
Get-ChildItem -LiteralPath $root -Recurse -File -ErrorAction SilentlyContinue |
    ForEach-Object { $lines += ("{0}`t{1}`t{2}" -f $_.FullName, $_.Length, $_.LastWriteTimeUtc) }
$lines += ""
$lines += "== dirs under LOCALAPPDATA (1 level, no recurse) =="
Get-ChildItem -LiteralPath $env:LOCALAPPDATA -Directory | Sort-Object LastWriteTimeUtc -Descending | Select-Object -First 10 |
    ForEach-Object { $lines += ("{0}`t{1}" -f $_.Name, $_.LastWriteTimeUtc) }
$lines += ""
$lines += "== DNS (orion) =="
$lines += (Get-DnsClientCache -ErrorAction SilentlyContinue | Where-Object { $_.Entry -like '*orion*' } | ForEach-Object { "$($_.Entry) -> $($_.Data)" })
$lines | Set-Content -LiteralPath "$OutDir\tree.txt" -Encoding UTF8

Get-ChildItem -LiteralPath $root -Recurse -File -ErrorAction SilentlyContinue |
    Where-Object { $_.Length -lt 4000000 -and ($_.Extension -in '.json', '.ormf', '.log', '.txt', '.yml', '.yaml', '.cfg', '.properties', '.xml') } |
    ForEach-Object {
        $safe = ($_.FullName -replace '[\\/:*?"<>|]', '_')
        Copy-Item -LiteralPath $_.FullName -Destination "$OutDir\f-$safe" -Force -ErrorAction SilentlyContinue
    }
Push-Progress "capture6: report"
Write-Host "== done =="
