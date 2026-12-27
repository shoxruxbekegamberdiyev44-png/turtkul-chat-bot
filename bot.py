import asyncio
import datetime
import html
import logging
import os
from pathlib import Path

from aiohttp import web
from aiogram import Bot, Dispatcher, F, Router
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    MenuButtonWebApp,
    Message,
    ReplyKeyboardMarkup,
    WebAppInfo,
)

import db
import webapp_api


# ---------- .env yuklash ----------
def load_dotenv():
    env_path = Path(__file__).resolve().parent / ".env"
    if not env_path.exists():
        return
    for raw in env_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        v = v.strip().strip('"').strip("'")
        if k and k not in os.environ:
            os.environ[k] = v


load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
ADMIN_SECRET = os.getenv("ADMIN_SECRET", "shoxrux2026").strip()
WEBAPP_URL = (os.getenv("WEBAPP_URL") or os.getenv("RENDER_EXTERNAL_URL") or "").strip()
INITIAL_ADMINS = [
    int(x.strip())
    for x in os.getenv("ADMIN_IDS", "").split(",")
    if x.strip().isdigit()
]

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("tanishuv_bot")

router = Router()

# ---------- Menyu tugmalari ----------
BTN_BROWSE = "🔍 Tanishish"
BTN_LIKERS = "❤️ Menga layk bosganlar"
BTN_MATCHES = "💑 Juftliklarim"
BTN_TOP = "🏆 TOP anketalar"
BTN_PROFILE = "👤 Mening anketam"
BTN_FILTER = "🎯 Filtr"
BTN_ADMIN = "👑 Admin panel"
BTN_END_CHAT = "🔚 Suhbatni yakunlash"

MENU_BUTTONS = {
    BTN_BROWSE,
    BTN_LIKERS,
    BTN_MATCHES,
    BTN_TOP,
    BTN_PROFILE,
    BTN_FILTER,
    BTN_ADMIN,
    BTN_END_CHAT,
}


# ---------- Holatlar (FSM) ----------
class RegState(StatesGroup):
    name = State()
    gender = State()
    looking = State()
    birth_year = State()
    city = State()
    about = State()
    photo = State()


class EditState(StatesGroup):
    photo = State()
    about = State()


class FilterState(StatesGroup):
    age_range = State()


class ChatState(StatesGroup):
    chatting = State()


class AdminState(StatesGroup):
    find_user = State()
    inspect_chat = State()
    broadcast = State()


# ---------- Yordamchi funksiyalar ----------
def esc(val) -> str:
    return html.escape(str(val or ""))


def fmt_time(ts: int) -> str:
    return datetime.datetime.fromtimestamp(ts).strftime("%d.%m %H:%M")


def gender_label(g: str) -> str:
    return "👦 Bola" if g == "m" else "👧 Qiz"


def looking_label(l: str) -> str:
    return {"m": "👦 Bolalar", "f": "👧 Qizlar", "any": "👥 Farqi yo'q"}.get(l, "👥 Farqi yo'q")


def main_kb(uid: int) -> ReplyKeyboardMarkup:
    cnt = db.likes_count(uid)
    likers_label = f"{BTN_LIKERS} ({cnt})" if cnt else BTN_LIKERS
    rows = [
        [KeyboardButton(text=BTN_BROWSE), KeyboardButton(text=likers_label)],
        [KeyboardButton(text=BTN_MATCHES), KeyboardButton(text=BTN_TOP)],
        [KeyboardButton(text=BTN_PROFILE), KeyboardButton(text=BTN_FILTER)],
    ]
    if db.is_admin(uid):
        rows.append([KeyboardButton(text=BTN_ADMIN)])
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)


def chat_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text=BTN_END_CHAT)]],
        resize_keyboard=True,
    )


def profile_caption(u, header: str = "") -> str:
    age = db.cur_year() - int(u["birth_year"])
    likes = db.likes_count(u["id"])
    prefix = f"{header}\n\n" if header else ""
    return (
        f"{prefix}"
        f"👤 <b>{esc(u['name'])}</b>\n"
        f"🚻 Jinsi: {gender_label(u['gender'])}\n"
        f"🎂 Yoshi: <b>{age} yosh</b> ({u['birth_year']}-yil)\n"
        f"📍 Shahar: {esc(u['city'])}\n"
        f"💫 <b>Nimani yoqtiradi / O'zi haqida:</b>\n{esc(u['about'])}\n\n"
        f"❤️ Layklar: <b>{likes}</b> ta"
    )


def browse_ikb(target_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="❤️ Layk", callback_data=f"lk:{target_id}"),
                InlineKeyboardButton(text="💬 Yozish", callback_data=f"chat:{target_id}"),
                InlineKeyboardButton(text="👎 Keyingi", callback_data=f"sk:{target_id}"),
            ],
            [InlineKeyboardButton(text="🚨 Shikoyat qilish", callback_data=f"rep:{target_id}")],
        ]
    )


async def ensure_ready(uid: int, username: str | None, target: Message | CallbackQuery) -> bool:
    if username is not None:
        db.touch_username(uid, username)
    if db.is_banned(uid) and not db.is_admin(uid):
        txt = "🚫 Sizning profilingiz qoidabuzarlik sababli admin tomonidan bloklangan."
        if isinstance(target, CallbackQuery):
            await target.answer(txt, show_alert=True)
        else:
            await target.answer(txt)
        return False
    u = db.get_user(uid)
    if not u or not u["photo"]:
        txt = "📝 Avval anketangizni to'ldiring! Boshlash uchun /start buyrug'ini bosing."
        if isinstance(target, CallbackQuery):
            await target.message.answer(txt)
            await target.answer()
        else:
            await target.answer(txt)
        return False
    return True


async def send_next_candidate(bot: Bot, chat_id: int, uid: int):
    cand = db.next_candidate(uid)
    if not cand:
        ikb = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="🔄 O'tkazilganlarni qayta ko'rish", callback_data="reset_skips"
                    )
                ],
                [InlineKeyboardButton(text="🎯 Filtrni ochish", callback_data="open_filter")],
            ]
        )
        await bot.send_message(
            chat_id,
            "😔 Hozircha sizning filtringizga mos yangi anketalar qolmadi.\n"
            "O'tkazib yuborilgan anketalarni qayta ko'rishingiz yoki filtrni kengaytirishingiz mumkin:",
            reply_markup=ikb,
        )
        return
    await bot.send_photo(
        chat_id,
        photo=cand["photo"],
        caption=profile_caption(cand),
        reply_markup=browse_ikb(cand["id"]),
    )


# ---------- /start, /myid, /admin_login ----------
@router.message(Command("myid"))
async def cmd_myid(message: Message):
    await message.answer(
        f"🆔 Sizning Telegram ID raqamingiz: <code>{message.from_user.id}</code>"
    )


@router.message(Command("admin_login"))
async def cmd_admin_login(message: Message, command: CommandObject):
    arg = (command.args or "").strip()
    if not ADMIN_SECRET or arg != ADMIN_SECRET:
        await message.answer(
            "❌ Maxfiy parol noto'g'ri.\nFoydalanish: <code>/admin_login PAROL</code>"
        )
        return
    db.add_admin(message.from_user.id)
    await message.answer(
        "✅ Tabriklaymiz! Siz botning <b>Admini</b> bo'ldingiz!\n"
        "Endi pastdagi <b>👑 Admin panel</b> tugmasi yoki /admin orqali barcha yozishmalar va botni boshqarishingiz mumkin.",
        reply_markup=main_kb(message.from_user.id),
    )


