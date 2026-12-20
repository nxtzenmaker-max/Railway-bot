import os
import json
import sqlite3
import logging
import random
import requests
import urllib.parse
from dotenv import load_dotenv
from telebot import TeleBot, types, apihelper

# Load environment variables
load_dotenv()

# Enable telebot middleware
apihelper.ENABLE_MIDDLEWARE = True

# ==========================================
# ⚙️ CONFIGURATION & CONSTANTS
# ==========================================
logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")

BOT_TOKEN = os.getenv("BOT_TOKEN", "8503517286:AAGMKnPMmAB0aBih4tePgM85FngUyyzAap8")
ADMIN_ID = int(os.getenv("ADMIN_ID", "8321630022"))
INTERNAL_REPO = os.getenv("REPO_NAME", "dhannik52-dev/ubuntu")
DEFAULT_SSH_USER = os.getenv("DEFAULT_SSH_USER", "urzeno")
DEFAULT_SSH_PASS = os.getenv("DEFAULT_SSH_PASS", "DEFAULTUSER@1")
BANNER_IMAGE_PATH = "/home/ipx/railway-vps-bot/bot_avatar.jpg"
DB_FILE = "/home/ipx/railway-vps-bot/database.db"

FORCE_CHANNEL_USERNAME = os.getenv("FORCE_CHANNEL", "DKEARNING3")
FORCE_CHANNEL_URL = f"https://t.me/{FORCE_CHANNEL_USERNAME}"

POINTS_PER_REFERRAL = 1
DEPLOY_POINTS_COST = 5

bot = TeleBot(BOT_TOKEN, parse_mode="HTML")
HTTP_SESSION = requests.Session()

# In-memory session trackers (e.g. active message IDs for in-place editing)
USER_SESSIONS = {}

# ==========================================
# 🗄️ PERSISTENT DATABASE ENGINE (SQLITE)
# ==========================================
def get_db():
    conn = sqlite3.connect(DB_FILE, timeout=30)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = get_db()
    try:
        c = conn.cursor()
        c.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                first_name TEXT,
                is_authorized INTEGER DEFAULT 0,
                request_pending INTEGER DEFAULT 0,
                railway_token TEXT,
                account_name TEXT,
                joined_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        try:
            c.execute("ALTER TABLE users ADD COLUMN request_pending INTEGER DEFAULT 0")
        except Exception:
            pass
        try:
            c.execute("ALTER TABLE users ADD COLUMN points INTEGER DEFAULT 0")
        except Exception:
            pass
        try:
            c.execute("ALTER TABLE users ADD COLUMN referred_by INTEGER DEFAULT NULL")
        except Exception:
            pass
        try:
            c.execute("ALTER TABLE users ADD COLUMN referrals_count INTEGER DEFAULT 0")
        except Exception:
            pass

        c.execute("""
            CREATE TABLE IF NOT EXISTS vps_instances (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                project_id TEXT,
                name TEXT,
                ssh_user TEXT,
                ssh_pass TEXT,
                host TEXT,
                port INTEGER,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        c.execute("INSERT OR IGNORE INTO users (user_id, username, first_name, is_authorized, request_pending) VALUES (?, 'Admin', 'Admin', 1, 0)", (ADMIN_ID,))
        c.execute("UPDATE users SET is_authorized = 1, request_pending = 0 WHERE user_id = ?", (ADMIN_ID,))
        conn.commit()
    finally:
        conn.close()

init_db()

def register_user(user_id: int, username: str, first_name: str):
    conn = get_db()
    try:
        c = conn.cursor()
        c.execute("SELECT user_id FROM users WHERE user_id = ?", (user_id,))
        row = c.fetchone()
        if not row:
            c.execute("INSERT OR IGNORE INTO users (user_id, username, first_name, is_authorized, request_pending, points, referrals_count) VALUES (?, ?, ?, 1, 0, 0, 0)",
                      (user_id, username or "Anonymous", first_name or "User"))
        else:
            c.execute("UPDATE users SET username = ?, first_name = ? WHERE user_id = ?",
                      (username or "Anonymous", first_name or "User", user_id))
        conn.commit()
    finally:
        conn.close()

def get_user_points(user_id: int) -> int:
    if user_id == ADMIN_ID:
        return 999999
    conn = get_db()
    try:
        c = conn.cursor()
        c.execute("SELECT points FROM users WHERE user_id = ?", (user_id,))
        row = c.fetchone()
        return row["points"] if row and row["points"] is not None else 0
    finally:
        conn.close()

def get_user_points_and_refs(user_id: int):
    conn = get_db()
    try:
        c = conn.cursor()
        c.execute("SELECT points, referrals_count FROM users WHERE user_id = ?", (user_id,))
        row = c.fetchone()
        points = (row["points"] if row and row["points"] is not None else 0) if user_id != ADMIN_ID else 999999
        refs = row["referrals_count"] if row and row["referrals_count"] is not None else 0
        return points, refs
    finally:
        conn.close()

def add_user_points(user_id: int, points: int):
    conn = get_db()
    try:
        c = conn.cursor()
        c.execute("UPDATE users SET points = COALESCE(points, 0) + ? WHERE user_id = ?", (points, user_id))
        conn.commit()
    finally:
        conn.close()

def deduct_user_points(user_id: int, points: int):
    if user_id == ADMIN_ID:
        return True
    conn = get_db()
    try:
        c = conn.cursor()
        c.execute("UPDATE users SET points = MAX(0, COALESCE(points, 0) - ?) WHERE user_id = ?", (points, user_id))
        conn.commit()
        return True
    finally:
        conn.close()

def process_referral(new_user_id: int, referrer_id: int, new_user_username: str = None) -> bool:
    """Awards points to referrer if valid new referral."""
    if not referrer_id or referrer_id == new_user_id:
        return False
    conn = get_db()
    try:
        c = conn.cursor()
        c.execute("SELECT user_id, points, referrals_count FROM users WHERE user_id = ?", (referrer_id,))
        referrer = c.fetchone()
        if not referrer:
            return False

        c.execute("SELECT referred_by FROM users WHERE user_id = ?", (new_user_id,))
        existing = c.fetchone()
        if existing and existing["referred_by"]:
            return False

        c.execute("UPDATE users SET points = COALESCE(points, 0) + ?, referrals_count = COALESCE(referrals_count, 0) + 1 WHERE user_id = ?", (POINTS_PER_REFERRAL, referrer_id))
        c.execute("UPDATE users SET referred_by = ? WHERE user_id = ?", (referrer_id, new_user_id))
        conn.commit()

        new_pts = (referrer["points"] or 0) + POINTS_PER_REFERRAL
        if new_pts >= DEPLOY_POINTS_COST:
            progress_msg = f"🎉 You now have {new_pts} points! You have enough points to deploy an Ubuntu VPS!"
        else:
            needed_more = DEPLOY_POINTS_COST - new_pts
            progress_msg = f"Invite {needed_more} more friend{'s' if needed_more > 1 else ''} to unlock your VPS ({new_pts}/{DEPLOY_POINTS_COST} Points)."

        try:
            ref_notif = [
                block_heading("🎉 Referral Reward Earned! 🎉"),
                block_pullquote("New Referral Added", "🎁"),
                block_table([
                    ["Friend", f"@{new_user_username or 'User'}"],
                    ["Points Earned", f"+{POINTS_PER_REFERRAL} Point 💰"],
                    ["Current Balance", f"{new_pts} Points"],
                    ["VPS Deploy Cost", f"{DEPLOY_POINTS_COST} Points (5 Friends)"]
                ]),
                block_paragraph([
                    "Congratulations! A new user joined using your referral link.",
                    f"+{POINTS_PER_REFERRAL} point has been added to your account.",
                    progress_msg
                ])
            ]
            ref_markup = types.InlineKeyboardMarkup()
            ref_markup.add(
                types.InlineKeyboardButton(f"🚀 {to_small_caps('deploy vps now')}", callback_data="deploy_auto", style="success"),
                types.InlineKeyboardButton(f"🎁 {to_small_caps('my referrals')}", callback_data="action_refer_earn", style="primary")
            )
            send_rich(referrer_id, ref_notif, ref_markup)
        except Exception as e:
            logging.error(f"Failed to notify referrer {referrer_id}: {e}")

        return True
    finally:
        conn.close()

def is_authorized(user_id: int) -> bool:
    """Authorization system is removed; all users have access."""
    return True

def is_request_pending(user_id: int) -> bool:
    conn = get_db()
    try:
        c = conn.cursor()
        c.execute("SELECT request_pending FROM users WHERE user_id = ?", (user_id,))
        row = c.fetchone()
        return bool(row and row["request_pending"] == 1)
    finally:
        conn.close()

def set_request_pending(user_id: int, status: bool):
    conn = get_db()
    try:
        c = conn.cursor()
        c.execute("UPDATE users SET request_pending = ? WHERE user_id = ?", (1 if status else 0, user_id))
        conn.commit()
    finally:
        conn.close()

def set_authorization(user_id: int, status: bool):
    conn = get_db()
    try:
        c = conn.cursor()
        c.execute("UPDATE users SET is_authorized = ?, request_pending = 0 WHERE user_id = ?", (1 if status else 0, user_id))
        conn.commit()
    finally:
        conn.close()

def get_user_token(user_id: int):
    conn = get_db()
    try:
        c = conn.cursor()
        c.execute("SELECT railway_token, account_name FROM users WHERE user_id = ?", (user_id,))
        row = c.fetchone()
        if row and row["railway_token"]:
            return row["railway_token"], row["account_name"]
        return None, None
    finally:
        conn.close()

def set_user_token(user_id: int, token: str, account_name: str):
    conn = get_db()
    try:
        c = conn.cursor()
        c.execute("UPDATE users SET railway_token = ?, account_name = ? WHERE user_id = ?", (token, account_name, user_id))
        conn.commit()
    finally:
        conn.close()

def get_all_users():
    conn = get_db()
    try:
        c = conn.cursor()
        c.execute("SELECT * FROM users ORDER BY joined_at DESC")
        return c.fetchall()
    finally:
        conn.close()

def get_db_stats():
    conn = get_db()
    try:
        c = conn.cursor()
        c.execute("SELECT COUNT(*) FROM users")
        total_users = c.fetchone()[0]
        c.execute("SELECT COUNT(*) FROM users WHERE is_authorized = 1")
        auth_users = c.fetchone()[0]
        c.execute("SELECT COUNT(*) FROM users WHERE request_pending = 1 AND is_authorized = 0")
        pending_users = c.fetchone()[0]
        c.execute("SELECT COUNT(*) FROM vps_instances")
        total_vps = c.fetchone()[0]
        return total_users, auth_users, pending_users, total_vps
    finally:
        conn.close()

def add_vps_record(user_id: int, proj_id: str, name: str, ssh_user: str, ssh_pass: str, host: str, port: int):
    conn = get_db()
    try:
        c = conn.cursor()
        c.execute("""
            INSERT INTO vps_instances (user_id, project_id, name, ssh_user, ssh_pass, host, port)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (user_id, proj_id, name, ssh_user, ssh_pass, host, port))
        conn.commit()
    finally:
        conn.close()

