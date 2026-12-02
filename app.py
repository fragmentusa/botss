#!/usr/bin/env python3
"""RENT — Telegram-бот + Mini App: аренда номеров +888, NFT-username и подарков.

Только стандартная библиотека Python 3.8+.
Оплата: xRocket, Telegram Stars, TON (Tonkeeper).
Два режима запуска:
  * WSGI/webhook (бесплатные хостинги): `from app import application`, webhook ставит set_webhook.py
  * локально: `python app.py` — HTTP-сервер + long polling
"""
import html
import hashlib
import hmac
import json
import math
import mimetypes
import os
import secrets
import sqlite3
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
from contextlib import closing
from socketserver import ThreadingMixIn
from urllib.parse import parse_qsl, quote, urlencode
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer, make_server

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PUBLIC_DIR = os.path.join(BASE_DIR, "public")


# ---------- .env ----------
def _load_env():
    path = os.path.join(BASE_DIR, ".env")
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip("\"'"))


_load_env()
_env = os.environ.get
TOKEN = _env("BOT_TOKEN", "")
WEBAPP_URL = _env("WEBAPP_URL", "").rstrip("/")
ADMIN_IDS = [int(x) for x in _env("ADMIN_IDS", "").replace(" ", "").split(",") if x]
SHOP_NAME = _env("SHOP_NAME", "RENT")
CURRENCY = _env("CURRENCY", "USDT")
SUPPORT_USERNAME = _env("SUPPORT_USERNAME", "").lstrip("@")  # кто выдаёт товар: «Для получения товара: @...»
WEBHOOK_SECRET = _env("WEBHOOK_SECRET", "")
PORT = int(_env("PORT", "3000"))
TG_API = _env("TG_API", "https://api.telegram.org")
DB_PATH = _env("DB_PATH", os.path.join(BASE_DIR, "shop.db"))
PENDING_MINUTES = int(_env("PENDING_MINUTES", "30"))  # сколько держим лот за неоплаченной заявкой
# Бесплатный PythonAnywhere пускает наружу только через прокси: PROXY_URL=http://proxy.server:3128
PROXY_URL = _env("PROXY_URL", "")

# --- оплата ---
XROCKET_TOKEN = _env("XROCKET_TOKEN", "")
XROCKET_WEBHOOK_SECRET = _env("XROCKET_WEBHOOK_SECRET", "")
XROCKET_API = _env("XROCKET_API", "https://pay.api.xrocket.exchange").rstrip("/")
STARS_ENABLED = _env("STARS_ENABLED", "1") != "0"
STARS_PER_USDT = float(_env("STARS_PER_USDT", "50"))  # курс: сколько звёзд берём за 1 USDT — задайте свой!
TON_WALLET = _env("TON_WALLET", "")
TON_RATE_USDT = float(_env("TON_RATE_USDT", "0") or 0)  # фикс. курс 1 TON в USDT; 0 = брать с CoinGecko
TONCENTER_API = _env("TONCENTER_API", "https://toncenter.com").rstrip("/")
TONCENTER_API_KEY = _env("TONCENTER_API_KEY", "")
COINGECKO_API = _env("COINGECKO_API", "https://api.coingecko.com/api/v3").rstrip("/")

_opener = urllib.request.build_opener(
    urllib.request.ProxyHandler({"http": PROXY_URL, "https": PROXY_URL}) if PROXY_URL else urllib.request.ProxyHandler()
)

if not TOKEN:
    sys.exit("Не задан BOT_TOKEN. Скопируйте .env.example в .env и заполните.")

STATUS_LABEL = {
    "pending": "⏳ Ожидает оплаты", "paid": "💳 Оплачена", "active": "✅ Активна", "done": "📦 Завершена",
    "canceled": "❌ Отменена", "expired": "⌛ Истекла", "conflict": "⚠️ Оплата без лота",
}
KIND_EMOJI = {"number": "📱", "username": "💎", "gift": "🎁"}
ALLOWED_UPDATES = ["message", "callback_query", "pre_checkout_query"]
LIVE = "'paid','active'"  # статусы, при которых лот занят (неоплаченная заявка лот не блокирует)


# ---------- БД ----------
def _conn():
    c = sqlite3.connect(DB_PATH, timeout=15)
    c.row_factory = sqlite3.Row
    return c


def db_all(sql, args=()):
    with closing(_conn()) as c:
        return [dict(r) for r in c.execute(sql, args).fetchall()]


def db_one(sql, args=()):
    rows = db_all(sql, args)
    return rows[0] if rows else None


