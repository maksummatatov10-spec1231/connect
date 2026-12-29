# strings2.ps1 — самый быстрый путь к URL манифеста: GUI не нужен вообще.
# Самообновление бутстраппера отрабатывает ДО создания окна, поэтому достаточно
# запустить exe без всякого OpenGL, дать ему скачать новый бутстраппер (124 МБ)
# и OrionLauncher.dll (99 МБ), а потом вытащить из них строки.
#
# Строки сканируются компилируемым C#-сканером (быстро на 100+ МБ).

param(
    [string]$OutDir = "strings2",
    [int]$RunSeconds = 90
)

$ErrorActionPreference = 'Continue'
$ProgressPreference = 'SilentlyContinue'
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null

Add-Type -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.IO;
using System.Text;
using System.Text.RegularExpressions;

public static class StringMiner {
    public static string[] Mine(string path, string filter, int minLen) {
        var rx = new Regex("[ -~]{" + minLen + ",}", RegexOptions.Compiled);
        var keep = new Regex(filter, RegexOptions.Compiled | RegexOptions.IgnoreCase);
        var hits = new HashSet<string>(StringComparer.Ordinal);
        byte[] buf = File.ReadAllBytes(path);
        string ascii = Encoding.Latin1.GetString(buf);
        foreach (Match m in rx.Matches(ascii)) if (keep.IsMatch(m.Value)) hits.Add(m.Value);
        ascii = null;
        string wide = Encoding.Unicode.GetString(buf);
        foreach (Match m in rx.Matches(wide)) if (keep.IsMatch(m.Value)) hits.Add(m.Value);
        wide = null; buf = null;
        var list = new List<string>(hits);
        list.Sort(StringComparer.Ordinal);
        return list.ToArray();
    }
}
'@ -ErrorAction SilentlyContinue

$root = Join-Path $env:LOCALAPPDATA "OrionOnline"
$exe = Join-Path $root "OrionBootstrapper.exe"

if (-not (Test-Path -LiteralPath $exe)) {
    Write-Host "== install =="
    Start-Process -FilePath (Resolve-Path ".\OrionSetup.exe") `
        -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/SP-", "/LOG=$OutDir\install.log" | Out-Null
    for ($w = 0; $w -lt 120 -and -not (Test-Path -LiteralPath $exe); $w += 2) { Start-Sleep -Seconds 2 }
}
Write-Host "exe: $(Test-Path -LiteralPath $exe)"

Write-Host "== one run, no GL, $RunSeconds s =="
$proc = Start-Process -FilePath $exe -WorkingDirectory $root -PassThru `
    -RedirectStandardOutput "$OutDir\run.stdout.txt" -RedirectStandardError "$OutDir\run.stderr.txt"
$t = 0
while ($t -lt $RunSeconds -and -not $proc.HasExited) { Start-Sleep -Seconds 5; $t += 5 }
Write-Host "t=$t exited=$($proc.HasExited)"
Get-Process -Name "OrionBootstrapper" -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
Start-Sleep -Seconds 3

Write-Host "== files =="
$files = Get-ChildItem -LiteralPath $root -Recurse -File -ErrorAction SilentlyContinue
$files | ForEach-Object { Write-Host ("  {0} {1}" -f $_.FullName, $_.Length) }
$files | ForEach-Object { "{0}`t{1}" -f $_.FullName, $_.Length } | Set-Content -LiteralPath "$OutDir\files.txt" -Encoding UTF8

$pattern = 'oriononline|/server/|\.ormf|manifest|/launcher|/api/|bundle|artifact|sha256|ed25519|https?://'
foreach ($f in ($files | Where-Object { $_.Extension -in '.exe', '.dll' -and $_.Length -gt 500000 })) {
    Write-Host "== mine $($f.Name) ($([math]::Round($f.Length / 1MB, 1)) MiB)"
    try {
        $hits = [StringMiner]::Mine($f.FullName, $pattern, 8)
        $hits | Set-Content -LiteralPath "$OutDir\hits-$($f.Name).txt" -Encoding UTF8
        Write-Host "  hits: $($hits.Count)"
    } catch { Write-Host "  failed: $_" }
}

Write-Host "== done =="
