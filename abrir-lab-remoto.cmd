@echo off
rem Abre o Laboratorio de Cortes no Remote Control do Claude Code.
rem Depois e so abrir claude.ai/code ou o app Claude no celular e escolher "Laboratorio de Cortes".
rem Cada sessao nova roda AQUI no PC (disco D:, GPU, venv). Deixe esta janela aberta e o PC ligado.
rem Fechar a janela (ou Ctrl+C) encerra o acesso remoto.
rem
rem O Remote Control so aceita o endereco oficial da Anthropic. O settings.json global manda o Claude Code
rem pelo proxy local (caveman, 127.0.0.1:8787); o arquivo abaixo troca isso so nas sessoes remotas.
chcp 65001 >nul
cd /d "%~dp0"
set "ANTHROPIC_BASE_URL="
set "RC_SETTINGS=%USERPROFILE%\.claude\remote-control-lab.json"
if not exist "%RC_SETTINGS%" (
  echo Falta "%RC_SETTINGS%" com {"env": {"ANTHROPIC_BASE_URL": "https://api.anthropic.com"}}
  pause
  exit /b 1
)
claude remote-control --name "Laboratorio de Cortes" --spawn same-dir --settings "%RC_SETTINGS%"
if errorlevel 1 pause
