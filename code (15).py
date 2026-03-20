
import asyncio
import logging
import re
import os
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import Command
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiogram.enums import ParseMode
from aiogram.client.bot import DefaultBotProperties
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage

# Авто-установка asyncpg, если не найдена
try:
    import asyncpg
except ModuleNotFoundError:
    import subprocess, sys
    logging.info("asyncpg не найден — пытаюсь установить через pip...")
    subprocess.check_call([sys.executable, "-m", "pip", "install", "asyncpg"])
    import asyncpg

# ================= КОНФИГУРАЦИЯ =================
TOKEN = "8556222128:AAF7mK4XsW9kVbkee61f5DMqxr5dFkVcnZk"
MANAGER_CHAT_ID = 8783731724
ADMINS = {MANAGER_CHAT_ID}

# Использование ID картинки напрямую (самый надежный способ)
MAIN_PHOTO = "AgACAgEAAxkBAAPnab0HlP0yKqBf2udtPpBncbFMphgAArwLaxs7e-hFvawlCcF9fccBAAMCAAN4AAM6BA"

def is_admin(user_id: int) -> bool:
    return user_id in ADMINS

DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql://bothost_db_79ccc7f8b9ec:UbSY8YkHEjaLrTyyBJYvR_lWjzkV9LWI5LGUMNPcckg@node1.pghost.ru:32857/bothost_db_79ccc7f8b9ec"
)
# =================================================

