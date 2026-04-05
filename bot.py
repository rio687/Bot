import discord
from discord.ext import commands, tasks
import aiosqlite
import asyncio
import random
import time
import string
import re
from datetime import datetime, timedelta
import yt_dlp
from PIL import Image, ImageDraw, ImageFont
import io
import traceback
import aiohttp

# ========== KONFIGURASI ==========
# ========== KONFIGURASI ==========
import os

TOKEN = os.environ.get("TOKEN")
if TOKEN is None:
    print("❌ Token Discord tidak ditemukan. Set environment variable TOKEN.")
    exit(1)

GROQ_API_KEY = os.environ.get("GROQ_API_KEY")
if GROQ_API_KEY is None:
    print("❌ API key Groq tidak ditemukan. Set environment variable GROQ_API_KEY.")
    exit(1)

LOG_CHANNEL_ID = int(os.environ.get("LOG_CHANNEL_ID", 0))
STARBOARD_CHANNEL_ID = int(os.environ.get("STARBOARD_CHANNEL_ID", 0))
SUGGESTION_CHANNEL_ID = int(os.environ.get("SUGGESTION_CHANNEL_ID", 0))

OWNER_IDS = [int(id.strip()) for id in os.environ.get("OWNER_IDS", "").split(",") if id.strip()]
if not OWNER_IDS:
    print("❌ OWNER_IDS tidak ditemukan. Set environment variable OWNER_IDS (contoh: 123456789,987654321).")
    exit(1)

intents = discord.Intents.all()
bot = commands.Bot(command_prefix="!", intents=intents, help_command=None)

# ========== DATABASE PATHS ==========
LEVELING_DB = "leveling.db"
ECONOMY_DB = "economy.db"
GIVEAWAY_DB = "giveaway.db"
BIRTHDAY_DB = "birthdays.db"
SUGGESTION_DB = "suggestions.db"
WARN_DB = "warnings.db"
CONFIG_DB = "config.db"
INVENTORY_DB = "inventory.db"
CUSTOMCMD_DB = "customcmds.db"
CONTEST_DB = "contest.db"

# ========== GROQ AI ==========
async def groq_chat(prompt: str, temperature: float = 0.7) -> str:
    url = "https://api.groq.com/openai/v1/chat/completions"
    headers = {"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"}
    payload = {
        "model": "llama-3.1-8b-instant",
        "messages": [{"role": "user", "content": prompt}],
        "temperature": temperature,
        "max_tokens": 500
    }
    async with aiohttp.ClientSession() as session:
        async with session.post(url, headers=headers, json=payload) as resp:
            if resp.status == 200:
                data = await resp.json()
                return data["choices"][0]["message"]["content"]
            return None

# ========== LEVELING SYSTEM ==========
async def init_leveling_db():
    async with aiosqlite.connect(LEVELING_DB) as db:
        await db.execute('''
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER, guild_id INTEGER,
                xp INTEGER DEFAULT 0, level INTEGER DEFAULT 1,
                total_xp INTEGER DEFAULT 0,
                last_message_time REAL DEFAULT 0,
                voice_xp_time REAL DEFAULT 0,
                PRIMARY KEY (user_id, guild_id)
            )
        ''')
        await db.commit()

async def get_user(guild_id, user_id):
    async with aiosqlite.connect(LEVELING_DB) as db:
        async with db.execute('SELECT xp, level, total_xp, voice_xp_time FROM users WHERE guild_id = ? AND user_id = ?', (guild_id, user_id)) as cursor:
            row = await cursor.fetchone()
            if row:
                return {"xp": row[0], "level": row[1], "total_xp": row[2], "voice_xp_time": row[3]}
            return {"xp": 0, "level": 1, "total_xp": 0, "voice_xp_time": 0}

async def save_user(guild_id, user_id, xp, level, total_xp, voice_xp_time=0):
    async with aiosqlite.connect(LEVELING_DB) as db:
        await db.execute('''
            INSERT OR REPLACE INTO users (guild_id, user_id, xp, level, total_xp, voice_xp_time)
            VALUES (?, ?, ?, ?, ?, ?)
        ''', (guild_id, user_id, xp, level, total_xp, voice_xp_time))
        await db.commit()

async def update_last_message(user_id, guild_id, current_time):
    async with aiosqlite.connect(LEVELING_DB) as db:
        await db.execute('UPDATE users SET last_message_time = ? WHERE user_id = ? AND guild_id = ?', (current_time, user_id, guild_id))
        await db.commit()

async def get_last_message(user_id, guild_id):
    async with aiosqlite.connect(LEVELING_DB) as db:
        async with db.execute('SELECT last_message_time FROM users WHERE user_id = ? AND guild_id = ?', (user_id, guild_id)) as cursor:
            row = await cursor.fetchone()
            return row[0] if row else 0

async def update_voice_xp_time(user_id, guild_id, current_time):
    async with aiosqlite.connect(LEVELING_DB) as db:
        await db.execute('UPDATE users SET voice_xp_time = ? WHERE user_id = ? AND guild_id = ?', (current_time, user_id, guild_id))
        await db.commit()

# ========== ROLE REWARDS (BERBASIS DATABASE) ==========
async def init_role_rewards_db():
    async with aiosqlite.connect(CONFIG_DB) as db:
        await db.execute('''
            CREATE TABLE IF NOT EXISTS role_rewards (
                guild_id INTEGER,
                level INTEGER,
                role_name TEXT,
                PRIMARY KEY (guild_id, level)
            )
        ''')
        await db.commit()

async def get_role_reward(guild_id, level):
    async with aiosqlite.connect(CONFIG_DB) as db:
        async with db.execute('SELECT role_name FROM role_rewards WHERE guild_id = ? AND level = ?', (guild_id, level)) as cursor:
            row = await cursor.fetchone()
            return row[0] if row else None

async def set_role_reward(guild_id, level, role_name):
    async with aiosqlite.connect(CONFIG_DB) as db:
        await db.execute('''
            INSERT OR REPLACE INTO role_rewards (guild_id, level, role_name)
            VALUES (?, ?, ?)
        ''', (guild_id, level, role_name))
        await db.commit()

async def delete_role_reward(guild_id, level):
    async with aiosqlite.connect(CONFIG_DB) as db:
        await db.execute('DELETE FROM role_rewards WHERE guild_id = ? AND level = ?', (guild_id, level))
        await db.commit()

async def get_all_role_rewards(guild_id):
    async with aiosqlite.connect(CONFIG_DB) as db:
        async with db.execute('SELECT level, role_name FROM role_rewards WHERE guild_id = ? ORDER BY level ASC', (guild_id,)) as cursor:
            rows = await cursor.fetchall()
            return {level: role_name for level, role_name in rows}

async def check_role_reward(member, new_level):
    role_name = await get_role_reward(member.guild.id, new_level)
    if role_name:
        role = discord.utils.get(member.guild.roles, name=role_name)
        if not role:
            try:
                role = await member.guild.create_role(name=role_name)
            except:
                return
        await member.add_roles(role)

# ========== EKONOMI ==========
async def init_economy_db():
    async with aiosqlite.connect(ECONOMY_DB) as db:
        await db.execute('''
            CREATE TABLE IF NOT EXISTS ekonomi (
                user_id INTEGER, guild_id INTEGER,
                uang INTEGER DEFAULT 0,
                last_daily TEXT,
                daily_streak INTEGER DEFAULT 0,
                PRIMARY KEY (user_id, guild_id)
            )
        ''')
        await db.commit()

async def get_balance(user_id, guild_id):
    async with aiosqlite.connect(ECONOMY_DB) as db:
        async with db.execute('SELECT uang FROM ekonomi WHERE user_id = ? AND guild_id = ?', (user_id, guild_id)) as cursor:
            row = await cursor.fetchone()
            return row[0] if row else 0

async def update_balance(user_id, guild_id, amount):
    async with aiosqlite.connect(ECONOMY_DB) as db:
        await db.execute('''
            INSERT INTO ekonomi (user_id, guild_id, uang)
            VALUES (?, ?, ?)
            ON CONFLICT(user_id, guild_id) DO UPDATE SET uang = uang + ?
        ''', (user_id, guild_id, amount, amount))
        await db.commit()

async def get_last_daily(user_id, guild_id):
    async with aiosqlite.connect(ECONOMY_DB) as db:
        async with db.execute('SELECT last_daily, daily_streak FROM ekonomi WHERE user_id = ? AND guild_id = ?', (user_id, guild_id)) as cursor:
            row = await cursor.fetchone()
            return (row[0], row[1]) if row else (None, 0)

async def update_daily(user_id, guild_id, last_daily, streak):
    async with aiosqlite.connect(ECONOMY_DB) as db:
        await db.execute('UPDATE ekonomi SET last_daily = ?, daily_streak = ? WHERE user_id = ? AND guild_id = ?', (last_daily, streak, user_id, guild_id))
        await db.commit()

# ========== INVENTORY ==========
async def init_inventory_db():
    async with aiosqlite.connect(INVENTORY_DB) as db:
        await db.execute('''
            CREATE TABLE IF NOT EXISTS inventory (
                user_id INTEGER, guild_id INTEGER, item TEXT,
                PRIMARY KEY (user_id, guild_id, item)
            )
        ''')
        await db.commit()