def get_user_vps_records(user_id: int):
    conn = get_db()
    try:
        c = conn.cursor()
        c.execute("SELECT * FROM vps_instances WHERE user_id = ? ORDER BY created_at DESC", (user_id,))
        return c.fetchall()
    finally:
        conn.close()

# ==========================================
# 🔤 SMALL CAPS HELPER
# ==========================================
SMALL_CAPS_MAP = {
    'a': 'ᴀ', 'b': 'ʙ', 'c': 'ᴄ', 'd': 'ᴅ', 'e': 'ᴇ', 'f': 'ꜰ',
    'g': 'ɢ', 'h': 'ʜ', 'i': 'ɪ', 'j': 'ᴊ', 'k': 'ᴋ', 'l': 'ʟ',
    'm': 'ᴍ', 'n': 'ɴ', 'o': 'ᴏ', 'p': 'ᴘ', 'q': 'ǫ', 'r': 'ʀ',
    's': 'ꜱ', 't': 'ᴛ', 'u': 'ᴜ', 'v': 'ᴠ', 'w': 'ᴡ', 'x': 'x',
    'y': 'ʏ', 'z': 'ᴢ',
    'A': 'ᴀ', 'B': 'ʙ', 'C': 'ᴄ', 'D': 'ᴅ', 'E': 'ᴇ', 'F': 'ꜰ',
    'G': 'ɢ', 'H': 'ʜ', 'I': 'ɪ', 'J': 'ᴊ', 'K': 'ᴋ', 'L': 'ʟ',
    'M': 'ᴍ', 'N': 'ɴ', 'O': 'ᴏ', 'P': 'ᴘ', 'Q': 'ǫ', 'R': 'ʀ',
    'S': 'ꜱ', 'T': 'ᴛ', 'U': 'ᴜ', 'V': 'ᴠ', 'W': 'ᴡ', 'X': 'x',
    'Y': 'ʏ', 'Z': 'ᴢ',
}
REV_SMALL_CAPS = {v: k.lower() for k, v in SMALL_CAPS_MAP.items()}

def to_small_caps(text: str) -> str:
    """Converts regular text to stylish Small Caps."""
    return "".join(SMALL_CAPS_MAP.get(char, char) for char in text)

def normalize_text(text: str) -> str:
    """Decodes small caps and emojis back to plain lowercase ASCII for reliable matching."""
    if not text:
        return ""
    ascii_chars = [REV_SMALL_CAPS.get(char, char) for char in text]
    return "".join(ascii_chars).lower().strip()

# ==========================================
# 🎨 TELEGRAM RICH MESSAGE & PULLQUOTE ENGINE
# ==========================================
def block_heading(text: str, size: int = 1):
    return {
        "type": "heading",
        "text": [{"type": "bold", "text": text}],
        "size": size
    }

def block_paragraph(parts):
    if isinstance(parts, str):
        parts = [parts]
    return {
        "type": "paragraph",
        "text": parts
    }

def block_pullquote(title: str, emoji: str = "⚡"):
    """
    Renders Telegram's stylish vertical border line (pullquote).
    """
    return {
        "type": "pullquote",
        "text": [
            f"{emoji} ",
            {"type": "bold", "text": {"type": "underline", "text": title}}
        ]
    }

def block_table(rows):
    """
    Renders Telegram's native bordered compact table.
    rows: list of [key, value]
    """
    cells = []
    for row in rows:
        c1, c2 = row[0], row[1]
        c1_t = [{"type": "bold", "text": c1}] if isinstance(c1, str) else c1
        c2_t = [{"type": "code", "text": str(c2)}] if isinstance(c2, str) else c2
        cells.append([
            {"text": c1_t, "align": "left", "valign": "middle"},
            {"text": c2_t, "align": "left", "valign": "middle"}
        ])
    return {
        "type": "table",
        "is_bordered": True,
        "is_compact": True,
        "cells": cells
    }

def make_cell_btn(val, style: str = "primary"):
    """Creates a clean native clickable button inside table cells that copies the value on tap (no copy icon)."""
    return {
        "type": "button",
        "button": {
            "text": str(val),
            "style": style,
            "copy_text": {"text": str(val)}
        }
    }

def make_in_cell_copy_btn(text_to_display: str, value_to_copy: str = None, btn_label: str = None, btn_style: str = "primary"):
    return make_cell_btn(text_to_display, style=btn_style)

def send_rich(chat_id: int, blocks: list, reply_markup=None):
    """Sends a rich message using Telegram's sendRichMessage API."""
    payload = {
        "chat_id": chat_id,
        "rich_message": {"blocks": blocks}
    }
    if reply_markup is not None:
        if hasattr(reply_markup, "to_dict"):
            payload["reply_markup"] = reply_markup.to_dict()
        elif hasattr(reply_markup, "to_json"):
            payload["reply_markup"] = json.loads(reply_markup.to_json())
        elif isinstance(reply_markup, dict):
            payload["reply_markup"] = reply_markup

    try:
        r = HTTP_SESSION.post(f"https://api.telegram.org/bot{BOT_TOKEN}/sendRichMessage", json=payload, timeout=15)
        res = r.json()
        if not res.get("ok"):
            logging.error(f"Telegram API send_rich error: {res}")
        return res
    except Exception as e:
        logging.error(f"Error in send_rich: {e}")
        return None

def edit_rich(chat_id: int, message_id: int, blocks: list, reply_markup=None):
    """Edits an existing message with rich blocks using Telegram's editMessageText API."""
    payload = {
        "chat_id": chat_id,
        "message_id": message_id,
        "rich_message": {"blocks": blocks}
    }
    if reply_markup is not None:
        if hasattr(reply_markup, "to_dict"):
            payload["reply_markup"] = reply_markup.to_dict()
        elif hasattr(reply_markup, "to_json"):
            payload["reply_markup"] = json.loads(reply_markup.to_json())
        elif isinstance(reply_markup, dict):
            payload["reply_markup"] = reply_markup

    try:
        r = HTTP_SESSION.post(f"https://api.telegram.org/bot{BOT_TOKEN}/editMessageText", json=payload, timeout=15)
        res = r.json()
        if not res.get("ok"):
            logging.error(f"Telegram API edit_rich error: {res}")
        return res
    except Exception as e:
        logging.error(f"Error in edit_rich: {e}")
        return None

# ==========================================
# 📡 INCOMING UPDATE LOGGER (MIDDLEWARE)
# ==========================================
@bot.middleware_handler(update_types=['message'])
def log_incoming_message(bot_instance, message):
    user = message.from_user
    username = f"@{user.username}" if user and user.username else "no_username"
    uid = user.id if user else "unknown"
    txt = message.text or f"[{message.content_type}]"
    logging.info(f"📩 [MESSAGE] From {uid} ({username}): {txt}")

@bot.middleware_handler(update_types=['callback_query'])
def log_incoming_callback(bot_instance, call):
    user = call.from_user
    username = f"@{user.username}" if user and user.username else "no_username"
    uid = user.id if user else "unknown"
    logging.info(f"🔘 [CALLBACK] From {uid} ({username}): {call.data}")

# ==========================================
# 🎛️ KEYBOARDS
# ==========================================
BTN_TEXT_CREATE = f"🚀 {to_small_caps('create ubuntu vps')}"
BTN_TEXT_STATUS = f"📊 {to_small_caps('my vps status')}"
BTN_TEXT_TOKEN  = f"🔑 {to_small_caps('set api token')}"
BTN_TEXT_REFER  = f"🎁 {to_small_caps('refer & earn')}"
BTN_TEXT_DEV    = f"💻 {to_small_caps('developer support')}"
BTN_TEXT_ADMIN  = f"🛠️ {to_small_caps('admin panel')}"

def get_main_reply_keyboard(user_id: int = None):
    """Generates the persistent reply keyboard buttons with colored styles."""
    markup = types.ReplyKeyboardMarkup(resize_keyboard=True, row_width=2)
    b1 = types.KeyboardButton(BTN_TEXT_CREATE, style="success")
    b2 = types.KeyboardButton(BTN_TEXT_STATUS, style="primary")
    b3 = types.KeyboardButton(BTN_TEXT_TOKEN, style="primary")
    b4 = types.KeyboardButton(BTN_TEXT_REFER, style="primary")
    b5 = types.KeyboardButton(BTN_TEXT_DEV, style="primary")
    markup.add(b1)
    markup.add(b2, b3)
    markup.add(b4, b5)
    
    if user_id == ADMIN_ID:
        markup.add(types.KeyboardButton(BTN_TEXT_ADMIN, style="danger"))
        
    return markup

def get_vps_deploy_inline():
    """Inline action buttons for VPS deployment with styles."""
    markup = types.InlineKeyboardMarkup(row_width=1)
    b1 = types.InlineKeyboardButton(f"⚡ {to_small_caps('1-click fast deploy')}", callback_data="deploy_auto", style="success")
    b2 = types.InlineKeyboardButton(f"❌ {to_small_caps('cancel')}", callback_data="cancel_action", style="danger")
    markup.add(b1, b2)
    return markup

def get_vps_copy_keyboard(host: str = "", port: int or str = "", user: str = "", password: str = ""):
    """Inline navigation buttons after VPS deployment (copying is handled directly inside table cells)."""
    markup = types.InlineKeyboardMarkup(row_width=2)
    b_status = types.InlineKeyboardButton(f"📊 {to_small_caps('my vps status')}", callback_data="action_view_status", style="primary")
    b_deploy = types.InlineKeyboardButton(f"🚀 {to_small_caps('deploy another')}", callback_data="deploy_auto", style="success")
    markup.add(b_status, b_deploy)
    return markup

