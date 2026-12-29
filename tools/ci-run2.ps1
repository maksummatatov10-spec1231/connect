# ci-run2.ps1 — то же, но БЕЗ убийства лаунчера. В прошлом прогоне скрипт считал
# «запуск закончился», когда завершался родительский бутстраппер, и сразу гасил
# всех OrionBootstrapper — включая только что стартовавший лаунчер. Отсюда
# мгновенные падения на 5-й секунде. Теперь ждём, пока не останется НИ ОДНОГО
# процесса, и снимаем скриншоты всё это время.
#
# ci-run.ps1 — финальный прогон: mesa уже подменяет System32\opengl32.dll, значит
# в процессе одна копия opengl32 и лаунчер стартует (в capture10 видно окно
# "Orion Launcher"). Дальше надо дать ему доработать: несколько запусков подряд,
# скриншоты на каждое изменение набора окон, чтение диалогов, дерево файлов.
#
# ВАЖНО: mesa НЕ кладём рядом с exe — иначе в процессе снова окажется две копии
# opengl32.dll (именно это ломало запуск в capture2..capture8).

param(
    [string]$OutDir = "capture12",
    [string]$Branch = "arena/fe0cbf64-connect",
    [int]$Launches = 4,
    [int]$PerLaunch = 300,
    [int]$TotalMinutes = 22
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
function Get-Win { (Get-Process | Where-Object { $_.MainWindowTitle } | ForEach-Object { "$($_.ProcessName)|$($_.MainWindowTitle)" }) -join ' ;; ' }

function Handle-Dialogs([int]$l, [int]$t) {
    try {
        $r = [System.Windows.Automation.AutomationElement]::RootElement
        foreach ($w in $r.FindAll([System.Windows.Automation.TreeScope]::Children, [System.Windows.Automation.Condition]::TrueCondition)) {
            $n = $w.Current.Name
            if ($n -notmatch 'Orion' -or $n -match 'Updater|Launcher') { continue }
            $texts = @(); $btns = @()
            foreach ($e in $w.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)) {
                if ($e.Current.ControlType.ProgrammaticName -eq 'ControlType.Text' -and $e.Current.Name) { $texts += $e.Current.Name }
                if ($e.Current.ControlType.ProgrammaticName -eq 'ControlType.Button' -and $e.Current.Name) { $btns += , @{ El = $e; N = $e.Current.Name } }
            }
            Add-Content -LiteralPath "$OutDir\dialogs.txt" -Value ("l={0} t={1} win='{2}' texts=[{3}] buttons=[{4}]" -f $l, $t, $n, ($texts -join ' | '), (($btns | ForEach-Object { $_.N }) -join ',')) -Encoding UTF8
            Save-Shot ("dlg_l{0}_t{1:d3}" -f $l, $t)
        }
    } catch {}
}

$root = Join-Path $env:LOCALAPPDATA "OrionOnline"
$exe = Join-Path $root "OrionBootstrapper.exe"

if (-not (Test-Path -LiteralPath $exe)) {
    Start-Process -FilePath (Resolve-Path ".\OrionSetup.exe") -ArgumentList "/VERYSILENT","/SUPPRESSMSGBOXES","/NORESTART","/SP-","/LOG=$OutDir\install.log" | Out-Null
    for ($w = 0; $w -lt 120 -and -not (Test-Path -LiteralPath $exe); $w += 2) { Start-Sleep -Seconds 2 }
}

