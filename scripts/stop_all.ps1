# Para server e worker (o job em andamento retoma depois, do ponto onde parou).
foreach ($c in "server", "worker") { Stop-ScheduledTask -TaskName "vod-clipper-$c" -ErrorAction SilentlyContinue }
Get-CimInstance Win32_Process | Where-Object {
  $_.CommandLine -match 'run_component\.ps1' -or $_.CommandLine -match '-m (server|worker daemon)'
} | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue; Write-Host "parado pid $($_.ProcessId)" }