bot = Bot(token=TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
dp = Dispatcher(storage=MemoryStorage())

user_discounts: dict[int, int] = {}
promo_attempts: set[int] = set()
db_pool: asyncpg.pool.Pool | None = None

# --- БАЗА ДАННЫХ ---
async def init_db(pool: asyncpg.pool.Pool):
    async with pool.acquire() as conn:
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS promos (
                code TEXT PRIMARY KEY,
                percent INTEGER NOT NULL
            )
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS promo_uses (
                user_id BIGINT PRIMARY KEY,
                code TEXT,
                percent INTEGER DEFAULT 0,
                used BOOLEAN DEFAULT FALSE
            )
        """)
        row = await conn.fetchrow("SELECT COUNT(*) AS cnt FROM promos")
        if row and row["cnt"] == 0:
            await conn.execute("INSERT INTO promos(code, percent) VALUES($1, $2), ($3, $4)",
                               "TEST", 10, "ЮМИКО", 10)

async def get_promo_percent(code: str):
    global db_pool
    if not db_pool: return None
    async with db_pool.acquire() as conn:
        row = await conn.fetchrow("SELECT percent FROM promos WHERE code = $1", code)
        return row["percent"] if row else None

async def add_promo_db(code: str, percent: int):
    global db_pool
    async with db_pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO promos(code, percent) VALUES($1, $2) ON CONFLICT (code) DO UPDATE SET percent = EXCLUDED.percent",
            code, percent
        )

async def save_promo_use(user_id: int, code: str | None, percent: int, used: bool):
    global db_pool
    if not db_pool: return
    async with db_pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO promo_uses(user_id, code, percent, used) VALUES($1, $2, $3, $4) "
            "ON CONFLICT (user_id) DO UPDATE SET code = EXCLUDED.code, percent = EXCLUDED.percent, used = EXCLUDED.used",
            user_id, code, percent, used
        )

async def mark_promo_used(user_id: int):
    global db_pool
    if not db_pool: return
    async with db_pool.acquire() as conn:
        await conn.execute("UPDATE promo_uses SET used = TRUE WHERE user_id = $1", user_id)

async def load_promo_uses():
    global db_pool
    if not db_pool: return
    async with db_pool.acquire() as conn:
        rows = await conn.fetch("SELECT user_id, percent, used FROM promo_uses")
        for r in rows:
            uid = r["user_id"]
            promo_attempts.add(uid)
            if r["percent"] and not r["used"]:
                user_discounts[uid] = r["percent"]

class PromoStates(StatesGroup):
    waiting_for_promo = State()

def get_discounted_text(text: str, user_id: int):
    discount = user_discounts.get(user_id, 0)
    if discount == 0: return text
    def replace_price(match):
        price_str = match.group(1).replace(" ", "").replace(",", "")
        try: price = int(price_str)
        except ValueError: return match.group(0)
        new_price = int(price * (1 - discount / 100))
        return f"{new_price} ₽"
    return re.sub(r'([\d\s,]+)\s*₽', replace_price, text)

# --- МЕНЮ ---
def main_menu(user_id: int):
    builder = InlineKeyboardBuilder()
    builder.row(types.InlineKeyboardButton(text="🕹 Metro Royale (Буст/Карты)", callback_data="metro"))
    builder.row(types.InlineKeyboardButton(text="🛒 Магазин Предметов", callback_data="metro_shop"))
    if user_id not in user_discounts and user_id not in promo_attempts:
        builder.row(types.InlineKeyboardButton(text="🎟 Ввести промокод", callback_data="enter_promo"))
    RULES_URL = "https://t.me/+SUlaqxQaZzdmZWZh"
    MANAGER_URL = "https://t.me/nn_mng"
    builder.row(types.InlineKeyboardButton(text="‼️ ПРАВИЛА НН ШОПА ‼️", url=RULES_URL))
    builder.row(types.InlineKeyboardButton(text="📞 Связь с менеджером", url=MANAGER_URL))
    builder.adjust(1)
    return builder.as_markup()

# --- ХЕНДЛЕРЫ ---
@dp.message(Command("start"))
async def cmd_start(message: types.Message, state: FSMContext):
    await state.clear()
    welcome_text = "👋 <b>Добро пожаловать в буст сервис MetroRoyale \"NoName\"</b>\n\nВыбирай нужную категорию услуг ниже:"
    try:
        await message.answer_photo(photo=MAIN_PHOTO, caption=welcome_text, reply_markup=main_menu(message.from_user.id))
    except Exception:
        await message.answer(welcome_text, reply_markup=main_menu(message.from_user.id))

@dp.callback_query(F.data == "start")
async def back_to_start_callback(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    try:
        await callback.message.delete()
    except:
        pass
    welcome_text = "Выбирай категорию услуг ниже:"
    try:
        await callback.message.answer_photo(photo=MAIN_PHOTO, caption=welcome_text, reply_markup=main_menu(callback.from_user.id))
    except Exception:
        await callback.message.answer(welcome_text, reply_markup=main_menu(callback.from_user.id))
    await callback.answer()

@dp.callback_query(F.data == "metro")
async def metro_section(callback: types.CallbackQuery):
    try: await callback.message.delete()
    except: pass
    builder = InlineKeyboardBuilder()
    builder.row(types.InlineKeyboardButton(text="🗺 Сопровождение (Карты 5-8)", callback_data="metro_maps"))
    builder.row(types.InlineKeyboardButton(text="💰 Буст Балика (Валюта)", callback_data="boost_palik"))
    builder.row(types.InlineKeyboardButton(text="⬅️ Назад", callback_data="start"))
    builder.adjust(1)
    await callback.message.answer("🕹 <b>УСЛУГИ METRO ROYALE</b>", reply_markup=builder.as_markup())
    await callback.answer()

@dp.callback_query(F.data == "metro_shop")
async def shop_section(callback: types.CallbackQuery):
    try: await callback.message.delete()
    except: pass
    builder = InlineKeyboardBuilder()
    items = ["🦋 Бабочка дубликат — 1600₽", "🦋 Бабочка — 2400₽", "🗡 Меч — 12000₽", "🛡 Золотой фулл 6 — 350₽", "🔫 МКА14 — 300₽"]
    for item in items:
        discounted_item = get_discounted_text(item, callback.from_user.id)
        builder.row(types.InlineKeyboardButton(text=discounted_item, callback_data=f"order:{discounted_item}"))
    builder.row(types.InlineKeyboardButton(text="⬅️ Назад", callback_data="start"))
    builder.adjust(1)
    await callback.message.answer("🛒 <b>Выберите предмет для покупки:</b>", reply_markup=builder.as_markup())
    await callback.answer()

@dp.callback_query(F.data == "enter_promo")
async def promo_start(callback: types.CallbackQuery, state: FSMContext):
    user_id = callback.from_user.id
    if user_id in promo_attempts or user_id in user_discounts:
        await callback.answer("Вы уже использовали попытку ввода.", show_alert=True)
        return
    await callback.message.answer("⌨️ Введите промокод (внимание: можно ввести только один раз):")
    await state.set_state(PromoStates.waiting_for_promo)
    await callback.answer()

@dp.message(PromoStates.waiting_for_promo)
async def promo_check(message: types.Message, state: FSMContext):
    user_id = message.from_user.id
    code = message.text.strip().upper()
    percent = await get_promo_percent(code)
    if percent:
        user_discounts[user_id] = percent
        await save_promo_use(user_id, code, percent, False)
        await message.answer(f"✅ Промокод активирован! Скидка {percent}% применена.", reply_markup=main_menu(user_id))
    else:
        promo_attempts.add(user_id)
        await save_promo_use(user_id, None, 0, True)
        await message.answer("❌ Неверный промокод. Попытка использована.", reply_markup=main_menu(user_id))
    await state.clear()

@dp.callback_query(F.data.startswith("order:"))
async def handle_purchase(callback: types.CallbackQuery):
    product_name = callback.data.split(":", 1)[1]
    user = callback.from_user
    disc_text = ""
    if user.id in user_discounts:
        percent = user_discounts.pop(user.id, 0)
        disc_text = f" (СКИДКА {percent}%)"
        await mark_promo_used(user.id)

    manager_msg = f"🛍 <b>Новый заказ!{disc_text}</b>\n\nТовар: {product_name}\nЮзер: {user.full_name}\nID: {user.id}"
    try: await bot.send_message(MANAGER_CHAT_ID, manager_msg)
    except: pass

    kb = InlineKeyboardBuilder()
    kb.row(types.InlineKeyboardButton(text="👨‍💻 Написать менеджеру", url="https://t.me/nn_mng"))
    kb.row(types.InlineKeyboardButton(text="⬅️ В меню", callback_data="start"))
    await callback.message.edit_text(f"✅ Запрос на «{product_name}» отправлен!", reply_markup=kb.as_markup())

async def main():
    global db_pool
    logging.basicConfig(level=logging.INFO)
    db_pool = await asyncpg.create_pool(DATABASE_URL)
    await init_db(db_pool)
    await load_promo_uses()
    try:
        await dp.start_polling(bot)
    finally:
        if db_pool: await db_pool.close()
        await bot.session.close()

if __name__ == "__main__":
    try: asyncio.run(main())
    except (KeyboardInterrupt, SystemExit): pass
