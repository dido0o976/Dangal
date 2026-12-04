import os, asyncio, logging, sqlite3, secrets, re
from datetime import datetime, timezone
from contextlib import closing
from aiohttp import web
from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import CommandStart, Command
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton, ReplyKeyboardMarkup, KeyboardButton, Update
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.memory import MemoryStorage
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger

BOT_TOKEN = os.getenv('BOT_TOKEN', '').strip()
OWNER_ID = int(os.getenv('OWNER_ID', '0') or 0)
PORT = int(os.getenv('PORT', '10000'))
BASE_URL = os.getenv('RENDER_EXTERNAL_URL', '').rstrip('/')
WEBHOOK_PATH = os.getenv('WEBHOOK_PATH', '/webhook').strip()
WEBHOOK_SECRET = os.getenv('WEBHOOK_SECRET', '').strip() or secrets.token_urlsafe(24)
DB_PATH = os.getenv('DB_PATH', 'anime_world.sqlite3')
TZ = os.getenv('TIMEZONE', 'Asia/Tashkent')

if not BOT_TOKEN or not OWNER_ID:
    raise RuntimeError('BOT_TOKEN va OWNER_ID environment variables kiritilishi shart')

logging.basicConfig(level=logging.INFO)
log = logging.getLogger('anime-world')
router = Router()
dp = Dispatcher(storage=MemoryStorage())
dp.include_router(router)
scheduler = AsyncIOScheduler(timezone=TZ)
bot = Bot(BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))

# ---------- Database ----------
def db():
    return sqlite3.connect(DB_PATH)

def init_db():
    with closing(db()) as c:
        q=c.cursor()
        q.execute('''CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, username TEXT, first_name TEXT, joined TEXT)''')
        q.execute('''CREATE TABLE IF NOT EXISTS admins(user_id INTEGER PRIMARY KEY)''')
        q.execute('''CREATE TABLE IF NOT EXISTS anime(id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT UNIQUE, title TEXT, genre TEXT, year TEXT, language TEXT, poster TEXT, description TEXT, created TEXT)''')
        q.execute('''CREATE TABLE IF NOT EXISTS episodes(id INTEGER PRIMARY KEY AUTOINCREMENT, anime_code TEXT, number TEXT, file_id TEXT, file_type TEXT, caption TEXT, UNIQUE(anime_code,number))''')
        q.execute('''CREATE TABLE IF NOT EXISTS favorites(user_id INTEGER, anime_code TEXT, UNIQUE(user_id,anime_code))''')
        q.execute('''CREATE TABLE IF NOT EXISTS required_channels(chat_id TEXT PRIMARY KEY, title TEXT)''')
        q.execute('''CREATE TABLE IF NOT EXISTS post_channels(chat_id TEXT PRIMARY KEY, title TEXT)''')
        q.execute('''CREATE TABLE IF NOT EXISTS schedules(id INTEGER PRIMARY KEY AUTOINCREMENT, anime_code TEXT, interval_minutes INTEGER, active INTEGER DEFAULT 1, last_sent TEXT)''')
        q.execute('''CREATE TABLE IF NOT EXISTS blocked(user_id INTEGER PRIMARY KEY)''')
        q.execute('INSERT OR IGNORE INTO admins(user_id) VALUES(?)',(OWNER_ID,))
        c.commit()

def is_admin(uid:int)->bool:
    with closing(db()) as c:
        return c.execute('SELECT 1 FROM admins WHERE user_id=?',(uid,)).fetchone() is not None

def get_anime(code):
    with closing(db()) as c:
        return c.execute('SELECT code,title,genre,year,language,poster,description FROM anime WHERE code=?',(str(code),)).fetchone()

