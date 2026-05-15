# Bot IPTV V6 — Auth autorizado e Diagnóstico

Esta versão vem com seu token e ID já configurados no `.env`.

## Instalar no Termux

```bash
cd /sdcard/Download
unzip -o telegram_iptv_bot_v6_auth_diagnostico.zip
cd telegram_iptv_bot_v6_auth_diagnostico
bash instalar.sh
```

## Rodar depois

```bash
cd ~/telegram_iptv_bot
python app.py
```

## Menu

No Telegram:

```text
/start
```

## Auth autorizado

```text
/auth_basic usuario senha
/auth_bearer SEU_TOKEN
/auth_header Nome-Header: valor
/auth_status
/auth_none
```

O bot usa essas credenciais/headers nas importações e nos testes da lista atual.

## Segurança

O bot não quebra proteção, não burla login e não remove DRM.  
Ele apenas usa credenciais válidas fornecidas por você e mostra diagnóstico quando algo falha.
