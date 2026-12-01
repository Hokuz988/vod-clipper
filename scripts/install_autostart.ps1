# Registra server e worker para iniciarem no seu logon (Agendador de Tarefas, sem admin).
# Se o Agendador recusar, usa a pasta Inicializar do Windows.
$ErrorActionPreference = "Stop"
$runner = Join-Path $PSScriptRoot "run_component.ps1"
$ok = $true
foreach ($c in "server", "worker") {
  $name = "vod-clipper-$c"
  $arg = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$runner`" -Component $c"
  try {
    $action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument $arg
    $trigger = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
    if ($c -eq "worker") { $trigger.Delay = "PT30S" }  # dá tempo do server subir
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
      -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) -StartWhenAvailable
    $principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited
    Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Force | Out-Null
    Write-Host "[ok] tarefa agendada: $name"
  } catch {
    $ok = $false
    Write-Host "[aviso] Agendador recusou ($($_.Exception.Message)); usando a pasta Inicializar"
    $startup = [Environment]::GetFolderPath("Startup")
    $cmd = Join-Path $startup "$name.cmd"
    "@start `"`" /min powershell.exe $arg" | Out-File -Encoding ascii $cmd
    Write-Host "[ok] atalho criado: $cmd"
  }
}
Write-Host "Pronto. Para iniciar agora sem reiniciar: .\scripts\start_now.ps1"