async def add_item(user_id, guild_id, item):
    async with aiosqlite.connect(INVENTORY_DB) as db:
        await db.execute('INSERT OR IGNORE INTO inventory (user_id, guild_id, item) VALUES (?, ?, ?)', (user_id, guild_id, item))
        await db.commit()

async def get_inventory(user_id, guild_id):
    async with aiosqlite.connect(INVENTORY_DB) as db:
        async with db.execute('SELECT item FROM inventory WHERE user_id = ? AND guild_id = ?', (user_id, guild_id)) as cursor:
            rows = await cursor.fetchall()
            return [row[0] for row in rows]

# ========== GIVEAWAY ==========
async def init_giveaway_db():
    async with aiosqlite.connect(GIVEAWAY_DB) as db:
        await db.execute('''
            CREATE TABLE IF NOT EXISTS giveaways (
                message_id INTEGER PRIMARY KEY, channel_id INTEGER,
                prize TEXT, end_time REAL, host_id INTEGER,
                winner_count INTEGER, participants TEXT, ended INTEGER DEFAULT 0
            )
        ''')
        await db.commit()

async def save_giveaway(message_id, channel_id, prize, end_time, host_id, winner_count, participants):
    async with aiosqlite.connect(GIVEAWAY_DB) as db:
        await db.execute('''
            INSERT OR REPLACE INTO giveaways (message_id, channel_id, prize, end_time, host_id, winner_count, participants)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        ''', (message_id, channel_id, prize, end_time, host_id, winner_count, ','.join(map(str, participants))))
        await db.commit()

async def end_giveaway(message_id):
    async with aiosqlite.connect(GIVEAWAY_DB) as db:
        await db.execute('UPDATE giveaways SET ended = 1 WHERE message_id = ?', (message_id,))
        await db.commit()

# ========== BIRTHDAY ==========
async def init_birthday_db():
    async with aiosqlite.connect(BIRTHDAY_DB) as db:
        await db.execute('CREATE TABLE IF NOT EXISTS birthdays (user_id INTEGER PRIMARY KEY, date TEXT)')
        await db.commit()

async def set_birthday(user_id, date):
    async with aiosqlite.connect(BIRTHDAY_DB) as db:
        await db.execute('INSERT OR REPLACE INTO birthdays (user_id, date) VALUES (?, ?)', (user_id, date))
        await db.commit()

# ========== SUGGESTION ==========
async def init_suggestion_db():
    async with aiosqlite.connect(SUGGESTION_DB) as db:
        await db.execute('''
            CREATE TABLE IF NOT EXISTS suggestions (
                suggestion_id INTEGER PRIMARY KEY AUTOINCREMENT,
                message_id INTEGER, author_id INTEGER,
                content TEXT, status TEXT DEFAULT 'pending'
            )
        ''')
        await db.commit()

async def add_suggestion(message_id, author_id, content):
    async with aiosqlite.connect(SUGGESTION_DB) as db:
        await db.execute('INSERT INTO suggestions (message_id, author_id, content) VALUES (?, ?, ?)', (message_id, author_id, content))
        await db.commit()

# ========== WARN ==========
async def init_warn_db():
    async with aiosqlite.connect(WARN_DB) as db:
        await db.execute('''
            CREATE TABLE IF NOT EXISTS warnings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER, guild_id INTEGER,
                moderator_id INTEGER, reason TEXT, time REAL
            )
        ''')
        await db.commit()

async def add_warn(user_id, guild_id, moderator_id, reason):
    async with aiosqlite.connect(WARN_DB) as db:
        await db.execute('INSERT INTO warnings (user_id, guild_id, moderator_id, reason, time) VALUES (?, ?, ?, ?, ?)',
                         (user_id, guild_id, moderator_id, reason, time.time()))
        await db.commit()

async def get_warns(user_id, guild_id):
    async with aiosqlite.connect(WARN_DB) as db:
        async with db.execute('SELECT id, moderator_id, reason, time FROM warnings WHERE user_id = ? AND guild_id = ?', (user_id, guild_id)) as cursor:
            return await cursor.fetchall()

async def remove_warn(warn_id):
    async with aiosqlite.connect(WARN_DB) as db:
        await db.execute('DELETE FROM warnings WHERE id = ?', (warn_id,))

# ========== CONFIG ==========
async def init_config_db():
    async with aiosqlite.connect(CONFIG_DB) as db:
        await db.execute('CREATE TABLE IF NOT EXISTS config (guild_id INTEGER PRIMARY KEY, autorole INTEGER, welcome_channel INTEGER, leave_channel INTEGER, welcome_msg TEXT, leave_msg TEXT)')
        await init_role_rewards_db()
        await db.commit()

async def get_config(guild_id):
    async with aiosqlite.connect(CONFIG_DB) as db:
        async with db.execute('SELECT autorole, welcome_channel, leave_channel, welcome_msg, leave_msg FROM config WHERE guild_id = ?', (guild_id,)) as cursor:
            row = await cursor.fetchone()
            if row:
                return {"autorole": row[0], "welcome_channel": row[1], "leave_channel": row[2], "welcome_msg": row[3], "leave_msg": row[4]}
            return {"autorole": 0, "welcome_channel": 0, "leave_channel": 0, "welcome_msg": None, "leave_msg": None}

async def set_config(guild_id, autorole=None, welcome_channel=None, leave_channel=None, welcome_msg=None, leave_msg=None):
    async with aiosqlite.connect(CONFIG_DB) as db:
        await db.execute('''
            INSERT OR REPLACE INTO config (guild_id, autorole, welcome_channel, leave_channel, welcome_msg, leave_msg)
            VALUES (?, COALESCE(?, autorole), COALESCE(?, welcome_channel), COALESCE(?, leave_channel), COALESCE(?, welcome_msg), COALESCE(?, leave_msg))
        ''', (guild_id, autorole, welcome_channel, leave_channel, welcome_msg, leave_msg))
        await db.commit()

# ========== CUSTOM COMMANDS ==========
async def init_customcmd_db():
    async with aiosqlite.connect(CUSTOMCMD_DB) as db:
        await db.execute('''
            CREATE TABLE IF NOT EXISTS customcmds (
                guild_id INTEGER, command TEXT, response TEXT,
                PRIMARY KEY (guild_id, command)
            )
        ''')
        await db.commit()

async def add_custom_cmd(guild_id, cmd, resp):
    async with aiosqlite.connect(CUSTOMCMD_DB) as db:
        await db.execute('INSERT OR REPLACE INTO customcmds (guild_id, command, response) VALUES (?, ?, ?)', (guild_id, cmd, resp))
        await db.commit()

async def get_custom_cmd(guild_id, cmd):
    async with aiosqlite.connect(CUSTOMCMD_DB) as db:
        async with db.execute('SELECT response FROM customcmds WHERE guild_id = ? AND command = ?', (guild_id, cmd)) as cursor:
            row = await cursor.fetchone()
            return row[0] if row else None

async def del_custom_cmd(guild_id, cmd):
    async with aiosqlite.connect(CUSTOMCMD_DB) as db:
        await db.execute('DELETE FROM customcmds WHERE guild_id = ? AND command = ?', (guild_id, cmd))
        await db.commit()

async def get_all_custom_cmds(guild_id):
    async with aiosqlite.connect(CUSTOMCMD_DB) as db:
        async with db.execute('SELECT command FROM customcmds WHERE guild_id = ?', (guild_id,)) as cursor:
            rows = await cursor.fetchall()
            return [row[0] for row in rows]

# ========== LOMBA ==========
async def init_contest_db():
    async with aiosqlite.connect(CONTEST_DB) as db:
        await db.execute('''
            CREATE TABLE IF NOT EXISTS contests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER,
                channel_id INTEGER,
                name TEXT,
                end_time REAL,
                host_id INTEGER,
                winner_count INTEGER,
                entries TEXT,
                ended INTEGER DEFAULT 0
            )
        ''')
        await db.commit()

async def create_contest(guild_id, channel_id, name, end_time, host_id, winner_count):
    async with aiosqlite.connect(CONTEST_DB) as db:
        cursor = await db.execute('''
            INSERT INTO contests (guild_id, channel_id, name, end_time, host_id, winner_count, entries)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        ''', (guild_id, channel_id, name, end_time, host_id, winner_count, ''))
        await db.commit()
        return cursor.lastrowid

async def add_contest_entry(contest_id, user_id, message_id):
    async with aiosqlite.connect(CONTEST_DB) as db:
        await db.execute('''
            UPDATE contests SET entries = entries || ? WHERE id = ?
        ''', (f"{user_id}:{message_id},", contest_id))
        await db.commit()

async def get_contest(contest_id):
    async with aiosqlite.connect(CONTEST_DB) as db:
        async with db.execute('SELECT * FROM contests WHERE id = ?', (contest_id,)) as cursor:
            row = await cursor.fetchone()
            if row:
                return {
                    "id": row[0], "guild_id": row[1], "channel_id": row[2],
                    "name": row[3], "end_time": row[4], "host_id": row[5],
                    "winner_count": row[6], "entries": row[7].split(',') if row[7] else [],
                    "ended": row[8]
                }
            return None