@router.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext):
    await state.clear()
    uid = message.from_user.id
    if db.is_banned(uid) and not db.is_admin(uid):
        await message.answer("🚫 Sizning profilingiz admin tomonidan bloklangan.")
        return

    u = db.get_user(uid)
    if u and u["photo"]:
        db.touch_username(uid, message.from_user.username)
        if WEBAPP_URL.startswith("https://"):
            ikb = InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        InlineKeyboardButton(
                            text="💖 Ilovani ochish (Turtkul Chat)",
                            web_app=WebAppInfo(url=WEBAPP_URL),
                        )
                    ]
                ]
            )
            await message.answer(
                f"👋 Xush kelibsiz, <b>{esc(u['name'])}</b>!\nIlovani oching yoki quyidagi menyudan foydalaning:",
                reply_markup=ikb,
            )
        await message.answer(
            "📋 Asosiy menyu:",
            reply_markup=main_kb(uid),
        )
        return

    if WEBAPP_URL.startswith("https://"):
        ikb = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="💖 Ilovani ochish (Turtkul Chat)",
                        web_app=WebAppInfo(url=WEBAPP_URL),
                    )
                ]
            ]
        )
        await message.answer(
            "💖 <b>Turtkul Chat — Tanishuv ilovasiga xush kelibsiz!</b>\n\n"
            "Tugmani bosib ilovani oching yoki shu yerda anketani to'ldiring 👇",
            reply_markup=ikb,
        )

    await state.set_state(RegState.name)
    await message.answer(
        "💖 <b>Tanishuv botiga xush kelibsiz!</b>\n\n"
        "Bu yerda yangi do'stlar topishingiz, layk bosishingiz va bot ichida suhbatlashishingiz mumkin.\n\n"
        "1️⃣ <b>Ismingizni kiriting:</b>"
    )


# ---------- Anketa ro'yxatdan o'tish ----------
@router.message(RegState.name, F.text)
async def reg_name(message: Message, state: FSMContext):
    name = message.text.strip()
    if len(name) < 2 or len(name) > 40 or name.startswith("/"):
        await message.answer("❗️ Iltimos, ismingizni to'g'ri kiriting (2-40 ta belgi):")
        return
    await state.update_data(name=name)
    await state.set_state(RegState.gender)
    kb = ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text="👦 Bola"), KeyboardButton(text="👧 Qiz")]],
        resize_keyboard=True,
        one_time_keyboard=True,
    )
    await message.answer("2️⃣ <b>Jinsingizni tanlang:</b>", reply_markup=kb)


@router.message(RegState.gender, F.text)
async def reg_gender(message: Message, state: FSMContext):
    t = message.text.lower()
    if "bola" in t or "erkak" in t:
        g = "m"
    elif "qiz" in t or "ayol" in t:
        g = "f"
    else:
        await message.answer("❗️ Pastdagi <b>👦 Bola</b> yoki <b>👧 Qiz</b> tugmasini bosing:")
        return
    await state.update_data(gender=g)
    await state.set_state(RegState.looking)
    kb = ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="👧 Qizlar"), KeyboardButton(text="👦 Bolalar")],
            [KeyboardButton(text="👥 Farqi yo'q")],
        ],
        resize_keyboard=True,
        one_time_keyboard=True,
    )
    await message.answer("3️⃣ <b>Kimlar bilan tanishmoqchisiz?</b>", reply_markup=kb)


@router.message(RegState.looking, F.text)
async def reg_looking(message: Message, state: FSMContext):
    t = message.text.lower()
    if "qiz" in t:
        lk = "f"
    elif "bola" in t:
        lk = "m"
    elif "farq" in t:
        lk = "any"
    else:
        await message.answer("❗️ Pastdagi tugmalardan birini tanlang:")
        return
    await state.update_data(looking=lk)
    await state.set_state(RegState.birth_year)
    from aiogram.types import ReplyKeyboardRemove

    await message.answer(
        "4️⃣ <b>Tug'ilgan yilingizni kiriting</b> (masalan: <code>2004</code>):",
        reply_markup=ReplyKeyboardRemove(),
    )


@router.message(RegState.birth_year, F.text)
async def reg_birth_year(message: Message, state: FSMContext):
    raw = "".join(ch for ch in message.text if ch.isdigit())
    if not raw:
        await message.answer("❗️ Iltimos, tug'ilgan yilingizni raqamda yozing (masalan: <code>2004</code>):")
        return
    val = int(raw)
    y = db.cur_year()
    if 14 <= val <= 80:
        birth_year = y - val
    else:
        birth_year = val
    age = y - birth_year
    if not (14 <= age <= 80):
        await message.answer(
            f"❗️ Tug'ilgan yil noto'g'ri (yosh 14 va 80 oralig'ida bo'lishi kerak, masalan: <code>{y - 20}</code>):"
        )
        return
    await state.update_data(birth_year=birth_year)
    await state.set_state(RegState.city)
    await message.answer(
        f"✅ Yoshingiz: <b>{age} yosh</b> ({birth_year}-yil).\n\n"
        "5️⃣ <b>Qaysi shahar yoki viloyatdansiz?</b> (masalan: <i>Toshkent</i>):"
    )


@router.message(RegState.city, F.text)
async def reg_city(message: Message, state: FSMContext):
    city = message.text.strip()
    if len(city) < 2 or len(city) > 40:
        await message.answer("❗️ Shahar nomini to'g'ri kiriting (2-40 ta belgi):")
        return
    await state.update_data(city=city)
    await state.set_state(RegState.about)
    await message.answer(
        "6️⃣ <b>O'zingiz haqingizda va nimani yoqtirishingizni yozing:</b>\n"
        "<i>(Masalan: qiziqishlaringiz, o'qish/ishingiz, xobbi, qanday inson qidiryapsiz)</i>"
    )


@router.message(RegState.about, F.text)
async def reg_about(message: Message, state: FSMContext):
    about = message.text.strip()
    if len(about) < 4 or len(about) > 400:
        await message.answer("❗️ Matn 4 tadan 400 tagacha belgidan iborat bo'lishi kerak:")
        return
    await state.update_data(about=about)
    await state.set_state(RegState.photo)
    await message.answer("7️⃣ <b>Endi o'z rasmingizni yuboring</b> (galereyadan oddiy rasm sifatida):")


@router.message(RegState.photo, F.photo)
async def reg_photo(message: Message, state: FSMContext):
    data = await state.get_data()
    photo_id = message.photo[-1].file_id
    uid = message.from_user.id
    db.save_user(
        uid=uid,
        username=message.from_user.username,
        name=data["name"],
        gender=data["gender"],
        birth_year=data["birth_year"],
        city=data["city"],
        about=data["about"],
        looking=data["looking"],
        photo=photo_id,
    )
    await state.clear()
    u = db.get_user(uid)
    await message.answer_photo(
        photo=u["photo"],
        caption=profile_caption(u, "✅ <b>Anketangiz tayyor!</b>"),
        reply_markup=main_kb(uid),
    )


@router.message(RegState.photo)
async def reg_photo_invalid(message: Message):
    await message.answer("📷 Iltimos, fayl emas, oddiy <b>rasm (photo)</b> yuboring:")


