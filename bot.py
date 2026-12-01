import asyncio
import json
import aiohttp
from aiogram import Bot, Dispatcher, F
from aiogram.types import Message, InlineKeyboardMarkup, InlineKeyboardButton, LabeledPrice, PreCheckoutQuery, WebAppInfo
from aiogram.filters import CommandStart

# --- НАСТРОЙКИ ---
BOT_TOKEN = "9205482574:AAHvPhaXEz0ml8SPsCqFtlMFgw6_8hYpu9k" # Замени на токен от @BotFather
MINI_APP_URL = "https://fragmentusa.github.io/rent-miniapp/" # Твоя ссылка на Mini App (обязательно с https и / на конце)
XROCKET_API_KEY = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJhcHBJZCI6IjMxMTk1NyIsImp0aSI6ImFwcDozMTE5NTc6ZDY4ODViZjktYjBmNS00MTczLWJlMDItNzFiOTA4ZDliZGEzIiwiaWF0IjoxNzk2MTQ5MDE1fQ.jKawzwXAejObBbqkYyTmSNgNnUYRkkMShiYRTjflYH8"
TON_WALLET = "UQBAcUSF1Mtr_UfbQaigNPw5npfpsSgmbtSm9PSdz0hqnXwo" # Твой кошелек TON
TON_RATE_USDT = 5.0 # Примерный курс: сколько USDT стоит 1 TON (для расчета)

bot = Bot(BOT_TOKEN)
dp = Dispatcher()

# --- 1. СТАРТ И КНОПКА MINI APP ---
@dp.message(CommandStart())
async def cmd_start(message: Message):
    text = (
        "Добро пожаловать в RENT\n\n"
        "💎Аренда NFT Username\n"
        "📱Анонимные номера +888\n\n"
        "Выберите нужную категорию ниже."
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🚀 Открыть mini app", web_app=WebAppInfo(url=MINI_APP_URL))]
    ])
    await message.answer(text, reply_markup=kb)

# --- 2. СОЗДАНИЕ СЧЕТА xROCKET ---
async def create_xrocket_invoice(amount_usdt: float, description: str):
    url = "https://pay.xrocket.tg/api/v1/invoice"
    headers = {
        "Rocket-Pay-Key": XROCKET_API_KEY,
        "Content-Type": "application/json"
    }
    payload = {
        "amount": amount_usdt,
        "currency": "USDT",
        "description": description,
        "hiddenMessage": "Оплата аренды RENT",
        "callbackUrl": f"{MINI_APP_URL}webhook" # Сюда придет уведомление об оплате (если настроишь сервер)
    }
    
    async with aiohttp.ClientSession() as session:
        async with session.post(url, json=payload, headers=headers) as response:
            if response.status == 200:
                data = await response.json()
                return data.get("link")
            else:
                print(f"Ошибка xRocket: {await response.text()}")
                return None

# --- 3. ОБРАБОТКА ДАННЫХ ИЗ MINI APP ---
@dp.message(F.web_app_data)
async def handle_webapp(message: Message):
    try:
        data = json.loads(message.web_app_data.data)
    except:
        return
        
    action = data.get("action")
    method = data.get("method")
    item = data.get("item")
    price = float(data.get("price", 10.0))
    
    if action != "create_invoice":
        return

    # --- ОПЛАТА xROCKET ---
    if method == "xrocket":
        await message.answer("⏳ Создаю счет в xRocket...")
        pay_link = await create_xrocket_invoice(price, f"Аренда: {item}")
        
        if pay_link:
            kb = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="💳 Оплатить в xRocket", url=pay_link)]
            ])
            await message.answer(f"✅ Счет на {price} USDT создан!\nТовар: {item}", reply_markup=kb)
        else:
            await message.answer("❌ Ошибка при создании счета. Попробуй позже.")

    # --- ОПЛАТА TELEGRAM STARS ---
    elif method == "stars":
        stars_amount = int(price * 50) # 1 USDT ≈ 50 звезд
        
        await bot.send_invoice(
            chat_id=message.chat.id,
            title=f"Аренда: {item}",
            description=f"Срок: {data.get('term')}",
            payload=f"stars_{item}_{price}",
            provider_token="", # Для Stars это поле пустое!
            currency="XTR", # Валюта Stars
            prices=[LabeledPrice(label="Аренда", amount=stars_amount)]
        )

    # --- ОПЛАТА TON (TONKEEPER) ---
    elif method == "ton":
        ton_amount = price / TON_RATE_USDT
        # Ссылка для Tonkeeper
        ton_link = f"https://app.tonkeeper.com/transfer/{TON_WALLET}?amount={int(ton_amount * 1e9)}&text=Rent_{item}"
        
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="💎 Открыть Tonkeeper", url=ton_link)]
        ])
        await message.answer(
            f"✅ Заказ: {item}\n"
            f"К оплате: {ton_amount:.2f} TON\n\n"
            f"Нажми кнопку ниже, чтобы перевести TON.",
            reply_markup=kb
        )

# --- 4. ПОДТВЕРЖДЕНИЕ ОПЛАТЫ STARS ---
@dp.pre_checkout_query()
async def process_pre_checkout_query(pre_checkout_query: PreCheckoutQuery):
    await bot.answer_pre_checkout_query(pre_checkout_query.id, ok=True)

@dp.message(F.successful_payment)
async def process_successful_payment(message: Message):
    await message.answer("🎉 Оплата Stars прошла успешно! Твой заказ активирован.")

# --- ЗАПУСК ---
async def main():
    print("Бот запущен...")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
