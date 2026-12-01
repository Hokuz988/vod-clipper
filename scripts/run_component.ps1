# Mantém um componente (server ou worker) rodando; reinicia se cair. Logs em DATA_DIR\logs (UTF-8).
param([Parameter(Mandatory)][ValidateSet("server","worker")][string]$Component)
$ErrorActionPreference = "Continue"
$repo = Split-Path -Parent $PSScriptRoot
$py = Join-Path $repo ".venv\Scripts\python.exe"
$dataDir = "D:\vod-clipper-data"
$envFile = Join-Path $repo ".env"
if (Test-Path $envFile) {
  $line = Select-String -Path $envFile -Pattern '^\s*DATA_DIR\s*=\s*(.+)$' | Select-Object -First 1
  if ($line) { $dataDir = $line.Matches[0].Groups[1].Value.Trim() }
}
$logDir = Join-Path $dataDir "logs"
New-Item -ItemType Directory -Force $logDir | Out-Null
$env:PYTHONIOENCODING = "utf-8"
$env:PYTHONUNBUFFERED = "1"
Set-Location $repo
$mod = if ($Component -eq "server") { "server" } else { "worker daemon" }
$delay = 5
while ($true) {
  $log = Join-Path $logDir ("{0}-{1}.log" -f $Component, (Get-Date -Format "yyyy-MM-dd"))
  [IO.File]::AppendAllText($log, "$(Get-Date -Format s) iniciando $Component`r`n")
  $started = Get-Date
  # cmd grava os bytes como vêm (UTF-8); o '>>' do PowerShell 5 gravaria UTF-16
  cmd.exe /c "`"$py`" -m $mod >> `"$log`" 2>&1"
  [IO.File]::AppendAllText($log, "$(Get-Date -Format s) $Component saiu (codigo $LASTEXITCODE); reiniciando em $delay s`r`n")
  # se rodou bem por um tempo, zera o atraso; se cai em loop, aumenta até 5 min
  if (((Get-Date) - $started).TotalMinutes -gt 10) { $delay = 5 } else { $delay = [Math]::Min($delay * 2, 300) }
  Start-Sleep -Seconds $delay
}