# ---------- Asosiy menyu tugmalari (har qanday holatdan chiqaradi) ----------
@router.message(F.text == BTN_END_CHAT)
async def menu_end_chat(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("🔚 Suhbat rejimi yakunlandi.", reply_markup=main_kb(message.from_user.id))


@router.message(F.text == BTN_BROWSE)
async def menu_browse(message: Message, state: FSMContext, bot: Bot):
    await state.clear()
    uid = message.from_user.id
    if not await ensure_ready(uid, message.from_user.username, message):
        return
    await send_next_candidate(bot, message.chat.id, uid)


@router.message(F.text.startswith(BTN_LIKERS))
async def menu_likers(message: Message, state: FSMContext):
    await state.clear()
    uid = message.from_user.id
    if not await ensure_ready(uid, message.from_user.username, message):
        return
    items = db.likers(uid)
    if not items:
        await message.answer(
            "💔 Hozircha sizga hech kim layk bosmagan.\n"
            "Ko'proq e'tibor tortish uchun <b>🔍 Tanishish</b> bo'limida faol bo'ling!",
            reply_markup=main_kb(uid),
        )
        return
    await show_liker_card(message, uid, items, 0, edit=False)


async def show_liker_card(target: Message, uid: int, items, idx: int, edit: bool):
    idx = max(0, min(idx, len(items) - 1))
    u = items[idx]
    mutual = db.has_like(uid, u["id"])
    like_btn = (
        InlineKeyboardButton(text="💑 Match bo'lgansiz", callback_data="noop")
        if mutual
        else InlineKeyboardButton(
            text="❤️ Qaytarib layk bosish", callback_data=f"lkback:{u['id']}:{idx}"
        )
    )
    nav = []
    if idx > 0:
        nav.append(InlineKeyboardButton(text="⬅️ Oldingi", callback_data=f"lkp:{idx - 1}"))
    nav.append(InlineKeyboardButton(text=f"{idx + 1} / {len(items)}", callback_data="noop"))
    if idx < len(items) - 1:
        nav.append(InlineKeyboardButton(text="Keyingi ➡️", callback_data=f"lkp:{idx + 1}"))

    rows = [
        [like_btn, InlineKeyboardButton(text="💬 Xabar yozish", callback_data=f"chat:{u['id']}")],
        nav,
        [InlineKeyboardButton(text="🚨 Shikoyat qilish", callback_data=f"rep:{u['id']}")],
    ]
    cap = profile_caption(u, f"❤️ <b>Sizga layk bosgan inson ({idx + 1}/{len(items)}):</b>")
    if edit:
        from aiogram.types import InputMediaPhoto

        await target.edit_media(
            InputMediaPhoto(media=u["photo"], caption=cap, parse_mode=ParseMode.HTML),
            reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
        )
    else:
        await target.answer_photo(
            photo=u["photo"],
            caption=cap,
            reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
        )


@router.message(F.text == BTN_MATCHES)
async def menu_matches(message: Message, state: FSMContext):
    await state.clear()
    uid = message.from_user.id
    if not await ensure_ready(uid, message.from_user.username, message):
        return
    items = db.matches(uid)
    if not items:
        await message.answer(
            "💑 Hozircha o'zaro layk (Match) yo'q.\n"
            "Anketalarga layk bosing va sizga layk bosganlarga javob qaytaring!"
        )
        return
    await show_match_card(message, items, 0, edit=False)


async def show_match_card(target: Message, items, idx: int, edit: bool):
    idx = max(0, min(idx, len(items) - 1))
    u = items[idx]
    nav = []
    if idx > 0:
        nav.append(InlineKeyboardButton(text="⬅️ Oldingi", callback_data=f"mtp:{idx - 1}"))
    nav.append(InlineKeyboardButton(text=f"{idx + 1} / {len(items)}", callback_data="noop"))
    if idx < len(items) - 1:
        nav.append(InlineKeyboardButton(text="Keyingi ➡️", callback_data=f"mtp:{idx + 1}"))
    rows = [
        [InlineKeyboardButton(text="💬 Xabar yozish", callback_data=f"chat:{u['id']}")],
        nav,
    ]
    cap = profile_caption(u, f"💑 <b>Sizning juftligingiz ({idx + 1}/{len(items)}):</b>")
    if edit:
        from aiogram.types import InputMediaPhoto

        await target.edit_media(
            InputMediaPhoto(media=u["photo"], caption=cap, parse_mode=ParseMode.HTML),
            reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
        )
    else:
        await target.answer_photo(
            photo=u["photo"],
            caption=cap,
            reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
        )


@router.message(F.text == BTN_TOP)
async def menu_top(message: Message, state: FSMContext):
    await state.clear()
    uid = message.from_user.id
    if not await ensure_ready(uid, message.from_user.username, message):
        return
    rows_db = db.top(10)
    if not rows_db:
        await message.answer("🏆 Hozircha reyting shakllanmagan — birinchi bo'lib layk yig'ing!")
        return
    medals = ["🥇", "🥈", "🥉"]
    lines = ["🏆 <b>Eng ko'p layk yig'gan TOP anketalar:</b>\n"]
    btns = []
    row_btns = []
    for i, u in enumerate(rows_db, 1):
        m = medals[i - 1] if i <= 3 else f"{i}."
        age = db.cur_year() - int(u["birth_year"])
        lines.append(
            f"{m} <b>{esc(u['name'])}</b> ({age} yosh, {esc(u['city'])}) — ❤️ <b>{u['cnt']}</b>"
        )
        row_btns.append(
            InlineKeyboardButton(text=f"{m} {u['name'][:10]}", callback_data=f"view:{u['id']}")
        )
        if len(row_btns) == 2:
            btns.append(row_btns)
            row_btns = []
    if row_btns:
        btns.append(row_btns)
    lines.append("\n👇 Anketasini ko'rish va yozish uchun ustiga bosing:")
    await message.answer("\n".join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=btns))


@router.message(F.text == BTN_PROFILE)
async def menu_profile(message: Message, state: FSMContext):
    await state.clear()
    uid = message.from_user.id
    if not await ensure_ready(uid, message.from_user.username, message):
        return
    u = db.get_user(uid)
    status = "🟢 Faol (qidiruvda ko'rinadi)" if u["active"] else "💤 Yashirilgan (qidiruvda ko'rinmaydi)"
    toggle_txt = "💤 Anketani yashirish" if u["active"] else "🟢 Anketani faollashtirish"
    ikb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="🖼 Rasmni yangilash", callback_data="ed_photo"),
                InlineKeyboardButton(text="✏️ Ma'lumotni o'zgartirish", callback_data="ed_about"),
            ],
            [InlineKeyboardButton(text="🔄 Anketani qayta to'ldirish", callback_data="ed_full")],
            [InlineKeyboardButton(text=toggle_txt, callback_data="ed_toggle")],
        ]
    )
    cap = profile_caption(
        u,
        f"👤 <b>Sizning anketangiz</b>\nHolati: {status}\nQidiruv: {looking_label(u['looking'])}",
    )
    await message.answer_photo(photo=u["photo"], caption=cap, reply_markup=ikb)


@router.message(F.text == BTN_FILTER)
async def menu_filter(message: Message, state: FSMContext):
    await state.clear()
    uid = message.from_user.id
    if not await ensure_ready(uid, message.from_user.username, message):
        return
    await send_filter_panel(message, uid, edit=False)


async def send_filter_panel(target: Message, uid: int, edit: bool):
    u = db.get_user(uid)
    city_mode = f"✅ Faqat {esc(u['city'])}" if u["same_city"] else "🌍 Barcha shaharlar"
    txt = (
        "🎯 <b>Qidiruv filtri sozlamalari:</b>\n\n"
        f"🎂 Yosh oralig'i: <b>{u['min_age']} - {u['max_age']} yosh</b>\n"
        f"📍 Shahar filtri: <b>{city_mode}</b>"
    )
    ikb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="🎂 Yoshni o'zgartirish", callback_data="flt_age"),
                InlineKeyboardButton(text="📍 Shahar filtrini almashtirish", callback_data="flt_city"),
            ],
            [InlineKeyboardButton(text="♻️ Filtrni tozalash (14-80, barchasi)", callback_data="flt_reset")],
        ]
    )
    if edit:
        await target.edit_text(txt, reply_markup=ikb)
    else:
        await target.answer(txt, reply_markup=ikb)


# ---------- Anketa tahrirlash & Filtr callbacklari ----------
@router.callback_query(F.data == "noop")
async def cb_noop(cb: CallbackQuery):
    await cb.answer()


@router.callback_query(F.data == "ed_photo")
async def cb_ed_photo(cb: CallbackQuery, state: FSMContext):
    await state.set_state(EditState.photo)
    await cb.message.answer("📷 Yangi rasmingizni yuboring:")
    await cb.answer()