def main_menu(uid):
    rows=[[KeyboardButton(text='🔎 Anime qidirish'),KeyboardButton(text='🔢 Kod orqali topish')],
          [KeyboardButton(text='📚 Barcha animelar'),KeyboardButton(text='❤️ Sevimlilar')],
          [KeyboardButton(text='🆕 Yangi animelar')]]
    if is_admin(uid): rows.append([KeyboardButton(text='⚙️ Admin panel')])
    return ReplyKeyboardMarkup(keyboard=rows,resize_keyboard=True)

def admin_kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text='➕ Anime qo‘shish',callback_data='adm:addanime'),InlineKeyboardButton(text='🎬 Qism qo‘shish',callback_data='adm:addepisode')],
        [InlineKeyboardButton(text='📋 Anime ro‘yxati',callback_data='adm:list'),InlineKeyboardButton(text='📊 Statistika',callback_data='adm:stats')],
        [InlineKeyboardButton(text='📢 Majburiy kanal',callback_data='adm:req'),InlineKeyboardButton(text='📮 Post kanal',callback_data='adm:post')],
        [InlineKeyboardButton(text='⏰ Takroriy post',callback_data='adm:schedule'),InlineKeyboardButton(text='🗂 Rejalar',callback_data='adm:plans')],
        [InlineKeyboardButton(text='👮 Adminlar',callback_data='adm:admins'),InlineKeyboardButton(text='🚫 Bloklash',callback_data='adm:block')],
        [InlineKeyboardButton(text='❌ Yopish',callback_data='adm:close')]
    ])

class AddAnime(StatesGroup):
    code=State(); title=State(); genre=State(); year=State(); language=State(); poster=State(); description=State()
class AddEpisode(StatesGroup):
    code=State(); number=State(); media=State(); caption=State()
class ChannelState(StatesGroup): chat=State()
class ScheduleState(StatesGroup): code=State(); minutes=State()
class AdminState(StatesGroup): user_id=State()
class SearchState(StatesGroup): query=State()

# Menu taps interrupt any unfinished form instead of being mistaken for field input.
MENU_TEXTS = {'🔎 Anime qidirish','🔢 Kod orqali topish','📚 Barcha animelar','❤️ Sevimlilar','🆕 Yangi animelar','⚙️ Admin panel'}

@router.message(F.text.in_(MENU_TEXTS))
async def menu_switch(m:Message, state:FSMContext):
    await state.clear()
    t=m.text
    if t=='⚙️ Admin panel':
        if not is_admin(m.from_user.id): return await m.answer('Ruxsat yo‘q.')
        return await m.answer('⚙️ <b>Admin panel</b>',reply_markup=admin_kb())
    if t=='🔎 Anime qidirish':
        await state.update_data(search_mode='title'); await state.set_state(SearchState.query)
        return await m.answer('Anime nomini yozing:')
    if t=='🔢 Kod orqali topish':
        await state.update_data(search_mode='code'); await state.set_state(SearchState.query)
        return await m.answer('Anime kodini yuboring:')
    if t=='📚 Barcha animelar': return await send_anime_list(m,'all')
    if t=='🆕 Yangi animelar': return await send_anime_list(m,'new')
    with closing(db()) as x: rows=x.execute('SELECT a.code,a.title FROM anime a JOIN favorites f ON f.anime_code=a.code WHERE f.user_id=? ORDER BY a.id DESC',(m.from_user.id,)).fetchall()
    if not rows: return await m.answer('Sevimlilaringiz hozircha bo‘sh.')
    return await m.answer('❤️ Sevimlilar:',reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=f'{title} · {code}',callback_data=f'anime:{code}')] for code,title in rows]))

@router.message(F.text.in_({'❌ Bekor qilish','Bekor qilish','/cancel'}))
async def cancel_any(m:Message,state:FSMContext):
    await state.clear(); await m.answer('Amal bekor qilindi.',reply_markup=main_menu(m.from_user.id))

async def cancel_if(message:Message,state:FSMContext)->bool:
    if message.text and message.text.strip() in ('❌ Bekor qilish','Bekor qilish','/cancel'):
        await state.clear(); await message.answer('Amal bekor qilindi.',reply_markup=main_menu(message.from_user.id)); return True
    return False

