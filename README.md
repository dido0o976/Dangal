# Anime World Telegram bot — Render Free Web Service

## Funksiyalar
- Admin menyusi faqat adminlarga ko'rinadi.
- Anime qo'shish: kod, nom, janr, yil, til, poster, tavsif.
- Qism qo'shish: anime kodi, qism raqami, video/document/animation.
- Foydalanuvchi menyusi: qidirish, kod orqali topish, barcha animelar, yangi animelar, sevimlilar.
- Majburiy obuna kanallari va post kanallari.
- Yangi anime post kanallariga yuboriladi.
- Takroriy post rejasi (kamida 5 daqiqa interval).
- Statistika, admin qo'shish/olib tashlash, bloklash.
- Render Web Service webhook va `/health` endpoint.

## Render sozlamalari
Service: Web Service; Plan: Free
Build: `pip install -r requirements.txt`
Start: `python main.py`
Health check: `/health`

Environment Variables:
- `BOT_TOKEN`: BotFather token
- `OWNER_ID`: o'zingizning Telegram numeric ID
- `TIMEZONE`: `Asia/Tashkent`
- `WEBHOOK_PATH`: `/webhook`
- `WEBHOOK_SECRET`: uzun maxfiy kalit (Render generate value ishlatishi mumkin)
- `DB_PATH`: `anime_world.sqlite3`

`RENDER_EXTERNAL_URL` va `PORT` Render tomonidan avtomatik beriladi.

## Kanal sozlash
Botni kanalga administrator qiling. Admin panel > Majburiy kanal yoki Post kanal bo'limida `@username` yoki kanal ID kiriting.

## Muhim cheklovlar
Render Free Web Service nofaol bo'lsa uxlaydi; bot doimiy 24/7 ishlashi kafolatlanmaydi. Free servisning fayl tizimi doimiy saqlash uchun mo'ljallanmagan: restart/redeploy bo'lsa SQLite ma'lumotlari yo'qolishi mumkin. Barqaror saqlash uchun persistent disk (odatda pullik) yoki tashqi ma'lumotlar bazasi kerak.

## Lokal ishga tushirish
Python 3.11+ tavsiya etiladi:
`pip install -r requirements.txt`
`.env.example` qiymatlarini Render environment variables yoki shell environment orqali kiriting. Lokal webhook sinovi uchun HTTPS tunnel kerak.