@router.message(EditState.photo, F.photo)
async def do_ed_photo(message: Message, state: FSMContext):
    db.update_photo(message.from_user.id, message.photo[-1].file_id)
    await state.clear()
    await message.answer("✅ Rasmingiz yangilandi!", reply_markup=main_kb(message.from_user.id))


@router.callback_query(F.data == "ed_about")
async def cb_ed_about(cb: CallbackQuery, state: FSMContext):
    await state.set_state(EditState.about)
    await cb.message.answer("✏️ O'zingiz haqingizda va nimani yoqtirishingizni yangidan yozing:")
    await cb.answer()


@router.message(EditState.about, F.text)
async def do_ed_about(message: Message, state: FSMContext):
    t = message.text.strip()
    if len(t) < 4 or len(t) > 400:
        await message.answer("❗️ Matn 4-400 ta belgidan iborat bo'lsin:")
        return
    db.update_about(message.from_user.id, t)
    await state.clear()
    await message.answer("✅ Ma'lumotingiz yangilandi!", reply_markup=main_kb(message.from_user.id))


@router.callback_query(F.data == "ed_full")
async def cb_ed_full(cb: CallbackQuery, state: FSMContext):
    await state.set_state(RegState.name)
    await cb.message.answer("🔄 Anketani qayta to'ldiramiz.\n1️⃣ <b>Ismingizni kiriting:</b>")
    await cb.answer()


@router.callback_query(F.data == "ed_toggle")
async def cb_ed_toggle(cb: CallbackQuery):
    u = db.get_user(cb.from_user.id)
    if not u:
        return
    new_state = not bool(u["active"])
    db.set_active(cb.from_user.id, new_state)
    msg = "🟢 Anketangiz faollashtirildi!" if new_state else "💤 Anketangiz qidiruvdan yashirildi."
    await cb.answer(msg, show_alert=True)
    await cb.message.delete()


@router.callback_query(F.data == "open_filter")
async def cb_open_filter(cb: CallbackQuery):
    await send_filter_panel(cb.message, cb.from_user.id, edit=False)
    await cb.answer()


@router.callback_query(F.data == "flt_city")
async def cb_flt_city(cb: CallbackQuery):
    u = db.get_user(cb.from_user.id)
    db.set_filter(u["id"], u["min_age"], u["max_age"], 0 if u["same_city"] else 1)
    await send_filter_panel(cb.message, u["id"], edit=True)
    await cb.answer("✅ Shahar filtri yangilandi")


@router.callback_query(F.data == "flt_reset")
async def cb_flt_reset(cb: CallbackQuery):
    db.set_filter(cb.from_user.id, 14, 80, 0)
    await send_filter_panel(cb.message, cb.from_user.id, edit=True)
    await cb.answer("♻️ Filtr tozalandi")


@router.callback_query(F.data == "flt_age")
async def cb_flt_age(cb: CallbackQuery, state: FSMContext):
    await state.set_state(FilterState.age_range)
    await cb.message.answer(
        "🎂 Qidirilayotgan yosh oralig'ini yozing (masalan: <code>18-25</code>):"
    )
    await cb.answer()


@router.message(FilterState.age_range, F.text)
async def do_flt_age(message: Message, state: FSMContext):
    parts = [int(x) for x in message.text.replace("-", " ").split() if x.isdigit()]
    if len(parts) != 2:
        await message.answer("❗️ Ikkita raqam kiriting, masalan: <code>18-25</code>")
        return
    lo, hi = min(parts), max(parts)
    lo, hi = max(14, lo), min(80, hi)
    u = db.get_user(message.from_user.id)
    db.set_filter(u["id"], lo, hi, u["same_city"])
    await state.clear()
    await message.answer(
        f"✅ Yosh filtri o'rnatildi: <b>{lo} - {hi} yosh</b>",
        reply_markup=main_kb(u["id"]),
    )


# ---------- Layk, Skip, Liker/Match sahifalash, Profil ko'rish, Shikoyat ----------
@router.callback_query(F.data == "reset_skips")
async def cb_reset_skips(cb: CallbackQuery, bot: Bot):
    db.clear_skips(cb.from_user.id)
    await cb.answer("🔄 Ro'yxat yangilandi!")
    await send_next_candidate(bot, cb.message.chat.id, cb.from_user.id)


@router.callback_query(F.data.startswith("sk:"))
async def cb_skip(cb: CallbackQuery, bot: Bot):
    uid = cb.from_user.id
    if not await ensure_ready(uid, cb.from_user.username, cb):
        return
    target_id = int(cb.data.split(":")[1])
    db.add_skip(uid, target_id)
    await cb.answer("👎 Keyingi anketa")
    await send_next_candidate(bot, cb.message.chat.id, uid)


@router.callback_query(F.data.startswith(("lk:", "lkonly:")))
async def cb_like(cb: CallbackQuery, bot: Bot):
    uid = cb.from_user.id
    if not await ensure_ready(uid, cb.from_user.username, cb):
        return
    target_id = int(cb.data.split(":")[1])
    if target_id == uid:
        await cb.answer("O'zingizga layk bosa olmaysiz 😊")
        return
    already = db.has_like(uid, target_id)
    matched = db.add_like(uid, target_id)
    await cb.answer("❤️ Layk yuborildi!")

    if not already:
        await notify_like(bot, uid, target_id, matched)
    if cb.data.startswith("lk:"):
        await send_next_candidate(bot, cb.message.chat.id, uid)


@router.callback_query(F.data.startswith("lkback:"))
async def cb_like_back(cb: CallbackQuery, bot: Bot):
    uid = cb.from_user.id
    if not await ensure_ready(uid, cb.from_user.username, cb):
        return
    _, t_str, idx_str = cb.data.split(":")
    target_id, idx = int(t_str), int(idx_str)
    already = db.has_like(uid, target_id)
    matched = db.add_like(uid, target_id)
    await cb.answer("💑 O'zaro layk! Endi suhbatlashishingiz mumkin!", show_alert=True)
    if not already:
        await notify_like(bot, uid, target_id, matched)
    items = db.likers(uid)
    if items:
        await show_liker_card(cb.message, uid, items, idx, edit=True)


async def notify_like(bot: Bot, from_id: int, to_id: int, matched: bool):
    me = db.get_user(from_id)
    other = db.get_user(to_id)
    if not me or not other:
        return
    if matched:
        ikb_to = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="💬 Xabar yozish", callback_data=f"chat:{from_id}")]
            ]
        )
        ikb_me = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="💬 Xabar yozish", callback_data=f"chat:{to_id}")]
            ]
        )
        try:
            await bot.send_photo(
                to_id,
                photo=me["photo"],
                caption=profile_caption(me, "🎉 <b>O'zaro layk (MATCH)!</b>"),
                reply_markup=ikb_to,
            )
        except Exception:
            pass
        try:
            await bot.send_photo(
                from_id,
                photo=other["photo"],
                caption=profile_caption(other, "🎉 <b>O'zaro layk (MATCH)!</b>"),
                reply_markup=ikb_me,
            )
        except Exception:
            pass
    else:
        ikb = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="👀 Kim layk bosganini ko'rish", callback_data="open_likers"
                    )
                ]
            ]
        )
        try:
            await bot.send_message(
                to_id,
                f"❤️ <b>Sizga yangi layk keldi!</b>\n"
                f"Jami sizga layk bosganlar: <b>{db.likes_count(to_id)}</b> ta.",
                reply_markup=ikb,
            )
        except Exception:
            pass


@router.callback_query(F.data == "open_likers")
async def cb_open_likers(cb: CallbackQuery):
    uid = cb.from_user.id
    items = db.likers(uid)
    await cb.answer()
    if not items:
        await cb.message.answer("💔 Hozircha layklar yo'q.")
        return
    await show_liker_card(cb.message, uid, items, 0, edit=False)