async def end_contest(contest_id):
    async with aiosqlite.connect(CONTEST_DB) as db:
        await db.execute('UPDATE contests SET ended = 1 WHERE id = ?', (contest_id,))
        await db.commit()

# ========== MUSIC ==========
music_queues = {}
ffmpeg_options = {'options': '-vn', 'before_options': '-reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5'}

async def play_next(guild_id, voice_client, text_channel):
    if guild_id in music_queues and music_queues[guild_id]:
        url = music_queues[guild_id].pop(0)
        try:
            ydl_opts = {'format': 'bestaudio', 'quiet': True}
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(url, download=False)
                url2 = info['url']
            source = await discord.FFmpegOpusAudio.from_probe(url2, **ffmpeg_options)
            voice_client.play(source, after=lambda e: asyncio.run_coroutine_threadsafe(play_next(guild_id, voice_client, text_channel), bot.loop))
            await text_channel.send(f"🎵 Sekarang memutar: **{info['title']}**")
        except Exception as e:
            await text_channel.send(f"❌ Gagal memutar: {e}")
            await play_next(guild_id, voice_client, text_channel)

# ========== STARBOARD ==========
starboard_messages = {}

# ========== RAID ==========
join_records = {}
raid_mode = {}

# ========== JTC ==========
jtc_channels = {}

# ========== AUTO MOD ==========
INVITE_PATTERN = r"(discord\.gg/|discordapp\.com/invite/|discord\.com/invite/)"
FORBIDDEN_WORDS = ["bodoh", "tolol", "idiot", "memek", "kontol"]

# ========== SHOP ITEMS ==========
shop_items = {
    "vip": {"price": 5000, "role_name": "👑 VIP", "type": "role"},
    "booster": {"price": 10000, "role_name": "🚀 Booster", "type": "role"},
    "rainbow": {"price": 7500, "role_name": "🌈 Rainbow", "type": "role"},
    "muted": {"price": 2000, "role_name": "🤐 Muted", "type": "role"}
}

# ========== TASKS ==========
@tasks.loop(minutes=10)
async def voice_xp_loop():
    for guild in bot.guilds:
        for vc in guild.voice_channels:
            for member in vc.members:
                if member.bot:
                    continue
                data = await get_user(guild.id, member.id)
                current = time.time()
                if current - data["voice_xp_time"] >= 600:
                    xp_gain = random.randint(15, 30)
                    new_xp = data["xp"] + xp_gain
                    new_total = data["total_xp"] + xp_gain
                    new_level = data["level"]
                    if new_xp >= 100:
                        new_level += 1
                        new_xp = 0
                        try:
                            await member.send(f"🎤 Naik level ke {new_level} karena aktif di voice!")
                        except:
                            pass
                    await save_user(guild.id, member.id, new_xp, new_level, new_total, current)
                    await update_voice_xp_time(member.id, guild.id, current)

@tasks.loop(hours=24)
async def check_birthdays():
    today = datetime.now().strftime("%m-%d")
    async with aiosqlite.connect(BIRTHDAY_DB) as db:
        async with db.execute('SELECT user_id FROM birthdays WHERE substr(date, 6) = ?', (today,)) as cursor:
            rows = await cursor.fetchall()
    for (user_id,) in rows:
        user = bot.get_user(user_id)
        if user:
            try:
                await user.send(f"🎂 Selamat ulang tahun {user.name}! 🎉")
            except:
                pass

@tasks.loop(seconds=10)
async def check_giveaways():
    async with aiosqlite.connect(GIVEAWAY_DB) as db:
        async with db.execute('SELECT message_id, channel_id, prize, winner_count FROM giveaways WHERE ended = 0 AND end_time <= ?', (time.time(),)) as cursor:
            rows = await cursor.fetchall()
    for message_id, channel_id, prize, winner_count in rows:
        channel = bot.get_channel(channel_id)
        if channel:
            try:
                message = await channel.fetch_message(message_id)
                reaction = discord.utils.get(message.reactions, emoji="🎉")
                users = [u async for u in reaction.users() if not u.bot] if reaction else []
                if users:
                    winners = random.sample(users, min(winner_count, len(users)))
                    await channel.send(f"🎉 **GIVEAWAY ENDED** 🎉\nHadiah: {prize}\nPemenang: {', '.join(w.mention for w in winners)}\nSelamat!")
                else:
                    await channel.send("❌ Tidak ada peserta giveaway.")
                await end_giveaway(message_id)
            except:
                pass

@tasks.loop(seconds=30)
async def check_contests():
    async with aiosqlite.connect(CONTEST_DB) as db:
        async with db.execute('SELECT id, channel_id, name, winner_count, entries FROM contests WHERE ended = 0 AND end_time <= ?', (time.time(),)) as cursor:
            rows = await cursor.fetchall()
    for contest_id, channel_id, name, winner_count, entries_str in rows:
        channel = bot.get_channel(channel_id)
        if channel:
            entries = [e for e in entries_str.split(',') if e]
            if entries:
                winners = random.sample(entries, min(winner_count, len(entries)))
                winner_mentions = []
                for w in winners:
                    user_id = int(w.split(':')[0])
                    user = bot.get_user(user_id)
                    if user:
                        winner_mentions.append(user.mention)
                await channel.send(f"🎉 **LOMBA BERAKHIR** 🎉\nLomba: {name}\nPemenang: {', '.join(winner_mentions) if winner_mentions else 'Tidak ada'}\nSelamat!")
            else:
                await channel.send(f"❌ Lomba {name} berakhir tanpa peserta.")
            await end_contest(contest_id)

# ========== EVENTS ==========
@bot.event
async def on_ready():
    await init_leveling_db()
    await init_economy_db()
    await init_giveaway_db()
    await init_birthday_db()
    await init_suggestion_db()
    await init_warn_db()
    await init_config_db()
    await init_inventory_db()
    await init_customcmd_db()
    await init_contest_db()
    print(f"✅ Bot {bot.user} siap! Aktif di {len(bot.guilds)} server.")
    check_giveaways.start()
    check_birthdays.start()
    voice_xp_loop.start()
    check_contests.start()

@bot.event
async def on_voice_state_update(member, before, after):
    if after.channel and after.channel.name == "➕ Create VC":
        category = after.channel.category
        new_channel = await category.create_voice_channel(f"{member.display_name}'s VC")
        await member.move_to(new_channel)
        jtc_channels[new_channel.id] = member.id
    if before.channel and before.channel.id in jtc_channels:
        if len(before.channel.members) == 0:
            del jtc_channels[before.channel.id]
            await before.channel.delete()

@bot.event
async def on_member_join(member):
    guild = member.guild
    now = time.time()
    # RAID protection
    if guild.id not in join_records:
        join_records[guild.id] = []
    join_records[guild.id].append(now)
    join_records[guild.id] = [t for t in join_records[guild.id] if now - t <= 10]
    if len(join_records[guild.id]) >= 5 and not raid_mode.get(guild.id, False):
        raid_mode[guild.id] = True
        for channel in guild.channels:
            await channel.set_permissions(guild.default_role, send_messages=False, create_instant_invite=False)
        if guild.system_channel:
            await guild.system_channel.send("⚠️ **RAID DETEKSI!** Server di-lockdown. Admin akan segera menindaklanjuti.")
        await asyncio.sleep(300)
        raid_mode[guild.id] = False
        for channel in guild.channels:
            await channel.set_permissions(guild.default_role, send_messages=None, create_instant_invite=None)
        if guild.system_channel:
            await guild.system_channel.send("✅ Lockdown selesai. Server kembali normal.")
    # Verification
    code = ''.join(random.choices(string.ascii_uppercase + string.digits, k=6))
    verification_codes[member.id] = code
    try:
        await member.send(f"Selamat datang! Verifikasi dengan ketik `!verify {code}` di DM ini.")
    except:
        pass
    # Autorole
    config = await get_config(guild.id)
    if config["autorole"]:
        role = guild.get_role(config["autorole"])
        if role:
            try:
                await member.add_roles(role)
            except:
                pass
    # Welcome message
    welcome_channel = guild.get_channel(config["welcome_channel"]) if config["welcome_channel"] else None
    if welcome_channel and config["welcome_msg"]:
        msg = config["welcome_msg"].replace("{user}", member.mention).replace("{server}", guild.name)
        await welcome_channel.send(msg)
    # Logging
    if LOG_CHANNEL_ID:
        channel = bot.get_channel(LOG_CHANNEL_ID)
        if channel:
            await channel.send(f"✅ {member.mention} bergabung ke server.")

@bot.event
async def on_member_remove(member):
    config = await get_config(member.guild.id)
    leave_channel = member.guild.get_channel(config["leave_channel"]) if config["leave_channel"] else None
    if leave_channel and config["leave_msg"]:
        msg = config["leave_msg"].replace("{user}", member.display_name).replace("{server}", member.guild.name)
        await leave_channel.send(msg)
    if LOG_CHANNEL_ID:
        channel = bot.get_channel(LOG_CHANNEL_ID)
        if channel:
            await channel.send(f"❌ {member.display_name} keluar dari server.")