def db_run(sql, args=()):
    """Выполнить запись, вернуть число изменённых строк."""
    with closing(_conn()) as c:
        cur = c.execute(sql, args)
        c.commit()
        return cur.rowcount


def db_insert(sql, args=()):
    with closing(_conn()) as c:
        cur = c.execute(sql, args)
        c.commit()
        return cur.lastrowid


DEFAULT_NUMBER_TERMS = {7: 10, 30: 30, 180: 100, 365: 200}  # сроки/цены (USDT) для номеров без своих terms
DERIVED_DAYS = (1, 3, 7, 14, 30)  # для лотов с per_day: цена = per_day * дни, но не меньше min_price


def resolve_terms(p):
    """Список (дни, цена в центах) для лота."""
    if p.get("terms"):
        return sorted((int(d), round(float(v) * 100)) for d, v in p["terms"].items())
    per_day = p.get("per_day")
    if per_day is not None:
        floor = round(float(p.get("min_price", per_day)) * 100)
        return [(d, max(round(per_day * 100) * d, floor)) for d in DERIVED_DAYS]
    return [(d, round(v * 100)) for d, v in sorted(DEFAULT_NUMBER_TERMS.items())]


def init_db():
    with closing(_conn()) as c:
        c.executescript(
            """
            CREATE TABLE IF NOT EXISTS items (
              id INTEGER PRIMARY KEY,
              kind TEXT NOT NULL,                      -- number | username | gift
              tier TEXT NOT NULL DEFAULT 'regular',    -- regular | vip
              name TEXT NOT NULL,
              per_day INTEGER,                         -- центы, может быть NULL
              terms TEXT NOT NULL,                     -- JSON [[дни, центы], ...]
              min_price INTEGER NOT NULL,
              active INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE IF NOT EXISTS rentals (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              ref TEXT UNIQUE NOT NULL,                -- публичный номер заказа rm_xxxxxxxx
              user_id INTEGER NOT NULL,
              user_name TEXT NOT NULL,
              item_id INTEGER NOT NULL,
              item_name TEXT NOT NULL,
              item_kind TEXT NOT NULL,
              days INTEGER NOT NULL,
              base INTEGER NOT NULL,                   -- цена без скидки (центы)
              total INTEGER NOT NULL,                  -- к оплате (центы)
              promo TEXT NOT NULL DEFAULT '',
              method TEXT NOT NULL,
              invoice_id TEXT NOT NULL DEFAULT '',
              pay_url TEXT NOT NULL DEFAULT '',
              pay_info TEXT NOT NULL DEFAULT '{}',
              charge_id TEXT NOT NULL DEFAULT '',
              status TEXT NOT NULL DEFAULT 'pending',
              last_check REAL NOT NULL DEFAULT 0,
              created_at TEXT NOT NULL DEFAULT (datetime('now')),
              paid_at TEXT
            );
            -- оплаченным/активным может быть только один заказ на лот; неоплаченные лот не держат
            DROP INDEX IF EXISTS one_live_rental;
            CREATE UNIQUE INDEX IF NOT EXISTS one_paid_rental ON rentals(item_id) WHERE status IN ('paid','active');
            """
        )
        c.commit()
    # items.json — источник правды для каталога, синхронизируется при каждом старте
    with open(os.path.join(BASE_DIR, "items.json"), encoding="utf-8") as f:
        items = json.load(f)
    with closing(_conn()) as c:
        c.execute("UPDATE items SET active = 0")
        for p in items:
            if p.get("kind") not in KIND_EMOJI:
                sys.exit("items.json: у лота %s неверный kind (number | username | gift)" % p.get("id"))
            terms = resolve_terms(p)
            per_day = p.get("per_day")
            c.execute(
                """INSERT INTO items (id, kind, tier, name, per_day, terms, min_price, active) VALUES (?,?,?,?,?,?,?,1)
                   ON CONFLICT(id) DO UPDATE SET kind=excluded.kind, tier=excluded.tier, name=excluded.name,
                     per_day=excluded.per_day, terms=excluded.terms, min_price=excluded.min_price, active=1""",
                (p["id"], p["kind"], p.get("tier", "regular"), p["name"],
                 None if per_day is None else round(per_day * 100),
                 json.dumps([[d, v] for d, v in terms]), min(v for _, v in terms)),
            )
        c.commit()


init_db()


# ---------- утилиты ----------
def money(cents):
    return "%.2f %s" % (cents / 100, CURRENCY)


def esc(s):
    return html.escape(str(s), quote=False)


def log(*a):
    print(*a, file=sys.stderr, flush=True)