async def subscribed(uid:int)->bool:
    with closing(db()) as c: channels=c.execute('SELECT chat_id,title FROM required_channels').fetchall()
    for chat_id,_ in channels:
        try:
            member=await bot.get_chat_member(chat_id,int(uid))
            if member.status in ('left','kicked'): return False
        except Exception:
            return False
    return True

async def ask_sub(message:Message):
    with closing(db()) as c: channels=c.execute('SELECT chat_id,title FROM required_channels').fetchall()
    rows=[]
    for chat_id,title in channels:
        try:
            ch=await bot.get_chat(chat_id)
            link=ch.invite_link or (f'https://t.me/{ch.username}' if ch.username else None)
        except Exception: link=None
        if link: rows.append([InlineKeyboardButton(text=f'📢 {title or chat_id}',url=link)])
    rows.append([InlineKeyboardButton(text='✅ Tekshirish',callback_data='check_sub')])
    await message.answer('Botdan foydalanish uchun quyidagi kanallarga obuna bo‘ling:',reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))

async def show_anime(message:Message,code:str):
    a=get_anime(code)
    if not a: await message.answer('❌ Bunday kodli anime topilmadi.'); return
    code,title,genre,year,lang,poster,desc=a
    with closing(db()) as c: eps=c.execute('SELECT number FROM episodes WHERE anime_code=? ORDER BY id',(code,)).fetchall()
    text=f'🎌 <b>{title}</b>\n\n🔢 Kod: <code>{code}</code>\n🎭 Janr: {genre or "—"}\n📅 Yil: {year or "—"}\n🌐 Til: {lang or "—"}\n🎬 Qismlar: {len(eps)}\n\n{desc or ""}'
    buttons=[]
    for n in eps:
        buttons.append([InlineKeyboardButton(text=f'▶️ {n[0]}-qism',callback_data=f'ep:{code}:{n[0]}')])
    with closing(db()) as c: fav=c.execute('SELECT 1 FROM favorites WHERE user_id=? AND anime_code=?',(message.from_user.id,code)).fetchone()
    buttons.append([InlineKeyboardButton(text=('💔 Sevimlidan olish' if fav else '❤️ Sevimliga qo‘shish'),callback_data=f'fav:{code}')])
    if poster:
        try: await message.answer_photo(poster,caption=text,reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))
        except Exception: await message.answer(text,reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))
    else: await message.answer(text,reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))

@router.message(CommandStart())
async def start(m:Message,state:FSMContext):
    await state.clear()
    with closing(db()) as c:
        c.execute('INSERT OR IGNORE INTO users(id,username,first_name,joined) VALUES(?,?,?,?)',(m.from_user.id,m.from_user.username,m.from_user.first_name,datetime.now(timezone.utc).isoformat())); c.commit()
        blocked=c.execute('SELECT 1 FROM blocked WHERE user_id=?',(m.from_user.id,)).fetchone()
    if blocked: return await m.answer('Siz botdan foydalanishdan cheklangansiz.')
    if not await subscribed(m.from_user.id): return await ask_sub(m)
    await m.answer('🌸 <b>Anime World</b> botiga xush kelibsiz!\nKerakli bo‘limni tanlang 👇',reply_markup=main_menu(m.from_user.id))

@router.callback_query(F.data=='check_sub')
async def check_sub(c:CallbackQuery):
    if await subscribed(c.from_user.id):
        await c.message.answer('✅ Obuna tasdiqlandi. Menudan foydalaning.',reply_markup=main_menu(c.from_user.id))
    else: await c.answer('Hali barcha kanallarga obuna bo‘lmagansiz.',show_alert=True)

@router.message(F.text=='⚙️ Admin panel')
async def admin_open(m:Message,state:FSMContext):
    await state.clear()
    if not is_admin(m.from_user.id): return await m.answer('Ruxsat yo‘q.')
    await m.answer('⚙️ <b>Admin panel</b>',reply_markup=admin_kb())