@router.callback_query(F.data.startswith("lkp:"))
async def cb_liker_page(cb: CallbackQuery):
    uid = cb.from_user.id
    idx = int(cb.data.split(":")[1])
    items = db.likers(uid)
    if items:
        await show_liker_card(cb.message, uid, items, idx, edit=True)
    await cb.answer()


@router.callback_query(F.data.startswith("mtp:"))
async def cb_match_page(cb: CallbackQuery):
    uid = cb.from_user.id
    idx = int(cb.data.split(":")[1])
    items = db.matches(uid)
    if items:
        await show_match_card(cb.message, items, idx, edit=True)
    await cb.answer()


@router.callback_query(F.data.startswith("view:"))
async def cb_view_user(cb: CallbackQuery):
    uid = cb.from_user.id
    if not await ensure_ready(uid, cb.from_user.username, cb):
        return
    target_id = int(cb.data.split(":")[1])
    u = db.get_user(target_id)
    if not u or u["banned"]:
        await cb.answer("Anketa topilmadi", show_alert=True)
        return
    ikb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="❤️ Layk", callback_data=f"lkonly:{u['id']}"),
                InlineKeyboardButton(text="💬 Xabar yozish", callback_data=f"chat:{u['id']}"),
            ],
            [InlineKeyboardButton(text="🚨 Shikoyat qilish", callback_data=f"rep:{u['id']}")],
        ]
    )
    await cb.message.answer_photo(photo=u["photo"], caption=profile_caption(u), reply_markup=ikb)
    await cb.answer()


@router.callback_query(F.data.startswith("rep:"))
async def cb_report(cb: CallbackQuery, bot: Bot):
    uid = cb.from_user.id
    target_id = int(cb.data.split(":")[1])
    if target_id == uid:
        await cb.answer()
        return
    db.add_report(uid, target_id)
    db.add_skip(uid, target_id)
    await cb.answer("🚨 Shikoyatingiz adminga yuborildi. Rahmat!", show_alert=True)

    u = db.get_user(target_id)
    me = db.get_user(uid)
    alert = (
        f"🚨 <b>Yangi shikoyat!</b>\n"
        f"Kimdan: {esc(me['name'] if me else uid)} (<code>{uid}</code>)\n"
        f"Kim ustidan: <b>{esc(u['name'] if u else target_id)}</b> (<code>{target_id}</code>)"
    )
    ikb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="👤 Anketani tekshirish", callback_data=f"adm_u:{target_id}"),
                InlineKeyboardButton(text="🚫 Ban qilish", callback_data=f"adm_ban:{target_id}"),
            ]
        ]
    )
    for aid in db.admins():
        try:
            await bot.send_message(aid, alert, reply_markup=ikb)
        except Exception:
            pass


# ---------- Bot ichidagi suhbat (Chat + Admin Jonli Kuzatuv) ----------
@router.callback_query(F.data.startswith("chat:"))
async def cb_start_chat(cb: CallbackQuery, state: FSMContext):
    uid = cb.from_user.id
    if not await ensure_ready(uid, cb.from_user.username, cb):
        return
    target_id = int(cb.data.split(":")[1])
    if target_id == uid:
        await cb.answer("O'zingizga yoza olmaysiz 😊", show_alert=True)
        return
    peer = db.get_user(target_id)
    if not peer or peer["banned"]:
        await cb.answer("Bu foydalanuvchi mavjud emas yoki bloklangan.", show_alert=True)
        return
    await state.set_state(ChatState.chatting)
    await state.update_data(peer_id=target_id)
    await cb.message.answer(
        f"💬 <b>{esc(peer['name'])}</b> bilan suhbat ochildi!\n"
        f"Xabaringizni yozing (matn, rasm, ovozli xabar yoki stiker yuborishingiz mumkin).\n"
        f"Chiqish uchun pastdagi <b>{BTN_END_CHAT}</b> tugmasini bosing.",
        reply_markup=chat_kb(),
    )
    await cb.answer()


@router.message(ChatState.chatting)
async def handle_chat_message(message: Message, state: FSMContext, bot: Bot):
    uid = message.from_user.id
    if not await ensure_ready(uid, message.from_user.username, message):
        await state.clear()
        return
    data = await state.get_data()
    peer_id = data.get("peer_id")
    peer = db.get_user(peer_id) if peer_id else None
    if not peer or peer["banned"]:
        await state.clear()
        await message.answer(
            "❌ Suhbatdosh topilmadi yoki bloklangan.", reply_markup=main_kb(uid)
        )
        return

    me = db.get_user(uid)
    age = db.cur_year() - int(me["birth_year"])
    sender_header = (
        f"📩 <b>{esc(me['name'])}</b> ({gender_label(me['gender'])}, {age} yosh) sizga yozdi:"
    )
    reply_ikb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="↩️ Javob yozish", callback_data=f"chat:{uid}"),
                InlineKeyboardButton(text="👤 Anketasi", callback_data=f"view:{uid}"),
            ],
            [InlineKeyboardButton(text="🚨 Shikoyat", callback_data=f"rep:{uid}")],
        ]
    )

    kind, content, file_id = "text", "", None
    if message.text:
        if message.text.startswith("/"):
            await message.answer(
                f"Suhbatdan chiqish uchun <b>{BTN_END_CHAT}</b> tugmasini bosing."
            )
            return
        kind = "text"
        content = message.text
    elif message.photo:
        kind = "photo"
        file_id = message.photo[-1].file_id
        content = message.caption or ""
    elif message.voice:
        kind = "voice"
        file_id = message.voice.file_id
        content = message.caption or ""
    elif message.video:
        kind = "video"
        file_id = message.video.file_id
        content = message.caption or ""
    elif message.sticker:
        kind = "sticker"
        file_id = message.sticker.file_id
        content = message.sticker.emoji or "stiker"
    else:
        await message.answer("❗️ Faqat matn, rasm, video, ovozli xabar yoki stiker yuborish mumkin.")
        return

    mid = db.log_message(uid, peer_id, kind, content, file_id)

    # 1) Qabul qiluvchiga yetkazish
    try:
        if kind == "text":
            await bot.send_message(
                peer_id, f"{sender_header}\n\n{esc(content)}", reply_markup=reply_ikb
            )
        elif kind == "photo":
            cap = f"{sender_header}\n\n{esc(content)}" if content else sender_header
            await bot.send_photo(peer_id, file_id, caption=cap[:1024], reply_markup=reply_ikb)
        elif kind == "voice":
            await bot.send_voice(peer_id, file_id, caption=sender_header, reply_markup=reply_ikb)
        elif kind == "video":
            cap = f"{sender_header}\n\n{esc(content)}" if content else sender_header
            await bot.send_video(peer_id, file_id, caption=cap[:1024], reply_markup=reply_ikb)
        elif kind == "sticker":
            await bot.send_message(peer_id, sender_header, reply_markup=reply_ikb)
            await bot.send_sticker(peer_id, file_id)
        await message.answer("✅ Xabar yetkazildi.")
    except Exception:
        await message.answer("⚠️ Foydalanuvchi botni to'xtatgan bo'lishi mumkin — xabar yetib bormadi.")

    # 2) Adminlarga jonli nazorat (Spy Mode)
    await notify_admins_spy(bot, mid, me, peer, kind, content, file_id)