def http_json(url, method="GET", headers=None, body=None, timeout=20):
    h = {"Accept": "application/json"}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        h["Content-Type"] = "application/json"
    h.update(headers or {})
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    try:
        with _opener.open(req, timeout=timeout) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        try:
            detail = e.read().decode("utf-8", "replace")[:300]
        except Exception:
            detail = ""
        raise RuntimeError("HTTP %s %s" % (e.code, detail))


# ---------- Telegram Bot API ----------
def tg(method, **params):
    timeout = int(params.get("timeout", 0)) + 15
    data = http_json("%s/bot%s/%s" % (TG_API, TOKEN, method), "POST", body=params, timeout=timeout)
    if not data.get("ok"):
        raise RuntimeError("%s: %s" % (method, data.get("description")))
    return data["result"]


def send(chat_id, text, **extra):
    try:
        return tg("sendMessage", chat_id=chat_id, text=text, parse_mode="HTML", **extra)
    except Exception as e:
        log("sendMessage:", e)


def open_button():
    if not WEBAPP_URL:
        return None
    return {"inline_keyboard": [[{"text": "🚀 Открыть Mini App", "web_app": {"url": WEBAPP_URL}}]]}


def setup_bot():
    """Команды и кнопка меню. Вызывается при старте polling и из set_webhook.py."""
    try:
        tg("setMyCommands", commands=[
            {"command": "start", "description": "Открыть магазин"},
            {"command": "rentals", "description": "Мои аренды"},
        ])
        if WEBAPP_URL:
            tg("setChatMenuButton", menu_button={"type": "web_app", "text": "Открыть", "web_app": {"url": WEBAPP_URL}})
    except Exception as e:
        log("setup_bot:", e)


