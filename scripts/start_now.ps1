# Inicia server e worker agora, em segundo plano (mesma coisa que acontece no logon).
$runner = Join-Path $PSScriptRoot "run_component.ps1"
foreach ($c in "server", "worker") {
  $t = Get-ScheduledTask -TaskName "vod-clipper-$c" -ErrorAction SilentlyContinue
  if ($t) { Start-ScheduledTask -TaskName "vod-clipper-$c"; Write-Host "[ok] $c iniciado (tarefa)" }
  else {
    Start-Process powershell.exe -WindowStyle Hidden -ArgumentList "-NoProfile -ExecutionPolicy Bypass -File `"$runner`" -Component $c"
    Write-Host "[ok] $c iniciado"
  }
  if ($c -eq "server") { Start-Sleep -Seconds 5 }
}