@router.callback_query(F.data.startswith('adm:'))
async def admin_actions(c:CallbackQuery,state:FSMContext):
    if not is_admin(c.from_user.id): return await c.answer('Ruxsat yo‘q',show_alert=True)
    action=c.data.split(':')[1]; await state.clear()
    await c.answer()
    if action=='close': return await c.message.edit_text('Admin panel yopildi.')
    if action=='addanime':
        await state.set_state(AddAnime.code); return await c.message.answer('Anime uchun takrorlanmaydigan kod yuboring:',reply_markup=ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text='❌ Bekor qilish')]],resize_keyboard=True))
    if action=='addepisode':
        await state.set_state(AddEpisode.code); return await c.message.answer('Anime kodini yuboring:',reply_markup=ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text='❌ Bekor qilish')]],resize_keyboard=True))
    if action=='list':
        with closing(db()) as x: rows=x.execute('SELECT code,title FROM anime ORDER BY id DESC LIMIT 50').fetchall()
        return await c.message.answer('📋 <b>Animelar</b>\n'+('\n'.join(f'<code>{r[0]}</code> — {r[1]}' for r in rows) if rows else 'Hozircha anime yo‘q.'))
    if action=='stats':
        with closing(db()) as x:
            u=x.execute('SELECT COUNT(*) FROM users').fetchone()[0]; a=x.execute('SELECT COUNT(*) FROM anime').fetchone()[0]; e=x.execute('SELECT COUNT(*) FROM episodes').fetchone()[0]
        return await c.message.answer(f'📊 <b>Statistika</b>\n👥 Foydalanuvchilar: {u}\n🎌 Animelar: {a}\n🎬 Qismlar: {e}')
    if action in ('req','post'):
        await state.update_data(channel_type=action); await state.set_state(ChannelState.chat)
        return await c.message.answer('Kanal username yoki ID yuboring. Bot kanalga admin qilingan bo‘lishi kerak. Masalan: @kanal yoki -1001234567890')
    if action=='schedule':
        await state.set_state(ScheduleState.code); return await c.message.answer('Takroriy post uchun anime kodini yuboring:')
    if action=='plans':
        with closing(db()) as x: rows=x.execute('SELECT id,anime_code,interval_minutes,active FROM schedules ORDER BY id DESC').fetchall()
        if not rows: return await c.message.answer('Reja mavjud emas.')
        kb=[[InlineKeyboardButton(text=f'#{i} {code} / {mins} daq. / {"ON" if active else "OFF"}',callback_data=f'plan:{i}')] for i,code,mins,active in rows]
        return await c.message.answer('⏰ Rejalar (bosib o‘chirish):',reply_markup=InlineKeyboardMarkup(inline_keyboard=kb))
    if action=='admins':
        with closing(db()) as x: rows=x.execute('SELECT user_id FROM admins').fetchall()
        await state.update_data(admin_action='toggle_admin')
        await state.set_state(AdminState.user_id)
        return await c.message.answer('Admin ID yuboring (yangi admin qo‘shiladi). Mavjudlar: '+', '.join(str(r[0]) for r in rows))
    if action=='block':
        await state.update_data(admin_action='toggle_block')
        await state.set_state(AdminState.user_id); return await c.message.answer('Bloklash yoki blokdan chiqarish uchun foydalanuvchi ID yuboring:')

@router.callback_query(F.data.startswith('plan:'))
async def plan_action(c:CallbackQuery):
    if not is_admin(c.from_user.id): return await c.answer('Ruxsat yo‘q',show_alert=True)
    pid=int(c.data.split(':')[1])
    with closing(db()) as x: x.execute('DELETE FROM schedules WHERE id=?',(pid,)); x.commit()
    await c.answer('Reja o‘chirildi'); await c.message.edit_text('Reja o‘chirildi.')