# Всегда подменяем System32\opengl32.dll на mesa: у раннера там родная заглушка
# GDI (999 424 B), у mesa — 139 264 B, так что проверять надо не размер, а факт
# подмены. Файл принадлежит TrustedInstaller'у -> takeown + icacls.
Write-Host "== system opengl32 -> mesa =="
$rel = Invoke-RestMethod -Uri "https://api.github.com/repos/pal1000/mesa-dist-win/releases/latest" -Headers @{ 'User-Agent'='ci' }
$asset = ($rel.assets | Where-Object { $_.name -like '*release-msvc.7z' } | Select-Object -First 1)
Invoke-WebRequest -Uri $asset.browser_download_url -OutFile mesa.7z
& 7z e mesa.7z "-omesa_tmp" -y "x64\opengl32.dll" "x64\libgallium_wgl.dll" "x64\dxil.dll" 2>&1 | Select-Object -Last 1
$mesaFull = (Resolve-Path mesa_tmp).Path
$mesaHash = (Get-FileHash "$mesaFull\opengl32.dll" -Algorithm SHA256).Hash
& takeown /f "C:\Windows\System32\opengl32.dll" | Out-Null
& icacls "C:\Windows\System32\opengl32.dll" /grant "*S-1-5-32-544:(F)" | Out-Null
Copy-Item "$mesaFull\opengl32.dll" "C:\Windows\System32\opengl32.dll" -Force
Copy-Item "$mesaFull\libgallium_wgl.dll" "C:\Windows\System32\libgallium_wgl.dll" -Force
Copy-Item "$mesaFull\dxil.dll" "C:\Windows\System32\dxil.dll" -Force
"system opengl32 replaced: $(((Get-FileHash 'C:\Windows\System32\opengl32.dll' -Algorithm SHA256).Hash) -eq $mesaHash)" | Tee-Object -FilePath "$OutDir\sysgl.txt"
Write-Host "system opengl32 size: $((Get-Item 'C:\Windows\System32\opengl32.dll').Length)"
$env:GALLIUM_DRIVER = 'llvmpipe'; $env:MESA_LOADER_DRIVER_OVERRIDE = 'llvmpipe'
$env:LIBGL_ALWAYS_SOFTWARE = '1'; $env:MESA_GL_VERSION_OVERRIDE = '4.6'; $env:MESA_GLSL_VERSION_OVERRIDE = '460'

$deadline = (Get-Date).AddMinutes($TotalMinutes)
$last = ''; $log = @()
for ($i = 1; $i -le $Launches -and (Get-Date) -lt $deadline; $i++) {
    Write-Host "== launch $i"
    $p = Start-Process -FilePath $exe -WorkingDirectory $root -PassThru `
        -RedirectStandardOutput "$OutDir\run$i.out.txt" -RedirectStandardError "$OutDir\run$i.err.txt"
    $t = 0
    while ($t -lt $PerLaunch -and (Get-Date) -lt $deadline) {
        Start-Sleep -Seconds 5; $t += 5
        $w = Get-Win
        # скриншот каждые 10 с: UI может перерисовываться в том же окне
        if (($t % 10) -eq 0) { Save-Shot ("l{0}_t{1:d3}" -f $i, $t) }
        Handle-Dialogs $i $t
        $alive = @(Get-Process -Name "OrionBootstrapper" -ErrorAction SilentlyContinue).Count
        $size = ((Get-ChildItem -LiteralPath $root -Recurse -File -ErrorAction SilentlyContinue | Measure-Object Length -Sum).Sum) / 1MB
        $line = "l={0} t={1} procs={2} size={3:N0}MiB win=[{4}]" -f $i, $t, $alive, $size, $w
        Write-Host "  $line"; $log += $line
        if ($alive -eq 0 -and $p.HasExited) { Write-Host "  all processes finished"; break }
    }
    Get-Content "$OutDir\run$i.err.txt" -ErrorAction SilentlyContinue | Select-Object -First 10 | ForEach-Object { Write-Host "  err| $_" }
    Save-Shot ("l{0}_end" -f $i)
    Stop-Process -Name "OrionBootstrapper" -Force -ErrorAction SilentlyContinue
    Start-Sleep -Seconds 3
    Get-ChildItem -LiteralPath $root -Recurse -File -ErrorAction SilentlyContinue |
        ForEach-Object { "{0}`t{1}" -f $_.FullName, $_.Length } | Set-Content -LiteralPath "$OutDir\files$i.txt" -Encoding UTF8
    Push "capture12: launch $i"
}
$log | Set-Content -LiteralPath "$OutDir\log.txt" -Encoding UTF8
Push "capture12: log"