def get_login_prompt_inline():
    """Inline buttons on the Token Guide screen with Back button & styles."""
    markup = types.InlineKeyboardMarkup(row_width=1)
    b1 = types.InlineKeyboardButton(f"🔑 {to_small_caps('enter api token')}", callback_data="action_enter_token", style="success")
    b2 = types.InlineKeyboardButton(f"🌐 {to_small_caps('open railway tokens')}", url="https://railway.app/account/tokens", style="primary")
    b3 = types.InlineKeyboardButton(f"🔙 {to_small_caps('back')}", callback_data="cancel_action", style="danger")
    markup.add(b1, b2, b3)
    return markup

def get_token_input_inline():
    """Inline button shown while waiting for token input (Back button) with style."""
    markup = types.InlineKeyboardMarkup(row_width=1)
    b1 = types.InlineKeyboardButton(f"🔙 {to_small_caps('back to menu')}", callback_data="action_back_token_menu", style="danger")
    markup.add(b1)
    return markup

def get_logged_in_inline():
    """Inline options when already logged in with colored styles."""
    markup = types.InlineKeyboardMarkup(row_width=2)
    b1 = types.InlineKeyboardButton(f"🔄 {to_small_caps('update token')}", callback_data="action_enter_token", style="primary")
    b2 = types.InlineKeyboardButton(f"🚪 {to_small_caps('logout')}", callback_data="action_logout", style="danger")
    b3 = types.InlineKeyboardButton(f"🚀 {to_small_caps('create vps')}", callback_data="deploy_auto", style="success")
    markup.add(b1, b2)
    markup.add(b3)
    return markup

def get_admin_dashboard_inline():
    """Admin Dashboard controls with styled buttons."""
    markup = types.InlineKeyboardMarkup(row_width=2)
    b1 = types.InlineKeyboardButton(f"📢 {to_small_caps('broadcast')}", callback_data="admin_broadcast", style="primary")
    b2 = types.InlineKeyboardButton(f"📋 {to_small_caps('user list')}", callback_data="admin_user_list", style="primary")
    b3 = types.InlineKeyboardButton(f"🎁 {to_small_caps('give points')}", callback_data="admin_give_points", style="success")
    b4 = types.InlineKeyboardButton(f"📁 {to_small_caps('get code')}", callback_data="admin_send_file", style="primary")
    markup.add(b1, b2)
    markup.add(b3, b4)
    return markup

def send_channel_promo_post(chat_id: int):
    """Sends the official channel promo post highlighting the new Refer & Earn system in rich message format."""
    blocks = [
        block_heading("⚡ FREE UBUNTU 24.04 VPS BOT ⚡"),
        
        block_pullquote("🎁 NEW: Refer & Earn System Live! 🎁", "🎉"),
        block_table([
            ["🎁 Referral Reward", f"+{POINTS_PER_REFERRAL} Point per Friend"],
            ["🚀 Deployment Cost", f"{DEPLOY_POINTS_COST} Points / VPS Deploy"],
            ["⚡ Formula", f"{DEPLOY_POINTS_COST} Friends Joined = 1 Free 24/7 VPS!"]
        ]),

        block_pullquote("How to Get Started", "📋"),
        block_table([
            ["Step 1", "Start bot @Railwayvps7bot"],
            ["Step 2", "Get your link from Refer & Earn"],
            ["Step 3", f"Invite {DEPLOY_POINTS_COST} friends to earn {DEPLOY_POINTS_COST} Points"],
            ["Step 4", "Deploy 24/7 Ubuntu VPS instantly!"]
        ]),
        
        block_pullquote("Instant Access", "⚡"),
        block_paragraph(["Tap below to start earning points and deploy your free Ubuntu VPS:"])
    ]

    markup = types.InlineKeyboardMarkup(row_width=1)
    markup.add(
        types.InlineKeyboardButton(f"🚀 {to_small_caps('launch free vps bot')}", url="https://t.me/Railwayvps7bot?start=promo", style="success"),
        types.InlineKeyboardButton(f"🎁 {to_small_caps('refer & earn points')}", url="https://t.me/Railwayvps7bot?start=refer", style="primary"),
        types.InlineKeyboardButton(f"🔑 {to_small_caps('get railway api token')}", url="https://railway.app/account/tokens", style="primary"),
        types.InlineKeyboardButton(f"💬 {to_small_caps('developer support')}", url=f"tg://openmessage?user_id={ADMIN_ID}", style="primary")
    )
    return send_rich(chat_id, blocks, markup)

# ==========================================
# 🌐 RAILWAY GRAPHQL ENGINE & TOKEN VERIFIER
# ==========================================
RAILWAY_GRAPHQL_URL = "https://backboard.railway.app/graphql/v2"

def verify_railway_token(token: str):
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json"
    }
    # 1. Try personal user query first
    try:
        query = {"query": "query { me { id email name } }"}
        res = requests.post(RAILWAY_GRAPHQL_URL, json=query, headers=headers, timeout=12)
        data = res.json()
        if "data" in data and data.get("data") and data["data"].get("me"):
            return True, data["data"]["me"]
    except Exception:
        pass

    # 2. Try apiToken / workspace query (for workspace tokens rlwy_wksp_...)
    try:
        q_wksp = {"query": "query { apiToken { workspaces { id name } } }"}
        res = requests.post(RAILWAY_GRAPHQL_URL, json=q_wksp, headers=headers, timeout=12)
        data = res.json()
        if "data" in data and data.get("data") and data["data"].get("apiToken"):
            ws_list = data["data"]["apiToken"].get("workspaces") or []
            if ws_list:
                ws = ws_list[0]
                ws_name = ws.get("name") or "Workspace"
                return True, {"name": ws_name, "email": ws_name, "id": ws.get("id")}
    except Exception:
        pass

    # 3. Fallback: try querying projects to verify authorization
    try:
        q_proj = {"query": "query { projects { edges { node { id name } } } }"}
        res = requests.post(RAILWAY_GRAPHQL_URL, json=q_proj, headers=headers, timeout=12)
        data = res.json()
        if "data" in data and data.get("data") and "projects" in data["data"]:
            return True, {"name": "Railway Workspace", "email": "Verified Workspace", "id": "workspace"}
        if "errors" in data:
            return False, data["errors"][0].get("message", "Invalid Token")
    except Exception as e:
        return False, str(e)

    return False, "Authorization failed"

def railway_deploy_ubuntu_vps(token: str, project_name: str, ssh_user: str, ssh_pass: str, on_progress=None):
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json"
    }

    if on_progress:
        on_progress(15, 1, 4, "Project Allocation", "Creating dedicated container project...")

    # 1. Project Create
    project_query = {
        "query": """
            mutation projectCreate($input: ProjectCreateInput!) {
                projectCreate(input: $input) {
                    id
                    name
                    environments {
                        edges {
                            node {
                                id
                                name
                            }
                        }
                    }
                }
            }
        """,
        "variables": {
            "input": {
                "name": project_name,
                "description": "Ubuntu 24.04 VPS Container"
            }
        }
    }

    try:
        p_res = requests.post(RAILWAY_GRAPHQL_URL, json=project_query, headers=headers, timeout=25)
        p_data = p_res.json()

        if "errors" in p_data:
            return False, p_data["errors"][0].get("message", "Railway Project Error")

        project_obj = p_data.get("data", {}).get("projectCreate", {})
        project_id = project_obj.get("id")
        env_edges = project_obj.get("environments", {}).get("edges", [])
        env_id = env_edges[0]["node"]["id"] if env_edges else None

        if not project_id:
            return False, "Failed to allocate project on Railway."

        if on_progress:
            on_progress(45, 2, 4, "Service Construction", "Deploying Ubuntu 24.04 from Docker repository...")

        # 2. Service Create
        service_query = {
            "query": """
                mutation serviceCreate($input: ServiceCreateInput!) {
                    serviceCreate(input: $input) {
                        id
                        name
                    }
                }
            """,
            "variables": {
                "input": {
                    "projectId": project_id,
                    "name": "ubuntu-vps",
                    "source": {
                        "repo": INTERNAL_REPO
                    }
                }
            }
        }

        s_res = requests.post(RAILWAY_GRAPHQL_URL, json=service_query, headers=headers, timeout=25)
        s_data = s_res.json()
        service_id = None
        if "data" in s_data and s_data["data"].get("serviceCreate"):
            service_id = s_data["data"]["serviceCreate"].get("id")

        if on_progress:
            on_progress(70, 3, 4, "Security & Credentials", "Injecting SSH daemon & root credentials...")

        # 3. Environment Variables
        if service_id and env_id:
            var_query = {
                "query": """
                    mutation variableCollectionUpsert($input: VariableCollectionUpsertInput!) {
                        variableCollectionUpsert(input: $input)
                    }
                """,
                "variables": {
                    "input": {
                        "projectId": project_id,
                        "environmentId": env_id,
                        "serviceId": service_id,
                        "variables": {
                            "SSH_USER": ssh_user,
                            "SSH_PASSWORD": ssh_pass,
                            "ROOT_PASSWORD": ssh_pass
                        }
                    }
                }
            }
            try:
                requests.post(RAILWAY_GRAPHQL_URL, json=var_query, headers=headers, timeout=15)
            except Exception:
                pass

        if on_progress:
            on_progress(90, 4, 4, "Network Exposure", "Binding TCP port 22 & public proxy...")

        # 4. TCP Proxy Port 22
        proxy_info = None
        if service_id and env_id:
            tcp_query = {
                "query": """
                    mutation tcpProxyCreate($input: TCPProxyCreateInput!) {
                        tcpProxyCreate(input: $input) {
                            id
                            domain
                            proxyPort
                        }
                    }
                """,
                "variables": {
                    "input": {
                        "environmentId": env_id,
                        "serviceId": service_id,
                        "applicationPort": 22
                    }
                }
            }
            try:
                t_res = requests.post(RAILWAY_GRAPHQL_URL, json=tcp_query, headers=headers, timeout=15)
                t_data = t_res.json()
                if "data" in t_data and t_data["data"].get("tcpProxyCreate"):
                    proxy_info = t_data["data"]["tcpProxyCreate"]
            except Exception:
                pass

        return True, {
            "projectId": project_id,
            "projectName": project_name,
            "serviceId": service_id,
            "proxy": proxy_info,
            "user": ssh_user,
            "password": ssh_pass
        }

    except Exception as e:
        return False, str(e)

# ==========================================
# 📢 MANDATORY CHANNEL SUBSCRIPTION (FORCE JOIN)
# ==========================================
def is_user_subscribed(user_id: int) -> bool:
    """Verifies whether user has joined the mandatory channel @DKEARNING3."""
    if user_id == ADMIN_ID:
        return True
    try:
        member = bot.get_chat_member(f"@{FORCE_CHANNEL_USERNAME}", user_id)
        return member.status in ["creator", "administrator", "member", "restricted"]
    except Exception as e:
        logging.warning(f"Error checking channel membership for {user_id}: {e}")
        return False