@bot.event
async def on_message(message):
    if message.author.bot:
        return
    # AutoMod
    if re.search(INVITE_PATTERN, message.content.lower()):
        await message.delete()
        await message.channel.send(f"{message.author.mention}, dilarang kirim invite server lain!", delete_after=5)
        return
    for word in FORBIDDEN_WORDS:
        if word in message.content.lower():
            await message.delete()
            await message.channel.send(f"{message.author.mention}, tidak boleh menggunakan kata kasar!", delete_after=5)
            return
    # Custom commands
    if message.content.startswith('!'):
        cmd = message.content[1:].split()[0].lower()
        resp = await get_custom_cmd(message.guild.id, cmd)
        if resp:
            await message.channel.send(resp)
            return
    # Leveling
    now = time.time()
    last_msg = await get_last_message(message.author.id, message.guild.id)
    if now - last_msg >= 10:
        data = await get_user(message.guild.id, message.author.id)
        xp = data["xp"] + random.randint(10, 20)
        level = data["level"]
        total_xp = data["total_xp"] + random.randint(10, 20)
        naik = False
        if xp >= 100:
            level += 1
            xp = 0
            naik = True
            msg = random.choice(LEVEL_UP_MESSAGES).format(mention=message.author.mention, level=level)
            await message.channel.send(msg)
            await check_role_reward(message.author, level)
        if level == 1 and data["xp"] == 0 and not naik:
            await check_role_reward(message.author, 1)
        await save_user(message.guild.id, message.author.id, xp, level, total_xp, data["voice_xp_time"])
        await update_last_message(message.author.id, message.guild.id, now)
    # Starboard
    if message.content and not message.author.bot:
        for reaction in message.reactions:
            if reaction.emoji == "⭐" and reaction.count >= 3 and message.id not in starboard_messages:
                starboard_channel = bot.get_channel(STARBOARD_CHANNEL_ID)
                if starboard_channel:
                    embed = discord.Embed(description=message.content, color=discord.Color.gold())
                    embed.set_author(name=message.author.display_name, icon_url=message.author.avatar.url)
                    embed.add_field(name="Source", value=f"[Jump]({message.jump_url})")
                    starboard_msg = await starboard_channel.send(embed=embed)
                    starboard_messages[message.id] = starboard_msg.id
                break
    await bot.process_commands(message)

@bot.event
async def on_message_edit(before, after):
    if LOG_CHANNEL_ID and not before.author.bot:
        channel = bot.get_channel(LOG_CHANNEL_ID)
        if channel:
            await channel.send(f"✏️ {before.author.mention} mengedit pesan di {before.channel.mention}\nSebelum: {before.content}\nSesudah: {after.content}")

@bot.event
async def on_guild_role_create(role):
    if LOG_CHANNEL_ID:
        channel = bot.get_channel(LOG_CHANNEL_ID)
        if channel:
            await channel.send(f"➕ Role {role.name} dibuat.")

@bot.event
async def on_guild_role_delete(role):
    if LOG_CHANNEL_ID:
        channel = bot.get_channel(LOG_CHANNEL_ID)
        if channel:
            await channel.send(f"➖ Role {role.name} dihapus.")

@bot.event
async def on_raw_reaction_add(payload):
    if payload.channel_id != SUGGESTION_CHANNEL_ID:
        return
    if payload.emoji.name not in ["✅", "❌"]:
        return
    guild = bot.get_guild(payload.guild_id)
    member = guild.get_member(payload.user_id)
    if not member.guild_permissions.administrator:
        return
    channel = bot.get_channel(payload.channel_id)
    message = await channel.fetch_message(payload.message_id)
    if payload.emoji.name == "✅":
        await message.reply("✅ Saran **disetujui** oleh admin.")
    else:
        await message.reply("❌ Saran **ditolak** oleh admin.")

# ========== COMMANDS ==========
# Global variables
verification_codes = {}
ticket_counter = {}
LEVEL_UP_MESSAGES = [
    "🎉 {mention} naik level ke {level}!",
    "✨ Selamat {mention}! Level {level}!",
    "🚀 {mention} semakin kuat! Level {level}!",
    "💪 {mention} naik level! Sekarang level {level}!"
]

# HELP
@bot.command()
async def help(ctx, command_name: str = None):
    if command_name:
        cmd = bot.get_command(command_name)
        if cmd:
            embed = discord.Embed(title=f"📖 Help: !{cmd.name}", description=cmd.help or "Tidak ada deskripsi.", color=discord.Color.blue())
            embed.add_field(name="Usage", value=f"!{cmd.name} {cmd.signature}" if cmd.signature else f"!{cmd.name}", inline=False)
            await ctx.send(embed=embed)
        else:
            resp = await get_custom_cmd(ctx.guild.id, command_name)
            if resp:
                embed = discord.Embed(title=f"📖 Custom Command: !{command_name}", description=resp, color=discord.Color.green())
                await ctx.send(embed=embed)
            else:
                await ctx.send("❌ Perintah tidak ditemukan.")
        return
    embed = discord.Embed(title="📖 Daftar Perintah", description="Gunakan `!help <command>` untuk detail.\nAdmin bisa tambah command sendiri dengan `!addcmd`.", color=discord.Color.blue())
    categories = {
        "🎮 Leveling & Economy": ["level", "rank", "leaderboard", "dompet", "kerja", "daily", "coinflip", "transfer", "rich"],
        "🛡️ Moderasi": ["kick", "ban", "unban", "clear", "timeout", "unmute", "slowmode", "lock", "unlock", "warn", "warnlist", "warnremove", "banlist"],
        "🎉 Fun & Utility": ["hug", "guess", "userinfo", "serverinfo", "avatar", "poll", "suggest", "ticket", "close", "announce", "set_birthday", "verify"],
        "🎵 Music": ["play", "skip", "stop"],
        "🤖 AI & Image": ["ai", "besti", "curhat", "ngobrol", "buatpengumuman", "meme", "gay", "wasted"],
        "⚙️ Role Management": ["role", "createrole", "deleterole", "editrole"],
        "🛒 Shop & Economy": ["shop", "beli", "inventory"],
        "🎨 Lomba": ["buatlomba", "ikutlomba"],
        "🔧 Admin & Owner": ["addcmd", "delcmd", "listcmd", "add_coin", "reset_leveling", "setautorole", "setwelcome", "setleave", "say", "dm", "massdm", "sendwebhook", "shutdown", "eval", "reload", "set_xp", "set_level", "add_role_reward", "remove_role_reward", "list_role_rewards", "rename"],
        "🎁 Giveaway": ["giveaway"]
    }
    for cat, cmds in categories.items():
        embed.add_field(name=cat, value=", ".join(f"`!{c}`" for c in cmds), inline=False)
    await ctx.send(embed=embed)

# LEVELING
@bot.command(aliases=['rank'])
async def level(ctx, member: discord.Member = None):
    member = member or ctx.author
    data = await get_user(ctx.guild.id, member.id)
    xp, level, total_xp = data["xp"], data["level"], data["total_xp"]
    xp_needed = 100 - xp
    persen = int((xp / 100) * 10)
    bar = "█" * persen + "░" * (10 - persen)
    async with aiosqlite.connect(LEVELING_DB) as db:
        async with db.execute('SELECT COUNT(*) FROM users WHERE guild_id = ? AND (level > ? OR (level = ? AND xp > ?))', (ctx.guild.id, level, level, xp)) as cursor:
            rank = (await cursor.fetchone())[0] + 1
    embed = discord.Embed(title="📊 RANK CARD", description=f"**{member.name}**", color=member.color)
    embed.set_thumbnail(url=member.avatar.url if member.avatar else member.default_avatar.url)
    embed.add_field(name="Level", value=f"**{level}**", inline=True)
    embed.add_field(name="Peringkat", value=f"**#{rank}**", inline=True)
    embed.add_field(name="Total XP", value=f"**{total_xp}**", inline=False)
    embed.add_field(name="XP saat ini", value=f"**{xp}/100**", inline=True)
    embed.add_field(name="XP ke next", value=f"**{xp_needed}**", inline=True)
    embed.add_field(name="Progress", value=f"`{bar}`", inline=False)
    await ctx.send(embed=embed)

@bot.command()
async def leaderboard(ctx):
    async with aiosqlite.connect(LEVELING_DB) as db:
        async with db.execute('SELECT user_id, level, total_xp FROM users WHERE guild_id = ? ORDER BY level DESC, total_xp DESC LIMIT 10', (ctx.guild.id,)) as cursor:
            rows = await cursor.fetchall()
    if rows:
        embed = discord.Embed(title="🏆 LEADERBOARD", color=discord.Color.gold())
        for i, (uid, lvl, ttl) in enumerate(rows, 1):
            m = ctx.guild.get_member(uid)
            name = m.display_name if m else f"User {uid}"
            medal = "🥇" if i==1 else "🥈" if i==2 else "🥉" if i==3 else "📌"
            embed.add_field(name=f"{medal} {i}. {name}", value=f"Level {lvl} | Total XP: {ttl}", inline=False)
        await ctx.send(embed=embed)
    else:
        await ctx.send("Belum ada data.")