@router.message(AddAnime.code)
async def anime_code(m:Message,s:FSMContext):
    if await cancel_if(m,s): return
    code=m.text.strip()
    with closing(db()) as x: exists=x.execute('SELECT 1 FROM anime WHERE code=?',(code,)).fetchone()
    if exists: return await m.answer('Bu kod band. Boshqa kod yuboring.')
    await s.update_data(code=code); await s.set_state(AddAnime.title); await m.answer('Anime nomini yuboring:')
@router.message(AddAnime.title)
async def anime_title(m:Message,s:FSMContext):
    if await cancel_if(m,s): return
    await s.update_data(title=m.text.strip()); await s.set_state(AddAnime.genre); await m.answer('Janrini yuboring (masalan: Sarguzasht, Fantastika):')
@router.message(AddAnime.genre)
async def anime_genre(m:Message,s:FSMContext):
    if await cancel_if(m,s): return
    await s.update_data(genre=m.text.strip()); await s.set_state(AddAnime.year); await m.answer('Chiqqan yilini yuboring (masalan: 2024):')
@router.message(AddAnime.year)
async def anime_year(m:Message,s:FSMContext):
    if await cancel_if(m,s): return
    await s.update_data(year=m.text.strip()); await s.set_state(AddAnime.language); await m.answer('Tilini yuboring (Uzbek/Rus/Japon va h.k.):')
@router.message(AddAnime.language)
async def anime_lang(m:Message,s:FSMContext):
    if await cancel_if(m,s): return
    await s.update_data(language=m.text.strip()); await s.set_state(AddAnime.poster); await m.answer('Poster rasmini yuboring yoki <code>-</code> yuborib o‘tkazing:')
@router.message(AddAnime.poster)
async def anime_poster(m:Message,s:FSMContext):
    if await cancel_if(m,s): return
    poster='-'
    if m.photo: poster=m.photo[-1].file_id
    elif m.text and m.text.strip()!='-': poster=m.text.strip()
    await s.update_data(poster=poster); await s.set_state(AddAnime.description); await m.answer('Anime haqida qisqacha tavsif yuboring:')
@router.message(AddAnime.description)
async def anime_desc(m:Message,s:FSMContext):
    if await cancel_if(m,s): return
    d=await s.get_data()
    with closing(db()) as x:
        x.execute('INSERT INTO anime(code,title,genre,year,language,poster,description,created) VALUES(?,?,?,?,?,?,?,?)',(d['code'],d['title'],d['genre'],d['year'],d['language'],'' if d['poster']=='-' else d['poster'],m.text or '',datetime.now(timezone.utc).isoformat())); x.commit()
    await s.clear(); await m.answer(f'✅ Anime saqlandi! Kod: <code>{d["code"]}</code>',reply_markup=main_menu(m.from_user.id))
    await publish_anime(d['code'])

@router.message(AddEpisode.code)
async def ep_code(m:Message,s:FSMContext):
    if await cancel_if(m,s): return
    code=m.text.strip()
    if not get_anime(code): return await m.answer('Bunday anime kodi topilmadi. Qayta yuboring:')
    await s.update_data(code=code); await s.set_state(AddEpisode.number); await m.answer('Qism raqamini yuboring (masalan: 1):')
@router.message(AddEpisode.number)
async def ep_num(m:Message,s:FSMContext):
    if await cancel_if(m,s): return
    await s.update_data(number=m.text.strip()); await s.set_state(AddEpisode.media); await m.answer('Qism videosi yoki faylini yuboring:')
@router.message(AddEpisode.media)
async def ep_media(m:Message,s:FSMContext):
    if await cancel_if(m,s): return
    if m.video: fid,typ=m.video.file_id,'video'
    elif m.document: fid,typ=m.document.file_id,'document'
    elif m.animation: fid,typ=m.animation.file_id,'animation'
    else: return await m.answer('Video, document yoki animation yuboring.')
    await s.update_data(file_id=fid,file_type=typ); await s.set_state(AddEpisode.caption); await m.answer('Qism uchun izoh yuboring yoki <code>-</code> deb yozing:')