def show_force_join_screen(chat_id: int, user_id: int, first_name: str = "User", message_id: int = None):
    """Renders the stylish channel subscription gatekeeper in pullquote rich format."""
    blocks = [
        block_heading("📢 Channel Subscription Required 📢"),
        block_pullquote(f"Hello, {first_name}", "👋"),
        block_table([
            ["Channel", f"@{FORCE_CHANNEL_USERNAME}"],
            ["Requirement", "Join channel to access bot"],
            ["Status", [{"type": "bold", "text": "🔴 Not Joined"}]]
        ]),
        block_pullquote("Unlock Instructions", "⚡"),
        block_paragraph([
            "1. Tap 'Join Channel' below.\n2. Click Join in Telegram.\n3. Return here and tap 'Joined • Verify'!"
        ])
    ]
    markup = types.InlineKeyboardMarkup(row_width=1)
    markup.add(
        types.InlineKeyboardButton(f"📢 {to_small_caps('join official channel')}", url=FORCE_CHANNEL_URL, style="primary"),
        types.InlineKeyboardButton(f"🔄 {to_small_caps('joined • verify')}", callback_data="check_fsub", style="success")
    )
    if message_id:
        edit_rich(chat_id, message_id, blocks, markup)
    else:
        send_rich(chat_id, blocks, markup)

# ==========================================
# 🔒 STRICT ACCESS GUARD (UNAUTHORIZED SCREEN)
# ==========================================
# 🎁 REFER & EARN DASHBOARD & POINTS SYSTEM
# ==========================================
def show_unauthorized_screen(chat_id: int, user_id: int, first_name: str = "User", username: str = None, message_id: int = None):
    """Fallback stub - authorization is removed."""
    show_main_start_dashboard(chat_id, user_id, first_name, message_id)

def show_refer_earn_screen(chat_id: int, user_id: int, message_id: int = None):
    """Renders the Refer & Earn screen in English with link & stats."""
    points, ref_count = get_user_points_and_refs(user_id)
    ref_link = f"https://t.me/Railwayvps7bot?start={user_id}"
    share_url = f"https://t.me/share/url?url={urllib.parse.quote(ref_link)}&text={urllib.parse.quote('🚀 Deploy Free 24/7 Ubuntu 24.04 VPS with Full Root Access!')}"

    pts_display = "Unlimited (Admin)" if user_id == ADMIN_ID else f"{points} Points"

    blocks = [
        block_heading("🎁 Refer & Earn Rewards 🎁"),
        block_pullquote("Your Referral Statistics", "📊"),
        block_table([
            ["Your Balance", pts_display],
            ["Total Referrals", f"{ref_count} Friends"],
            ["Per Referral", f"+{POINTS_PER_REFERRAL} Point 💰"],
            ["Deployment Cost", f"{DEPLOY_POINTS_COST} Points (5 Friends = 1 VPS)"]
        ]),
        block_pullquote("Your Unique Referral Link", "🔗"),
        block_paragraph([
            {"type": "code", "text": ref_link}
        ]),
        block_paragraph([
            f"💡 Share your referral link with friends. Refer {DEPLOY_POINTS_COST} friends to earn {DEPLOY_POINTS_COST} Points and unlock 1 free Ubuntu VPS deployment!"
        ])
    ]
    markup = types.InlineKeyboardMarkup(row_width=1)
    markup.add(
        types.InlineKeyboardButton(f"📤 {to_small_caps('share referral link')}", url=share_url, style="success"),
        types.InlineKeyboardButton(f"🚀 {to_small_caps('deploy vps')}", callback_data="deploy_auto", style="primary")
    )
    if message_id:
        edit_rich(chat_id, message_id, blocks, markup)
    else:
        send_rich(chat_id, blocks, markup)

def show_insufficient_points_screen(chat_id: int, user_id: int, current_points: int, message_id: int = None):
    """Screen shown when user attempts to deploy with less than DEPLOY_POINTS_COST points."""
    ref_link = f"https://t.me/Railwayvps7bot?start={user_id}"
    share_url = f"https://t.me/share/url?url={urllib.parse.quote(ref_link)}&text={urllib.parse.quote('🚀 Deploy Free 24/7 Ubuntu 24.04 VPS with Full Root Access!')}"

    needed = max(0, DEPLOY_POINTS_COST - current_points)

    blocks = [
        block_heading("⚠️ Points Required ⚠️"),
        block_pullquote("VPS Deployment Cost", "💰"),
        block_table([
            ["Required Points", f"{DEPLOY_POINTS_COST} Points / Deploy"],
            ["Your Balance", f"{current_points} Points"],
            ["Points Needed", f"{needed} Points ({needed} more friend{'s' if needed > 1 else ''})"]
        ]),
        block_pullquote("How to Earn Points", "🎁"),
        block_paragraph([
            f"Each VPS deployment requires {DEPLOY_POINTS_COST} Points.",
            f"You earn {POINTS_PER_REFERRAL} Point for every friend who joins using your referral link.",
            f"Invite {DEPLOY_POINTS_COST} friends to unlock 1 free Ubuntu VPS deployment!"
        ]),
        block_pullquote("Your Referral Link", "🔗"),
        block_paragraph([
            {"type": "code", "text": ref_link}
        ]),
        block_paragraph([
            "Tap below to share your link and earn points instantly!"
        ])
    ]
    markup = types.InlineKeyboardMarkup(row_width=1)
    markup.add(
        types.InlineKeyboardButton(f"📤 {to_small_caps('share link & earn points')}", url=share_url, style="success"),
        types.InlineKeyboardButton(f"🎁 {to_small_caps('refer & earn dashboard')}", callback_data="action_refer_earn", style="primary"),
        types.InlineKeyboardButton(f"🔙 {to_small_caps('back')}", callback_data="cancel_action", style="danger")
    )
    if message_id:
        edit_rich(chat_id, message_id, blocks, markup)
    else:
        send_rich(chat_id, blocks, markup)

def show_main_start_dashboard(chat_id: int, user_id: int, user_name: str, message_id: int = None):
    """Renders the main dashboard in English with Points & Railway Status."""
    token, account_name = get_user_token(user_id)
    is_logged_in = bool(token)
    login_status = "🟢 Connected" if is_logged_in else "🔴 Not Connected"
    points, ref_count = get_user_points_and_refs(user_id)
    pts_display = "Unlimited (Admin)" if user_id == ADMIN_ID else f"{points} Points"

    blocks = [
        block_heading("⚡ Railway VPS Manager ⚡"),
        block_pullquote(f"Welcome, {user_name}", "👋"),
        block_table([
            ["OS", "Ubuntu 24.04 LTS"],
            ["Points Balance", pts_display],
            ["Deploy Cost", f"{DEPLOY_POINTS_COST} Points / VPS"],
            ["Total Referrals", f"{ref_count} Friends"],
            ["Railway API", [{"type": "bold", "text": login_status}]]
        ]),
        block_pullquote("Your Referral Link", "🎁"),
        block_paragraph([
            f"Invite friends to earn {POINTS_PER_REFERRAL} point per referral ({DEPLOY_POINTS_COST} referrals = 1 VPS deployment):"
        ]),
        block_paragraph([
            {"type": "code", "text": f"https://t.me/Railwayvps7bot?start={user_id}"}
        ])
    ]
    
    if message_id:
        edit_rich(chat_id, message_id, blocks)
        bot.send_message(chat_id, "👇 Access unlocked! Use menu buttons below:", reply_markup=get_main_reply_keyboard(user_id))
    else:
        send_rich(chat_id, blocks, get_main_reply_keyboard(user_id))

# ==========================================
# 💬 MESSAGE HANDLERS
# ==========================================

# /start or /menu command with live referral tracking
@bot.message_handler(commands=["start", "menu"])
def cmd_start(message):
    user_name = message.from_user.first_name or "User"
    user_id = message.from_user.id
    
    referrer_id = None
    if message.text:
        parts = message.text.strip().split()
        if len(parts) > 1:
            raw_ref = parts[1].strip()
            if raw_ref.startswith("ref_"):
                raw_ref = raw_ref[4:]
            if raw_ref.isdigit():
                ref_num = int(raw_ref)
                if ref_num != user_id:
                    referrer_id = ref_num

    conn = get_db()
    is_new = False
    try:
        c = conn.cursor()
        c.execute("SELECT user_id FROM users WHERE user_id = ?", (user_id,))
        is_new = (c.fetchone() is None)
    finally:
        conn.close()

    register_user(user_id, message.from_user.username, message.from_user.first_name)

    if is_new and referrer_id:
        process_referral(user_id, referrer_id, message.from_user.username)

    if not is_user_subscribed(user_id):
        show_force_join_screen(message.chat.id, user_id, user_name)
        return

    show_main_start_dashboard(message.chat.id, user_id, user_name)

# 1. CREATE UBUNTU VPS
def check_create_msg(m):
    if not m.text: return False
    norm = normalize_text(m.text)
    return any(w in norm for w in ["create", "ubuntu", "deploy", "launch", "start vps"])

@bot.message_handler(func=check_create_msg)
def handle_create_vps(message):
    user_id = message.from_user.id
    register_user(user_id, message.from_user.username, message.from_user.first_name)
    
    if not is_user_subscribed(user_id):
        show_force_join_screen(message.chat.id, user_id, message.from_user.first_name)
        return

    user_points = get_user_points(user_id)
    if user_id != ADMIN_ID and user_points < DEPLOY_POINTS_COST:
        show_insufficient_points_screen(message.chat.id, user_id, user_points)
        return

    token, account_name = get_user_token(user_id)
    if not token:
        blocks = [
            block_heading("🔑 Railway API Token Needed 🔑"),
            block_pullquote("Setup Instructions", "🛡️"),
            block_table([
                ["1. Open", "railway.app/account/tokens"],
                ["2. Token", "Create Personal or Workspace Token"],
                ["3. Tap", "Enter API Token button below"]
            ])
        ]
        send_rich(message.chat.id, blocks, get_login_prompt_inline())
        return

    pts_display = "Unlimited (Admin)" if user_id == ADMIN_ID else f"{user_points} Points"

    blocks = [
        block_heading("🚀 Deploy Ubuntu Container 🚀"),
        block_pullquote("Server Configuration", "⚙️"),
        block_table([
            ["Distro", "Ubuntu 24.04 LTS"],
            ["Deploy Cost", f"{DEPLOY_POINTS_COST} Points"],
            ["Your Balance", pts_display],
            ["SSH User", DEFAULT_SSH_USER],
            ["SSH Port", "22 (TCP)"]
        ])
    ]
    send_rich(message.chat.id, blocks, get_vps_deploy_inline())