async def notify_admins_spy(bot: Bot, mid: int, me, peer, kind: str, content: str, file_id: str | None):
    spies = db.spy_admins()
    if not spies:
        return
    u_from = f"@{esc(me['username'])}" if me["username"] else "username yo'q"
    u_to = f"@{esc(peer['username'])}" if peer["username"] else "username yo'q"
    log_head = (
        f"👁 <b>[Chat nazorati #{mid}]</b>\n"
        f"📤 Kimdan: <b>{esc(me['name'])}</b> (<code>{me['id']}</code>, {u_from})\n"
        f"📥 Kimga: <b>{esc(peer['name'])}</b> (<code>{peer['id']}</code>, {u_to})\n"
    )
    adm_ikb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="📜 Suhbat tarixi", callback_data=f"adm_pair:{me['id']}:{peer['id']}"
                ),
                InlineKeyboardButton(
                    text="🚫 Yozuvchini Ban", callback_data=f"adm_ban:{me['id']}"
                ),
            ]
        ]
    )
    for aid in spies:
        if aid in (me["id"], peer["id"]):
            continue
        try:
            if kind == "text":
                await bot.send_message(
                    aid, f"{log_head}💬 Matn: {esc(content)}", reply_markup=adm_ikb
                )
            elif kind == "photo":
                await bot.send_photo(
                    aid,
                    file_id,
                    caption=f"{log_head}🖼 Rasm: {esc(content)}"[:1024],
                    reply_markup=adm_ikb,
                )
            elif kind == "voice":
                await bot.send_voice(aid, file_id, caption=log_head, reply_markup=adm_ikb)
            elif kind == "video":
                await bot.send_video(
                    aid,
                    file_id,
                    caption=f"{log_head}🎬 Video: {esc(content)}"[:1024],
                    reply_markup=adm_ikb,
                )
            elif kind == "sticker":
                await bot.send_message(
                    aid, f"{log_head}🎭 Stiker ({esc(content)})", reply_markup=adm_ikb
                )
        except Exception:
            pass


# ==================== ADMIN PANEL ====================
def admin_panel_text(uid: int) -> str:
    s = db.stats()
    spy = "🟢 YOQIQ (har bir xabar jonli keladi)" if db.get_spy(uid) else "🔴 O'CHIQ"
    return (
        "👑 <b>ADMIN BOSHQARUV PANELI</b>\n\n"
        f"👥 Jami foydalanuvchilar: <b>{s['users']}</b> (👦 {s['boys']} / 👧 {s['girls']})\n"
        f"🆕 Oxirgi 24 soatda: <b>+{s['new24']}</b>\n"
        f"❤️ Layklar: <b>{s['likes']}</b> | 💑 Matchlar: <b>{s['matches']}</b>\n"
        f"💬 Yozishmalar: <b>{s['messages']}</b> (24s ichida: <b>{s['messages24']}</b>)\n"
        f"🚨 Shikoyatlar: <b>{s['reports']}</b> | 🚫 Ban: <b>{s['banned']}</b>\n\n"
        f"👁 Jonli chat kuzatuvi: {spy}"
    )


def admin_panel_ikb(uid: int) -> InlineKeyboardMarkup:
    spy_btn = (
        "🔕 Jonli kuzatuvni O'CHIRISH" if db.get_spy(uid) else "🔔 Jonli kuzatuvni YOQISH"
    )
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=spy_btn, callback_data="adm_spy")],
            [
                InlineKeyboardButton(text="👦 Bolalar anketalari", callback_data="adm_g:m:0"),
                InlineKeyboardButton(text="👧 Qizlar anketalari", callback_data="adm_g:f:0"),
            ],
            [
                InlineKeyboardButton(text="📜 Oxirgi yozishmalar", callback_data="adm_msgs"),
                InlineKeyboardButton(text="🔎 Chatni tekshirish", callback_data="adm_chat_q"),
            ],
            [
                InlineKeyboardButton(text="👤 ID bo'yicha qidiruv/Ban", callback_data="adm_find"),
                InlineKeyboardButton(text="🆕 Yangi a'zolar", callback_data="adm_recent"),
            ],
            [
                InlineKeyboardButton(text="🚨 Shikoyatlar", callback_data="adm_reports"),
                InlineKeyboardButton(text="📢 Rassilka (E'lon)", callback_data="adm_bc"),
            ],
            [InlineKeyboardButton(text="🔄 Yangilash", callback_data="adm_home")],
        ]
    )


@router.message(Command("admin"))
@router.message(F.text == BTN_ADMIN)
async def cmd_admin(message: Message, state: FSMContext):
    await state.clear()
    uid = message.from_user.id
    if not db.is_admin(uid):
        await message.answer(
            "🔒 Siz admin emassiz.\n"
            "Agar bot egasi bo'lsangiz: <code>/admin_login PAROL</code> buyrug'ini yuboring."
        )
        return
    await message.answer(admin_panel_text(uid), reply_markup=admin_panel_ikb(uid))


@router.callback_query(F.data == "adm_home")
async def cb_adm_home(cb: CallbackQuery, state: FSMContext):
    if not db.is_admin(cb.from_user.id):
        await cb.answer("Ruxsat yo'q", show_alert=True)
        return
    await state.clear()
    try:
        await cb.message.edit_text(
            admin_panel_text(cb.from_user.id), reply_markup=admin_panel_ikb(cb.from_user.id)
        )
    except Exception:
        await cb.message.answer(
            admin_panel_text(cb.from_user.id), reply_markup=admin_panel_ikb(cb.from_user.id)
        )
    await cb.answer()


@router.callback_query(F.data == "adm_spy")
async def cb_adm_spy(cb: CallbackQuery):
    if not db.is_admin(cb.from_user.id):
        return
    on = db.toggle_spy(cb.from_user.id)
    await cb.answer("🟢 Jonli kuzatuv yoqildi!" if on else "🔴 Jonli kuzatuv o'chirildi!")
    await cb.message.edit_text(
        admin_panel_text(cb.from_user.id), reply_markup=admin_panel_ikb(cb.from_user.id)
    )


def format_msg_rows(rows, title: str) -> str:
    if not rows:
        return f"{title}\n\n<i>Yozishmalar topilmadi.</i>"
    lines = [title, ""]
    for m in rows:
        fn = esc(m["from_name"] or m["from_id"])
        tn = esc(m["to_name"] or m["to_id"])
        body = esc(m["content"] or "")
        tag = "" if m["kind"] == "text" else f"[{m['kind']}] "
        line = (
            f"<code>#{m['id']}</code> ({fmt_time(m['created'])}) "
            f"<b>{fn}</b> [<code>{m['from_id']}</code>] ➡️ "
            f"<b>{tn}</b> [<code>{m['to_id']}</code>]:\n"
            f"   {tag}{body[:120]}"
        )
        lines.append(line)
    text = "\n".join(lines)
    return text[-4000:]


@router.callback_query(F.data == "adm_msgs")
async def cb_adm_msgs(cb: CallbackQuery):
    if not db.is_admin(cb.from_user.id):
        return
    rows = db.last_messages(25)
    txt = format_msg_rows(rows, "📜 <b>Oxirgi 25 ta yozishma:</b>")
    ikb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🔎 Suhbat yoki #xabar ochish", callback_data="adm_chat_q")],
            [InlineKeyboardButton(text="⬅️ Admin panel", callback_data="adm_home")],
        ]
    )
    await cb.message.edit_text(txt, reply_markup=ikb)
    await cb.answer()


@router.callback_query(F.data.startswith("adm_pair:"))
async def cb_adm_pair(cb: CallbackQuery):
    if not db.is_admin(cb.from_user.id):
        return
    _, a_s, b_s = cb.data.split(":")
    a, b = int(a_s), int(b_s)
    rows = db.chat_between(a, b, 40)
    txt = format_msg_rows(rows, f"📜 <b>Suhbat tarixi (<code>{a}</code> ↔️ <code>{b}</code>):</b>")
    ikb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text=f"👤 {a}", callback_data=f"adm_u:{a}"),
                InlineKeyboardButton(text=f"👤 {b}", callback_data=f"adm_u:{b}"),
            ],
            [InlineKeyboardButton(text="⬅️ Admin panel", callback_data="adm_home")],
        ]
    )
    await cb.message.answer(txt, reply_markup=ikb)
    await cb.answer()


