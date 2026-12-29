# ci-capture4.ps1 — четвёртый заход: программный OpenGL регистрируется
# системно (mesa opengl32.dll в System32), чтобы его подхватывал не только
# бутстраппер, но и отдельный процесс OrionLauncher (у него свой JDK в
# launcher\, и DLL из родительского каталога он не видит).
#
# Плюс: диалоги ошибок читаются через UI Automation (текст в dialogs.txt) и
# автоматически закрываются, чтобы лаунчер не стоял на модальном окне.
#
# Итог: полное дерево файлов, все манифесты/логи, скриншоты ключевых моментов.

param(
    [int]$TotalMinutes = 25,
    [int]$MaxLaunches = 8,
    [int]$WindowSeconds = 240,
    [string]$OutDir = "capture4"
)

$ErrorActionPreference = 'Continue'
$ProgressPreference = 'SilentlyContinue'
New-Item -ItemType Directory -Force -Path $OutDir, "$OutDir\shots" | Out-Null

Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
try {
    Add-Type -AssemblyName UIAutomationClient
    Add-Type -AssemblyName UIAutomationTypes
} catch { Write-Host "UIAutomation unavailable: $_" }

$root = Join-Path $env:LOCALAPPDATA "OrionOnline"
$exe = Join-Path $root "OrionBootstrapper.exe"
$dialogLog = Join-Path $OutDir "dialogs.txt"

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

# читает текст и кнопки окон-диалогов, жмёт Ok/Close
function Handle-Dialogs([int]$launch, [int]$t) {
    if (-not ([System.Management.Automation.PSTypeName]'System.Windows.Automation.AutomationElement').Type) { return }
    try {
        $rootEl = [System.Windows.Automation.AutomationElement]::RootElement
        foreach ($w in $rootEl.FindAll([System.Windows.Automation.TreeScope]::Children, [System.Windows.Automation.Condition]::TrueCondition)) {
            $name = $w.Current.Name
            if ($name -notmatch 'Orion') { continue }
            if ($name -eq 'Orion Updater') { continue }        # это главное окно, не трогаем
            $pid_ = $w.Current.ProcessId
            $texts = @()
            $buttons = @()
            $all = $w.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
            foreach ($e in $all) {
                switch ($e.Current.ControlType.ProgrammaticName) {
                    'ControlType.Text'   { if ($e.Current.Name) { $texts += $e.Current.Name } }
                    'ControlType.Button' { if ($e.Current.Name) { $buttons += , @{ El = $e; Name = $e.Current.Name } } }
                }
            }
            $line = "launch=$launch t=$t pid=$pid_ window='$name' texts=[$($texts -join ' | ')] buttons=[$(($buttons | ForEach-Object { $_.Name }) -join ',')]"
            Write-Host "  DIALOG $line"
            Add-Content -LiteralPath $dialogLog -Value $line -Encoding UTF8
            Save-Shot ("dlg_l{0:d2}_t{1:d3}" -f $launch, $t)
            foreach ($b in $buttons) {
                if ($b.Name -match '^(Ok|OK|ОК|Close|Закрыть|Continue|Продолжить|Retry|Повторить)$') {
                    try {
                        $b.El.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
                        Write-Host "  pressed '$($b.Name)'"
                    } catch { Write-Host "  press failed: $_" }
                }
            }
        }
    } catch { Write-Host "dialogs: $_" }
}