# EKONOMI
@bot.command()
async def dompet(ctx, member: discord.Member = None):
    member = member or ctx.author
    saldo = await get_balance(member.id, ctx.guild.id)
    await ctx.send(f"💰 {member.mention} memiliki **{saldo}** koin.")

@bot.command()
async def kerja(ctx):
    dapat = random.randint(50, 200)
    await update_balance(ctx.author.id, ctx.guild.id, dapat)
    await ctx.send(f"💼 {ctx.author.mention} bekerja dan mendapat **{dapat}** koin!")

@bot.command()
async def daily(ctx):
    today = datetime.now().strftime("%Y-%m-%d")
    last, streak = await get_last_daily(ctx.author.id, ctx.guild.id)
    if last == today:
        await ctx.send("⏰ Kamu sudah ambil daily reward hari ini! Coba lagi besok.")
        return
    if last and (datetime.now() - datetime.strptime(last, "%Y-%m-%d")).days == 1:
        streak += 1
    else:
        streak = 1
    bonus = min(200 + streak * 50, 1000)
    await update_balance(ctx.author.id, ctx.guild.id, bonus)
    await update_daily(ctx.author.id, ctx.guild.id, today, streak)
    await ctx.send(f"🎁 {ctx.author.mention} mendapat **{bonus}** koin! Streak: {streak} hari.")

@bot.command()
async def coinflip(ctx, taruhan: int, pilihan: str = None):
    if pilihan is None:
        await ctx.send("❌ Format: `!coinflip <jumlah> head/tail`\nContoh: `!coinflip 100 head`")
        return
    pilihan = pilihan.lower()
    if pilihan not in ["head", "tail", "kepala", "ekor"]:
        await ctx.send("❌ Pilih 'head' vagy 'tail' (atau 'kepala'/'ekor').")
        return
    saldo = await get_balance(ctx.author.id, ctx.guild.id)
    if taruhan <= 0 or taruhan > saldo:
        await ctx.send(f"❌ Taruhan tidak valid atau saldo tidak cukup (punya {saldo} koin).")
        return
    if pilihan in ["kepala"]:
        pilihan = "head"
    elif pilihan in ["ekor"]:
        pilihan = "tail"
    hasil = random.choice(["head", "tail"])
    if pilihan == hasil:
        await update_balance(ctx.author.id, ctx.guild.id, taruhan)
        await ctx.send(f"🪙 Melempar koin... **{hasil.upper()}**! Kamu menang! +{taruhan} koin.")
    else:
        await update_balance(ctx.author.id, ctx.guild.id, -taruhan)
        await ctx.send(f"🪙 Melempar koin... **{hasil.upper()}**! Kamu kalah! -{taruhan} koin.")

@bot.command()
async def transfer(ctx, member: discord.Member, jumlah: int):
    if jumlah <= 0:
        await ctx.send("Jumlah harus positif.")
        return
    saldo = await get_balance(ctx.author.id, ctx.guild.id)
    if jumlah > saldo:
        await ctx.send("Saldo tidak cukup.")
        return
    await update_balance(ctx.author.id, ctx.guild.id, -jumlah)
    await update_balance(member.id, ctx.guild.id, jumlah)
    await ctx.send(f"✅ {ctx.author.mention} mentransfer **{jumlah}** koin ke {member.mention}.")

@bot.command()
async def rich(ctx):
    async with aiosqlite.connect(ECONOMY_DB) as db:
        async with db.execute('SELECT user_id, uang FROM ekonomi WHERE guild_id = ? ORDER BY uang DESC LIMIT 10', (ctx.guild.id,)) as cursor:
            rows = await cursor.fetchall()
    if rows:
        embed = discord.Embed(title="💰 RICH LEADERBOARD", color=discord.Color.gold())
        for i, (uid, uang) in enumerate(rows, 1):
            m = ctx.guild.get_member(uid)
            name = m.display_name if m else f"User {uid}"
            medal = "🥇" if i==1 else "🥈" if i==2 else "🥉" if i==3 else "📌"
            embed.add_field(name=f"{medal} {i}. {name}", value=f"{uang} koin", inline=False)
        await ctx.send(embed=embed)
    else:
        await ctx.send("Belum ada data.")

# MODERASI
@bot.command()
@commands.has_permissions(kick_members=True)
async def kick(ctx, member: discord.Member, *, alasan="Tidak ada alasan"):
    await member.kick(reason=alasan)
    await ctx.send(f"👢 {member.mention} ditendang. Alasan: {alasan}")

@bot.command()
@commands.has_permissions(ban_members=True)
async def ban(ctx, member: discord.User, *, alasan="Tidak ada alasan"):
    await ctx.guild.ban(member, reason=alasan)
    await ctx.send(f"🔨 {member.mention} diblokir. Alasan: {alasan}")

@bot.command()
@commands.has_permissions(ban_members=True)
async def unban(ctx, user_id: int):
    user = await bot.fetch_user(user_id)
    if user:
        await ctx.guild.unban(user)
        await ctx.send(f"✅ {user.mention} telah diunban.")
    else:
        await ctx.send("❌ User tidak ditemukan.")

@bot.command()
@commands.has_permissions(ban_members=True)
async def banlist(ctx):
    bans = [entry async for entry in ctx.guild.bans()]
    if bans:
        embed = discord.Embed(title="🚫 Banned Users", color=discord.Color.red())
        for entry in bans[:10]:
            embed.add_field(name=entry.user.name, value=f"ID: {entry.user.id}\nReason: {entry.reason or 'No reason'}", inline=False)
        await ctx.send(embed=embed)
    else:
        await ctx.send("Tidak ada user yang diban.")

@bot.command()
@commands.has_permissions(manage_messages=True)
async def clear(ctx, jumlah: int):
    if jumlah < 1:
        await ctx.send("Jumlah harus >0.")
        return
    await ctx.channel.purge(limit=jumlah+1)
    await ctx.send(f"🗑️ {jumlah} pesan dihapus.", delete_after=3)

@bot.command()
@commands.has_permissions(moderate_members=True)
async def timeout(ctx, member: discord.Member, duration: int, *, reason="Tidak ada alasan"):
    until = discord.utils.utcnow() + timedelta(minutes=duration)
    await member.timeout(until, reason=reason)
    await ctx.send(f"⏰ {member.mention} di-timeout selama {duration} menit. Alasan: {reason}")

@bot.command()
@commands.has_permissions(moderate_members=True)
async def unmute(ctx, member: discord.Member):
    await member.timeout(None)
    await ctx.send(f"🔊 {member.mention} tidak lagi di-timeout.")

@bot.command()
@commands.has_permissions(manage_messages=True)
async def slowmode(ctx, seconds: int):
    await ctx.channel.edit(slowmode_delay=seconds)
    await ctx.send(f"🐢 Slowmode channel diatur ke {seconds} detik.")

@bot.command()
@commands.has_permissions(manage_channels=True)
async def lock(ctx, channel: discord.TextChannel = None):
    channel = channel or ctx.channel
    await channel.set_permissions(ctx.guild.default_role, send_messages=False)
    await ctx.send(f"🔒 Channel {channel.mention} dikunci.")

@bot.command()
@commands.has_permissions(manage_channels=True)
async def unlock(ctx, channel: discord.TextChannel = None):
    channel = channel or ctx.channel
    await channel.set_permissions(ctx.guild.default_role, send_messages=None)
    await ctx.send(f"🔓 Channel {channel.mention} dibuka.")

@bot.command()
@commands.has_permissions(kick_members=True)
async def warn(ctx, member: discord.Member, *, reason: str):
    await add_warn(member.id, ctx.guild.id, ctx.author.id, reason)
    await ctx.send(f"⚠️ {member.mention} mendapat peringatan. Alasan: {reason}")

@bot.command()
async def warnlist(ctx, member: discord.Member):
    warns = await get_warns(member.id, ctx.guild.id)
    if warns:
        embed = discord.Embed(title=f"⚠️ Warnings for {member.display_name}", color=discord.Color.orange())
        for idx, (wid, mod_id, reason, t) in enumerate(warns[:10], 1):
            mod = ctx.guild.get_member(mod_id)
            mod_name = mod.display_name if mod else "Unknown"
            time_str = datetime.fromtimestamp(t).strftime("%Y-%m-%d %H:%M:%S")
            embed.add_field(name=f"Warning #{wid}", value=f"Moderator: {mod_name}\nReason: {reason}\nTime: {time_str}", inline=False)
        await ctx.send(embed=embed)
    else:
        await ctx.send(f"{member.mention} tidak memiliki peringatan.")

@bot.command()
@commands.has_permissions(kick_members=True)
async def warnremove(ctx, warn_id: int):
    await remove_warn(warn_id)
    await ctx.send(f"✅ Peringatan ID {warn_id} dihapus.")