@router.callback_query(F.data == "adm_chat_q")
async def cb_adm_chat_q(cb: CallbackQuery, state: FSMContext):
    if not db.is_admin(cb.from_user.id):
        return
    await state.set_state(AdminState.inspect_chat)
    await cb.message.answer(
        "🔎 <b>Chat nazorati qidiruvi:</b>\n\n"
        "• Bitta ID yozsangiz (masalan <code>12345678</code>) — shu odamning barcha yozishmalari chiqadi.\n"
        "• Ikkita ID yozsangiz (masalan <code>12345 67890</code>) — ikkalasi orasidagi yozishmalar chiqadi.\n"
        "• Xabar raqamini yozsangiz (masalan <code>#15</code>) — o'sha xabar (rasm/ovoz/video) to'liq ochiladi."
    )
    await cb.answer()


@router.message(AdminState.inspect_chat, F.text)
async def do_adm_inspect_chat(message: Message, state: FSMContext):
    if not db.is_admin(message.from_user.id):
        await state.clear()
        return
    t = message.text.strip()
    await state.clear()
    if t.startswith("#") and t[1:].isdigit():
        m = db.get_message(int(t[1:]))
        if not m:
            await message.answer("❌ Bunday raqamli xabar topilmadi.")
            return
        head = (
            f"🗂 <b>Xabar #{m['id']}</b> ({fmt_time(m['created'])})\n"
            f"Kimdan: <b>{esc(m['from_name'])}</b> (<code>{m['from_id']}</code>)\n"
            f"Kimga: <b>{esc(m['to_name'])}</b> (<code>{m['to_id']}</code>)\n"
            f"Turi: {m['kind']}\nMatn: {esc(m['content'])}"
        )
        if m["kind"] == "photo" and m["file_id"]:
            await message.answer_photo(m["file_id"], caption=head[:1024])
        elif m["kind"] == "voice" and m["file_id"]:
            await message.answer_voice(m["file_id"], caption=head[:1024])
        elif m["kind"] == "video" and m["file_id"]:
            await message.answer_video(m["file_id"], caption=head[:1024])
        else:
            await message.answer(head)
        return

    nums = [int(x) for x in t.split() if x.isdigit()]
    if len(nums) == 1:
        rows = db.user_messages(nums[0], 35)
        await message.answer(
            format_msg_rows(rows, f"📜 <b>Foydalanuvchi <code>{nums[0]}</code> yozishmalari:</b>")
        )
    elif len(nums) >= 2:
        rows = db.chat_between(nums[0], nums[1], 50)
        await message.answer(
            format_msg_rows(
                rows, f"📜 <b><code>{nums[0]}</code> ↔️ <code>{nums[1]}</code> suhbati:</b>"
            )
        )
    else:
        await message.answer("❗️ ID yoki #xabar_raqamini to'g'ri kiriting.")


@router.callback_query(F.data == "adm_find")
async def cb_adm_find(cb: CallbackQuery, state: FSMContext):
    if not db.is_admin(cb.from_user.id):
        return
    await state.set_state(AdminState.find_user)
    await cb.message.answer("👤 Foydalanuvchining <b>Telegram ID</b> raqamini yuboring:")
    await cb.answer()


@router.message(AdminState.find_user, F.text)
async def do_adm_find(message: Message, state: FSMContext):
    if not db.is_admin(message.from_user.id):
        await state.clear()
        return
    raw = message.text.strip()
    await state.clear()
    if not raw.isdigit():
        await message.answer("❗️ Faqat raqamli Telegram ID yuboring.")
        return
    await send_admin_user_card(message, int(raw))


@router.callback_query(F.data.startswith("adm_u:"))
async def cb_adm_user_card(cb: CallbackQuery):
    if not db.is_admin(cb.from_user.id):
        return
    uid = int(cb.data.split(":")[1])
    await send_admin_user_card(cb.message, uid)
    await cb.answer()


@router.callback_query(F.data.startswith("adm_g:"))
async def cb_adm_gender_list(cb: CallbackQuery):
    if not db.is_admin(cb.from_user.id):
        return
    _, g, page_s = cb.data.split(":")
    page = max(0, int(page_s))
    per_page = 12
    total = db.count_by_gender(g)
    users = db.users_by_gender(g, limit=per_page, offset=page * per_page)
    title = "👦 <b>Barcha bolalar anketalari</b>" if g == "m" else "👧 <b>Barcha qizlar anketalari</b>"
    if not users:
        await cb.message.edit_text(
            f"{title}\n\n<i>Hozircha anketalar yo'q.</i>",
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[[InlineKeyboardButton(text="⬅️ Admin panel", callback_data="adm_home")]]
            ),
        )
        await cb.answer()
        return

    lines = [f"{title} (jami: <b>{total}</b> ta | sahifa {page + 1}):\n"]
    btns = []
    row = []
    for u in users:
        age = db.cur_year() - int(u["birth_year"])
        uname = f"@{esc(u['username'])}" if u["username"] else f"ID:{u['id']}"
        lines.append(f"• <b>{esc(u['name'])}</b> ({age} yosh, {esc(u['city'])}) — {uname}")
        row.append(InlineKeyboardButton(text=f"👤 {u['name'][:12]}", callback_data=f"adm_u:{u['id']}"))
        if len(row) == 2:
            btns.append(row)
            row = []
    if row:
        btns.append(row)

    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton(text="⬅️ Oldingi", callback_data=f"adm_g:{g}:{page - 1}"))
    if (page + 1) * per_page < total:
        nav.append(InlineKeyboardButton(text="Keyingi ➡️", callback_data=f"adm_g:{g}:{page + 1}"))
    if nav:
        btns.append(nav)
    btns.append([InlineKeyboardButton(text="⬅️ Admin panel", callback_data="adm_home")])

    await cb.message.edit_text("\n".join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=btns))
    await cb.answer()


async def send_admin_user_card(target: Message, uid: int):
    u = db.get_user(uid)
    if not u:
        await target.answer(f"❌ <code>{uid}</code> ID li foydalanuvchi bazada topilmadi.")
        return
    uname = f"@{esc(u['username'])}" if u["username"] else "yo'q"
    tg_link = f"https://t.me/{u['username']}" if u["username"] else f"tg://user?id={uid}"
    ban_txt = "✅ Bandan chiqarish (Unban)" if u["banned"] else "🚫 Bloklash (Ban)"
    adm_txt = "👑 Adminlikni olish" if db.is_admin(uid) else "👑 Admin qilish"
    head = (
        f"🔎 <b>Foydalanuvchi kartasi</b>\n"
        f"🆔 ID: <code>{u['id']}</code> | Username: {uname}\n"
        f"Holati: {'🚫 BAN' if u['banned'] else '🟢 Ruxsatda'}"
    )
    ikb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="✈️ Telegram lichkasiga o'tish", url=tg_link)],
            [
                InlineKeyboardButton(text=ban_txt, callback_data=f"adm_ban:{uid}"),
                InlineKeyboardButton(text="🗑 O'chirish", callback_data=f"adm_del:{uid}"),
            ],
            [
                InlineKeyboardButton(text="📜 Yozishmalari", callback_data=f"adm_umsg:{uid}"),
                InlineKeyboardButton(text=adm_txt, callback_data=f"adm_mkadm:{uid}"),
            ],
        ]
    )
    if u["photo"]:
        await target.answer_photo(u["photo"], caption=profile_caption(u, head), reply_markup=ikb)
    else:
        await target.answer(head, reply_markup=ikb)


@router.callback_query(F.data.startswith("adm_umsg:"))
async def cb_adm_umsg(cb: CallbackQuery):
    if not db.is_admin(cb.from_user.id):
        return
    uid = int(cb.data.split(":")[1])
    rows = db.user_messages(uid, 35)
    await cb.message.answer(
        format_msg_rows(rows, f"📜 <b>Foydalanuvchi <code>{uid}</code> yozishmalari:</b>")
    )
    await cb.answer()