@router.message(AddEpisode.caption)
async def ep_caption(m:Message,s:FSMContext):
    if await cancel_if(m,s): return
    d=await s.get_data()
    try:
        with closing(db()) as x: x.execute('INSERT INTO episodes(anime_code,number,file_id,file_type,caption) VALUES(?,?,?,?,?)',(d['code'],d['number'],d['file_id'],d['file_type'],'' if m.text=='-' else (m.text or ''))); x.commit()
    except sqlite3.IntegrityError: return await m.answer('Bu qism raqami oldin qo‘shilgan. Bekor qilib qayta boshlang.')
    await s.clear(); await m.answer(f'✅ {d["code"]} animega {d["number"]}-qism qo‘shildi.',reply_markup=main_menu(m.from_user.id))

@router.message(ChannelState.chat)
async def channel_add(m:Message,s:FSMContext):
    if await cancel_if(m,s): return
    d=await s.get_data(); kind=d['channel_type']; chat=m.text.strip()
    try:
        ch=await bot.get_chat(chat)
        me=await bot.get_chat_member(ch.id,(await bot.get_me()).id)
        if me.status not in ('administrator','creator'): return await m.answer('Bot avval kanalga admin qilinishi kerak.')
    except Exception as e: return await m.answer(f'Kanalni tekshirib bo‘lmadi: {e}')
    table='required_channels' if kind=='req' else 'post_channels'
    with closing(db()) as x: x.execute(f'INSERT OR REPLACE INTO {table}(chat_id,title) VALUES(?,?)',(str(ch.id),ch.title)); x.commit()
    await s.clear(); await m.answer(f'✅ {ch.title} saqlandi.',reply_markup=main_menu(m.from_user.id))

@router.message(ScheduleState.code)
async def schedule_code(m:Message,s:FSMContext):
    if await cancel_if(m,s): return
    code=m.text.strip()
    if not get_anime(code): return await m.answer('Anime kodi topilmadi. Qayta yuboring:')
    await s.update_data(code=code); await s.set_state(ScheduleState.minutes); await m.answer('Necha daqiqada bir post qilinsin? (masalan 60)')
@router.message(ScheduleState.minutes)
async def schedule_minutes(m:Message,s:FSMContext):
    if await cancel_if(m,s): return
    try: mins=int(m.text.strip()); assert mins>=5
    except: return await m.answer('Kamida 5 daqiqa bo‘lgan butun son yuboring.')
    d=await s.get_data()
    with closing(db()) as x: x.execute('INSERT INTO schedules(anime_code,interval_minutes) VALUES(?,?)',(d['code'],mins)); x.commit()
    await s.clear(); await refresh_jobs(); await m.answer(f'✅ {d["code"]} anime har {mins} daqiqada post qilinadi.',reply_markup=main_menu(m.from_user.id))

@router.message(AdminState.user_id)
async def admin_user_action(m:Message,s:FSMContext):
    if await cancel_if(m,s): return
    try: uid=int(m.text.strip())
    except: return await m.answer('Faqat raqamli Telegram ID yuboring.')
    data=await s.get_data()
    if data.get('admin_action')=='toggle_block':
        with closing(db()) as x:
            exists=x.execute('SELECT 1 FROM blocked WHERE user_id=?',(uid,)).fetchone()
            if exists: x.execute('DELETE FROM blocked WHERE user_id=?',(uid,)); msg='Blokdan chiqarildi.'
            else: x.execute('INSERT OR IGNORE INTO blocked(user_id) VALUES(?)',(uid,)); msg='Foydalanuvchi bloklandi.'
            x.commit()
    else:
        with closing(db()) as x:
            exists=x.execute('SELECT 1 FROM admins WHERE user_id=?',(uid,)).fetchone()
            if exists and uid!=OWNER_ID: x.execute('DELETE FROM admins WHERE user_id=?',(uid,)); msg='Adminlik olib tashlandi.'
            else: x.execute('INSERT OR IGNORE INTO admins(user_id) VALUES(?)',(uid,)); msg='Admin qo‘shildi.'
            x.commit()
    await s.clear(); await m.answer('✅ '+msg,reply_markup=main_menu(m.from_user.id))

