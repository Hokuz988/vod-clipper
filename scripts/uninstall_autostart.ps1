foreach ($c in "server", "worker") {
  Unregister-ScheduledTask -TaskName "vod-clipper-$c" -Confirm:$false -ErrorAction SilentlyContinue
  Remove-Item -ErrorAction SilentlyContinue (Join-Path ([Environment]::GetFolderPath("Startup")) "vod-clipper-$c.cmd")
}
Write-Host "inicialização automática removida"
