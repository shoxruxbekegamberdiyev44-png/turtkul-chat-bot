import hashlib
import hmac
import json
import os
import time
from pathlib import Path
from urllib.parse import parse_qsl

from aiohttp import web

import db

BASE_DIR = Path(__file__).resolve().parent
WEBAPP_HTML = BASE_DIR / "webapp" / "index.html"
UPLOADS_DIR = BASE_DIR / "uploads"
UPLOADS_DIR.mkdir(exist_ok=True)


def verify_init_data(init_data: str, bot_token: str) -> dict | None:
    """Telegram WebApp initData imzosini HMAC-SHA256 orqali tekshiradi."""
    if not init_data or not bot_token:
        return None
    pairs = dict(parse_qsl(init_data, keep_blank_values=True))
    received_hash = pairs.pop("hash", None)
    if not received_hash:
        return None

    data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
    secret_key = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    calc_hash = hmac.new(secret_key, data_check_string.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(calc_hash, received_hash):
        return None

    auth_date = int(pairs.get("auth_date", "0") or 0)
    if auth_date and time.time() - auth_date > 86400 * 7:
        return None

    user_raw = pairs.get("user")
    if not user_raw:
        return None
    try:
        return json.loads(user_raw)
    except Exception:
        return None


def serialize_user(u, include_private: bool = False) -> dict:
    age = db.cur_year() - int(u["birth_year"]) if u["birth_year"] else 0
    data = {
        "id": u["id"],
        "username": u["username"] or "",
        "name": u["name"] or "",
        "gender": u["gender"] or "m",
        "birth_year": u["birth_year"] or 2000,
        "age": age,
        "city": u["city"] or "",
        "about": u["about"] or "",
        "looking": u["looking"] or "any",
        "has_photo": bool(u["photo"]),
        "photo_url": f"/api/photo/{u['id']}?v={abs(hash(u['photo'] or '')) % 100000}",
        "likes_count": db.likes_count(u["id"]),
        "active": bool(u["active"]),
        "banned": bool(u["banned"]),
    }
    if include_private:
        data["min_age"] = u["min_age"] or 14
        data["max_age"] = u["max_age"] or 80
        data["same_city"] = bool(u["same_city"])
        data["is_admin"] = db.is_admin(u["id"])
    return data


def setup_webapp_routes(app: web.Application, bot, bot_token: str, notify_like_fn, notify_spy_fn):
    def get_tg_user(request: web.Request) -> dict | None:
        init_data = request.headers.get("X-Tg-Init-Data", "")
        return verify_init_data(init_data, bot_token)

    def require_user(request: web.Request) -> tuple[int, str | None]:
        tg = get_tg_user(request)
        if not tg:
            raise web.HTTPUnauthorized(text=json.dumps({"error": "Telegram auth required"}))
        uid = int(tg["id"])
        uname = tg.get("username")
        if db.is_banned(uid) and not db.is_admin(uid):
            raise web.HTTPForbidden(text=json.dumps({"error": "Siz bloklangansiz"}))
        return uid, uname

    async def index_handler(_request: web.Request):
        if WEBAPP_HTML.exists():
            return web.FileResponse(WEBAPP_HTML)
        return web.Response(text="Tanishuv Bot 24/7 ishlayapti!")

    async def photo_handler(request: web.Request):
        uid_str = request.match_info["uid"]
        if not uid_str.isdigit():
            raise web.HTTPNotFound()
        u = db.get_user(int(uid_str))
        if not u or not u["photo"]:
            raise web.HTTPNotFound()
        photo = u["photo"]
        if photo.startswith("local:"):
            fpath = UPLOADS_DIR / photo.split("local:", 1)[1]
            if fpath.exists():
                return web.FileResponse(fpath)
            raise web.HTTPNotFound()
        try:
            tg_file = await bot.get_file(photo)
            bio = await bot.download_file(tg_file.file_path)
            raw = bio.read()
            return web.Response(
                body=raw,
                content_type="image/jpeg",
                headers={"Cache-Control": "public, max-age=3600"},
            )
        except Exception:
            raise web.HTTPNotFound()

    async def me_handler(request: web.Request):
        uid, uname = require_user(request)
        u = db.get_user(uid)
        if u:
            if uname is not None:
                db.touch_username(uid, uname)
            return web.json_response({"registered": bool(u["photo"]), "user": serialize_user(u, True)})
        return web.json_response(
            {
                "registered": False,
                "user": {
                    "id": uid,
                    "username": uname or "",
                    "is_admin": db.is_admin(uid),
                },
            }
        )

    async def save_profile_handler(request: web.Request):
        uid, uname = require_user(request)
        body = await request.json()
        name = str(body.get("name", "")).strip()
        gender = body.get("gender", "m")
        looking = body.get("looking", "any")
        city = str(body.get("city", "")).strip()
        about = str(body.get("about", "")).strip()
        birth_year = int(body.get("birth_year", 2002))

        if len(name) < 2 or len(name) > 40:
            return web.json_response({"error": "Ism 2-40 ta belgi bo'lsin"}, status=400)
        if gender not in ("m", "f"):
            gender = "m"
        if looking not in ("m", "f", "any"):
            looking = "any"
        age = db.cur_year() - birth_year
        if not (14 <= age <= 80):
            return web.json_response({"error": "Yosh 14-80 oralig'ida bo'lsin"}, status=400)
        if len(city) < 2 or len(city) > 40:
            return web.json_response({"error": "Shahar nomini kiriting"}, status=400)
        if len(about) < 2 or len(about) > 400:
            return web.json_response({"error": "O'zingiz haqingizda yozing"}, status=400)

        existing = db.get_user(uid)
        photo = existing["photo"] if existing else None
        if not photo:
            return web.json_response({"error": "Avval rasm yuklang"}, status=400)

        db.save_user(uid, uname, name, gender, birth_year, city, about, looking, photo)
        u = db.get_user(uid)
        return web.json_response({"ok": True, "user": serialize_user(u, True)})

    async def upload_photo_handler(request: web.Request):
        uid, uname = require_user(request)
        reader = await request.multipart()
        field = await reader.next()
        if not field or field.name != "photo":
            return web.json_response({"error": "Rasm topilmadi"}, status=400)
        data = await field.read(decode=False)
        if len(data) > 8 * 1024 * 1024:
            return web.json_response({"error": "Rasm 8MB dan kichik bo'lsin"}, status=400)

        fname = f"{uid}_{int(time.time())}.jpg"
        fpath = UPLOADS_DIR / fname
        fpath.write_bytes(data)
        photo_ref = f"local:{fname}"

        existing = db.get_user(uid)
        if existing:
            db.update_photo(uid, photo_ref)
        else:
            db.save_user(uid, uname, "Foydalanuvchi", "m", 2002, "Toshkent", "...", "any", photo_ref)
            db.set_active(uid, False)

        return web.json_response({"ok": True, "photo_url": f"/api/photo/{uid}?v={int(time.time())}"})

    async def filter_handler(request: web.Request):
        uid, _ = require_user(request)
        body = await request.json()
        min_age = max(14, min(80, int(body.get("min_age", 14))))
        max_age = max(min_age, min(80, int(body.get("max_age", 80))))
        same_city = 1 if body.get("same_city") else 0
        db.set_filter(uid, min_age, max_age, same_city)
        u = db.get_user(uid)
        return web.json_response({"ok": True, "user": serialize_user(u, True)})

    async def feed_handler(request: web.Request):
        uid, uname = require_user(request)
        if uname is not None:
            db.touch_username(uid, uname)
        rows = db.feed_candidates(uid, limit=15)
        return web.json_response({"items": [serialize_user(r) for r in rows]})

    async def like_handler(request: web.Request):
        uid, _ = require_user(request)
        body = await request.json()
        target_id = int(body.get("target_id", 0))
        if not target_id or target_id == uid:
            return web.json_response({"error": "Noto'g'ri ID"}, status=400)
        already = db.has_like(uid, target_id)
        matched = db.add_like(uid, target_id)
        if not already:
            await notify_like_fn(bot, uid, target_id, matched)
        return web.json_response({"ok": True, "matched": matched})

    async def skip_handler(request: web.Request):
        uid, _ = require_user(request)
        body = await request.json()
        target_id = int(body.get("target_id", 0))
        if target_id:
            db.add_skip(uid, target_id)
        return web.json_response({"ok": True})

    async def reset_skips_handler(request: web.Request):
        uid, _ = require_user(request)
        db.clear_skips(uid)
        return web.json_response({"ok": True})

    async def report_handler(request: web.Request):
        uid, _ = require_user(request)
        body = await request.json()
        target_id = int(body.get("target_id", 0))
        if target_id and target_id != uid:
            db.add_report(uid, target_id)
            db.add_skip(uid, target_id)
        return web.json_response({"ok": True})

    async def likers_handler(request: web.Request):
        uid, _ = require_user(request)
        rows = db.likers(uid, limit=100)
        items = []
        for r in rows:
            d = serialize_user(r)
            d["mutual"] = db.has_like(uid, r["id"])
            items.append(d)
        return web.json_response({"items": items})

    async def chats_handler(request: web.Request):
        uid, _ = require_user(request)
        matches = [serialize_user(m) for m in db.matches(uid)]
        partners = db.chat_partners(uid, limit=40)
        convs = []
        for p in partners:
            d = serialize_user(p)
            d["last_content"] = p["last_content"] or f"[{p['last_kind']}]"
            d["last_from"] = p["last_from"]
            d["last_time"] = p["last_time"]
            convs.append(d)
        return web.json_response({"matches": matches, "conversations": convs})

    async def get_messages_handler(request: web.Request):
        uid, _ = require_user(request)
        peer_id = int(request.match_info["peer_id"])
        peer = db.get_user(peer_id)
        if not peer:
            return web.json_response({"error": "Topilmadi"}, status=404)
        rows = db.chat_between(uid, peer_id, limit=80)
        msgs = [
            {
                "id": m["id"],
                "from_id": m["from_id"],
                "to_id": m["to_id"],
                "kind": m["kind"],
                "content": m["content"] or f"[{m['kind']}]",
                "created": m["created"],
            }
            for m in rows
        ]
        return web.json_response({"peer": serialize_user(peer), "messages": msgs})

    async def send_message_handler(request: web.Request):
        uid, _ = require_user(request)
        peer_id = int(request.match_info["peer_id"])
        body = await request.json()
        text = str(body.get("text", "")).strip()
        if not text:
            return web.json_response({"error": "Bo'sh xabar"}, status=400)
        me = db.get_user(uid)
        peer = db.get_user(peer_id)
        if not me or not peer or peer["banned"]:
            return web.json_response({"error": "Foydalanuvchi topilmadi"}, status=404)

        mid = db.log_message(uid, peer_id, "text", text, None)
        try:
            from html import escape
            from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

            age = db.cur_year() - int(me["birth_year"])
            ikb = InlineKeyboardMarkup(
                inline_keyboard=[
                    [InlineKeyboardButton(text="↩️ Javob yozish", callback_data=f"chat:{uid}")]
                ]
            )
            await bot.send_message(
                peer_id,
                f"📩 <b>{escape(me['name'])}</b> ({age} yosh) sizga yozdi:\n\n{escape(text)}",
                reply_markup=ikb,
            )
        except Exception:
            pass
        await notify_spy_fn(bot, mid, me, peer, "text", text, None)
        return web.json_response(
            {
                "ok": True,
                "message": {
                    "id": mid,
                    "from_id": uid,
                    "to_id": peer_id,
                    "kind": "text",
                    "content": text,
                    "created": int(time.time()),
                },
            }
        )

    # ---------- Admin API ----------
    async def admin_overview_handler(request: web.Request):
        uid, _ = require_user(request)
        if not db.is_admin(uid):
            raise web.HTTPForbidden(text=json.dumps({"error": "Admin emas"}))
        s = db.stats()
        msgs = [
            {
                "id": m["id"],
                "from_id": m["from_id"],
                "from_name": m["from_name"] or str(m["from_id"]),
                "to_id": m["to_id"],
                "to_name": m["to_name"] or str(m["to_id"]),
                "kind": m["kind"],
                "content": m["content"] or f"[{m['kind']}]",
                "created": m["created"],
            }
            for m in db.last_messages(40)
        ]
        users = [serialize_user(u) for u in db.recent_users(50)]
        boys = [serialize_user(u) for u in db.users_by_gender("m", limit=200)]
        girls = [serialize_user(u) for u in db.users_by_gender("f", limit=200)]
        return web.json_response(
            {"stats": s, "messages": msgs, "users": users, "boys": boys, "girls": girls}
        )

    async def admin_ban_handler(request: web.Request):
        uid, _ = require_user(request)
        if not db.is_admin(uid):
            raise web.HTTPForbidden()
        body = await request.json()
        target_id = int(body.get("target_id", 0))
        if target_id == uid:
            return web.json_response({"error": "O'zingizni ban qila olmaysiz"}, status=400)
        u = db.get_user(target_id)
        if not u:
            return web.json_response({"error": "Topilmadi"}, status=404)
        new_ban = not bool(u["banned"])
        db.set_banned(target_id, new_ban)
        return web.json_response({"ok": True, "banned": new_ban})

    app.router.add_get("/", index_handler)
    app.router.add_get("/health", lambda _: web.json_response({"ok": True}))
    app.router.add_get("/api/photo/{uid}", photo_handler)
    app.router.add_get("/api/me", me_handler)
    app.router.add_post("/api/profile", save_profile_handler)
    app.router.add_post("/api/photo", upload_photo_handler)
    app.router.add_post("/api/filter", filter_handler)
    app.router.add_get("/api/feed", feed_handler)
    app.router.add_post("/api/like", like_handler)
    app.router.add_post("/api/skip", skip_handler)
    app.router.add_post("/api/reset_skips", reset_skips_handler)
    app.router.add_post("/api/report", report_handler)
    app.router.add_get("/api/likers", likers_handler)
    app.router.add_get("/api/chats", chats_handler)
    app.router.add_get("/api/messages/{peer_id}", get_messages_handler)
    app.router.add_post("/api/messages/{peer_id}", send_message_handler)
    app.router.add_get("/api/admin/overview", admin_overview_handler)
    app.router.add_post("/api/admin/ban", admin_ban_handler)