# ---------- установка ----------
if (-not (Test-Path -LiteralPath $exe)) {
    Write-Host "== installing =="
    Start-Process -FilePath (Resolve-Path ".\OrionSetup.exe") `
        -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/SP-", "/LOG=$OutDir\install.log" | Out-Null
    for ($w = 0; $w -lt 120 -and -not (Test-Path -LiteralPath $exe); $w += 2) { Start-Sleep -Seconds 2 }
}
Write-Host "exe: $(Test-Path -LiteralPath $exe)"

# ---------- mesa: системно + рядом ----------
Write-Host "== mesa =="
$rel = Invoke-RestMethod -Uri "https://api.github.com/repos/pal1000/mesa-dist-win/releases/latest" -Headers @{ 'User-Agent' = 'ci' }
$asset = ($rel.assets | Where-Object { $_.name -like '*release-msvc.7z' } | Select-Object -First 1)
Write-Host "asset: $($asset.name)"
Invoke-WebRequest -Uri $asset.browser_download_url -OutFile mesa.7z
& 7z e mesa.7z "-omesa_tmp" -y "x64\opengl32.dll" "x64\libgallium_wgl.dll" "x64\dxil.dll" 2>&1 | Select-Object -Last 2
$targets = @($root, (Join-Path $root "launcher"), "C:\Windows\System32")
foreach ($t in $targets) {
    if (-not (Test-Path -LiteralPath $t)) { New-Item -ItemType Directory -Force -Path $t | Out-Null }
    Get-ChildItem -LiteralPath mesa_tmp -File | ForEach-Object {
        try { Copy-Item -LiteralPath $_.FullName -Destination $t -Force; Write-Host "  $($_.Name) -> $t" }
        catch { Write-Host "  copy failed to $t : $_" }
    }
}
$env:GALLIUM_DRIVER = 'llvmpipe'
$env:LIBGL_ALWAYS_SOFTWARE = '1'
$env:MESA_GL_VERSION_OVERRIDE = '4.6'
$env:MESA_GLSL_VERSION_OVERRIDE = '460'

# ---------- запуски ----------
$deadline = (Get-Date).AddMinutes($TotalMinutes)
$launch = 0
$log = @()
$lastSig = ''
while ($launch -lt $MaxLaunches -and (Get-Date) -lt $deadline) {
    $launch++
    $so = Join-Path $OutDir ("run{0:d2}.stdout.txt" -f $launch)
    $se = Join-Path $OutDir ("run{0:d2}.stderr.txt" -f $launch)
    Write-Host "== launch $launch"
    $proc = Start-Process -FilePath $exe -WorkingDirectory $root -PassThru -RedirectStandardOutput $so -RedirectStandardError $se
    $t = 0
    while ($t -lt $WindowSeconds -and (Get-Date) -lt $deadline) {
        Start-Sleep -Seconds 5
        $t += 5
        $win = Get-Windows
        if ($win -ne $lastSig) { Save-Shot ("l{0:d2}_t{1:d3}s_sig" -f $launch, $t); $lastSig = $win }
        elseif ($t % 60 -eq 0) { Save-Shot ("l{0:d2}_t{1:d3}s" -f $launch, $t) }
        Handle-Dialogs $launch $t
        $alive = -not $proc.HasExited
        $line = ("launch={0} t={1,3}s alive={2} root={3:N0} MiB win=[{4}]" -f $launch, $t, $alive, ((Get-DirSize $root) / 1MB), $win)
        Write-Host "  $line"
        $log += $line
        if (-not $alive) { Write-Host "  exit $($proc.ExitCode)"; break }
    }
    Get-Content -LiteralPath $so -ErrorAction SilentlyContinue | Select-Object -First 25 | ForEach-Object { Write-Host "  out| $_" }
    Get-Content -LiteralPath $se -ErrorAction SilentlyContinue | Select-Object -First 25 | ForEach-Object { Write-Host "  err| $_" }
    Stop-Process -Name "OrionBootstrapper" -Force -ErrorAction SilentlyContinue
    Start-Sleep -Seconds 3
}
Save-Shot "zz_final"

# ---------- отчёт ----------
Stop-Process -Name "OrionBootstrapper" -Force -ErrorAction SilentlyContinue
Start-Sleep -Seconds 2
$lines = @("== run log ==") + $log + @("")
$candidates = @($root, (Join-Path $env:APPDATA "OrionOnline"), (Join-Path $env:PROGRAMDATA "OrionOnline"), (Join-Path $env:USERPROFILE "OrionOnline"))
$lines += "== candidate dirs =="
foreach ($d in $candidates) { $lines += ("{0}`t{1:N1} MiB`t{2}" -f $d, ((Get-DirSize $d) / 1MB), (Test-Path -LiteralPath $d)) }
$lines += ""
$lines += "== top level of C:\ (only >50 MiB) =="
Get-ChildItem "C:\" -Directory -ErrorAction SilentlyContinue | ForEach-Object {
    $s = (Get-DirSize $_.FullName) / 1MB
    if ($s -gt 50) { $lines += ("{0}`t{1:N0} MiB`t{2}" -f $_.Name, $s, $_.LastWriteTimeUtc) }
}
$lines += ""
$lines += "== files under OrionOnline =="
foreach ($d in $candidates) {
    Get-ChildItem -LiteralPath $d -Recurse -File -ErrorAction SilentlyContinue |
        ForEach-Object { $lines += ("{0}`t{1}`t{2}" -f $_.FullName, $_.Length, $_.LastWriteTimeUtc) }
}
$lines += ""
$lines += "== DNS cache =="
$lines += (Get-DnsClientCache -ErrorAction SilentlyContinue | Where-Object { $_.Entry -like '*orion*' } | ForEach-Object { "$($_.Entry) -> $($_.Data)" })
$lines | Set-Content -LiteralPath "$OutDir\tree.txt" -Encoding UTF8

foreach ($d in $candidates) {
    Get-ChildItem -LiteralPath $d -Recurse -File -ErrorAction SilentlyContinue |
        Where-Object { $_.Length -lt 4000000 -and ($_.Extension -in '.json', '.ormf', '.log', '.txt', '.yml', '.yaml', '.cfg', '.properties', '.xml') -and $_.Name -notlike '*.bak' } |
        ForEach-Object {
            $safe = ($_.FullName -replace '[\\/:*?"<>|]', '_')
            Copy-Item -LiteralPath $_.FullName -Destination "$OutDir\f-$safe" -Force -ErrorAction SilentlyContinue
        }
}
Write-Host "== done =="
