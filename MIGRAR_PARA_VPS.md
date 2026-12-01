# Migrar o `server/` para uma VPS (Fase 5 - esboço)

> Executar **só quando pedido**. O worker não muda: continua no PC, só troca o `SERVER_URL`.
> Este roteiro será completado (e ganhará `scripts/setup_vps.sh`) quando a Fase 4 estiver pronta.

1. **VPS**: Ubuntu 22.04/24.04, acesso root por SSH, sem cPanel, portas 80 e 443 liberadas.
2. **DuckDNS**: criar subdomínio gratuito apontando para o IP da VPS; o token fica só no `.env` da VPS
   (cron de atualização do IP).
3. Copiar `server/` e o `.env` (scp/rsync), criar venv, instalar dependências e um serviço `systemd`
   (`vod-clipper-server.service`, usuário sem privilégios).
4. **Caddy** com HTTPS automático: `meu-subdominio.duckdns.org { reverse_proxy 127.0.0.1:8000 }`.
5. (Opcional) copiar o arquivo SQLite do PC para manter o histórico.
6. No PC: trocar `SERVER_URL=https://<meu-subdominio>.duckdns.org` no `.env` e reiniciar o worker.
7. Cadastrar o conector `clipper` no claude.ai (Configurações > Conectores) e habilitá-lo no Projeto
   "vod-clipper".
8. Teste ponta a ponta com um VOD curto, desligando o PC no meio do job para validar a retomada.

Passos no navegador (DuckDNS, conector, Discord): o Claude para e pede ajuda em login, 2FA, CAPTCHA,
pagamento, aceite de termos ou ação irreversível, e avisa antes de mudar qualquer configuração da conta.