# GIVEAWAY
@bot.command()
@commands.has_permissions(administrator=True)
async def giveaway(ctx, durasi: int, channel: discord.TextChannel, winner_count: int, *, prize: str):
    end_time = time.time() + durasi * 60
    embed = discord.Embed(title="🎉 GIVEAWAY 🎉", description=f"Hadiah: **{prize}**\nHost: {ctx.author.mention}\nPemenang: {winner_count}\nBerakhir dalam {durasi} menit", color=discord.Color.green())
    message = await channel.send(embed=embed)
    await message.add_reaction("🎉")
    await save_giveaway(message.id, channel.id, prize, end_time, ctx.author.id, winner_count, [])

# AI
@bot.command()
async def ai(ctx, *, pertanyaan: str):
    async with ctx.typing():
        jawaban = await groq_chat(pertanyaan)
    if jawaban:
        await ctx.send(jawaban[:2000])
    else:
        await ctx.send("❌ AI sedang sibuk, coba lagi nanti.")

@bot.command(aliases=['curhat', 'ngobrol', 'bestie'])
async def besti(ctx, *, pesan: str):
    prompt = f"""Kamu adalah Besti, sahabat curhat yang baik, pengertian, dan selalu mendukung. 
Kamu berbicara dengan bahasa Indonesia sehari-hari yang santai, hangat, dan penuh empati. 
Jawablah pesan berikut dengan ramah, beri saran jika diminta, atau hanya mendengarkan.

Pesan dari temanmu: {pesan}

Jawaban Besti:"""
    async with ctx.typing():
        jawaban = await groq_chat(prompt, temperature=1.0)
    if jawaban:
        await ctx.send(jawaban[:2000])
    else:
        await ctx.send("❌ Besti lagi sibuk, coba lagi nanti.")

@bot.command()
async def buatpengumuman(ctx, *, topik: str):
    prompt = f"Buatlah teks pengumuman yang menarik dan profesional untuk Discord tentang: {topik}. Panjang sekitar 3-5 kalimat, bahasa Indonesia."
    async with ctx.typing():
        jawaban = await groq_chat(prompt, temperature=0.8)
    if jawaban:
        await ctx.send(f"📢 **Pengumuman**\n{jawaban}")
    else:
        await ctx.send("❌ Gagal membuat pengumuman.")

# ========== MUSIC (DENGAN DUKUNGAN JUDUL LAGU) ==========
@bot.command()
async def play(ctx, *, query: str):
    if not ctx.author.voice:
        await ctx.send("❌ Kamu harus join voice channel dulu!")
        return
    vc = ctx.author.voice.channel
    if ctx.voice_client is None:
        await vc.connect()
    elif ctx.voice_client.channel != vc:
        await ctx.voice_client.move_to(vc)
    gid = ctx.guild.id
    
    # Cek apakah query adalah URL atau judul
    if not query.startswith(('http://', 'https://')):
        # Lakukan pencarian dengan ytsearch
        search_query = f"ytsearch1:{query}"
        try:
            ydl_opts = {'format': 'bestaudio', 'quiet': True, 'noplaylist': True}
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(search_query, download=False)
                if 'entries' in info:
                    info = info['entries'][0]
                url = info['webpage_url']
                title = info.get('title', 'Unknown')
                await ctx.send(f"🔎 Mencari: **{query}** -> **{title}**")
        except Exception as e:
            await ctx.send(f"❌ Gagal mencari lagu: {e}")
            return
    else:
        url = query
        title = url  # sementara, nanti play_next akan menampilkan judul sebenarnya
    
    if gid not in music_queues:
        music_queues[gid] = []
    music_queues[gid].append(url)
    if not ctx.voice_client.is_playing():
        await play_next(gid, ctx.voice_client, ctx.channel)
    else:
        await ctx.send(f"🎵 Ditambahkan ke antrian: {title}")

@bot.command()
async def skip(ctx):
    if ctx.voice_client and ctx.voice_client.is_playing():
        ctx.voice_client.stop()
        await ctx.send("⏭️ Melewati lagu.")
    else:
        await ctx.send("Tidak ada lagu yang diputar.")

@bot.command()
async def stop(ctx):
    if ctx.voice_client:
        await ctx.voice_client.disconnect()
        if ctx.guild.id in music_queues:
            music_queues[ctx.guild.id].clear()
        await ctx.send("🛑 Bot berhenti dan keluar dari voice.")

# FUN
@bot.command()
async def hug(ctx, member: discord.Member):
    gif = random.choice(["https://media1.tenor.com/m/-B7V9RkoIwIAAAAC/anime-hug.gif", "https://media.tenor.com/YGmR7R3m9CkAAAAi/hug.gif"])
    await ctx.send(f"{ctx.author.mention} memeluk {member.mention} 🤗\n{gif}")

@bot.command()
async def guess(ctx, angka: int = None):
    if not angka:
        await ctx.send("Gunakan: `!guess <angka>` (1-100)")
        return
    if not hasattr(ctx, 'guess_number'):
        ctx.guess_number = random.randint(1, 100)
        ctx.guess_attempts = 0
    ctx.guess_attempts += 1
    if angka < ctx.guess_number:
        await ctx.send("❌ Terlalu kecil!")
    elif angka > ctx.guess_number:
        await ctx.send("❌ Terlalu besar!")
    else:
        await ctx.send(f"🎉 Benar! Setelah {ctx.guess_attempts} percobaan.")
        del ctx.guess_number
        del ctx.guess_attempts

@bot.command()
async def userinfo(ctx, member: discord.Member = None):
    member = member or ctx.author
    embed = discord.Embed(title=f"ℹ️ Info {member.name}", color=member.color)
    embed.set_thumbnail(url=member.avatar.url if member.avatar else member.default_avatar.url)
    embed.add_field(name="ID", value=member.id, inline=True)
    embed.add_field(name="Akun dibuat", value=member.created_at.strftime("%Y-%m-%d %H:%M:%S"), inline=True)
    embed.add_field(name="Bergabung", value=member.joined_at.strftime("%Y-%m-%d %H:%M:%S"), inline=True)
    await ctx.send(embed=embed)

@bot.command()
async def serverinfo(ctx):
    g = ctx.guild
    embed = discord.Embed(title=g.name, description=g.description, color=discord.Color.blue())
    if g.icon:
        embed.set_thumbnail(url=g.icon.url)
    embed.add_field(name="Owner", value=g.owner.mention, inline=True)
    embed.add_field(name="Member", value=g.member_count, inline=True)
    embed.add_field(name="Channels", value=len(g.channels), inline=True)
    embed.add_field(name="Roles", value=len(g.roles), inline=True)
    embed.add_field(name="Boosts", value=g.premium_subscription_count or 0, inline=True)
    await ctx.send(embed=embed)

@bot.command()
async def avatar(ctx, member: discord.Member = None):
    member = member or ctx.author
    embed = discord.Embed(title=f"Avatar {member.name}", color=member.color)
    embed.set_image(url=member.avatar.url if member.avatar else member.default_avatar.url)
    await ctx.send(embed=embed)

@bot.command()
async def ping(ctx):
    """Cek respon bot."""
    await ctx.send("Pong!")

# IMAGE
@bot.command()
async def meme(ctx, *, teks: str = None):
    if not teks:
        await ctx.send("Gunakan: `!meme teks_atas|teks_bawah`")
        return
    parts = teks.split('|')
    top = parts[0] if len(parts) > 0 else ""
    bottom = parts[1] if len(parts) > 1 else ""
    img = Image.new('RGB', (800, 600), color=(255,255,255))
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("arial.ttf", 40)
    except:
        font = ImageFont.load_default()
    draw.text((400, 50), top, fill=(0,0,0), anchor="mt", font=font)
    draw.text((400, 550), bottom, fill=(0,0,0), anchor="mb", font=font)
    with io.BytesIO() as img_bytes:
        img.save(img_bytes, 'PNG')
        img_bytes.seek(0)
        await ctx.send(file=discord.File(fp=img_bytes, filename='meme.png'))

@bot.command()
async def gay(ctx, member: discord.Member = None):
    member = member or ctx.author
    await ctx.send(f"🏳️‍🌈 {member.mention} 100% gay! (candaan ya)")

@bot.command()
async def wasted(ctx, member: discord.Member = None):
    member = member or ctx.author
    await ctx.send(f"💀 {member.mention} WASTED! 💀")

# CUSTOM COMMANDS
@bot.command()
@commands.has_permissions(administrator=True)
async def addcmd(ctx, name: str, *, response: str):
    await add_custom_cmd(ctx.guild.id, name.lower(), response)
    await ctx.send(f"✅ Command `!{name}` ditambahkan.")

@bot.command()
@commands.has_permissions(administrator=True)
async def delcmd(ctx, name: str):
    await del_custom_cmd(ctx.guild.id, name.lower())
    await ctx.send(f"✅ Command `!{name}` dihapus (jika ada).")

@bot.command()
async def listcmd(ctx):
    cmds = await get_all_custom_cmds(ctx.guild.id)
    if cmds:
        await ctx.send(f"📋 Custom commands: {', '.join(f'`!{c}`' for c in cmds)}")
    else:
        await ctx.send("📋 Belum ada custom command. Tambah dengan `!addcmd`.")