@router.callback_query(F.data.startswith("adm_ban:"))
async def cb_adm_ban(cb: CallbackQuery):
    if not db.is_admin(cb.from_user.id):
        return
    uid = int(cb.data.split(":")[1])
    if uid == cb.from_user.id:
        await cb.answer("O'zingizni ban qila olmaysiz!", show_alert=True)
        return
    u = db.get_user(uid)
    if not u:
        await cb.answer("Topilmadi", show_alert=True)
        return
    new_ban = not bool(u["banned"])
    db.set_banned(uid, new_ban)
    await cb.answer(
        "🚫 Foydalanuvchi BAN qilindi!" if new_ban else "✅ Foydalanuvchi bandan chiqarildi!",
        show_alert=True,
    )


@router.callback_query(F.data.startswith("adm_del:"))
async def cb_adm_del(cb: CallbackQuery):
    if not db.is_admin(cb.from_user.id):
        return
    uid = int(cb.data.split(":")[1])
    db.delete_user(uid)
    await cb.answer("🗑 Anketa bazadan o'chirildi!", show_alert=True)


@router.callback_query(F.data.startswith("adm_mkadm:"))
async def cb_adm_mkadm(cb: CallbackQuery):
    if not db.is_admin(cb.from_user.id):
        return
    uid = int(cb.data.split(":")[1])
    if uid == cb.from_user.id:
        await cb.answer("O'zingizdan adminlikni ololmaysiz!", show_alert=True)
        return
    if db.is_admin(uid):
        db.remove_admin(uid)
        await cb.answer("Adminlik olindi", show_alert=True)
    else:
        db.add_admin(uid)
        await cb.answer("👑 Yangi admin qo'shildi!", show_alert=True)


@router.callback_query(F.data == "adm_recent")
async def cb_adm_recent(cb: CallbackQuery):
    if not db.is_admin(cb.from_user.id):
        return
    users = db.recent_users(15)
    lines = ["🆕 <b>Oxirgi qo'shilgan a'zolar:</b>\n"]
    btns = []
    row = []
    for u in users:
        lines.append(
            f"• <b>{esc(u['name'])}</b> ({gender_label(u['gender'])}, {esc(u['city'])}) — <code>{u['id']}</code>"
        )
        row.append(InlineKeyboardButton(text=u["name"][:12], callback_data=f"adm_u:{u['id']}"))
        if len(row) == 3:
            btns.append(row)
            row = []
    if row:
        btns.append(row)
    btns.append([InlineKeyboardButton(text="⬅️ Admin panel", callback_data="adm_home")])
    await cb.message.edit_text("\n".join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=btns))
    await cb.answer()


@router.callback_query(F.data == "adm_reports")
async def cb_adm_reports(cb: CallbackQuery):
    if not db.is_admin(cb.from_user.id):
        return
    reps = db.reports_summary(15)
    if not reps:
        txt = "✅ Hozircha shikoyatlar yo'q."
        btns = [[InlineKeyboardButton(text="⬅️ Admin panel", callback_data="adm_home")]]
    else:
        lines = ["🚨 <b>Eng ko'p shikoyat tushganlar:</b>\n"]
        btns = []
        for r in reps:
            nm = esc(r["name"] or r["to_id"])
            lines.append(f"• <b>{nm}</b> (<code>{r['to_id']}</code>) — 🚨 <b>{r['cnt']}</b> ta")
            btns.append(
                [
                    InlineKeyboardButton(
                        text=f"👤 {r['name'] or r['to_id']} ({r['cnt']})",
                        callback_data=f"adm_u:{r['to_id']}",
                    )
                ]
            )
        btns.append([InlineKeyboardButton(text="⬅️ Admin panel", callback_data="adm_home")])
        txt = "\n".join(lines)
    await cb.message.edit_text(txt, reply_markup=InlineKeyboardMarkup(inline_keyboard=btns))
    await cb.answer()


@router.callback_query(F.data == "adm_bc")
async def cb_adm_bc(cb: CallbackQuery, state: FSMContext):
    if not db.is_admin(cb.from_user.id):
        return
    await state.set_state(AdminState.broadcast)
    await cb.message.answer(
        "📢 <b>Rassilka (barchaga xabar yuborish):</b>\n"
        "Yubormoqchi bo'lgan xabaringizni (matn, rasm yoki video) yuboring.\n"
        "Bekor qilish uchun /admin yozing."
    )
    await cb.answer()


@router.message(AdminState.broadcast)
async def do_adm_bc(message: Message, state: FSMContext, bot: Bot):
    if not db.is_admin(message.from_user.id):
        await state.clear()
        return
    await state.clear()
    uids = db.all_user_ids()
    sent, fail = 0, 0
    status_msg = await message.answer(f"⏳ Yuborilmoqda (0 / {len(uids)})...")
    for uid in uids:
        try:
            await bot.copy_message(
                chat_id=uid, from_chat_id=message.chat.id, message_id=message.message_id
            )
            sent += 1
        except Exception:
            fail += 1
        await asyncio.sleep(0.04)
    await status_msg.edit_text(
        f"✅ <b>Rassilka yakunlandi!</b>\nYetib bordi: <b>{sent}</b>\nYetib bormadi: <b>{fail}</b>"
    )


# ---------- Fallback ----------
@router.message()
async def fallback_handler(message: Message):
    uid = message.from_user.id
    u = db.get_user(uid)
    if not u or not u["photo"]:
        await message.answer("Boshlash uchun /start tugmasini bosing 😊")
    else:
        await message.answer(
            "Quyidagi menyu tugmalaridan foydalaning 👇", reply_markup=main_kb(uid)
        )


# ---------- 24/7 Cloud Keep-Alive & Mini App HTTP Server ----------
async def start_web_server(bot: Bot):
    port_str = os.getenv("PORT", "8080").strip()
    port = int(port_str) if port_str.isdigit() else 8080
    app = web.Application()
    webapp_api.setup_webapp_routes(app, bot, BOT_TOKEN, notify_like, notify_admins_spy)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()
    log.info("WebApp & Health HTTP server 0.0.0.0:%s da ishga tushdi", port)
    return runner


def make_bot(token: str) -> Bot:
    try:
        from aiogram.client.default import DefaultBotProperties

        return Bot(token=token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    except ImportError:
        return Bot(token=token, parse_mode=ParseMode.HTML)


async def main():
    if not BOT_TOKEN or "TOKENINGIZNI_SHU_YERGA" in BOT_TOKEN:
        print(
            "\n[DIQQAT] .env fayliga BOT_TOKEN kiritilmagan!\n"
            ".env faylini ochib @BotFather bergan tokenni BOT_TOKEN=... qatoriga yozing.\n"
        )
        return

    db.init()
    for aid in INITIAL_ADMINS:
        db.add_admin(aid)

    bot = make_bot(BOT_TOKEN)
    runner = await start_web_server(bot)
    dp = Dispatcher(storage=MemoryStorage())
    dp.include_router(router)

    if WEBAPP_URL.startswith("https://"):
        try:
            await bot.set_chat_menu_button(
                menu_button=MenuButtonWebApp(
                    text="💖 Ilova", web_app=WebAppInfo(url=WEBAPP_URL)
                )
            )
            log.info("Mini App menyu tugmasi ulandi: %s", WEBAPP_URL)
        except Exception as e:
            log.warning("Menu button o'rnatilmadi: %s", e)

    me = await bot.get_me()
    log.info("Bot ishga tushdi: @%s (ID: %s)", me.username, me.id)
    try:
        await bot.delete_webhook(drop_pending_updates=True)
        await dp.start_polling(bot)
    finally:
        if runner:
            await runner.cleanup()


if __name__ == "__main__":
    asyncio.run(main())
