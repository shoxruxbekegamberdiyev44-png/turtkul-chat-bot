# 💖 Tanishuv Telegram Boti (24/7 Serverga Tayyor)

## 1. Kompyuterda tez ishga tushirish

1. `.env` faylini ochib `@BotFather` bergan tokeningizni yozing:
   ```env
   BOT_TOKEN=123456789:AAH...
   ADMIN_SECRET=shoxrux2026
   ```
2. `start_bot.bat` ustiga ikki marta bosing (yoki terminalda `python bot.py` yozing).
3. Telegramda botingizga kirib `/start` bosing va o'zingizni admin qilish uchun quyidagi buyruqni yuboring:
   ```
   /admin_login shoxrux2026
   ```
   *(Yoki `/myid` yozib ID raqamingizni oling va `.env` dagi `ADMIN_IDS=` qatoriga yozib qo'ying — o'zingiz admin bo'lgach `ADMIN_SECRET` parolini o'zgartirib qo'yishingiz mumkin).*

---

## 2. Kompyuter o'chiq paytda ham 24/7 ishlashi uchun (Bepul Bulutli Server)

Kompyuteringiz o'chirilganda bot to'xtab qolmasligi uchun uni onlayn serverga joylash kerak. Bot ichiga maxsus **Keep-Alive HTTP server (`/health`)** o'rnatilgan, shu sababli bepul bulutli xizmatlarda 24/7 uxlamasdan ishlaydi.

> ⚠️ **Muhim:** Bepul serverlarning (Render Free va h.k.) diski doimiy emas — server qayta ishga tushganda yoki yangilanganda `tanishuv.db` (anketalar, layklar, yozishmalar) **o'chib ketadi**. Haqiqiy foydalanuvchilar uchun doimiy disk (Railway Volume, VPS) yoki tashqi baza kerak.

### Variant A: Render.com (bepul, faqat sinov uchun mos)
1. Ushbu `tanishuv_bot` papkasini GitHub akkountingizga **Private repository** qilib yuklang (`.gitignore` fayli `.env` ni avtomatik yashiradi).
2. https://render.com saytiga GitHub orqali kiring -> **New +** -> **Web Service** ni tanlang va shu repozitoriyani ulang.
3. Sozlamalar:
   - **Runtime:** `Python 3` (yoki `Docker`)
   - **Build Command:** `pip install -r requirements.txt`
   - **Start Command:** `python bot.py`
   - **Instance Type:** `Free`
4. **Environment Variables** bo'limiga quyidagilarni qo'shing:
   - `BOT_TOKEN` = *(BotFather tokeningiz)*
   - `ADMIN_IDS` = *(Telegram ID raqamingiz)*
   - `ADMIN_SECRET` = *(o'zingiz xohlagan maxfiy parol)*
5. **Deploy** tugmasini bosing. Render sizga `https://tanishuv-bot-xxxx.onrender.com` manzilini beradi.
6. **Uxlab qolmasligi uchun:** https://cron-job.org (bepul) saytiga kirib, `https://tanishuv-bot-xxxx.onrender.com/health` manziliga **har 5 daqiqada** so'rov yuboradigan vazifa yoqing — shunda bot 24/7 to'xtovsiz ishlaydi!

### Variant B: Railway.app / Koyeb.com / VPS
- **Railway / Koyeb:** GitHub repozitoriyani ulasangiz `Dockerfile` ni avtomatik o'qiydi. Faqat `BOT_TOKEN` va `ADMIN_IDS` ni Environment Variables ga kiritsangiz kifoya.
- **VPS (Ubuntu Linux):** `docker build -t tanishuv-bot . && docker run -d --restart always --env-file .env tanishuv-bot` — server qayta yonsa ham avtomatik ishlayveradi.