# SUGGESTION
@bot.command()
async def suggest(ctx, *, suggestion: str):
    channel = bot.get_channel(SUGGESTION_CHANNEL_ID)
    if not channel:
        await ctx.send("❌ Channel saran belum dikonfigurasi.")
        return
    embed = discord.Embed(title="💡 Saran Baru", description=suggestion, color=discord.Color.blue())
    embed.set_author(name=ctx.author.display_name, icon_url=ctx.author.avatar.url)
    embed.set_footer(text="Reaksi ✅ untuk setuju, ❌ untuk tolak.")
    msg = await channel.send(embed=embed)
    await msg.add_reaction("✅")
    await msg.add_reaction("❌")
    await add_suggestion(msg.id, ctx.author.id, suggestion)
    await ctx.send("✅ Saran telah dikirim!")

# ANNOUNCE
@bot.command()
@commands.has_permissions(administrator=True)
async def announce(ctx, channel: discord.TextChannel, *, message: str):
    await channel.send(f"📢 **PENGUMUMAN**\n{message}")
    await ctx.send("✅ Pengumuman telah dikirim.")

@bot.command()
@commands.has_permissions(administrator=True)
async def say(ctx, channel: discord.TextChannel, *, message: str):
    await channel.send(message)
    await ctx.send(f"✅ Pesan dikirim ke {channel.mention}")

# DM
@bot.command()
@commands.is_owner()
async def dm(ctx, user: discord.User, *, message: str):
    try:
        await user.send(message)
        await ctx.send(f"✅ Pesan terkirim ke {user.mention}")
    except:
        await ctx.send("❌ Gagal mengirim DM.")

@bot.command()
@commands.is_owner()
async def massdm(ctx, role: discord.Role, *, message: str):
    success = 0
    fail = 0
    for member in role.members:
        try:
            await member.send(message)
            success += 1
            await asyncio.sleep(0.5)
        except:
            fail += 1
    await ctx.send(f"✅ DM terkirim ke {success} member, gagal {fail}.")

# WEBHOOK
@bot.command()
@commands.has_permissions(administrator=True)
async def sendwebhook(ctx, channel: discord.TextChannel, *, message: str):
    webhook = await channel.create_webhook(name="BotWebhook")
    await webhook.send(message, username=ctx.author.display_name, avatar_url=ctx.author.avatar.url)
    await webhook.delete()
    await ctx.send(f"✅ Pesan terkirim ke {channel.mention} melalui webhook.")

# VERIFICATION
@bot.command()
async def verify(ctx, code: str):
    if verification_codes.get(ctx.author.id) == code:
        role = discord.utils.get(ctx.guild.roles, name="Member")
        if role:
            await ctx.author.add_roles(role)
            await ctx.send("✅ Verifikasi berhasil!")
            del verification_codes[ctx.author.id]
        else:
            await ctx.send("❌ Role 'Member' tidak ditemukan.")
    else:
        await ctx.send("❌ Kode salah!")

# TICKET
@bot.command()
@commands.has_permissions(manage_channels=True)
async def ticket(ctx):
    guild = ctx.guild
    category = discord.utils.get(guild.categories, name="SUPPORT TICKETS")
    if not category:
        category = await guild.create_category("SUPPORT TICKETS")
    num = ticket_counter.get(guild.id, 0) + 1
    ticket_counter[guild.id] = num
    chan_name = f"ticket-{num}"
    overwrites = {guild.default_role: discord.PermissionOverwrite(read_messages=False), ctx.author: discord.PermissionOverwrite(read_messages=True, send_messages=True)}
    channel = await guild.create_text_channel(chan_name, category=category, overwrites=overwrites)
    await channel.send(f"{ctx.author.mention}, tiketmu telah dibuat. Gunakan `!close` untuk menutup.")

@bot.command()
async def close(ctx):
    if "ticket-" in ctx.channel.name:
        await ctx.channel.send("Tiket akan ditutup dalam 5 detik...")
        await asyncio.sleep(5)
        await ctx.channel.delete()

# POLL
@bot.command()
async def poll(ctx, *, q_and_opts: str):
    parts = q_and_opts.split('|')
    if len(parts) < 3:
        await ctx.send("Format: `!poll Pertanyaan|Opsi1|Opsi2|...` (min 2 opsi, max 9)")
        return
    question = parts[0]
    options = parts[1:]
    if len(options) > 9:
        await ctx.send("Maksimal 9 opsi.")
        return
    embed = discord.Embed(title=f"📊 POLL: {question}", color=discord.Color.blue())
    desc = ""
    for i, opt in enumerate(options):
        desc += f"{i+1}. {opt}\n"
    embed.description = desc
    msg = await ctx.send(embed=embed)
    for i in range(len(options)):
        await msg.add_reaction(f"{i+1}\u20e3")

# ROLE MANAGEMENT
@bot.command()
@commands.has_permissions(manage_roles=True)
async def role(ctx, member: discord.Member, role: discord.Role, action: str = "add"):
    if action.lower() == "add":
        await member.add_roles(role, reason=f"Role given by {ctx.author}")
        await ctx.send(f"✅ Role {role.mention} diberikan ke {member.mention}.")
    elif action.lower() == "remove":
        await member.remove_roles(role, reason=f"Role removed by {ctx.author}")
        await ctx.send(f"✅ Role {role.mention} dihapus dari {member.mention}.")
    else:
        await ctx.send("❌ Action harus 'add' atau 'remove'.")

@bot.command()
@commands.has_permissions(manage_roles=True)
async def createrole(ctx, name: str, color: str = "random"):
    cmap = {"merah": discord.Colour.red(), "biru": discord.Colour.blue(), "hijau": discord.Colour.green(),
            "kuning": discord.Colour.yellow(), "ungu": discord.Colour.purple(), "oren": discord.Colour.orange(),
            "pink": discord.Colour.pink(), "random": discord.Colour.random()}
    colour = cmap.get(color.lower(), discord.Colour.random())
    try:
        role = await ctx.guild.create_role(name=name, colour=colour)
        await ctx.send(f"✅ Role {role.mention} berhasil dibuat.")
    except Exception as e:
        await ctx.send(f"❌ Error: {e}")

@bot.command()
@commands.has_permissions(manage_roles=True)
async def deleterole(ctx, role: discord.Role):
    await role.delete()
    await ctx.send(f"✅ Role {role.name} dihapus.")

@bot.command()
@commands.has_permissions(manage_roles=True)
async def editrole(ctx, role: discord.Role, name: str = None, color: str = None):
    if name:
        await role.edit(name=name)
    if color:
        cmap = {"merah": discord.Colour.red(), "biru": discord.Colour.blue(), "hijau": discord.Colour.green(),
                "kuning": discord.Colour.yellow(), "ungu": discord.Colour.purple(), "oren": discord.Colour.orange(),
                "pink": discord.Colour.pink()}
        if color.lower() in cmap:
            await role.edit(colour=cmap[color.lower()])
    await ctx.send(f"✅ Role {role.mention} telah diupdate.")

# CHANNEL & CATEGORY
@bot.command()
@commands.has_permissions(manage_channels=True)
async def buatchannel(ctx, category: discord.CategoryChannel, name: str, channel_type: str = "text"):
    if channel_type.lower() == "text":
        await category.create_text_channel(name)
    elif channel_type.lower() == "voice":
        await category.create_voice_channel(name)
    else:
        await ctx.send("Tipe channel harus 'text' atau 'voice'")
        return
    await ctx.send(f"✅ Channel {name} berhasil dibuat dalam kategori {category.name}.")

@bot.command()
@commands.has_permissions(manage_channels=True)
async def buatkategori(ctx, name: str):
    await ctx.guild.create_category(name)
    await ctx.send(f"✅ Kategori {name} berhasil dibuat.")

@bot.command()
@commands.has_permissions(manage_channels=True)
async def hapuschannel(ctx, channel: discord.TextChannel):
    await channel.delete()
    await ctx.send(f"✅ Channel {channel.name} dihapus.")

@bot.command()
@commands.has_permissions(manage_channels=True)
async def hapuskategori(ctx, category: discord.CategoryChannel):
    await category.delete()
    await ctx.send(f"✅ Kategori {category.name} dihapus.")

@bot.command()
@commands.has_permissions(manage_channels=True)
async def rename(ctx, channel: discord.abc.GuildChannel, *, new_name: str):
    """Ganti nama channel (text/voice/kategori). Contoh: !rename #general nama-baru"""
    old_name = channel.name
    try:
        await channel.edit(name=new_name)
        await ctx.send(f"✅ Channel `{old_name}` berhasil diubah menjadi **{new_name}**.")
    except discord.Forbidden:
        await ctx.send("❌ Bot tidak punya izin Manage Channels.")
    except Exception as e:
        await ctx.send(f"❌ Error: {e}")

# VOICE
@bot.command()
@commands.has_permissions(move_members=True)
async def voicekick(ctx, member: discord.Member):
    if member.voice and member.voice.channel:
        await member.move_to(None)
        await ctx.send(f"🔊 {member.mention} dikeluarkan dari voice.")
    else:
        await ctx.send("❌ Member tidak berada di voice channel.")

@bot.command()
@commands.has_permissions(move_members=True)
async def voicemove(ctx, member: discord.Member, channel: discord.VoiceChannel):
    if member.voice and member.voice.channel:
        await member.move_to(channel)
        await ctx.send(f"🔊 {member.mention} dipindahkan ke {channel.mention}.")
    else:
        await ctx.send("❌ Member tidak berada di voice channel.")