# 2. STATUS
def check_status_msg(m):
    if not m.text: return False
    norm = normalize_text(m.text)
    return any(w in norm for w in ["status", "my vps", "instances", "check"])

@bot.message_handler(func=check_status_msg)
def handle_status(message):
    user_id = message.from_user.id
    if not is_user_subscribed(user_id):
        show_force_join_screen(message.chat.id, user_id, message.from_user.first_name)
        return
    show_user_vps_status(message.chat.id, user_id)

def show_user_vps_status(chat_id: int, user_id: int, message_id: int = None):
    token, account_name = get_user_token(user_id)
    instances = get_user_vps_records(user_id)
    points, ref_count = get_user_points_and_refs(user_id)
    pts_display = "Unlimited (Admin)" if user_id == ADMIN_ID else f"{points} Points"

    if not token:
        blocks = [
            block_heading("📊 VPS Status 📊"),
            block_pullquote("Account Overview", "🛡️"),
            block_table([
                ["Points Balance", pts_display],
                ["Railway Token", [{"type": "bold", "text": "🔴 Not Linked"}]]
            ])
        ]
        if message_id:
            edit_rich(chat_id, message_id, blocks, get_login_prompt_inline())
        else:
            send_rich(chat_id, blocks, get_login_prompt_inline())
        return
        
    if not instances:
        blocks = [
            block_heading("📊 VPS Status 📊"),
            block_pullquote("Active Containers", "🛡️"),
            block_table([
                ["Points Balance", pts_display],
                ["Account", account_name or "Verified Account"],
                ["Active VPS", "0 Containers Deployed"]
            ])
        ]
        markup = types.InlineKeyboardMarkup()
        markup.add(types.InlineKeyboardButton(f"🚀 {to_small_caps('deploy first vps')}", callback_data="deploy_auto", style="success"))
        if message_id:
            edit_rich(chat_id, message_id, blocks, markup)
        else:
            send_rich(chat_id, blocks, get_main_reply_keyboard(user_id))
    else:
        blocks = [
            block_heading(f"📊 Active VPS ({len(instances)}) 📊")
        ]
        for i, inst in enumerate(instances, 1):
            blocks.append(block_pullquote(f"Server #{i}: {inst['name'] or 'Ubuntu VPS'}", "🖥️"))
            blocks.append(block_table([
                ["Project ID", inst['project_id']],
                ["🌐 Host", make_in_cell_copy_btn(inst['host'])],
                ["🔌 Port", make_in_cell_copy_btn(inst['port'])],
                ["👤 User", make_in_cell_copy_btn(inst['ssh_user'])],
                ["🔑 Password", make_in_cell_copy_btn(inst['ssh_pass'])],
                ["⚡ Status", [{"type": "bold", "text": "🟢 Active 24/7"}]]
            ]))
            blocks.append(block_pullquote("Full SSH Command", "🚀"))
            blocks.append({
                "type": "paragraph",
                "text": [
                    make_cell_btn(f"ssh {inst['ssh_user']}@{inst['host']} -p {inst['port']}", "success")
                ]
            })
            
        markup = types.InlineKeyboardMarkup()
        markup.add(types.InlineKeyboardButton(f"🚀 {to_small_caps('deploy new vps')}", callback_data="deploy_auto", style="success"))
        if message_id:
            edit_rich(chat_id, message_id, blocks, markup)
        else:
            send_rich(chat_id, blocks, get_main_reply_keyboard(user_id))

# 3. SET API TOKEN
def check_token_msg(m):
    if not m.text: return False
    norm = normalize_text(m.text)
    return any(w in norm for w in ["token", "api", "key", "login"])

@bot.message_handler(func=check_token_msg)
def handle_set_token(message):
    user_id = message.from_user.id
    if not is_user_subscribed(user_id):
        show_force_join_screen(message.chat.id, user_id, message.from_user.first_name)
        return
    show_token_main_menu(message.chat.id, user_id)

def show_token_main_menu(chat_id: int, user_id: int, message_id: int = None):
    token, account_name = get_user_token(user_id)
    
    if token:
        masked_token = f"{token[:4]}****{token[-4:]}"
        blocks = [
            block_heading("🔑 Railway Account 🔑"),
            block_pullquote("Connected Profile", "👤"),
            block_table([
                ["Account", account_name or "Connected"],
                ["Token", masked_token],
                ["Status", [{"type": "bold", "text": "🟢 Verified"}]]
            ])
        ]
        markup = get_logged_in_inline()
    else:
        blocks = [
            block_heading("🔑 Railway API Token 🔑"),
            block_pullquote("Quick Setup", "📖"),
            block_table([
                ["1. Link", "railway.app/account/tokens"],
                ["2. Token", "Create Personal API Token"],
                ["3. Tap", "Enter API Token button below"]
            ])
        ]
        markup = get_login_prompt_inline()

    if message_id:
        edit_rich(chat_id, message_id, blocks, markup)
    else:
        res = send_rich(chat_id, blocks, markup)
        if res and res.get("ok"):
            if user_id not in USER_SESSIONS:
                USER_SESSIONS[user_id] = {}
            USER_SESSIONS[user_id]["prompt_msg_id"] = res["result"]["message_id"]

def prompt_user_for_token(chat_id: int, user_id: int, message_id: int):
    blocks = [
        block_heading("🔑 Enter Railway Token 🔑"),
        block_pullquote("Paste Token", "📝"),
        block_paragraph(["Please paste your Railway API token in this chat:"])
    ]
    markup = get_token_input_inline()
    edit_rich(chat_id, message_id, blocks, markup)

    if user_id not in USER_SESSIONS:
        USER_SESSIONS[user_id] = {}
    USER_SESSIONS[user_id]["prompt_msg_id"] = message_id
    
    bot.register_next_step_handler_by_chat_id(chat_id, process_token_input)

def process_token_input(message):
    if not message.text:
        return

    user_id = message.from_user.id
    chat_id = message.chat.id
    raw_text = message.text.strip()
    norm = normalize_text(raw_text)
    
    target_msg_id = USER_SESSIONS.get(user_id, {}).get("prompt_msg_id")

    if any(btn_kw in norm for btn_kw in ["create", "status", "guide", "developer", "admin", "cancel", "/cancel"]):
        try:
            bot.delete_message(chat_id, message.message_id)
        except Exception:
            pass
        if target_msg_id:
            show_token_main_menu(chat_id, user_id, target_msg_id)
        return

    try:
        bot.delete_message(chat_id, message.message_id)
    except Exception:
        pass

    if raw_text.startswith("/token"):
        parts = raw_text.split(maxsplit=1)
        token = parts[1].strip() if len(parts) > 1 else ""
    else:
        token = raw_text

    verifying_blocks = [
        block_heading("⏳ Verifying Token ⏳"),
        block_pullquote("Authenticating", "⚙️"),
        block_paragraph(["Verifying credentials with Railway cloud..."])
    ]
    if target_msg_id:
        edit_rich(chat_id, target_msg_id, verifying_blocks)

    if not token or len(token) < 10:
        err_blocks = [
            block_heading("❌ Invalid Format ❌"),
            block_pullquote("Requirements", "⚠️"),
            block_table([
                ["Format", "Must start with rwy_..."],
                ["Help", "railway.app/account/tokens"]
            ])
        ]
        markup = types.InlineKeyboardMarkup()
        markup.add(types.InlineKeyboardButton(f"🔄 {to_small_caps('try again')}", callback_data="action_enter_token", style="primary"))
        markup.add(types.InlineKeyboardButton(f"🔙 {to_small_caps('back')}", callback_data="action_back_token_menu", style="danger"))
        if target_msg_id:
            edit_rich(chat_id, target_msg_id, err_blocks, markup)
        else:
            send_rich(chat_id, err_blocks, markup)
        return

    is_valid, user_info = verify_railway_token(token)
    
    if not is_valid:
        error_msg = str(user_info)
        fail_blocks = [
            block_heading("❌ Verification Failed ❌"),
            block_pullquote("Error Details", "⚠️"),
            block_table([
                ["Error", error_msg[:40]],
                ["Status", "Inactive or Invalid Permissions"]
            ])
        ]
        markup = types.InlineKeyboardMarkup()
        markup.add(types.InlineKeyboardButton(f"🔄 {to_small_caps('try again')}", callback_data="action_enter_token", style="primary"))
        markup.add(types.InlineKeyboardButton(f"🔙 {to_small_caps('back')}", callback_data="action_back_token_menu", style="danger"))
        if target_msg_id:
            edit_rich(chat_id, target_msg_id, fail_blocks, markup)
        else:
            send_rich(chat_id, fail_blocks, markup)
        return

    account_label = user_info.get("email") or user_info.get("name") or "Verified Account"
    masked_token = f"{token[:4]}****{token[-4:]}"
    
    set_user_token(user_id, token, account_label)

    succ_blocks = [
        block_heading("🎉 Account Connected 🎉"),
        block_pullquote("Profile Unlocked", "👤"),
        block_table([
            ["Account", account_label],
            ["Token", masked_token],
            ["Status", [{"type": "bold", "text": "🟢 Verified & Ready"}]]
        ])
    ]
    markup = get_logged_in_inline()
    
    if target_msg_id:
        edit_rich(chat_id, target_msg_id, succ_blocks, markup)
    else:
        send_rich(chat_id, succ_blocks, markup)

# 4. REFER & EARN
def check_refer_msg(m):
    if not m.text: return False
    norm = normalize_text(m.text)
    return any(w in norm for w in ["refer", "earn", "invite", "points", "point", "ref"])

@bot.message_handler(func=check_refer_msg)
@bot.message_handler(commands=["refer", "points", "invite"])
def handle_refer_earn(message):
    user_id = message.from_user.id
    if not is_user_subscribed(user_id):
        show_force_join_screen(message.chat.id, user_id, message.from_user.first_name)
        return
    show_refer_earn_screen(message.chat.id, user_id)

# 5. DEVELOPER & SUPPORT (DIRECT CHAT BUTTON)
def check_support_msg(m):
    if not m.text: return False
    norm = normalize_text(m.text)
    return any(w in norm for w in ["support", "developer", "admin contact", "dev"])

