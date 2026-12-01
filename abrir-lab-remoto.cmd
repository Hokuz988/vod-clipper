@echo off
rem Abre o Laboratorio de Cortes no Remote Control do Claude Code.
rem Depois e so abrir claude.ai/code ou o app Claude no celular e escolher "Laboratorio de Cortes".
rem Cada sessao nova roda AQUI no PC (disco D:, GPU, venv). Deixe esta janela aberta e o PC ligado.
rem Fechar a janela (ou Ctrl+C) encerra o acesso remoto.
chcp 65001 >nul
cd /d "%~dp0"
claude remote-control --name "Laboratorio de Cortes" --spawn same-dir
if errorlevel 1 pause
