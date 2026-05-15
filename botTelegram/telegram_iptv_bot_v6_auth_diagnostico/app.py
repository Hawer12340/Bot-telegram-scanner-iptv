#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Bot Telegram IPTV V6 — Listas, Botões, Auth Autorizado e Diagnóstico

Recursos:
- Botões inline no Telegram
- Várias listas
- Importação de M3U/M3U8 autorizada
- Importação Xtream autorizada
- Exportação M3U/JSON
- Teste de todos os canais
- Cancelar teste
- Ver/remover falhos
- Diagnóstico de 401, 403, 404, SSL, timeout, redirecionamento
- Suporte a Basic Auth, Bearer Token e headers autorizados

Não faz:
- Não quebra senha
- Não burla login
- Não contorna DRM
- Não remove bloqueio de servidor
- Não acessa conteúdo sem credenciais válidas
"""

import base64
import html
import json
import os
import re
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from urllib.parse import urlencode, urlparse, parse_qsl, urlunparse

import requests


BASE_DIR = Path(__file__).resolve().parent
STATE_FILE = BASE_DIR / "bot_state_v6.json"
CANCEL_FILE = BASE_DIR / "cancel_test.flag"

MAX_PLAYLIST_DOWNLOAD_BYTES = 800_000_000
DOWNLOAD_TIMEOUT = 60
STREAM_TEST_TIMEOUT = 10
PROGRESS_EVERY = 25


def load_dotenv(path: Path = BASE_DIR / ".env") -> None:
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
ALLOWED_CHAT_ID = os.getenv("ALLOWED_CHAT_ID", "").strip()
ALLOW_INSECURE_SSL = os.getenv("ALLOW_INSECURE_SSL", "true").lower() in {"1", "true", "sim", "yes"}
DEFAULT_LIST_NAME = os.getenv("DEFAULT_LIST_NAME", "lista 1").strip() or "lista 1"

if not BOT_TOKEN:
    raise SystemExit("BOT_TOKEN não configurado no .env")

API = f"https://api.telegram.org/bot{BOT_TOKEN}"


# ---------------- TELEGRAM ----------------

def e(x) -> str:
    return html.escape(str(x), quote=False)


def now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def chunk(text: str, limit: int = 3800) -> List[str]:
    out = []
    while len(text) > limit:
        cut = text.rfind("\n", 0, limit)
        if cut < 200:
            cut = limit
        out.append(text[:cut])
        text = text[cut:].lstrip()
    if text:
        out.append(text)
    return out


def kb(rows):
    return json.dumps(
        {"inline_keyboard": [[{"text": t, "callback_data": d} for t, d in row] for row in rows]},
        ensure_ascii=False,
    )


def main_kb():
    return kb([
        [("📚 Listas", "lists"), ("📌 Atual", "current")],
        [("📥 Importar", "import_help"), ("🔐 Auth", "auth_help")],
        [("🧪 Testar todos", "test_all"), ("⛔ Cancelar", "cancel")],
        [("❌ Falhos", "failed"), ("🧹 Remover falhos", "remove_failed")],
        [("📤 M3U", "export_m3u"), ("📤 JSON", "export_json")],
        [("❓ Ajuda", "help")],
    ])


def telegram(method, data=None, files=None):
    try:
        r = requests.post(f"{API}/{method}", data=data or {}, files=files, timeout=DOWNLOAD_TIMEOUT)
        p = r.json()
        if not p.get("ok"):
            print(method, p)
        return p
    except Exception as ex:
        print("telegram error", method, ex)
        return {"ok": False}


def send(chat_id: int, text: str, reply_markup: Optional[str] = None):
    parts = chunk(text)
    for i, part in enumerate(parts):
        data = {
            "chat_id": chat_id,
            "text": part,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        if reply_markup and i == len(parts) - 1:
            data["reply_markup"] = reply_markup
        telegram("sendMessage", data)


def edit(chat_id: int, msg_id: int, text: str, reply_markup: Optional[str] = None):
    data = {
        "chat_id": chat_id,
        "message_id": msg_id,
        "text": text[:3800],
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    if reply_markup:
        data["reply_markup"] = reply_markup
    res = telegram("editMessageText", data)
    if not res.get("ok"):
        send(chat_id, text, reply_markup)


def answer(cb_id: str, text: str = "OK"):
    telegram("answerCallbackQuery", {"callback_query_id": cb_id, "text": text[:180]})


def send_doc(chat_id: int, path: Path, caption: str = ""):
    with path.open("rb") as f:
        telegram("sendDocument", {"chat_id": chat_id, "caption": caption, "parse_mode": "HTML"}, {"document": (path.name, f)})


def authorized(chat_id: int) -> bool:
    return not ALLOWED_CHAT_ID or str(chat_id) == ALLOWED_CHAT_ID


# ---------------- STATE ----------------

def empty_state():
    return {
        "version": 6,
        "current_list": DEFAULT_LIST_NAME,
        "global_auth": {
            "mode": "none",
            "basic_user": "",
            "basic_pass": "",
            "bearer_token": "",
            "headers": {}
        },
        "lists": {
            DEFAULT_LIST_NAME: {
                "created_at": now(),
                "updated_at": now(),
                "last_tested_at": "",
                "auth": {"mode": "inherit", "basic_user": "", "basic_pass": "", "bearer_token": "", "headers": {}},
                "channels": [],
            }
        },
    }


def ensure_channel(c: dict):
    c.setdefault("name", "Sem nome")
    c.setdefault("group", "")
    c.setdefault("logo", "")
    c.setdefault("tvg_id", "")
    c.setdefault("url", "")
    c.setdefault("status", "nao_testado")
    c.setdefault("http_status", "")
    c.setdefault("test_reason", "")
    c.setdefault("tested_at", "")


def normalize(st: dict):
    if not isinstance(st, dict):
        return empty_state()
    if "lists" not in st:
        old = st.get("channels", [])
        ns = empty_state()
        if isinstance(old, list):
            for c in old:
                ensure_channel(c)
            ns["lists"][DEFAULT_LIST_NAME]["channels"] = old
        return ns
    st.setdefault("version", 6)
    st.setdefault("global_auth", {"mode": "none", "basic_user": "", "basic_pass": "", "bearer_token": "", "headers": {}})
    st["global_auth"].setdefault("mode", "none")
    st["global_auth"].setdefault("headers", {})
    if not st.get("lists"):
        return empty_state()
    st.setdefault("current_list", next(iter(st["lists"])))
    if st["current_list"] not in st["lists"]:
        st["current_list"] = next(iter(st["lists"]))
    for name, item in st["lists"].items():
        item.setdefault("created_at", now())
        item.setdefault("updated_at", now())
        item.setdefault("last_tested_at", "")
        item.setdefault("auth", {"mode": "inherit", "basic_user": "", "basic_pass": "", "bearer_token": "", "headers": {}})
        item["auth"].setdefault("mode", "inherit")
        item["auth"].setdefault("headers", {})
        item.setdefault("channels", [])
        for c in item["channels"]:
            ensure_channel(c)
    return st


def load_state():
    if not STATE_FILE.exists():
        return empty_state()
    try:
        return normalize(json.loads(STATE_FILE.read_text(encoding="utf-8")))
    except Exception:
        return empty_state()


def save_state(st):
    STATE_FILE.write_text(json.dumps(normalize(st), ensure_ascii=False, indent=2), encoding="utf-8")


def list_name(name: str) -> str:
    name = re.sub(r"\s+", " ", name.strip())
    if not name:
        raise RuntimeError("Informe o nome. Exemplo: /nova_lista lista 2")
    if len(name) > 60:
        raise RuntimeError("Nome muito grande.")
    return name


def current_name(st):
    return st.get("current_list") or next(iter(st["lists"]))


def get_list(st, name: Optional[str] = None):
    name = list_name(name) if name else current_name(st)
    if name not in st["lists"]:
        raise RuntimeError(f"Lista '{name}' não existe.")
    return name, st["lists"][name]


def dedupe(channels):
    seen = set()
    out = []
    for c in channels:
        ensure_channel(c)
        key = (c.get("url") or "").strip() or f"{c.get('name','')}|{c.get('group','')}"
        if key in seen:
            continue
        seen.add(key)
        out.append(c)
    return out


def add_channels(st, name, channels):
    _, pl = get_list(st, name)
    before = len(pl["channels"])
    for c in channels:
        ensure_channel(c)
    pl["channels"].extend(channels)
    pl["channels"] = dedupe(pl["channels"])
    pl["updated_at"] = now()
    after = len(pl["channels"])
    save_state(st)
    return after - before, max(0, len(channels) - (after - before))


# ---------------- AUTH AUTORIZADO ----------------

def effective_auth(st: dict, pl: dict) -> dict:
    la = pl.get("auth", {})
    if la.get("mode", "inherit") == "inherit":
        return st.get("global_auth", {"mode": "none", "headers": {}})
    return la


def build_headers(st: dict, pl: dict, stream: bool = False) -> dict:
    h = {
        "User-Agent": "Mozilla/5.0 (Linux; Android 13; Mobile) AppleWebKit/537.36 Chrome/120 Safari/537.36",
        "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.8",
        "Connection": "close",
    }
    h["Accept"] = "*/*" if stream else "application/x-mpegURL, application/vnd.apple.mpegurl, audio/mpegurl, text/plain, */*"
    if stream:
        h["Range"] = "bytes=0-4096"

    auth = effective_auth(st, pl)
    mode = auth.get("mode", "none")

    if mode == "basic":
        raw = f"{auth.get('basic_user','')}:{auth.get('basic_pass','')}".encode("utf-8")
        h["Authorization"] = "Basic " + base64.b64encode(raw).decode("ascii")
    elif mode == "bearer":
        token = auth.get("bearer_token", "").strip()
        if token:
            h["Authorization"] = "Bearer " + token
    elif mode == "headers":
        for k, v in auth.get("headers", {}).items():
            if k and v:
                h[str(k)] = str(v)

    return h


def auth_summary(auth: dict) -> str:
    mode = auth.get("mode", "none")
    if mode == "basic":
        return f"Basic Auth usuário={e(auth.get('basic_user',''))}"
    if mode == "bearer":
        token = auth.get("bearer_token", "")
        masked = token[:4] + "***" + token[-4:] if len(token) >= 10 else "***"
        return f"Bearer Token {e(masked)}"
    if mode == "headers":
        return "Headers personalizados: " + ", ".join(e(k) for k in auth.get("headers", {}).keys())
    if mode == "inherit":
        return "Herdar auth global"
    return "Sem auth extra"


# ---------------- URL / M3U ----------------

def is_http_url(url):
    return url.strip().lower().startswith(("http://", "https://"))


def mask_url(url):
    try:
        p = urlparse(url)
        q = []
        for k, v in parse_qsl(p.query, keep_blank_values=True):
            if k.lower() in {"password", "pass", "senha", "token", "key"}:
                v = "***"
            q.append((k, v))
        return urlunparse((p.scheme, p.netloc, p.path, p.params, urlencode(q), p.fragment))
    except Exception:
        return url


def fetch_playlist(st, pl, url):
    if not is_http_url(url):
        raise RuntimeError("URL inválida. Use http ou https.")
    info = {}
    with requests.get(
        url,
        headers=build_headers(st, pl, False),
        timeout=DOWNLOAD_TIMEOUT,
        stream=True,
        allow_redirects=True,
        verify=not ALLOW_INSECURE_SSL,
    ) as r:
        info["status"] = r.status_code
        info["content_type"] = r.headers.get("content-type", "")
        info["final_url"] = r.url
        info["bytes"] = 0
        r.raise_for_status()

        total = 0
        parts = []
        for ch in r.iter_content(128 * 1024):
            if not ch:
                continue
            total += len(ch)
            if total > MAX_PLAYLIST_DOWNLOAD_BYTES:
                raise RuntimeError(f"Lista passou de {MAX_PLAYLIST_DOWNLOAD_BYTES//1_000_000} MB.")
            parts.append(ch)

    raw = b"".join(parts)
    info["bytes"] = len(raw)
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("latin-1", errors="replace")
    return text, info


def parse_attrs(line):
    return {k.lower(): v for k, v in re.findall(r'([a-zA-Z0-9_-]+)="([^"]*)"', line)}


def parse_m3u(text):
    channels = []
    cur = None
    for raw in text.splitlines():
        line = raw.strip().replace("\ufeff", "")
        if not line:
            continue
        if line.upper().startswith("#EXTINF"):
            attrs = parse_attrs(line)
            name = "Sem nome"
            if "," in line:
                name = line.rsplit(",", 1)[-1].strip() or name
            cur = {
                "name": name,
                "group": attrs.get("group-title", ""),
                "logo": attrs.get("tvg-logo", ""),
                "tvg_id": attrs.get("tvg-id", ""),
                "url": "",
                "status": "nao_testado",
                "http_status": "",
                "test_reason": "",
                "tested_at": "",
            }
            continue
        if cur is not None and line.startswith("#"):
            continue
        if cur is not None and not line.startswith("#"):
            cur["url"] = line
            channels.append(cur)
            cur = None
    return channels


def diagnose_text(text):
    low = text[:3000].lower()
    if "#extm3u" in low or "#extinf" in low:
        return "Parece M3U, mas o formato veio incompleto/diferente."
    if "<html" in low or "<!doctype" in low:
        return "Servidor retornou HTML, não M3U."
    if "invalid" in low or "expired" in low:
        return "Credencial inválida ou teste vencido."
    if "unauthorized" in low:
        return "Não autorizado."
    if "forbidden" in low or "blocked" in low:
        return "Bloqueio/autorização negada."
    if not text.strip():
        return "Resposta vazia."
    return "Resposta não parece M3U."


def build_xtream(server, user, password):
    server = server.strip().rstrip("/")
    if not is_http_url(server):
        raise RuntimeError("Servidor inválido. Use http ou https.")
    return server + "/get.php?" + urlencode({"username": user.strip(), "password": password.strip(), "type": "m3u_plus", "output": "ts"})


def parse_xtream(text):
    parts = text.strip().split()
    if parts and parts[0].lower() == "/xtream" and len(parts) >= 4:
        return parts[1], parts[2], parts[3]
    patterns = {
        "server": r"(?:servidor|server|host|url)\s*[:=]\s*(\S+)",
        "username": r"(?:usuario|usuário|user|username|login)\s*[:=]\s*(\S+)",
        "password": r"(?:senha|pass|password)\s*[:=]\s*(\S+)",
    }
    values = {}
    for k, pat in patterns.items():
        m = re.search(pat, text, flags=re.I)
        if m:
            values[k] = m.group(1).strip()
    if {"server", "username", "password"}.issubset(values):
        return values["server"], values["username"], values["password"]
    return None


# ---------------- EXPORT / TEST ----------------

def safe_name(name):
    return re.sub(r"[^a-zA-Z0-9_-]+", "_", name.strip()).strip("_") or "lista"


def c_to_m3u(c):
    attrs = []
    if c.get("tvg_id"): attrs.append(f'tvg-id="{c["tvg_id"]}"')
    if c.get("logo"): attrs.append(f'tvg-logo="{c["logo"]}"')
    if c.get("group"): attrs.append(f'group-title="{c["group"]}"')
    a = " ".join(attrs)
    return f'#EXTINF:-1 {a},{c.get("name","Sem nome")}\n{c.get("url","")}' if a else f'#EXTINF:-1,{c.get("name","Sem nome")}\n{c.get("url","")}'


def export_file(name, channels, fmt="m3u", suffix=""):
    path = BASE_DIR / f"{safe_name(name)}{suffix}.{fmt}"
    if fmt == "json":
        path.write_text(json.dumps(channels, ensure_ascii=False, indent=2), encoding="utf-8")
    else:
        path.write_text("#EXTM3U\n" + "\n".join(c_to_m3u(c) for c in channels) + "\n", encoding="utf-8")
    return path


def test_url(st, pl, url):
    if not is_http_url(url):
        return "falhou", "", "URL inválida"
    try:
        with requests.get(
            url,
            headers=build_headers(st, pl, True),
            timeout=STREAM_TEST_TIMEOUT,
            stream=True,
            allow_redirects=True,
            verify=not ALLOW_INSECURE_SSL,
        ) as r:
            code = r.status_code
            if code == 401:
                return "falhou", "401", "não autorizado"
            if code == 403:
                return "falhou", "403", "proibido/bloqueado"
            if code == 404:
                return "falhou", "404", "não encontrado"
            if code >= 500:
                return "falhou", str(code), "erro servidor"
            if code not in {200, 206, 301, 302, 303, 307, 308}:
                return "falhou", str(code), f"HTTP {code}"
            for ch in r.iter_content(2048):
                if ch:
                    break
            return "ok", str(code), "respondeu"
    except requests.exceptions.SSLError:
        return "falhou", "", "SSL/certificado"
    except requests.exceptions.ConnectTimeout:
        return "falhou", "", "timeout conexão"
    except requests.exceptions.ReadTimeout:
        return "falhou", "", "timeout leitura"
    except requests.exceptions.ConnectionError:
        return "falhou", "", "erro conexão"
    except Exception as ex:
        return "falhou", "", str(ex)[:120]


# ---------------- COMMANDS ----------------

def home_text():
    st = load_state()
    cur = current_name(st)
    total = sum(len(x.get("channels", [])) for x in st["lists"].values())
    return (
        "📺 <b>Bot IPTV V6</b>\n\n"
        f"📌 Lista atual: <b>{e(cur)}</b>\n"
        f"📚 Listas: <b>{len(st['lists'])}</b>\n"
        f"📺 Canais salvos: <b>{total}</b>\n"
        f"🔐 Auth global: <b>{auth_summary(st.get('global_auth', {}))}</b>\n\n"
        "Use os botões abaixo ou envie comandos."
    )


def cmd_start(chat_id):
    send(chat_id, home_text(), main_kb())


def cmd_help(chat_id):
    send(chat_id,
        "❓ <b>Ajuda V6</b>\n\n"
        "<b>Listas</b>\n"
        "<code>/nova_lista lista 1</code>\n"
        "<code>/usar_lista lista 1</code>\n"
        "<code>/listas</code>\n\n"
        "<b>Importar</b>\n"
        "<code>/importar URL</code>\n"
        "<code>/xtream http://servidor.com:8080 usuario senha</code>\n\n"
        "<b>Auth autorizado</b>\n"
        "<code>/auth_none</code>\n"
        "<code>/auth_basic usuario senha</code>\n"
        "<code>/auth_bearer SEU_TOKEN</code>\n"
        "<code>/auth_header Nome-Header: valor</code>\n"
        "<code>/auth_status</code>\n\n"
        "<b>Testes</b>\n"
        "<code>/testar_todos</code>\n"
        "<code>/cancelar_teste</code>\n"
        "<code>/falhos</code>\n"
        "<code>/remover_falhos</code>\n\n"
        "<b>Exportar</b>\n"
        "<code>/exportar m3u</code>\n"
        "<code>/exportar json</code>\n"
        "<code>/exportar_falhos m3u</code>\n"
        "<code>/exportar_falhos json</code>",
        main_kb()
    )


def cmd_lists(chat_id):
    st = load_state()
    cur = current_name(st)
    lines = ["📚 <b>Listas</b>\n"]
    buttons = []
    for name, item in st["lists"].items():
        chans = item.get("channels", [])
        ok = sum(1 for c in chans if c.get("status") == "ok")
        fail = sum(1 for c in chans if c.get("status") == "falhou")
        mark = "✅" if name == cur else "▫️"
        lines.append(f"{mark} <b>{e(name)}</b> — {len(chans)} canais | ok {ok} | falhos {fail}")
        buttons.append([(f"{mark} {name}", f"use::{name}")])
    buttons.append([("➕ Criar lista", "new_help"), ("🔙 Menu", "menu")])
    send(chat_id, "\n".join(lines), kb(buttons))


def cmd_new_list(chat_id, name):
    st = load_state()
    name = list_name(name)
    if name not in st["lists"]:
        st["lists"][name] = {
            "created_at": now(),
            "updated_at": now(),
            "last_tested_at": "",
            "auth": {"mode": "inherit", "basic_user": "", "basic_pass": "", "bearer_token": "", "headers": {}},
            "channels": [],
        }
    st["current_list"] = name
    save_state(st)
    send(chat_id, f"✅ Lista criada/selecionada: <b>{e(name)}</b>", main_kb())


def cmd_use(chat_id, name):
    st = load_state()
    name = list_name(name)
    if name not in st["lists"]:
        send(chat_id, f"❌ Lista não existe: <b>{e(name)}</b>")
        return
    st["current_list"] = name
    save_state(st)
    send(chat_id, f"✅ Lista atual: <b>{e(name)}</b>", main_kb())


def cmd_current(chat_id):
    st = load_state()
    name, pl = get_list(st)
    chans = pl.get("channels", [])
    ok = sum(1 for c in chans if c.get("status") == "ok")
    fail = sum(1 for c in chans if c.get("status") == "falhou")
    nt = sum(1 for c in chans if c.get("status", "nao_testado") == "nao_testado")
    groups = len({c.get("group","") for c in chans if c.get("group")})
    send(chat_id,
        f"📌 <b>{e(name)}</b>\n\n"
        f"📺 Canais: <b>{len(chans)}</b>\n"
        f"🗂 Grupos: <b>{groups}</b>\n"
        f"✅ OK: <b>{ok}</b>\n"
        f"❌ Falhos: <b>{fail}</b>\n"
        f"▫️ Não testados: <b>{nt}</b>\n"
        f"🔐 Auth efetivo: <b>{auth_summary(effective_auth(st, pl))}</b>\n"
        f"🕒 Último teste: <b>{e(pl.get('last_tested_at') or 'nunca')}</b>",
        main_kb()
    )


def cmd_auth_status(chat_id):
    st = load_state()
    name, pl = get_list(st)
    send(chat_id,
        "🔐 <b>Status Auth</b>\n\n"
        f"Global: <b>{auth_summary(st.get('global_auth', {}))}</b>\n"
        f"Lista atual: <b>{e(name)}</b>\n"
        f"Auth efetivo: <b>{auth_summary(effective_auth(st, pl))}</b>\n\n"
        "Comandos:\n"
        "<code>/auth_none</code>\n"
        "<code>/auth_basic usuario senha</code>\n"
        "<code>/auth_bearer SEU_TOKEN</code>\n"
        "<code>/auth_header Nome-Header: valor</code>",
        main_kb()
    )


def cmd_auth_none(chat_id):
    st = load_state()
    st["global_auth"] = {"mode": "none", "basic_user": "", "basic_pass": "", "bearer_token": "", "headers": {}}
    save_state(st)
    send(chat_id, "✅ Auth global removido.", main_kb())


def cmd_auth_basic(chat_id, args):
    parts = args.strip().split(maxsplit=1)
    if len(parts) < 2:
        send(chat_id, "Use: <code>/auth_basic usuario senha</code>")
        return
    user, pw = parts
    st = load_state()
    st["global_auth"] = {"mode": "basic", "basic_user": user, "basic_pass": pw, "bearer_token": "", "headers": {}}
    save_state(st)
    send(chat_id, f"✅ Basic Auth configurado para usuário <b>{e(user)}</b>.", main_kb())


def cmd_auth_bearer(chat_id, token):
    token = token.strip()
    if not token:
        send(chat_id, "Use: <code>/auth_bearer SEU_TOKEN</code>")
        return
    st = load_state()
    st["global_auth"] = {"mode": "bearer", "basic_user": "", "basic_pass": "", "bearer_token": token, "headers": {}}
    save_state(st)
    send(chat_id, "✅ Bearer Token configurado.", main_kb())


def cmd_auth_header(chat_id, line):
    if ":" not in line:
        send(chat_id, "Use: <code>/auth_header Nome-Header: valor</code>")
        return
    k, v = line.split(":", 1)
    k = k.strip()
    v = v.strip()
    if not k or not v:
        send(chat_id, "Header inválido.")
        return
    st = load_state()
    headers = st.get("global_auth", {}).get("headers", {})
    headers[k] = v
    st["global_auth"] = {"mode": "headers", "basic_user": "", "basic_pass": "", "bearer_token": "", "headers": headers}
    save_state(st)
    send(chat_id, f"✅ Header autorizado configurado: <b>{e(k)}</b>", main_kb())


def cmd_import(chat_id, url):
    st = load_state()
    name, pl = get_list(st)
    send(chat_id, f"📥 Importando para <b>{e(name)}</b>...\n<code>{e(mask_url(url))}</code>")
    text, info = fetch_playlist(st, pl, url)
    chans = parse_m3u(text)
    if not chans:
        send(chat_id,
            "⚠️ <b>Não consegui ler canais.</b>\n\n"
            f"Diagnóstico: <b>{e(diagnose_text(text))}</b>\n"
            f"HTTP: <b>{e(info.get('status'))}</b>\n"
            f"Tipo: <b>{e(info.get('content_type'))}</b>\n"
            f"Tamanho: <b>{e(info.get('bytes'))}</b>\n"
            f"URL final: <code>{e(mask_url(info.get('final_url','')))}</code>\n\n"
            f"<b>Começo:</b>\n<code>{e(text[:900])}</code>",
            main_kb()
        )
        return
    added, dup = add_channels(st, name, chans)
    preview = "\n".join(f"• {e(c.get('name','Sem nome'))}" for c in chans[:15])
    send(chat_id,
        f"✅ <b>Importado!</b>\n\n"
        f"📌 Lista: <b>{e(name)}</b>\n"
        f"📺 Encontrados: <b>{len(chans)}</b>\n"
        f"➕ Adicionados: <b>{added}</b>\n"
        f"🔁 Duplicados: <b>{dup}</b>\n\n{preview}",
        main_kb()
    )


def cmd_search(chat_id, term):
    st = load_state()
    name, pl = get_list(st)
    term = term.strip().lower()
    if not term:
        send(chat_id, "Use: <code>/buscar globo</code>")
        return
    res = [c for c in pl["channels"] if term in c.get("name","").lower() or term in c.get("group","").lower()]
    if not res:
        send(chat_id, f"🔎 Nada encontrado em <b>{e(name)}</b>.", main_kb())
        return
    lines = [f"🔎 <b>{len(res)} resultado(s) em {e(name)}</b>\n"]
    for i, c in enumerate(res[:40], 1):
        icon = "✅" if c.get("status") == "ok" else "❌" if c.get("status") == "falhou" else "▫️"
        lines.append(f"\n{icon} <b>{i}. {e(c.get('name'))}</b>\nGrupo: {e(c.get('group') or '-')}\nStatus: {e(c.get('status'))} {e(c.get('http_status'))} {e(c.get('test_reason'))}\n<code>{e(c.get('url'))}</code>")
    send(chat_id, "\n".join(lines), main_kb())


def cmd_groups(chat_id):
    st = load_state()
    name, pl = get_list(st)
    groups = sorted({c.get("group","") for c in pl["channels"] if c.get("group")})
    if not groups:
        send(chat_id, "Nenhum grupo encontrado.")
        return
    lines = [f"🗂 <b>Grupos em {e(name)}</b>\n"]
    for g in groups[:250]:
        lines.append(f"• {e(g)} — {sum(1 for c in pl['channels'] if c.get('group') == g)}")
    send(chat_id, "\n".join(lines), main_kb())


def cmd_export(chat_id, fmt="m3u", failed=False):
    st = load_state()
    name, pl = get_list(st)
    chans = pl["channels"]
    if failed:
        chans = [c for c in chans if c.get("status") == "falhou"]
    if not chans:
        send(chat_id, "Nada para exportar.", main_kb())
        return
    path = export_file(name, chans, fmt, "_falhos" if failed else "")
    send_doc(chat_id, path, f"📤 Exportação {fmt.upper()} {'falhos ' if failed else ''}- {e(name)}")


def cmd_failed(chat_id):
    st = load_state()
    name, pl = get_list(st)
    failed = [c for c in pl["channels"] if c.get("status") == "falhou"]
    if not failed:
        send(chat_id, f"✅ Nenhum falho em <b>{e(name)}</b>.", main_kb())
        return
    lines = [f"❌ <b>Falhos em {e(name)}</b> — {len(failed)}\n"]
    for i, c in enumerate(failed[:80], 1):
        lines.append(f"\n{i}. <b>{e(c.get('name'))}</b>\nMotivo: {e(c.get('http_status'))} {e(c.get('test_reason'))}\n<code>{e(c.get('url'))}</code>")
    send(chat_id, "\n".join(lines), kb([[("📤 JSON falhos", "export_failed_json"), ("📤 M3U falhos", "export_failed_m3u")],[("🧹 Remover", "remove_failed"), ("🔙 Menu", "menu")]]))


def cmd_remove_failed(chat_id):
    st = load_state()
    name, pl = get_list(st)
    before = len(pl["channels"])
    pl["channels"] = [c for c in pl["channels"] if c.get("status") != "falhou"]
    removed = before - len(pl["channels"])
    pl["updated_at"] = now()
    save_state(st)
    send(chat_id, f"🧹 Removidos: <b>{removed}</b>\nRestantes: <b>{len(pl['channels'])}</b>", main_kb())


def cmd_cancel(chat_id):
    CANCEL_FILE.write_text("cancel", encoding="utf-8")
    send(chat_id, "⛔ Cancelamento solicitado. Vai parar no próximo canal.", main_kb())


def cmd_test_all(chat_id):
    st = load_state()
    name, pl = get_list(st)
    chans = pl["channels"]
    if not chans:
        send(chat_id, "Lista vazia.")
        return
    if CANCEL_FILE.exists():
        CANCEL_FILE.unlink()
    send(chat_id, f"🧪 Testando todos os canais de <b>{e(name)}</b>...\nTotal: <b>{len(chans)}</b>", kb([[("⛔ Cancelar", "cancel")]]))
    ok = fail = 0
    fail_prev = []
    for i, c in enumerate(chans, 1):
        if CANCEL_FILE.exists():
            CANCEL_FILE.unlink()
            pl["last_tested_at"] = now()
            save_state(st)
            send(chat_id, f"⛔ Teste cancelado.\nTestados: <b>{i-1}</b>\n✅ {ok} | ❌ {fail}", main_kb())
            return
        status, code, reason = test_url(st, pl, c.get("url",""))
        c["status"] = status
        c["http_status"] = code
        c["test_reason"] = reason
        c["tested_at"] = now()
        if status == "ok":
            ok += 1
        else:
            fail += 1
            if len(fail_prev) < 30:
                fail_prev.append(f"❌ {i}. {e(c.get('name'))} — {e(code)} {e(reason)}")
        if i % PROGRESS_EVERY == 0:
            pl["last_tested_at"] = now()
            save_state(st)
            send(chat_id, f"⏳ Progresso: <b>{i}/{len(chans)}</b>\n✅ {ok} | ❌ {fail}", kb([[("⛔ Cancelar", "cancel")]]))
    pl["last_tested_at"] = now()
    save_state(st)
    text = f"✅ <b>Teste finalizado</b>\n\nTotal: <b>{len(chans)}</b>\n✅ OK: <b>{ok}</b>\n❌ Falhos: <b>{fail}</b>\n\n"
    if fail_prev:
        text += "\n".join(fail_prev)
    send(chat_id, text, main_kb())


def cmd_join(chat_id, args):
    if "|" not in args:
        send(chat_id, "Use: <code>/juntar lista 1 | lista 2</code>")
        return
    st = load_state()
    src, dst = [list_name(x) for x in args.split("|", 1)]
    if src not in st["lists"]:
        send(chat_id, "Origem não existe.")
        return
    if dst not in st["lists"]:
        st["lists"][dst] = {"created_at": now(), "updated_at": now(), "last_tested_at": "", "auth": {"mode":"inherit","headers":{}}, "channels": []}
    added, dup = add_channels(st, dst, [dict(c) for c in st["lists"][src]["channels"]])
    send(chat_id, f"✅ Juntado.\n➕ {added}\n🔁 {dup}", main_kb())


def cmd_join_all(chat_id, dst):
    st = load_state()
    dst = list_name(dst)
    if dst not in st["lists"]:
        st["lists"][dst] = {"created_at": now(), "updated_at": now(), "last_tested_at": "", "auth": {"mode":"inherit","headers":{}}, "channels": []}
    total_a = total_d = 0
    for name, item in list(st["lists"].items()):
        if name == dst:
            continue
        a, d = add_channels(st, dst, [dict(c) for c in item["channels"]])
        total_a += a
        total_d += d
    st = load_state()
    st["current_list"] = dst
    save_state(st)
    send(chat_id, f"✅ Todas juntas em <b>{e(dst)}</b>\n➕ {total_a}\n🔁 {total_d}", main_kb())


# ---------------- ROUTER ----------------

def callback(cb):
    cb_id = cb.get("id","")
    data = cb.get("data","")
    msg = cb.get("message",{})
    chat_id = msg.get("chat",{}).get("id")
    msg_id = msg.get("message_id")
    if chat_id is None:
        return
    if not authorized(chat_id):
        answer(cb_id, "Não autorizado.")
        return
    answer(cb_id)
    if data == "menu":
        edit(chat_id, msg_id, home_text(), main_kb())
    elif data == "help":
        cmd_help(chat_id)
    elif data == "lists":
        cmd_lists(chat_id)
    elif data == "current":
        cmd_current(chat_id)
    elif data == "import_help":
        edit(chat_id, msg_id, "📥 Cole a URL M3U/M3U8 no chat ou use:\n<code>/importar URL</code>\n\nXtream:\n<code>/xtream http://servidor usuario senha</code>", main_kb())
    elif data == "auth_help":
        cmd_auth_status(chat_id)
    elif data == "test_all":
        cmd_test_all(chat_id)
    elif data == "cancel":
        cmd_cancel(chat_id)
    elif data == "failed":
        cmd_failed(chat_id)
    elif data == "remove_failed":
        cmd_remove_failed(chat_id)
    elif data == "export_m3u":
        cmd_export(chat_id, "m3u", False)
    elif data == "export_json":
        cmd_export(chat_id, "json", False)
    elif data == "export_failed_json":
        cmd_export(chat_id, "json", True)
    elif data == "export_failed_m3u":
        cmd_export(chat_id, "m3u", True)
    elif data == "new_help":
        send(chat_id, "Use: <code>/nova_lista lista 2</code>", main_kb())
    elif data.startswith("use::"):
        cmd_use(chat_id, data.split("::",1)[1])
    else:
        send(chat_id, "Botão desconhecido.", main_kb())


def handle_text(chat_id, text):
    s = (text or "").strip()
    if s in {"/start", "/menu"}:
        cmd_start(chat_id); return
    if s in {"/help", "/ajuda"}:
        cmd_help(chat_id); return
    if s == "/listas":
        cmd_lists(chat_id); return
    if s == "/lista_atual":
        cmd_current(chat_id); return
    if s.startswith("/nova_lista"):
        cmd_new_list(chat_id, s.replace("/nova_lista","",1)); return
    if s.startswith("/usar_lista"):
        cmd_use(chat_id, s.replace("/usar_lista","",1)); return
    if s.startswith("/importar"):
        cmd_import(chat_id, s.replace("/importar","",1).strip()); return
    xt = parse_xtream(s)
    if xt:
        cmd_import(chat_id, build_xtream(*xt)); return
    if s.startswith("/buscar"):
        cmd_search(chat_id, s.replace("/buscar","",1)); return
    if s == "/grupos":
        cmd_groups(chat_id); return
    if s == "/auth_status":
        cmd_auth_status(chat_id); return
    if s == "/auth_none":
        cmd_auth_none(chat_id); return
    if s.startswith("/auth_basic"):
        cmd_auth_basic(chat_id, s.replace("/auth_basic","",1)); return
    if s.startswith("/auth_bearer"):
        cmd_auth_bearer(chat_id, s.replace("/auth_bearer","",1)); return
    if s.startswith("/auth_header"):
        cmd_auth_header(chat_id, s.replace("/auth_header","",1)); return
    if s == "/testar_todos":
        cmd_test_all(chat_id); return
    if s == "/cancelar_teste":
        cmd_cancel(chat_id); return
    if s == "/falhos":
        cmd_failed(chat_id); return
    if s == "/remover_falhos":
        cmd_remove_failed(chat_id); return
    if s.startswith("/exportar_falhos"):
        arg = s.replace("/exportar_falhos","",1).strip().lower()
        cmd_export(chat_id, "json" if arg == "json" else "m3u", True); return
    if s.startswith("/exportar"):
        arg = s.replace("/exportar","",1).strip().lower()
        cmd_export(chat_id, "json" if arg == "json" else "m3u", False); return
    if s.startswith("/juntar_todas"):
        cmd_join_all(chat_id, s.replace("/juntar_todas","",1)); return
    if s.startswith("/juntar"):
        cmd_join(chat_id, s.replace("/juntar","",1)); return
    if is_http_url(s):
        cmd_import(chat_id, s); return
    send(chat_id, "Não reconheci. Use /menu.", main_kb())


def handle_message(msg):
    chat_id = msg.get("chat",{}).get("id")
    if chat_id is None:
        return
    if not authorized(chat_id):
        send(chat_id, "⛔ Bot privado.")
        return
    try:
        handle_text(chat_id, msg.get("text",""))
    except requests.HTTPError as ex:
        code = ex.response.status_code if ex.response is not None else "?"
        body = ex.response.text[:800].replace("\r","") if ex.response is not None else ""
        send(chat_id, f"⚠️ HTTP <b>{e(code)}</b>\n\n<code>{e(body)}</code>", main_kb())
    except Exception as ex:
        send(chat_id, f"⚠️ Erro: {e(ex)}", main_kb())


def main():
    print("Bot IPTV V6 iniciado. Envie /start no Telegram.")
    telegram("deleteWebhook", {"drop_pending_updates": False})
    offset = 0
    while True:
        try:
            r = requests.post(f"{API}/getUpdates", data={
                "offset": offset,
                "timeout": 30,
                "allowed_updates": json.dumps(["message", "callback_query"])
            }, timeout=45)
            p = r.json()
            if not p.get("ok"):
                print(p)
                time.sleep(3)
                continue
            for upd in p.get("result", []):
                offset = upd["update_id"] + 1
                if "message" in upd:
                    handle_message(upd["message"])
                elif "callback_query" in upd:
                    callback(upd["callback_query"])
        except KeyboardInterrupt:
            print("\nBot parado.")
            break
        except Exception as ex:
            print("loop error", ex)
            time.sleep(5)


if __name__ == "__main__":
    main()
