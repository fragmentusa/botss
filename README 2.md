# RENT — Telegram-бот + Mini App (Python, без зависимостей)

Оплата: xRocket, Telegram Stars, TON (Tonkeeper). Хостинг: Render (free) + UptimeRobot.

## Файлы
- `app.py` — сервер и бот (запуск: `python app.py`)
- `items.json` — каталог лотов
- `promos.json` — промокоды: `{"SALE10": {"percent": 10}, "MINUS5": {"amount": 5}}`
- `public/` — Mini App: `index.html`, `style.css`, `app.js`, `snow.js`, `logo.jpg`
- `requirements.txt`, `.gitignore`, `.env.example`, `set_webhook.py` (на Render не нужен)

## Render
- Build Command: `echo build`
- Start Command: `python app.py`
- Бот работает через long polling в том же процессе, webhook ставить не нужно.
- Переменные окружения — см. `.env.example` (файл `.env` на Render не нужен).
- Для UptimeRobot: HTTP(s) монитор на `https://<имя>.onrender.com/health`, интервал 5 минут.

## Важно
На бесплатном Render диск временный: при каждом рестарте/деплое `shop.db` стирается, и заказы пропадают. Подтверждения оплат админу приходят в Telegram — это ваша история. Для постоянной базы нужен платный диск или внешняя БД.