@bot.message_handler(commands=["developer", "support", "dev"])
@bot.message_handler(func=check_support_msg)
def handle_support(message):
    user_id = message.from_user.id
    if not is_user_subscribed(user_id):
        show_force_join_screen(message.chat.id, user_id, message.from_user.first_name)
        return

    blocks = [
        block_heading("💻 Developer & Support 💻"),
        block_pullquote("Developer & Admin Profile", "🛠️"),
        block_table([
            ["Developer", "M0NST4R"],
            ["Developer ID", str(ADMIN_ID)],
            ["Role", "System Administrator"],
            ["Bot Handle", "@Railwayvps7bot"],
            ["Engine", "Railway Cloud v2.5 Pro"]
        ]),
        block_pullquote("Direct Chat", "💬"),
        block_paragraph(["Tap the button below to start a direct 1-on-1 chat with Developer:"])
    ]
    markup = types.InlineKeyboardMarkup(row_width=1)
    markup.add(
        types.InlineKeyboardButton(f"💬 {to_small_caps('chat with monster')}", url=f"tg://openmessage?user_id={ADMIN_ID}", style="success")
    )
    send_rich(message.chat.id, blocks, markup)

# ==========================================
# 🛠️ ADMIN PANEL & MANAGEMENT (BOLD TOOLS)
# ==========================================
def check_admin_msg(m):
    if not m.text: return False
    norm = normalize_text(m.text)
    return any(w in norm for w in ["admin", "admin panel", "panel"]) and m.from_user.id == ADMIN_ID

@bot.message_handler(commands=["admin"])
@bot.message_handler(func=check_admin_msg)
def cmd_admin_panel(message):
    user_id = message.from_user.id
    if user_id != ADMIN_ID:
        bot.reply_to(message, "❌ Unauthorized access.")
        return

    show_admin_panel(message.chat.id)

def show_admin_panel(chat_id: int, message_id: int = None):
    total, auth, pending, vps_count = get_db_stats()
    
    blocks = [
        block_heading("🛠️ Master Admin Terminal 🛠️"),
        block_pullquote("Live Node Metrics", "🛠️"),
        block_table([
            ["👥 Total Users", f"{total} (🟢 {auth} | ⏳ {pending})"],
            ["🖥️ Active VPS", f"{vps_count} Containers"],
            ["⚡ Engine Status", "🟢 Online • Normal"],
            ["🗄️ Database", "SQLite • Persistent"]
        ])
    ]
    markup = get_admin_dashboard_inline()
    
    if message_id:
        edit_rich(chat_id, message_id, blocks, markup)
    else:
        send_rich(chat_id, blocks, markup)

# DIRECT /authorize & /unauthorize COMMANDS
@bot.message_handler(commands=["authorize", "auth"])
def cmd_auth_direct(message):
    if message.from_user.id != ADMIN_ID:
        return
    parts = message.text.split(maxsplit=1)
    if len(parts) < 2:
        bot.reply_to(message, "❌ Usage: /authorize [user_id]")
        return
    try:
        target_id = int(parts[1].strip())
        set_authorization(target_id, True)
        bot.reply_to(message, f"✅ User <code>{target_id}</code> is now authorized!")
        try:
            notify_blocks = [
                block_heading("🎉 Account Authorized 🎉"),
                block_pullquote("Full Access Granted", "🟢"),
                block_paragraph(["Your account has been authorized by admin! Send /start to load your VPS dashboard."])
            ]
            send_rich(target_id, notify_blocks, get_main_reply_keyboard(target_id))
        except Exception:
            pass
    except ValueError:
        bot.reply_to(message, "❌ Invalid user ID.")

@bot.message_handler(commands=["unauthorize", "unauth"])
def cmd_unauth_direct(message):
    if message.from_user.id != ADMIN_ID:
        return
    parts = message.text.split(maxsplit=1)
    if len(parts) < 2:
        bot.reply_to(message, "❌ Usage: /unauthorize [user_id]")
        return
    try:
        target_id = int(parts[1].strip())
        set_authorization(target_id, False)
        bot.reply_to(message, f"🔴 User <code>{target_id}</code> is now unauthorized.")
        try:
            show_unauthorized_screen(target_id, target_id)
        except Exception:
            pass
    except ValueError:
        bot.reply_to(message, "❌ Invalid user ID.")

# COMMAND /broadcast
@bot.message_handler(commands=["broadcast"])
def cmd_broadcast(message):
    if message.from_user.id != ADMIN_ID:
        return
    parts = message.text.split(maxsplit=1)
    if len(parts) < 2:
        prompt_broadcast(message.chat.id)
    else:
        execute_broadcast(message.chat.id, parts[1])

def prompt_broadcast(chat_id: int, message_id: int = None):
    blocks = [
        block_heading("📢 Broadcast Announcement 📢"),
        block_pullquote("Send Announcement", "📝"),
        block_paragraph(["Please send the announcement text to broadcast to all users:"])
    ]
    markup = types.InlineKeyboardMarkup()
    markup.add(types.InlineKeyboardButton(f"🔙 {to_small_caps('back to panel')}", callback_data="admin_back_panel", style="primary"))
    
    if message_id:
        edit_rich(chat_id, message_id, blocks, markup)
        bot.register_next_step_handler_by_chat_id(chat_id, handle_broadcast_input)
        return

    res = send_rich(chat_id, blocks, markup)
    if res and res.get("ok"):
        bot.register_next_step_handler_by_chat_id(chat_id, handle_broadcast_input)

def handle_broadcast_input(message):
    if not message.text or message.text.strip().lower() == "/cancel":
        bot.send_message(message.chat.id, "❌ Broadcast cancelled.")
        return
    execute_broadcast(message.chat.id, message.text)

def execute_broadcast(admin_chat_id: int, broadcast_text: str):
    users = get_all_users()
    total = len(users)
    sent_count = 0
    fail_count = 0
    
    prog = bot.send_message(admin_chat_id, f"⏳ Sending broadcast to {total} users...")
    
    ann_blocks = [
        block_heading("📢 Official Announcement 📢"),
        block_pullquote("Notice From Administrator", "⚡"),
        block_paragraph([broadcast_text])
    ]

    for u in users:
        uid = u["user_id"]
        try:
            send_rich(uid, ann_blocks)
            sent_count += 1
        except Exception:
            fail_count += 1
            
    summary_blocks = [
        block_heading("🎉 Broadcast Completed 🎉"),
        block_pullquote("Summary", "📤"),
        block_table([
            ["Delivered", str(sent_count)],
            ["Failed", str(fail_count)],
            ["Total Targets", str(total)]
        ])
    ]
    edit_rich(admin_chat_id, prog.message_id, summary_blocks)

# COMMAND /file OR /getcode
@bot.message_handler(commands=["file", "getcode"])
def cmd_send_file(message):
    if message.from_user.id != ADMIN_ID:
        return
    send_source_file_to_admin(message.chat.id)

def send_source_file_to_admin(chat_id: int, message_id: int = None):
    file_path = "/home/ipx/railway-vps-bot/bot.py"
    if not os.path.exists(file_path):
        bot.send_message(chat_id, "❌ Source file not found.")
        return

    file_size_kb = round(os.path.getsize(file_path) / 1024, 1)

    prep_blocks = [
        block_heading("📁 Source Code Delivery 📁"),
        block_pullquote("File Manifest", "📄"),
        block_table([
            ["File", "bot.py"],
            ["Size", f"{file_size_kb} KB"],
            ["Engine", "Pullquote & Rich Table"],
            ["Database", "SQLite Persistent"]
        ])
    ]
    
    if message_id:
        edit_rich(chat_id, message_id, prep_blocks)

    with open(file_path, "rb") as doc:
        bot.send_document(
            chat_id=chat_id,
            document=doc,
            caption="📁 <b>Railway VPS Bot Complete Source Code</b>\n🛠️ <i>Bold Crossed Tools Admin & Pullquote Architecture</i>"
        )

    deliv_blocks = [
        block_heading("✅ Source Delivered 📁"),
        block_pullquote("Receipt", "📥"),
        block_table([
            ["File", "bot.py"],
            ["Status", "Delivered in chat above"]
        ])
    ]
    markup = types.InlineKeyboardMarkup()
    markup.add(types.InlineKeyboardButton(f"🔙 {to_small_caps('back to panel')}", callback_data="admin_back_panel", style="primary"))
    send_rich(chat_id, deliv_blocks, markup)

# COMMAND /post OR /promopost
@bot.message_handler(commands=["post", "promopost"])
def cmd_post_promo(message):
    if message.from_user.id != ADMIN_ID:
        return
    send_channel_promo_post(message.chat.id)

# Fallback for plain messages & rich messages
@bot.message_handler(content_types=['text', 'rich_message', 'photo', 'document'], func=lambda m: True)
def handle_fallback(message):
    user_id = message.from_user.id
    
    # 1. Force Channel Subscription Check
    if not is_user_subscribed(user_id):
        show_force_join_screen(message.chat.id, user_id, message.from_user.first_name)
        return

    blocks = [
        block_heading("⚡ Railway VPS Manager ⚡"),
        block_pullquote("Navigation", "💡"),
        block_paragraph(["Please use the menu buttons below:"])
    ]
    send_rich(message.chat.id, blocks, get_main_reply_keyboard(user_id))

