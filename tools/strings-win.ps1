# strings-win.ps1 — быстрый путь: не доводить GUI до конца, а вытащить из уже
# скачанных бинарей (новый бутстраппер 124 МБ + launcher\OrionLauncher.dll)
# адреса и имена файлов манифеста релиза. Тогда игру можно тянуть curl'ом без
# всякого GUI.
#
# 1. ставит Orion Online, кладёт mesa в System32 (иначе libGDX не создаст окно);
# 2. один короткий запуск, чтобы прошло самообновление и скачался launcher;
# 3. вытаскивает ASCII/UTF-16 строки из exe и dll и фильтрует по интересному;
# 4. пишет hits в -OutDir.

param(
    [string]$OutDir = "strings",
    [int]$RunSeconds = 75
)

$ErrorActionPreference = 'Continue'
$ProgressPreference = 'SilentlyContinue'
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null

$root = Join-Path $env:LOCALAPPDATA "OrionOnline"
$exe = Join-Path $root "OrionBootstrapper.exe"

if (-not (Test-Path -LiteralPath $exe)) {
    Write-Host "== install =="
    Start-Process -FilePath (Resolve-Path ".\OrionSetup.exe") `
        -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/SP-", "/LOG=$OutDir\install.log" | Out-Null
    for ($w = 0; $w -lt 120 -and -not (Test-Path -LiteralPath $exe); $w += 2) { Start-Sleep -Seconds 2 }
}

Write-Host "== mesa -> System32 =="
$rel = Invoke-RestMethod -Uri "https://api.github.com/repos/pal1000/mesa-dist-win/releases/latest" -Headers @{ 'User-Agent' = 'ci' }
$asset = ($rel.assets | Where-Object { $_.name -like '*release-msvc.7z' } | Select-Object -First 1)
Invoke-WebRequest -Uri $asset.browser_download_url -OutFile mesa.7z
& 7z e mesa.7z "-omesa_tmp" -y "x64\opengl32.dll" "x64\libgallium_wgl.dll" "x64\dxil.dll" 2>&1 | Select-Object -Last 1
foreach ($t in @($root, "C:\Windows\System32")) {
    Get-ChildItem -LiteralPath mesa_tmp -File | ForEach-Object { Copy-Item -LiteralPath $_.FullName -Destination $t -Force }
}
$env:GALLIUM_DRIVER = 'llvmpipe'; $env:LIBGL_ALWAYS_SOFTWARE = '1'
$env:MESA_GL_VERSION_OVERRIDE = '4.6'; $env:MESA_GLSL_VERSION_OVERRIDE = '460'

Write-Host "== one run ($RunSeconds s) to pull the launcher =="
$proc = Start-Process -FilePath $exe -WorkingDirectory $root -PassThru `
    -RedirectStandardOutput "$OutDir\run.stdout.txt" -RedirectStandardError "$OutDir\run.stderr.txt"
$t = 0
while ($t -lt $RunSeconds -and -not $proc.HasExited) { Start-Sleep -Seconds 5; $t += 5 }
Write-Host "t=$t exited=$($proc.HasExited)"
Get-Process -Name "OrionBootstrapper" -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
Start-Sleep -Seconds 2
Get-Content "$OutDir\run.stderr.txt" -ErrorAction SilentlyContinue | Select-Object -First 15 | Write-Host

Write-Host "== files =="
Get-ChildItem -LiteralPath $root -Recurse -File -ErrorAction SilentlyContinue |
    ForEach-Object { Write-Host ("  {0} {1}" -f $_.FullName, $_.Length) }

# ---------- строки ----------
$patterns = 'oriononline|/server/|/api/|\.ormf|manifest|Manifest|bundle|Bundle|\.pack|\.bin|https?://|release|artifact|sha256|ed25519|latest|version'
$rx = [regex]'[ -~]{8,}'
$targets = Get-ChildItem -LiteralPath $root -Recurse -File -ErrorAction SilentlyContinue |
    Where-Object { $_.Extension -in '.exe', '.dll' -and $_.Length -gt 100000 }

foreach ($f in $targets) {
    $name = ($f.FullName -replace '[\\/:*?"<>|]', '_')
    Write-Host "== strings: $($f.FullName) ($([math]::Round($f.Length / 1MB, 1)) MiB)"
    try {
        $bytes = [System.IO.File]::ReadAllBytes($f.FullName)
        $text = [System.Text.Encoding]::Latin1.GetString($bytes)
        $hits = New-Object System.Collections.Generic.HashSet[string]
        foreach ($m in $rx.Matches($text)) {
            if ($m.Value -match $patterns) { [void]$hits.Add($m.Value) }
        }
        $textU = [System.Text.Encoding]::Unicode.GetString($bytes)
        foreach ($m in $rx.Matches($textU)) {
            if ($m.Value -match $patterns) { [void]$hits.Add($m.Value) }
        }
        $bytes = $null; $text = $null; $textU = $null
        $hits | Sort-Object | Set-Content -LiteralPath (Join-Path $OutDir "hits$name.txt") -Encoding UTF8
        Write-Host "  hits: $($hits.Count)"
    } catch { Write-Host "  failed: $_" }
}

Write-Host "== done =="