@bot.command()
@commands.has_permissions(move_members=True)
async def voicedisconnect(ctx, channel: discord.VoiceChannel = None):
    channel = channel or ctx.author.voice.channel if ctx.author.voice else None
    if not channel:
        await ctx.send("❌ Tidak ada channel yang ditentukan atau kamu tidak di voice.")
        return
    for m in channel.members:
        await m.move_to(None)
    await ctx.send(f"🔊 Semua member dikeluarkan dari {channel.mention}.")

# SHOP
@bot.command()
async def shop(ctx):
    embed = discord.Embed(title="🛒 Toko Server", color=discord.Color.green())
    for item, data in shop_items.items():
        embed.add_field(name=f"`{item}`", value=f"Harga: {data['price']} koin\nHadiah: Role {data['role_name']}", inline=False)
    await ctx.send(embed=embed)

@bot.command()
async def beli(ctx, item: str):
    if item not in shop_items:
        await ctx.send("❌ Item tidak tersedia. Ketik `!shop` untuk lihat daftar.")
        return
    data = shop_items[item]
    harga = data["price"]
    saldo = await get_balance(ctx.author.id, ctx.guild.id)
    if saldo < harga:
        await ctx.send(f"❌ Saldo tidak cukup. Kamu punya {saldo} koin, butuh {harga}.")
        return
    await update_balance(ctx.author.id, ctx.guild.id, -harga)
    role_name = data["role_name"]
    role = discord.utils.get(ctx.guild.roles, name=role_name)
    if not role:
        try:
            role = await ctx.guild.create_role(name=role_name)
        except:
            await ctx.send("❌ Gagal membuat role. Hubungi admin.")
            return
    await ctx.author.add_roles(role)
    await add_item(ctx.author.id, ctx.guild.id, item)
    await ctx.send(f"✅ Kamu membeli `{item}` dan mendapatkan role {role.mention}! Sisa saldo: {saldo - harga} koin.")

@bot.command()
async def inventory(ctx):
    items = await get_inventory(ctx.author.id, ctx.guild.id)
    if items:
        await ctx.send(f"📦 **Inventory {ctx.author.display_name}:** {', '.join(items)}")
    else:
        await ctx.send("📦 Kamu belum memiliki barang apapun. Beli di `!shop`!")

# CONFIG
@bot.command()
@commands.has_permissions(administrator=True)
async def setautorole(ctx, role: discord.Role = None):
    if role:
        await set_config(ctx.guild.id, autorole=role.id)
        await ctx.send(f"✅ Autorole diatur ke {role.mention}.")
    else:
        await set_config(ctx.guild.id, autorole=0)
        await ctx.send("✅ Autorole dinonaktifkan.")

@bot.command()
@commands.has_permissions(administrator=True)
async def setwelcome(ctx, channel: discord.TextChannel = None, *, message: str = None):
    if channel and message:
        await set_config(ctx.guild.id, welcome_channel=channel.id, welcome_msg=message)
        await ctx.send(f"✅ Welcome message diatur ke channel {channel.mention}.\nPesan: {message}")
    else:
        await set_config(ctx.guild.id, welcome_channel=0, welcome_msg=None)
        await ctx.send("✅ Welcome message dinonaktifkan.")

@bot.command()
@commands.has_permissions(administrator=True)
async def setleave(ctx, channel: discord.TextChannel = None, *, message: str = None):
    if channel and message:
        await set_config(ctx.guild.id, leave_channel=channel.id, leave_msg=message)
        await ctx.send(f"✅ Leave message diatur ke channel {channel.mention}.\nPesan: {message}")
    else:
        await set_config(ctx.guild.id, leave_channel=0, leave_msg=None)
        await ctx.send("✅ Leave message dinonaktifkan.")

# LOMBA
@bot.command()
@commands.has_permissions(administrator=True)
async def buatlomba(ctx, channel: discord.TextChannel, durasi: int, winner_count: int, *, name: str):
    end_time = time.time() + durasi * 60
    contest_id = await create_contest(ctx.guild.id, channel.id, name, end_time, ctx.author.id, winner_count)
    embed = discord.Embed(title=f"🎨 LOMBA: {name}", description=f"Kirim gambar terbaikmu di channel ini!\nBerakhir dalam {durasi} menit.\nPemenang: {winner_count}\nHost: {ctx.author.mention}", color=discord.Color.green())
    embed.set_footer(text=f"ID Lomba: {contest_id} | Kirim gambar dengan `!ikutlomba {contest_id}` beserta lampiran gambar.")
    await channel.send(embed=embed)

@bot.command()
async def ikutlomba(ctx, contest_id: int):
    contest = await get_contest(contest_id)
    if not contest or contest["ended"]:
        await ctx.send("❌ Lomba tidak ditemukan atau sudah berakhir.")
        return
    if contest["channel_id"] != ctx.channel.id:
        await ctx.send("❌ Lomba ini hanya bisa diikuti di channel yang ditentukan.")
        return
    entries = [e for e in contest["entries"] if e]
    if any(str(ctx.author.id) in e for e in entries):
        await ctx.send("❌ Kamu sudah ikut lomba ini.")
        return
    if ctx.message.attachments:
        attachment = ctx.message.attachments[0]
        if attachment.content_type and attachment.content_type.startswith('image'):
            await add_contest_entry(contest_id, ctx.author.id, attachment.url)
            await ctx.send(f"✅ Gambarmu berhasil diikutsertakan dalam lomba **{contest['name']}**!")
        else:
            await ctx.send("❌ Harus mengirim file gambar.")
    else:
        await ctx.send("❌ Kirim gambar sebagai lampiran (attachment) saat menggunakan command ini.")

# OWNER COMMANDS (untuk mengatur XP, level, role rewards)
@bot.command()
@commands.is_owner()
async def set_xp(ctx, member: discord.Member, amount: int):
    """Set XP member (owner only)."""
    data = await get_user(ctx.guild.id, member.id)
    total_xp = data["total_xp"] + (amount - data["xp"])
    await save_user(ctx.guild.id, member.id, amount, data["level"], total_xp, data["voice_xp_time"])
    await ctx.send(f"✅ XP {member.mention} diubah menjadi {amount}.")

@bot.command()
@commands.is_owner()
async def set_level(ctx, member: discord.Member, level: int):
    """Set level member (owner only)."""
    data = await get_user(ctx.guild.id, member.id)
    await save_user(ctx.guild.id, member.id, data["xp"], level, data["total_xp"], data["voice_xp_time"])
    await ctx.send(f"✅ Level {member.mention} diubah menjadi {level}.")

@bot.command()
@commands.is_owner()
async def add_role_reward(ctx, level: int, role: discord.Role):
    """Tambah role reward (owner only). Contoh: !add_role_reward 5 @RoleName"""
    await set_role_reward(ctx.guild.id, level, role.name)
    await ctx.send(f"✅ Role reward level {level} diatur ke {role.mention}.")

@bot.command()
@commands.is_owner()
async def remove_role_reward(ctx, level: int):
    """Hapus role reward (owner only)."""
    await delete_role_reward(ctx.guild.id, level)
    await ctx.send(f"✅ Role reward level {level} dihapus.")

@bot.command()
@commands.is_owner()
async def list_role_rewards(ctx):
    """Lihat daftar role reward (owner only)."""
    rewards = await get_all_role_rewards(ctx.guild.id)
    if rewards:
        embed = discord.Embed(title="🎁 Role Rewards", color=discord.Color.green())
        for level, role_name in rewards.items():
            embed.add_field(name=f"Level {level}", value=role_name, inline=True)
        await ctx.send(embed=embed)
    else:
        await ctx.send("📋 Belum ada role reward yang diatur. Gunakan `!add_role_reward`.")

# ADD_COIN, RESET_LEVELING, SHUTDOWN, EVAL, RELOAD
@bot.command()
@commands.is_owner()
async def add_coin(ctx, member: discord.Member, amount: int):
    await update_balance(member.id, ctx.guild.id, amount)
    await ctx.send(f"✅ {amount} koin ditambahkan ke {member.mention}.")

@bot.command()
@commands.is_owner()
async def reset_leveling(ctx):
    async with aiosqlite.connect(LEVELING_DB) as db:
        await db.execute('DELETE FROM users')
        await db.commit()
    await ctx.send("⚠️ Semua data leveling direset.")

@bot.command()
@commands.is_owner()
async def shutdown(ctx):
    await ctx.send("🛑 Bot dimatikan...")
    await bot.close()

@bot.command()
@commands.is_owner()
async def eval(ctx, *, code: str):
    try:
        result = eval(code)
        await ctx.send(f"```py\n{result}\n```")
    except Exception as e:
        await ctx.send(f"```py\n{traceback.format_exc()}\n```")

@bot.command()
@commands.is_owner()
async def reload(ctx):
    await ctx.send("Bot di-reload? Tidak diperlukan karena ini monolitik.")

# ========== RUN ==========
if __name__ == "__main__":
    bot.run(TOKEN)