# ==========================================
# 🔘 INLINE CALLBACKS
# ==========================================
@bot.callback_query_handler(func=lambda call: True)
def handle_callbacks(call):
    user_id = call.from_user.id
    chat_id = call.message.chat.id
    bot.answer_callback_query(call.id)
    
    # Verify Channel Subscription Callback
    if call.data == "check_fsub":
        if is_user_subscribed(user_id):
            bot.answer_callback_query(call.id, "✅ Channel membership verified!", show_alert=True)
            show_main_start_dashboard(chat_id, user_id, call.from_user.first_name, call.message.message_id)
        else:
            bot.answer_callback_query(call.id, "⚠️ You have not joined yet! Please join @DKEARNING3 first.", show_alert=True)
        return

    # Refer & Earn Callback
    if call.data == "action_refer_earn":
        show_refer_earn_screen(chat_id, user_id, call.message.message_id)
        return

    # Admin Give Points Callback
    if call.data == "admin_give_points":
        if user_id != ADMIN_ID: return
        give_pts_blocks = [
            block_heading("🎁 Add User Points 🎁"),
            block_pullquote("Admin Credit Terminal", "💳"),
            block_paragraph([
                "Send Telegram User ID and Points count separated by a space:",
                "Example: <code>8918073744 10</code>"
            ])
        ]
        markup = types.InlineKeyboardMarkup()
        markup.add(types.InlineKeyboardButton(f"🔙 {to_small_caps('back to panel')}", callback_data="admin_back_panel", style="primary"))
        edit_rich(chat_id, call.message.message_id, give_pts_blocks, markup)
        bot.register_next_step_handler_by_chat_id(chat_id, handle_admin_points_input)
        return

    # Gatekeeper: ensure user joined channel before executing any other callback
    if not is_user_subscribed(user_id):
        bot.answer_callback_query(call.id, "⚠️ Please join @DKEARNING3 first!", show_alert=True)
        show_force_join_screen(chat_id, user_id, call.from_user.first_name, call.message.message_id)
        return

    if call.data == "cancel_action":
        cancel_blocks = [
            block_heading("❌ Action Cancelled ❌"),
            block_pullquote("Status", "💡"),
            block_paragraph(["The previous operation was cancelled. Use menu buttons below."])
        ]
        edit_rich(chat_id, call.message.message_id, cancel_blocks)
        return

    # Dynamic Admin Logo Selector
    if call.data.startswith("set_logo_"):
        if user_id != ADMIN_ID: return
        logo_choice = call.data.replace("set_logo_", "")
        logos = {
            "1": ("⚒️", "Crossed Hammer & Pick"),
            "2": ("🛠️", "Bold Hammer & Wrench"),
            "3": ("⚔️", "Crossed Heavy Blades"),
            "4": ("🛡️", "Bold Guardian Shield"),
            "5": ("🔱", "Golden Trident Emblem"),
        }
        if logo_choice in logos:
            new_emoji, name = logos[logo_choice]
            global BTN_TEXT_ADMIN
            BTN_TEXT_ADMIN = f"{new_emoji} {to_small_caps('admin panel')}"
            bot.answer_callback_query(call.id, f"✅ Selected: {new_emoji} ({name})!", show_alert=True)
            
            confirm_blocks = [
                block_heading(f"{new_emoji} Admin Logo Set {new_emoji}"),
                block_pullquote("Active Setting", "✅"),
                block_table([
                    ["Selected Logo", new_emoji],
                    ["Style", name],
                    ["Button Text", BTN_TEXT_ADMIN]
                ]),
                block_paragraph([f"Main menu keyboard is now updated with {new_emoji}!"])
            ]
            edit_rich(chat_id, call.message.message_id, confirm_blocks)
            send_rich(chat_id, [
                block_heading(f"{new_emoji} Keyboard Refreshed {new_emoji}"),
                block_pullquote("Live UI", "⚡"),
                block_paragraph([f"Admin button is now set to {BTN_TEXT_ADMIN}."])
            ], get_main_reply_keyboard(user_id))
        return

    # Check status for unauthorized user
    if call.data == "check_my_auth_status":
        if is_authorized(user_id):
            auth_blocks = [
                block_heading("🎉 You Are Authorized 🎉"),
                block_pullquote("Access Unlocked", "🟢"),
                block_paragraph(["Your account is authorized! Send /start to load your dashboard."])
            ]
            edit_rich(chat_id, call.message.message_id, auth_blocks)
        else:
            bot.answer_callback_query(call.id, "⏳ Your request is still pending admin approval. Please wait!", show_alert=True)
        return

    # User requesting authorization (WITH ANTI-SPAM GUARD!)
    if call.data.startswith("req_auth_"):
        req_uid = int(call.data.replace("req_auth_", ""))
        
        if is_request_pending(req_uid):
            bot.answer_callback_query(call.id, "⚠️ Your request is already pending with admin. Please wait!", show_alert=True)
            return

        set_request_pending(req_uid, True)

        pending_blocks = [
            block_heading("⏳ Request Delivered ⏳"),
            block_pullquote("Status Information", "🛡️"),
            block_table([
                ["User ID", str(req_uid)],
                ["Status", [{"type": "bold", "text": "⏳ Pending Approval"}]]
            ])
        ]
        markup = types.InlineKeyboardMarkup()
        markup.add(types.InlineKeyboardButton(f"🔄 {to_small_caps('check status')}", callback_data="check_my_auth_status", style="primary"))
        edit_rich(chat_id, call.message.message_id, pending_blocks, markup)

        # Send notification to Admin (Crossed Hammers)
        admin_alert_blocks = [
            block_heading("🔔 New Access Request 🔔"),
            block_pullquote("Applicant Details", "👤"),
            block_table([
                ["User", f"{call.from_user.first_name} (@{call.from_user.username or 'none'})"],
                ["User ID", str(req_uid)]
            ])
        ]
        adm_markup = types.InlineKeyboardMarkup(row_width=2)
        adm_markup.add(
            types.InlineKeyboardButton(f"🟢 {to_small_caps('authorize')}", callback_data=f"adm_approve_{req_uid}", style="success"),
            types.InlineKeyboardButton(f"🔴 {to_small_caps('reject')}", callback_data=f"adm_reject_{req_uid}", style="danger")
        )
        try:
            send_rich(ADMIN_ID, admin_alert_blocks, adm_markup)
        except Exception:
            pass
        return

    # Admin Approve via Button
    if call.data.startswith("adm_approve_"):
        if user_id != ADMIN_ID: return
        target_uid = int(call.data.replace("adm_approve_", ""))
        set_authorization(target_uid, True)
        
        adm_done_blocks = [
            block_heading("✅ User Authorized ✅"),
            block_pullquote("Operation Complete", "🟢"),
            block_table([
                ["Target ID", str(target_uid)],
                ["Status", [{"type": "bold", "text": "Authorized Successfully"}]]
            ])
        ]
        edit_rich(chat_id, call.message.message_id, adm_done_blocks)
        try:
            user_notif_blocks = [
                block_heading("🎉 Account Authorized 🎉"),
                block_pullquote("Full Access Granted", "🟢"),
                block_paragraph(["Your account has been authorized by admin! Send /start to load your VPS dashboard."])
            ]
            send_rich(target_uid, user_notif_blocks, get_main_reply_keyboard(target_uid))
        except Exception:
            pass
        return

    # Admin Reject via Button
    if call.data.startswith("adm_reject_"):
        if user_id != ADMIN_ID: return
        target_uid = int(call.data.replace("adm_reject_", ""))
        set_authorization(target_uid, False)
        
        adm_rej_blocks = [
            block_heading("🔴 Request Rejected 🔴"),
            block_pullquote("Operation Complete", "⚠️"),
            block_table([
                ["Target ID", str(target_uid)],
                ["Status", [{"type": "bold", "text": "Rejected"}]]
            ])
        ]
        edit_rich(chat_id, call.message.message_id, adm_rej_blocks)
        try:
            show_unauthorized_screen(target_uid, target_uid)
        except Exception:
            pass
        return

    # Admin Dashboard Actions
    if call.data == "admin_broadcast":
        if user_id != ADMIN_ID: return
        prompt_broadcast(chat_id, call.message.message_id)
        return

    if call.data == "admin_send_file":
        if user_id != ADMIN_ID: return
        send_source_file_to_admin(chat_id, call.message.message_id)
        return

    if call.data == "admin_channel_promo":
        if user_id != ADMIN_ID: return
        send_channel_promo_post(chat_id)
        bot.answer_callback_query(call.id, "✅ Official Channel Promo Post sent!", show_alert=True)
        return

    if call.data == "admin_user_list":
        if user_id != ADMIN_ID: return
        users = get_all_users()
        rows = []
        for u in users[:25]:
            status = "🟢" if u["is_authorized"] else ("⏳" if u["request_pending"] else "🔴")
            rows.append([f"{status} {u['first_name']}", str(u['user_id'])])
        
        list_blocks = [
            block_heading(f"📋 Users ({len(users)}) 📋"),
            block_pullquote("Directory", "👥"),
            block_table(rows)
        ]
        if len(users) > 25:
            list_blocks.append(block_paragraph([f"...and {len(users) - 25} more users."]))
            
        markup = types.InlineKeyboardMarkup()
        markup.add(types.InlineKeyboardButton(f"🔙 {to_small_caps('back to panel')}", callback_data="admin_back_panel", style="primary"))
        edit_rich(chat_id, call.message.message_id, list_blocks, markup)
        return

    if call.data == "admin_back_panel":
        if user_id != ADMIN_ID: return
        show_admin_panel(chat_id, call.message.message_id)
        return

    if call.data == "admin_auth_user":
        if user_id != ADMIN_ID: return
        auth_in_blocks = [
            block_heading("🟢 Authorize User 🟢"),
            block_pullquote("Enter User ID", "📝"),
            block_paragraph(["Send the numeric Telegram User ID to authorize:"])
        ]
        markup = types.InlineKeyboardMarkup()
        markup.add(types.InlineKeyboardButton(f"🔙 {to_small_caps('back to panel')}", callback_data="admin_back_panel", style="primary"))
        edit_rich(chat_id, call.message.message_id, auth_in_blocks, markup)
        bot.register_next_step_handler_by_chat_id(chat_id, handle_admin_auth_input)
        return

    if call.data == "admin_unauth_user":
        if user_id != ADMIN_ID: return
        unauth_in_blocks = [
            block_heading("🔴 Unauthorize User 🔴"),
            block_pullquote("Enter User ID", "⚠️"),
            block_paragraph(["Send the numeric Telegram User ID to unauthorize:"])
        ]
        markup = types.InlineKeyboardMarkup()
        markup.add(types.InlineKeyboardButton(f"🔙 {to_small_caps('back to panel')}", callback_data="admin_back_panel", style="primary"))
        edit_rich(chat_id, call.message.message_id, unauth_in_blocks, markup)
        bot.register_next_step_handler_by_chat_id(chat_id, handle_admin_unauth_input)
        return

    # Enter token button clicked
    if call.data == "action_enter_token":
        prompt_user_for_token(chat_id, user_id, call.message.message_id)
        return

    # Back button clicked
    if call.data == "action_back_token_menu":
        show_token_main_menu(chat_id, user_id, call.message.message_id)
        return

    # Logout
    if call.data == "action_logout":
        set_user_token(user_id, "", "")
        show_token_main_menu(chat_id, user_id, call.message.message_id)
        return

    # View VPS Status Callback
    if call.data == "action_view_status":
        show_user_vps_status(chat_id, user_id, call.message.message_id)
        return

    # Deploy action (ANIMATED LIVE PROGRESS BAR)
    if call.data in ["deploy_auto", "deploy_custom"]:
        # Enforce Points requirement: DEPLOY_POINTS_COST point per deploy (Admin is exempt)
        user_points = get_user_points(user_id)
        if user_id != ADMIN_ID and user_points < DEPLOY_POINTS_COST:
            show_insufficient_points_screen(chat_id, user_id, user_points, call.message.message_id)
            return

        token, account_name = get_user_token(user_id)
        if not token:
            lock_blocks = [
                block_heading("🔒 Token Required 🔒"),
                block_pullquote("Notice", "⚠️"),
                block_paragraph(["Please link your Railway API token first."])
            ]
            send_rich(chat_id, lock_blocks, get_login_prompt_inline())
            return

        ssh_user = DEFAULT_SSH_USER
        ssh_pass = DEFAULT_SSH_PASS
        
        if call.data == "deploy_custom":
            ssh_pass = f"Pass{random.randint(1000, 9999)}@"
        
        # Initial animated progress stage
        init_blocks = [
            block_heading("🚀 Deploying Ubuntu VPS 🚀"),
            block_pullquote("Step 1/4: Project Allocation", "⚙️"),
            block_table([
                ["Progress", "[ ▓░░░░░░░░░ ] 10%"],
                ["Target OS", "Ubuntu 24.04 LTS"],
                ["Phase", "Project Allocation"],
                ["Operation", "Allocating cloud project on Railway..."]
            ])
        ]
        
        prog_res = edit_rich(chat_id, call.message.message_id, init_blocks)
        if not prog_res or not prog_res.get("ok"):
            prog_res = send_rich(chat_id, init_blocks)

        prog_mid = call.message.message_id
        if prog_res and "result" in prog_res and prog_res["result"].get("message_id"):
            prog_mid = prog_res["result"]["message_id"]

        def on_step_progress(percent, step_num, total_steps, step_name, step_detail):
            if not prog_mid:
                return
            filled = max(1, min(10, int(round(percent / 10))))
            bar = "▓" * filled + "░" * (10 - filled)
            stage_blocks = [
                block_heading("🚀 Deploying Ubuntu VPS 🚀"),
                block_pullquote(f"Step {step_num}/{total_steps}: {step_name}", "⚙️"),
                block_table([
                    ["Progress", f"[ {bar} ] {percent}%"],
                    ["Target OS", "Ubuntu 24.04 LTS"],
                    ["Phase", step_name],
                    ["Operation", step_detail]
                ])
            ]
            try:
                edit_rich(chat_id, prog_mid, stage_blocks)
            except Exception:
                pass

        p_name = f"vps-{call.from_user.username or user_id}-{random.randint(100, 999)}"
        success, result = railway_deploy_ubuntu_vps(token, p_name, ssh_user, ssh_pass, on_progress=on_step_progress)

        if success:
            if user_id != ADMIN_ID:
                deduct_user_points(user_id, DEPLOY_POINTS_COST)
            rem_points = get_user_points(user_id)
            rem_display = "Unlimited (Admin)" if user_id == ADMIN_ID else f"{rem_points} Points"

            proj_id = result.get("projectId")
            proxy = result.get("proxy") or {}
            host = (proxy.get("domain") or "roundhouse.proxy.rlwy.net").rstrip('.')
            port = proxy.get("proxyPort", 22)
            
            add_vps_record(user_id, proj_id, "Ubuntu 24.04 LTS", ssh_user, ssh_pass, host, port)

            succ_blocks = [
                block_heading("🎉 VPS Deployed Successfully! 🎉"),
                block_pullquote("Server Node Credentials", "🔐"),
                block_table([
                    ["OS Version", "Ubuntu 24.04 LTS (Noble)"],
                    ["🌐 Host", make_in_cell_copy_btn(host)],
                    ["🔌 Port", make_in_cell_copy_btn(port)],
                    ["👤 User", make_in_cell_copy_btn(ssh_user)],
                    ["🔑 Password", make_in_cell_copy_btn(ssh_pass)],
                    ["⚡ Status", [{"type": "bold", "text": "🟢 Active 24/7"}]],
                    ["🎁 Points Left", rem_display]
                ]),
                block_pullquote("Full SSH Command", "🚀"),
                {
                    "type": "paragraph",
                    "text": [
                        make_cell_btn(f"ssh {ssh_user}@{host} -p {port}", "success")
                    ]
                }
            ]
            succ_markup = get_vps_copy_keyboard(host, port, ssh_user, ssh_pass)
            if prog_mid:
                edit_rich(chat_id, prog_mid, succ_blocks, succ_markup)
            else:
                send_rich(chat_id, succ_blocks, succ_markup)
        else:
            fail_blocks = [
                block_heading("❌ Deployment Failed ❌"),
                block_pullquote("Error Details", "⚠️"),
                block_table([
                    ["Status", [{"type": "bold", "text": "🔴 Failed"}]],
                    ["Reason", str(result)[:60]]
                ]),
                block_paragraph([f"Details: {result}"])
            ]
            fail_markup = types.InlineKeyboardMarkup()
            fail_markup.add(types.InlineKeyboardButton(f"🔄 {to_small_caps('retry deploy')}", callback_data="deploy_auto", style="danger"))
            if prog_mid:
                edit_rich(chat_id, prog_mid, fail_blocks, fail_markup)
            else:
                send_rich(chat_id, fail_blocks, fail_markup)