@router.message(F.text=='🔎 Anime qidirish')
async def search_start(m:Message,s:FSMContext): await s.clear(); await s.set_state(SearchState.query); await m.answer('Anime nomini yozing:')
@router.message(SearchState.query)
async def search_result(m:Message,s:FSMContext):
    if await cancel_if(m,s): return
    term=m.text.strip(); data=await s.get_data()
    if data.get('search_mode')=='code':
        a=get_anime(term); rows=[(a[0],a[1])] if a else []
    else:
        with closing(db()) as x: rows=x.execute('SELECT code,title FROM anime WHERE title LIKE ? ORDER BY id DESC LIMIT 20',(f'%{term}%',)).fetchall()
    await s.clear()
    if not rows: return await m.answer('Hech narsa topilmadi.',reply_markup=main_menu(m.from_user.id))
    kb=[[InlineKeyboardButton(text=f'{title} · {code}',callback_data=f'anime:{code}')] for code,title in rows]
    await m.answer('🔎 Natijalar:',reply_markup=InlineKeyboardMarkup(inline_keyboard=kb))

@router.message(F.text=='🔢 Kod orqali topish')
async def code_search(m:Message,s:FSMContext): await s.clear(); await s.set_state(SearchState.query); await m.answer('Anime kodini yuboring:')
@router.message(F.text=='📚 Barcha animelar')
async def all_anime(m:Message): await send_anime_list(m, 'all')
@router.message(F.text=='🆕 Yangi animelar')
async def new_anime(m:Message): await send_anime_list(m, 'new')
async def send_anime_list(m,mode):
    with closing(db()) as x: rows=x.execute('SELECT code,title FROM anime ORDER BY id DESC LIMIT 30').fetchall()
    if not rows: return await m.answer('Hozircha anime qo‘shilmagan.')
    kb=[[InlineKeyboardButton(text=f'{title} · {code}',callback_data=f'anime:{code}')] for code,title in rows]
    await m.answer('🎌 Anime ro‘yxati:',reply_markup=InlineKeyboardMarkup(inline_keyboard=kb))
@router.message(F.text=='❤️ Sevimlilar')
async def favorites(m:Message):
    with closing(db()) as x: rows=x.execute('SELECT a.code,a.title FROM anime a JOIN favorites f ON f.anime_code=a.code WHERE f.user_id=? ORDER BY a.id DESC',(m.from_user.id,)).fetchall()
    if not rows: return await m.answer('Sevimlilaringiz hozircha bo‘sh.')
    await m.answer('❤️ Sevimlilar:',reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=f'{t} · {c}',callback_data=f'anime:{c}')] for c,t in rows]))

@router.callback_query(F.data.startswith('anime:'))
async def anime_open(c:CallbackQuery):
    code=c.data.split(':',1)[1]; a=get_anime(code)
    if not a: return await c.answer('Anime topilmadi',show_alert=True)
    # use message-based rendering to keep media support consistent
    fake=type('Obj',(),{'from_user':c.from_user,'answer':c.message.answer,'answer_photo':c.message.answer_photo})()
    await show_anime(fake,code); await c.answer()
@router.callback_query(F.data.startswith('fav:'))
async def favorite_toggle(c:CallbackQuery):
    code=c.data.split(':',1)[1]
    with closing(db()) as x:
        row=x.execute('SELECT 1 FROM favorites WHERE user_id=? AND anime_code=?',(c.from_user.id,code)).fetchone()
        if row: x.execute('DELETE FROM favorites WHERE user_id=? AND anime_code=?',(c.from_user.id,code)); msg='Sevimlilardan olib tashlandi.'
        else: x.execute('INSERT OR IGNORE INTO favorites(user_id,anime_code) VALUES(?,?)',(c.from_user.id,code)); msg='Sevimlilarga qo‘shildi.'
        x.commit()
    await c.answer(msg,show_alert=True)