# ---------- initData ----------
def validate_init_data(init_data, max_age=24 * 3600):
    if not init_data:
        return None
    pairs = dict(parse_qsl(init_data, keep_blank_values=True))
    got = pairs.pop("hash", None)
    if not got:
        return None
    dcs = "\n".join("%s=%s" % (k, pairs[k]) for k in sorted(pairs))
    secret = hmac.new(b"WebAppData", TOKEN.encode(), hashlib.sha256).digest()
    calc = hmac.new(secret, dcs.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(calc, got):
        return None
    try:
        age = time.time() - int(pairs.get("auth_date", "0"))
        if not (-60 <= age <= max_age):
            return None
        return json.loads(pairs.get("user", "null"))
    except (ValueError, TypeError):
        return None


# ---------- платёжные провайдеры ----------
def available_methods():
    m = []
    if XROCKET_TOKEN:
        m.append({"id": "xrocket", "title": "xRocket", "sub": "Счёт в USDT"})
    if STARS_ENABLED and STARS_PER_USDT > 0:
        m.append({"id": "stars", "title": "Telegram Stars", "sub": "Звёзды внутри Telegram"})
    if TON_WALLET:
        m.append({"id": "ton", "title": "TON / Tonkeeper", "sub": "Перевод в блокчейне TON"})
    return m


def _title(r):
    return ("Аренда %s" % r["item_name"])[:32]


# --- xRocket (Pay API v1; поля создания счёта сверьте с вашим кабинетом, см. README) ---
def _xr(method, path, params=None, body=None):
    url = XROCKET_API + path + ("?" + urlencode(params) if params else "")
    return http_json(url, method, {"Authorization": "Bearer " + XROCKET_TOKEN}, body)


def create_xrocket(r):
    body = {"priceAmount": "%.2f" % (r["total"] / 100), "priceCurrency": "USDT", "clientInvoiceId": r["ref"]}
    try:
        # description в документации Pay API не подтверждён — если API его не принимает, повторяем без него
        inv = _xr("POST", "/api/v1/invoices", body=dict(body, description="%s, %d дн." % (r["item_name"], r["days"])))
    except RuntimeError as e:
        if "HTTP 400" not in str(e):
            raise
        log("xRocket: счёт с description отклонён, пробуем без него:", e)
        inv = _xr("POST", "/api/v1/invoices", body=body)
    links = inv.get("links") or {}
    url = links.get("telegramBotLink") or inv.get("link") or ""
    if not url:
        raise RuntimeError("xRocket: в ответе нет ссылки на оплату: %s" % json.dumps(inv)[:200])
    return {"invoice_id": str(inv.get("id", "")), "url": url}


def check_xrocket(r):
    inv = _xr("GET", "/api/v1/invoice", params={"clientInvoiceId": r["ref"]})
    return inv.get("status") == "paid"


# --- Telegram Stars ---
def create_stars(r):
    stars = max(1, math.ceil(r["total"] / 100 * STARS_PER_USDT))
    url = tg("createInvoiceLink", title=_title(r), description=("%s на %d дн." % (r["item_name"], r["days"]))[:255],
             payload=r["ref"], provider_token="", currency="XTR", prices=[{"label": _title(r), "amount": stars}])
    return {"invoice_id": "", "url": url, "info": {"stars": stars}}


# --- TON ---
_rate = {"t": 0.0, "v": 0.0}


def ton_rate():
    if TON_RATE_USDT > 0:
        return TON_RATE_USDT
    if _rate["v"] and time.time() - _rate["t"] < 300:
        return _rate["v"]
    d = http_json(COINGECKO_API + "/simple/price?ids=the-open-network&vs_currencies=usd")
    v = float(d["the-open-network"]["usd"])
    _rate.update(t=time.time(), v=v)
    return v


def create_ton(r):
    rate = ton_rate()
    nano = int(math.ceil(r["total"] / 100 / rate * 1e9))  # вверх: округление не должно давать недоплату
    comment = "RENT-" + r["ref"]
    q = "amount=%d&text=%s" % (nano, quote(comment))
    return {"invoice_id": "", "url": "https://app.tonkeeper.com/transfer/%s?%s" % (TON_WALLET, q),
            "info": {"address": TON_WALLET, "amount": nano, "comment": comment, "rate": rate,
                     "ton": "%.4f" % (nano / 1e9)}}


def check_ton(r):
    info = json.loads(r["pay_info"] or "{}")
    comment = info.get("comment") or ("RENT-" + r["ref"])
    need = int(info.get("amount", 0) * 0.99)  # допуск 1% на округление в кошельке
    headers = {"X-API-Key": TONCENTER_API_KEY} if TONCENTER_API_KEY else {}
    d = http_json("%s/api/v2/getTransactions?address=%s&limit=100" % (TONCENTER_API, quote(TON_WALLET)), headers=headers)
    for tx in d.get("result", []):
        m = tx.get("in_msg") or {}
        if m.get("source") and m.get("message") == comment and int(m.get("value") or 0) >= need > 0:
            return True
    return False


PROVIDERS = {
    "xrocket": (create_xrocket, check_xrocket),
    "stars": (create_stars, None),   # подтверждение приходит апдейтом successful_payment
    "ton": (create_ton, check_ton),
}


# ---------- аренды ----------
def rental_text(r):
    text = "<b>Аренда #%d</b> · %s\n%s %s\n⏱ %d дн. · 💵 %s" % (
        r["id"], STATUS_LABEL.get(r["status"], r["status"]),
        KIND_EMOJI.get(r["item_kind"], "•"), esc(r["item_name"]), r["days"], money(r["total"]))
    return text


def admin_keyboard(rental_id):
    return {"inline_keyboard": [[
        {"text": "✅ Выдано", "callback_data": "r:%d:active" % rental_id},
        {"text": "📦 Завершить", "callback_data": "r:%d:done" % rental_id},
        {"text": "❌ Отменить", "callback_data": "r:%d:canceled" % rental_id},
    ]]}


class OrderError(Exception):
    pass


def expire_pending():
    db_run("UPDATE rentals SET status='expired' WHERE status='pending' AND created_at < datetime('now', ?)",
           ("-%d minutes" % PENDING_MINUTES,))


def get_promos():
    path = _env("PROMOS_PATH", os.path.join(BASE_DIR, "promos.json"))
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def apply_promo(base, code):
    code = (code or "").strip().upper()
    if not code:
        return base, ""
    p = {k.upper(): v for k, v in get_promos().items()}.get(code)
    if not p:
        raise OrderError("Промокод не найден")
    total = base
    if p.get("percent"):
        total = base - round(base * float(p["percent"]) / 100)
    if p.get("amount"):
        total = total - round(float(p["amount"]) * 100)
    return max(total, 1), code


def _item_and_price(item_id, days):
    try:
        item_id, days = int(item_id), int(days)
    except (TypeError, ValueError):
        raise OrderError("Неверные данные")
    item = db_one("SELECT * FROM items WHERE id = ? AND active = 1", (item_id,))
    if not item:
        raise OrderError("Лот недоступен")
    terms = {d: c for d, c in json.loads(item["terms"])}
    if days not in terms:
        raise OrderError("Такого срока нет")
    return item, days, terms[days]


def promo_preview(body):
    _, _, base = _item_and_price(body.get("item_id"), body.get("days"))
    total, code = apply_promo(base, body.get("promo"))
    return {"code": code, "base": base, "total": total}


def create_checkout(user, body):
    expire_pending()
    method = body.get("method")
    if method not in {m["id"] for m in available_methods()}:
        raise OrderError("Способ оплаты недоступен")
    item, days, base = _item_and_price(body.get("item_id"), body.get("days"))
    total, code = apply_promo(base, body.get("promo"))
    name = " ".join(x for x in [user.get("first_name"), user.get("last_name")] if x)
    if user.get("username"):
        name += " (@%s)" % user["username"]
    # у пользователя уже есть неоплаченная заявка на этот лот: тот же счёт отдаём повторно, иной — заменяем
    old = db_one("SELECT * FROM rentals WHERE user_id = ? AND item_id = ? AND status = 'pending'", (user["id"], item["id"]))
    if old:
        if old["method"] == method and old["days"] == days and old["total"] == total and old["pay_url"]:
            return public_rental(old, with_pay=True)
        db_run("UPDATE rentals SET status='canceled' WHERE ref = ? AND status = 'pending'", (old["ref"],))
    if db_one("SELECT 1 FROM rentals WHERE item_id = ? AND status IN (%s)" % LIVE, (item["id"],)):
        raise OrderError("Этот лот уже занят")
    ref = "rm_" + secrets.token_hex(10)
    try:
        db_insert(
            "INSERT INTO rentals (ref, user_id, user_name, item_id, item_name, item_kind, days, base, total, promo, method) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (ref, user["id"], name or str(user["id"]), item["id"], item["name"], item["kind"], days, base, total, code, method))
    except sqlite3.IntegrityError:
        raise OrderError("Этот лот уже занят")
    r = db_one("SELECT * FROM rentals WHERE ref = ?", (ref,))
    try:
        res = PROVIDERS[method][0](r)
    except Exception as e:
        log("create invoice failed (%s):" % method, e)
        db_run("UPDATE rentals SET status='canceled' WHERE ref = ?", (ref,))
        raise OrderError("Не удалось создать счёт. Попробуйте другой способ оплаты.")
    db_run("UPDATE rentals SET invoice_id = ?, pay_url = ?, pay_info = ? WHERE ref = ?",
           (res.get("invoice_id", ""), res.get("url", ""), json.dumps(res.get("info", {})), ref))
    return public_rental(db_one("SELECT * FROM rentals WHERE ref = ?", (ref,)), with_pay=True)


def paid_text(r):
    t = "✅ <b>%s: оплата подтверждена!</b>\n\n%s\nСрок: %d дн.\nЗаказ: <code>%s</code>" % (
        esc(SHOP_NAME), esc(r["item_name"]), r["days"], r["ref"])
    if SUPPORT_USERNAME:
        t += "\n\nДля получения товара: @%s" % SUPPORT_USERNAME
    return t


METHOD_TITLE = {"xrocket": "xRocket", "stars": "Telegram Stars", "ton": "TON"}
UNPAID = "'pending','expired','canceled'"


def mark_paid(ref, charge_id=""):
    """Идемпотентно помечает заказ оплаченным и шлёт уведомления. True — если это первая фиксация оплаты."""
    r = db_one("SELECT * FROM rentals WHERE ref = ?", (ref,))
    if not r or r["status"] not in ("pending", "expired", "canceled"):
        return False
    try:
        n = db_run("UPDATE rentals SET status='paid', paid_at=datetime('now'), charge_id=? WHERE ref=? AND status IN (%s)" % UNPAID,
                   (charge_id, ref))
    except sqlite3.IntegrityError:
        # заявка успела истечь, лот занят другим — деньги получены, нужен ручной возврат
        db_run("UPDATE rentals SET status='conflict', paid_at=datetime('now'), charge_id=? WHERE ref=? AND status IN (%s)" % UNPAID,
               (charge_id, ref))
        r = db_one("SELECT * FROM rentals WHERE ref = ?", (ref,))
        send(r["user_id"], "Оплата получена, но лот уже занят другим клиентом. Мы вернём деньги — напишите в поддержку, заказ <code>%s</code>." % ref)
        for a in ADMIN_IDS:
            send(a, "⚠️ <b>Оплата без лота</b>\n%s\nЗаказ <code>%s</code> · %s · %s\n👤 %s\nНужен возврат." % (
                esc(r["item_name"]), ref, METHOD_TITLE.get(r["method"], r["method"]), money(r["total"]), esc(r["user_name"])))
        return False
    if n != 1:
        return False
    r = db_one("SELECT * FROM rentals WHERE ref = ?", (ref,))
    send(r["user_id"], paid_text(r))
    for a in ADMIN_IDS:
        send(a, "%s\n💳 %s · <code>%s</code>%s\n👤 %s" % (
            rental_text(r), METHOD_TITLE.get(r["method"], r["method"]), r["ref"],
            ("\n🏷 промокод " + esc(r["promo"])) if r["promo"] else "", esc(r["user_name"])), reply_markup=admin_keyboard(r["id"]))
    return True


def refresh_rental(r):
    """Для неоплаченной заявки спрашиваем провайдера (не чаще раза в 3 сек).
    Проверяем и истёкшие: клиент мог заплатить после таймаута."""
    if r["status"] not in ("pending", "expired"):
        return r
    check = PROVIDERS.get(r["method"], (None, None))[1]
    if check and time.time() - r["last_check"] >= 3:
        db_run("UPDATE rentals SET last_check = ? WHERE ref = ?", (time.time(), r["ref"]))
        try:
            if check(r):
                mark_paid(r["ref"])
        except Exception as e:
            log("check %s:" % r["method"], e)
    return db_one("SELECT * FROM rentals WHERE ref = ?", (r["ref"],))


def public_rental(r, with_pay=False):
    out = {"ref": r["ref"], "item_id": r["item_id"], "item_name": r["item_name"], "item_kind": r["item_kind"],
           "days": r["days"], "total": r["total"], "status": r["status"], "method": r["method"],
           "created_at": r["created_at"]}
    if with_pay and r["status"] == "pending":
        out["url"] = r["pay_url"]
        out["info"] = json.loads(r["pay_info"] or "{}")
    return out


# ---------- логика бота ----------
def on_message(m):
    sp = m.get("successful_payment")
    if sp:
        mark_paid(sp.get("invoice_payload", ""), sp.get("telegram_payment_charge_id", ""))
        return
    text = (m.get("text") or "").strip()
    chat_id = m["chat"]["id"]
    uid = m["from"]["id"]
    if text.startswith("/start"):
        caption = "Добро пожаловать в <b>%s</b>\n\n💎Аренда NFT Username\n📱Анонимные номера +888\n\nВыберите нужную категорию ниже." % esc(SHOP_NAME)
        if WEBAPP_URL:
            # логотип отдаётся с нашего же хоста (public/logo.jpg), Telegram сам его скачивает
            try:
                return tg("sendPhoto", chat_id=chat_id, photo=WEBAPP_URL + "/logo.jpg", caption=caption,
                          parse_mode="HTML", reply_markup=open_button())
            except Exception as e:
                log("sendPhoto, шлём текстом:", e)
        return send(chat_id, caption, reply_markup=open_button())
    if text.startswith("/rentals") or text.startswith("/orders"):
        rows = db_all("SELECT * FROM rentals WHERE user_id = ? AND status NOT IN ('pending','expired') ORDER BY id DESC LIMIT 5", (uid,))
        if not rows:
            return send(chat_id, "У вас пока нет аренд.", reply_markup=open_button())
        return send(chat_id, "\n\n———\n\n".join(rental_text(r) for r in rows))
    if text.startswith("/admin") and uid in ADMIN_IDS:
        rows = db_all("SELECT * FROM rentals WHERE status IN ('paid','active') ORDER BY id DESC LIMIT 10")
        if not rows:
            return send(chat_id, "Активных аренд нет.")
        for r in rows:
            send(chat_id, rental_text(r) + "\n👤 " + esc(r["user_name"]), reply_markup=admin_keyboard(r["id"]))
        return
    if text.startswith("/help"):
        return send(chat_id, "/start — открыть магазин\n/rentals — мои аренды")
    return send(chat_id, "Откройте магазин кнопкой ниже 👇", reply_markup=open_button())


def on_pre_checkout(q):
    r = db_one("SELECT * FROM rentals WHERE ref = ?", (q.get("invoice_payload", ""),))
    ok = bool(r and r["status"] == "pending" and r["method"] == "stars")
    try:
        if ok:
            tg("answerPreCheckoutQuery", pre_checkout_query_id=q["id"], ok=True)
        else:
            tg("answerPreCheckoutQuery", pre_checkout_query_id=q["id"], ok=False,
               error_message="Заказ устарел. Оформите аренду заново.")
    except Exception as e:
        log("pre_checkout:", e)


ADMIN_TRANSITIONS = {"active": ("paid",), "done": ("paid", "active"), "canceled": ("paid", "active", "pending")}


def on_callback(q):
    parts = (q.get("data") or "").split(":")
    if len(parts) != 3 or parts[0] != "r" or parts[2] not in ADMIN_TRANSITIONS or not parts[1].isdigit() or q["from"]["id"] not in ADMIN_IDS:
        try:
            tg("answerCallbackQuery", callback_query_id=q["id"], text="Нет доступа")
        except Exception:
            pass
        return
    rid, status = int(parts[1]), parts[2]
    frm = ADMIN_TRANSITIONS[status]
    n = db_run("UPDATE rentals SET status = ? WHERE id = ? AND status IN (%s)" % ",".join("?" * len(frm)), (status, rid) + frm)
    r = db_one("SELECT * FROM rentals WHERE id = ?", (rid,))
    try:
        tg("answerCallbackQuery", callback_query_id=q["id"], text=STATUS_LABEL[status] if n else "Статус уже изменён")
    except Exception:
        pass
    if r:
        try:
            tg("editMessageText", chat_id=q["message"]["chat"]["id"], message_id=q["message"]["message_id"],
               parse_mode="HTML", text=rental_text(r) + "\n👤 " + esc(r["user_name"]), reply_markup=admin_keyboard(rid))
        except Exception as e:
            log("edit:", e)
        if n:
            send(r["user_id"], "Статус аренды #%d: %s" % (rid, STATUS_LABEL[status]))


def handle_update(u):
    try:
        if "message" in u:
            on_message(u["message"])
        elif "callback_query" in u:
            on_callback(u["callback_query"])
        elif "pre_checkout_query" in u:
            on_pre_checkout(u["pre_checkout_query"])
    except Exception:
        log(traceback.format_exc())


def poll_forever():
    try:
        tg("deleteWebhook")
    except Exception as e:
        log(e)
    setup_bot()
    offset = 0
    while True:
        try:
            for u in tg("getUpdates", offset=offset, timeout=30, allowed_updates=ALLOWED_UPDATES):
                offset = u["update_id"] + 1
                handle_update(u)
        except Exception as e:
            log("poll:", e)
            time.sleep(3)


# ---------- вебхуки платёжных систем ----------
def webhook_xrocket(raw, environ):
    if not XROCKET_WEBHOOK_SECRET:
        return 403
    ts = environ.get("HTTP_SIGNATURE_TIMESTAMP", "")
    try:
        if abs(time.time() * 1000 - int(ts)) > 300000:
            return 403
    except ValueError:
        return 403
    calc = hmac.new(XROCKET_WEBHOOK_SECRET.encode(), ts.encode() + b"." + raw, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(calc, environ.get("HTTP_SIGNATURE", "")):
        return 403
    data = json.loads(raw.decode("utf-8"))
    d = data.get("data") or {}
    inv = d.get("invoice") or {}
    if data.get("type") == "invoice" and d.get("event") == "invoice_status_changed" and inv.get("status") == "paid":
        ref = inv.get("clientInvoiceId") or (inv.get("callback") or {}).get("payload") or ""
        if not ref and inv.get("id"):
            row = db_one("SELECT ref FROM rentals WHERE invoice_id = ?", (str(inv["id"]),))
            ref = row["ref"] if row else ""
        if ref:
            mark_paid(ref)
    return 200


# ---------- WSGI ----------
MAX_BODY = 64 * 1024
_STATUS_TEXT = {200: "OK", 400: "Bad Request", 401: "Unauthorized", 403: "Forbidden", 404: "Not Found",
                405: "Method Not Allowed", 500: "Internal Server Error"}


def _resp(start_response, code, body, ctype="application/json; charset=utf-8", extra=None):
    if not isinstance(body, bytes):
        body = json.dumps(body, ensure_ascii=False).encode()
    headers = [("Content-Type", ctype), ("Content-Length", str(len(body))), ("Cache-Control", "no-store")]
    headers += extra or []
    start_response("%d %s" % (code, _STATUS_TEXT.get(code, "OK")), headers)
    return [body]


def _read_raw(environ):
    try:
        n = int(environ.get("CONTENT_LENGTH") or 0)
    except ValueError:
        n = 0
    if n > MAX_BODY:
        raise ValueError("too large")
    return environ["wsgi.input"].read(n) if n else b""


def _json_body(environ):
    return json.loads(_read_raw(environ).decode("utf-8") or "{}")


def _serve_static(path, start_response):
    rel = "index.html" if path in ("", "/") else path.lstrip("/")
    full = os.path.realpath(os.path.join(PUBLIC_DIR, rel))
    if not full.startswith(os.path.realpath(PUBLIC_DIR) + os.sep) or not os.path.isfile(full):
        return _resp(start_response, 404, b"Not found", "text/plain; charset=utf-8")
    ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
    if ctype.startswith("text/") or ctype in ("application/javascript", "text/javascript"):
        ctype += "; charset=utf-8"
    with open(full, "rb") as f:
        body = f.read()
    return _resp(start_response, 200, body, ctype, [("Cache-Control", "no-cache")])


ITEMS_SQL = """
SELECT i.id, i.kind, i.tier, i.name, i.per_day, i.min_price, i.terms,
       EXISTS(SELECT 1 FROM rentals r WHERE r.item_id = i.id AND r.status IN (%s)) AS busy
FROM items i WHERE i.active = 1
ORDER BY busy, (i.tier = 'vip') DESC, i.id
""" % LIVE


def application(environ, start_response):
    try:
        method = environ["REQUEST_METHOD"]
        path = environ.get("PATH_INFO", "/")
        if method == "HEAD":  # UptimeRobot по умолчанию шлёт HEAD
            method = "GET"
        if path == "/health":
            return _resp(start_response, 200, {"ok": True})

        # --- входящие вебхуки ---
        if method == "POST" and path.startswith("/webhook"):
            if path == "/webhook":
                got = environ.get("HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN", "")
                if not WEBHOOK_SECRET or not hmac.compare_digest(got, WEBHOOK_SECRET):
                    return _resp(start_response, 403, {"error": "forbidden"})
                handle_update(_json_body(environ))
                return _resp(start_response, 200, {"ok": True})
            if path != "/webhook/xrocket":
                return _resp(start_response, 404, {"error": "not found"})
            code = webhook_xrocket(_read_raw(environ), environ)
            return _resp(start_response, code, {"ok": code == 200})

        # --- публичное API ---
        if path == "/api/config" and method == "GET":
            return _resp(start_response, 200, {
                "currency": CURRENCY, "shopName": SHOP_NAME, "support": SUPPORT_USERNAME,
                "methods": available_methods(), "pendingMinutes": PENDING_MINUTES,
                "starsPerUsdt": STARS_PER_USDT if STARS_ENABLED else 0})
        if path == "/api/items" and method == "GET":
            expire_pending()
            rows = db_all(ITEMS_SQL)
            for r in rows:
                r["busy"] = bool(r["busy"])
                r["terms"] = json.loads(r["terms"])
            return _resp(start_response, 200, rows)

        # --- API с авторизацией через Telegram initData ---
        if path.startswith("/api/"):
            user = validate_init_data(environ.get("HTTP_X_TELEGRAM_INIT_DATA", ""))
            if not user or "id" not in user:
                return _resp(start_response, 401, {"error": "Откройте магазин из Telegram"})

            if path == "/api/promo" and method == "POST":
                try:
                    return _resp(start_response, 200, promo_preview(_json_body(environ)))
                except OrderError as e:
                    return _resp(start_response, 400, {"error": str(e)})
            if path == "/api/checkout" and method == "POST":
                try:
                    return _resp(start_response, 200, create_checkout(user, _json_body(environ)))
                except OrderError as e:
                    return _resp(start_response, 400, {"error": str(e)})
            if path == "/api/rentals/my" and method == "GET":
                expire_pending()
                rows = db_all("SELECT * FROM rentals WHERE user_id = ? AND status != 'canceled' ORDER BY id DESC LIMIT 50", (user["id"],))
                return _resp(start_response, 200, [public_rental(r, with_pay=True) for r in rows])
            parts = path.split("/")  # ['', 'api', 'rentals', ref]
            if len(parts) == 4 and parts[2] == "rentals" and method == "GET":
                r = db_one("SELECT * FROM rentals WHERE ref = ? AND user_id = ?", (parts[3], user["id"]))
                if not r:
                    return _resp(start_response, 404, {"error": "Заказ не найден"})
                return _resp(start_response, 200, public_rental(refresh_rental(r), with_pay=True))
            return _resp(start_response, 404, {"error": "not found"})

        if method != "GET":
            return _resp(start_response, 405, {"error": "method not allowed"})
        return _serve_static(path, start_response)
    except Exception:
        log(traceback.format_exc())
        return _resp(start_response, 500, {"error": "Ошибка сервера"})


# ---------- локальный запуск ----------
class _Server(ThreadingMixIn, WSGIServer):
    daemon_threads = True


class _Quiet(WSGIRequestHandler):
    def log_message(self, *args):
        pass


if __name__ == "__main__":
    if not WEBAPP_URL:
        log("WEBAPP_URL не задан — кнопка Mini App не появится (нужен https-адрес).")
    if not ADMIN_IDS:
        log("ADMIN_IDS не задан — уведомления об оплатах никому не придут.")
    if not available_methods():
        log("Не настроен ни один способ оплаты (см. .env.example).")
    threading.Thread(target=poll_forever, daemon=True).start()
    log("HTTP: http://localhost:%d" % PORT)
    make_server("", PORT, application, server_class=_Server, handler_class=_Quiet).serve_forever()