def handle_admin_points_input(message):
    if not message.text or message.text.strip().lower() in ["/cancel", "cancel"]:
        bot.send_message(message.chat.id, "❌ Operation cancelled.")
        return
    parts = message.text.strip().split()
    if len(parts) < 2:
        bot.send_message(message.chat.id, "❌ Invalid format. Please provide: <code>user_id points</code>\nExample: <code>8918073744 10</code>")
        return
    try:
        target_id = int(parts[0])
        pts_amount = int(parts[1])
        if pts_amount <= 0:
            bot.send_message(message.chat.id, "❌ Points must be a positive integer.")
            return
        add_user_points(target_id, pts_amount)
        new_pts, _ = get_user_points_and_refs(target_id)
        bot.send_message(message.chat.id, f"✅ Successfully credited <b>+{pts_amount} points</b> to user <code>{target_id}</code>! New Balance: <b>{new_pts} points</b>.")
        try:
            credit_blocks = [
                block_heading("🎁 Points Received! 🎁"),
                block_pullquote("Admin Reward", "🎉"),
                block_table([
                    ["Credited", f"+{pts_amount} Points"],
                    ["New Balance", f"{new_pts} Points"],
                    ["Deploy Cost", f"{DEPLOY_POINTS_COST} Point / VPS"]
                ]),
                block_paragraph(["You can now use your points to deploy a 24/7 Ubuntu VPS!"])
            ]
            deploy_markup = types.InlineKeyboardMarkup()
            deploy_markup.add(types.InlineKeyboardButton(f"🚀 {to_small_caps('deploy vps')}", callback_data="deploy_auto", style="success"))
            send_rich(target_id, credit_blocks, deploy_markup)
        except Exception:
            pass
    except ValueError:
        bot.send_message(message.chat.id, "❌ Invalid numbers. Please provide numeric User ID and Points.")

@bot.message_handler(commands=["givepoints", "addpoints"])
def cmd_give_points_command(message):
    if message.from_user.id != ADMIN_ID:
        return
    parts = message.text.strip().split()
    if len(parts) < 3:
        bot.reply_to(message, "❌ Usage: <code>/givepoints user_id points</code>\nExample: <code>/givepoints 8918073744 10</code>")
        return
    try:
        target_id = int(parts[1])
        pts_amount = int(parts[2])
        if pts_amount <= 0:
            bot.reply_to(message, "❌ Points must be a positive integer.")
            return
        add_user_points(target_id, pts_amount)
        new_pts, _ = get_user_points_and_refs(target_id)
        bot.reply_to(message, f"✅ Successfully credited <b>+{pts_amount} points</b> to user <code>{target_id}</code>! New Balance: <b>{new_pts} points</b>.")
        try:
            credit_blocks = [
                block_heading("🎁 Points Received! 🎁"),
                block_pullquote("Admin Reward", "🎉"),
                block_table([
                    ["Credited", f"+{pts_amount} Points"],
                    ["New Balance", f"{new_pts} Points"],
                    ["Deploy Cost", f"{DEPLOY_POINTS_COST} Point / VPS"]
                ]),
                block_paragraph(["You can now use your points to deploy a 24/7 Ubuntu VPS!"])
            ]
            deploy_markup = types.InlineKeyboardMarkup()
            deploy_markup.add(types.InlineKeyboardButton(f"🚀 {to_small_caps('deploy vps')}", callback_data="deploy_auto", style="success"))
            send_rich(target_id, credit_blocks, deploy_markup)
        except Exception:
            pass
    except ValueError:
        bot.reply_to(message, "❌ Invalid numbers. Usage: <code>/givepoints user_id points</code>")

def handle_admin_auth_input(message):
    if not message.text or message.text.strip().lower() == "/cancel":
        bot.send_message(message.chat.id, "❌ Operation cancelled.")
        return
    try:
        target_id = int(message.text.strip())
        set_authorization(target_id, True)
        bot.send_message(message.chat.id, f"✅ User <code>{target_id}</code> authorized successfully!")
        try:
            notif_blocks = [
                block_heading("🎉 Account Authorized 🎉"),
                block_pullquote("Admin Approval", "🟢"),
                block_paragraph(["Your account has been authorized by admin! Send /start to load your dashboard."])
            ]
            send_rich(target_id, notif_blocks, get_main_reply_keyboard(target_id))
        except Exception:
            pass
    except ValueError:
        bot.send_message(message.chat.id, "❌ Invalid user ID. Please provide numeric ID.")

def handle_admin_unauth_input(message):
    if not message.text or message.text.strip().lower() == "/cancel":
        bot.send_message(message.chat.id, "❌ Operation cancelled.")
        return
    try:
        target_id = int(message.text.strip())
        set_authorization(target_id, False)
        bot.send_message(message.chat.id, f"🔴 User <code>{target_id}</code> is now unauthorized.")
        try:
            show_unauthorized_screen(target_id, target_id)
        except Exception:
            pass
    except ValueError:
        bot.send_message(message.chat.id, "❌ Invalid user ID. Please provide numeric ID.")

# ==========================================
# 🚀 MAIN ENTRY POINT
# ==========================================
if __name__ == "__main__":
    print(f"[{to_small_caps('railway vps bot')}] 🚀 @Railwayvps7bot started with Bold Cross Hammer Admin & M0NST4R Developer ID!")
    bot.infinity_polling(skip_pending=False)