@router.callback_query(F.data.startswith('ep:'))
async def episode_send(c:CallbackQuery):
    _,code,num=c.data.split(':',2)
    with closing(db()) as x: row=x.execute('SELECT file_id,file_type,caption FROM episodes WHERE anime_code=? AND number=?',(code,num)).fetchone()
    if not row: return await c.answer('Qism topilmadi',show_alert=True)
    fid,typ,cap=row
    if typ=='video': await c.message.answer_video(fid,caption=cap or f'🎬 {num}-qism')
    elif typ=='animation': await c.message.answer_animation(fid,caption=cap or f'🎬 {num}-qism')
    else: await c.message.answer_document(fid,caption=cap or f'🎬 {num}-qism')
    await c.answer()

async def publish_anime(code):
    a=get_anime(code)
    if not a: return
    with closing(db()) as x: channels=x.execute('SELECT chat_id FROM post_channels').fetchall()
    if not channels: return
    text=f'🎌 <b>{a[1]}</b>\n🔢 Kod: <code>{code}</code>\n🎭 {a[2]} · 📅 {a[3]} · 🌐 {a[4]}\n\n{a[6] or ""}\n\n🤖 Botda ko‘rish uchun kodni kiriting.'
    for (ch,) in channels:
        try:
            if a[5]: await bot.send_photo(ch,a[5],caption=text)
            else: await bot.send_message(ch,text)
        except Exception: log.exception('Post channel error: %s',ch)

async def scheduled_posts():
    with closing(db()) as x: rows=x.execute('SELECT id,anime_code,interval_minutes,last_sent FROM schedules WHERE active=1').fetchall()
    now=datetime.now(timezone.utc)
    for pid,code,mins,last in rows:
        due=True
        if last:
            try: due=(now-datetime.fromisoformat(last)).total_seconds()>=mins*60
            except: due=True
        if due:
            await publish_anime(code)
            with closing(db()) as x: x.execute('UPDATE schedules SET last_sent=? WHERE id=?',(now.isoformat(),pid)); x.commit()

async def refresh_jobs():
    # One polling job checks all plans every minute; per-plan intervals are respected in DB.
    if not scheduler.get_job('repeat-posts'):
        scheduler.add_job(scheduled_posts,IntervalTrigger(minutes=1),id='repeat-posts',replace_existing=True)

async def on_startup(app):
    init_db(); await refresh_jobs(); scheduler.start()
    if not BASE_URL: raise RuntimeError('RENDER_EXTERNAL_URL Render tomonidan berilishi kerak')
    await bot.set_webhook(f'{BASE_URL}{WEBHOOK_PATH}',secret_token=WEBHOOK_SECRET,drop_pending_updates=True)
    log.info('Webhook configured')
async def on_cleanup(app):
    if scheduler.running: scheduler.shutdown(wait=False)
    await bot.delete_webhook(); await bot.session.close()

async def health(request): return web.json_response({'status':'ok','service':'Anime World'})
async def webhook(request):
    if request.headers.get('X-Telegram-Bot-Api-Secret-Token') != WEBHOOK_SECRET:
        raise web.HTTPUnauthorized()
    data=await request.json()
    update=Update.model_validate(data,context={'bot':bot})
    await dp.feed_update(bot,update)
    return web.Response(text='ok')

app=web.Application()
app.router.add_get('/',health); app.router.add_get('/health',health); app.router.add_post(WEBHOOK_PATH,webhook)
app.on_startup.append(on_startup); app.on_cleanup.append(on_cleanup)

if __name__=='__main__':
    web.run_app(app,host='0.0.0.0',port=PORT)
