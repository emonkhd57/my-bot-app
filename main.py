import asyncio
import io
import json
import os
import re
import threading
import firebase_admin
from firebase_admin import credentials, firestore
from flask import Flask
from openpyxl import Workbook, load_workbook
from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputFile,
    ReplyKeyboardMarkup,
    Update,
)
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

# --- কনফিগারেশন ---
BOT_TOKEN = os.environ.get("BOT_TOKEN", "YOUR_BOT_TOKEN_HERE")
ADMIN_ID = int(os.environ.get("ADMIN_ID", "123456789"))
BKASH_NUMBER = os.environ.get("BKASH_NUMBER", "01XXXXXXXXX")
NAGAD_NUMBER = os.environ.get("NAGAD_NUMBER", "01XXXXXXXXX")
SUPPORT_USERNAME = os.environ.get("SUPPORT_USERNAME", "help100k").lstrip("@")
FIREBASE_JSON = os.environ.get("FIREBASE_JSON", "")

DEFAULT_PRICE = 1.0
TRX_PATTERN = re.compile(r"^(?=.*[A-Za-z])(?=.*\d)[A-Za-z0-9]{8,30}$")

MENU_BUTTONS = {
    "Buy Meta AI",
    "Add Money",
    "Profile",
    "Help",
    "Admin Panel",
}


def init_firestore():
    if not firebase_admin._apps:
        if not FIREBASE_JSON:
            raise RuntimeError("FIREBASE_JSON environment variable is missing!")
        cred_dict = json.loads(FIREBASE_JSON)
        cred = credentials.Certificate(cred_dict)
        firebase_admin.initialize_app(cred)
    return firestore.client()


fs_db = init_firestore()
state_doc_ref = fs_db.collection("telegram_bot_state").document("main_state")


def default_state():
    return {
        "users": {},
        "number_stock": 0,
        "real_items": [],
        "price": DEFAULT_PRICE,
        "deposits": {},
        "payment_methods": {
            "Bkash": {
                "address": BKASH_NUMBER,
                "min": 100.0,
                "max": 10000.0,
                "unit": "TK",
                "rate": 1.0,
            },
            "Nagad": {
                "address": NAGAD_NUMBER,
                "min": 100.0,
                "max": 10000.0,
                "unit": "TK",
                "rate": 1.0,
            },
        },
    }


def load_data():
    snap = state_doc_ref.get()
    if snap.exists:
        data = snap.to_dict() or {}
    else:
        data = {}

    base = default_state()
    data.setdefault("users", {})
    if "number_stock" not in data:
        data["number_stock"] = int(data.get("stock", 0) or 0)
    data.setdefault("real_items", [])
    if not isinstance(data["real_items"], list):
        data["real_items"] = []
    data.setdefault("price", DEFAULT_PRICE)
    data.setdefault("deposits", {})
    if "payment_methods" not in data or not data["payment_methods"]:
        data["payment_methods"] = base["payment_methods"]

    if not snap.exists:
        state_doc_ref.set(data)
    return data


def save_data(data):
    state_doc_ref.set(data)


db = load_data()


def get_total_stock() -> int:
    return int(db.get("number_stock", 0) or 0) + len(db.get("real_items", []))


def ensure_user(user):
    uid = str(user.id)
    if uid not in db["users"]:
        db["users"][uid] = {
            "name": user.full_name or "User",
            "username": f"@{user.username}" if user.username else "None",
            "balance": 0.0,
            "purchased": 0,
            "state": None,
            "temp_data": {},
        }
        save_data(db)
    else:
        u = db["users"][uid]
        u["name"] = user.full_name or u.get("name", "User")
        u["username"] = f"@{user.username}" if user.username else u.get("username", "None")
        u.setdefault("balance", 0.0)
        u.setdefault("purchased", 0)
        u.setdefault("state", None)
        u.setdefault("temp_data", {})
        save_data(db)
    return db["users"][uid]


def main_menu_keyboard(user_id: int):
    rows = [
        ["Buy Meta AI", "Add Money"],
        ["Profile", "Help"],
    ]
    if user_id == ADMIN_ID:
        rows.append(["Admin Panel"])
    return ReplyKeyboardMarkup(rows, resize_keyboard=True)


def cancel_reply_keyboard():
    return ReplyKeyboardMarkup([["❌ Cancel"]], resize_keyboard=True)


def admin_panel_keyboard():
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("➕ Add Meta AI", callback_data="adm_meta_menu"),
                InlineKeyboardButton("💲 Set Price", callback_data="adm_set_price"),
            ],
            [
                InlineKeyboardButton("💰 Add/Cut Balance", callback_data="adm_balance"),
                InlineKeyboardButton("📥 Deposit Requests", callback_data="adm_dep_reqs"),
            ],
            [
                InlineKeyboardButton("📉 Set Min Deposit", callback_data="adm_min_dep_menu"),
                InlineKeyboardButton("👤 User Details", callback_data="adm_user_lookup"),
            ],
            [
                InlineKeyboardButton("💳 Add Pay Method", callback_data="adm_add_pm"),
                InlineKeyboardButton("🗑️ Del Pay Method", callback_data="adm_del_pm"),
            ],
            [
                InlineKeyboardButton("📊 Stats", callback_data="adm_stats"),
                InlineKeyboardButton("📢 Broadcast", callback_data="adm_broadcast"),
            ],
        ]
    )


def meta_stock_options_keyboard():
    num_cnt = int(db.get("number_stock", 0) or 0)
    real_cnt = len(db.get("real_items", []))
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    f"🔢 Number Add ({num_cnt})", callback_data="adm_add_num_stock"
                ),
                InlineKeyboardButton(
                    f"📄 Real Excel Add ({real_cnt})", callback_data="adm_add_real_excel"
                ),
            ],
            [
                InlineKeyboardButton(
                    f"✂️ Cut Real Account ({real_cnt})", callback_data="adm_cut_real"
                ),
                InlineKeyboardButton(
                    f"✂️ Cut Number Stock ({num_cnt})", callback_data="adm_cut_num"
                ),
            ],
            [InlineKeyboardButton("❌ Cancel", callback_data="cancel_action")],
        ]
    )


def parse_uploaded_table(file_bytes: bytes, filename: str) -> list[list[str]]:
    lower_name = (filename or "").lower()
    rows_out: list[list[str]] = []

    if lower_name.endswith(".csv"):
        text_content = file_bytes.decode("utf-8-sig", errors="ignore")
        for line in text_content.splitlines():
            clean = line.strip()
            if not clean:
                continue
            parts = [cell.strip() for cell in clean.split(",")]
            if any(parts):
                rows_out.append(parts)
        return rows_out

    wb = load_workbook(filename=io.BytesIO(file_bytes), read_only=True, data_only=True)
    ws = wb.active
    for row in ws.iter_rows(values_only=True):
        if row is None:
            continue
        cells = [str(c).strip() for c in row if c is not None and str(c).strip() != ""]
        if cells:
            rows_out.append(cells)
    wb.close()
    return rows_out


def build_purchased_excel(items: list, buyer_uid: str) -> io.BytesIO:
    wb = Workbook()
    ws = wb.active
    ws.title = "Meta AI Accounts"
    ws.append(["SL", "Meta AI Account"])

    for idx, entry in enumerate(items, start=1):
        if isinstance(entry, list):
            val = " | ".join(str(x) for x in entry)
        else:
            val = str(entry)
        ws.append([idx, val])

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    buf.name = f"Meta_AI_{buyer_uid}_{len(items)}pcs.xlsx"
    return buf


def format_user_details(query_str: str) -> str:
    clean = query_str.strip()
    target_uid = None
    target_u = None

    # সরাসরি User ID দিয়ে খোঁজা
    if clean in db["users"]:
        target_uid = clean
        target_u = db["users"][clean]
    else:
        # @username বা username দিয়ে খোঁজা
        uname_lookup = clean.lower()
        if not uname_lookup.startswith("@"):
            uname_lookup = "@" + uname_lookup
        for uid_k, u_val in db["users"].items():
            u_name = str(u_val.get("username", "")).lower()
            if u_name == uname_lookup:
                target_uid = uid_k
                target_u = u_val
                break

    if not target_u or not target_uid:
        return "❌ এই ইউজারনেম বা User ID পাওয়া যায়নি। সঠিক `@username` অথবা User ID লিখুন:"

    approved_total = 0.0
    approved_count = 0
    pending_total = 0.0
    pending_count = 0

    for dep in db.get("deposits", {}).values():
        if str(dep.get("uid")) == str(target_uid):
            amt = float(dep.get("amount", 0.0) or 0.0)
            st = dep.get("status")
            if st == "approved":
                approved_total += amt
                approved_count += 1
            elif st == "pending":
                pending_total += amt
                pending_count += 1

    return (
        f"👤 *User Details*\n\n"
        f"▪️ *Name:* {target_u.get('name', 'User')}\n"
        f"▪️ *Username:* {target_u.get('username', 'None')}\n"
        f"▪️ *User ID:* `{target_uid}`\n"
        f"💰 *Current Balance:* *{float(target_u.get('balance', 0.0)):.1f} Tk*\n"
        f"🛒 *Total Bought:* *{int(target_u.get('purchased', 0))} pcs*\n"
        f"📥 *Approved Deposit:* *{approved_total:.1f} Tk* ({approved_count} বার)\n"
        f"⏳ *Pending Deposit:* *{pending_total:.1f} Tk* ({pending_count} টি)"
    )


async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    u_data = ensure_user(user)
    u_data["state"] = None
    u_data["temp_data"] = {}
    save_data(db)
    await update.message.reply_text(
        "স্বাগতম! নিচের মেনু থেকে আপনার প্রয়োজনীয় অপশন বেছে নিন।",
        reply_markup=main_menu_keyboard(user.id),
    )


async def admin_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID:
        return
    u_data = ensure_user(update.effective_user)
    u_data["state"] = None
    u_data["temp_data"] = {}
    save_data(db)

    num_cnt = int(db.get("number_stock", 0) or 0)
    real_cnt = len(db.get("real_items", []))
    total_cnt = num_cnt + real_cnt
    pending_deps = sum(1 for d in db.get("deposits", {}).values() if d.get("status") == "pending")
    methods_list = ", ".join(db["payment_methods"].keys()) or "None"

    await update.message.reply_text(
        f"🛠️ *Admin Control Panel*\n\n"
        f"📦 Total Stock: *{total_cnt} pcs* (Real: {real_cnt} | Number: {num_cnt})\n"
        f"💲 Current Price: *{db['price']:.1f} Tk/pcs*\n"
        f"📥 Pending Deposits: *{pending_deps}*\n"
        f"💳 Payment Methods: *{methods_list}*\n"
        f"👥 Total Users: *{len(db['users'])}*",
        parse_mode="Markdown",
        reply_markup=admin_panel_keyboard(),
    )


async def handle_document(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    u_data = ensure_user(user)
    state = u_data.get("state")

    if user.id == ADMIN_ID and state == "adm_await_excel":
        doc = update.message.document
        if not doc:
            return
        fname = doc.file_name or "accounts.xlsx"
        if not fname.lower().endswith((".xlsx", ".csv")):
            await update.message.reply_text(
                "❌ অনুগ্রহ করে `.xlsx` অথবা `.csv` ফাইল আপলোড করুন।",
                reply_markup=cancel_reply_keyboard(),
            )
            return

        tg_file = await doc.get_file()
        raw_bytes = bytes(await tg_file.download_as_bytearray())
        try:
            parsed_rows = parse_uploaded_table(raw_bytes, fname)
        except Exception:
            await update.message.reply_text(
                "❌ ফাইলটি পড়া যায়নি। সঠিক `.xlsx` ফাইল আপলোড করুন অথবা `❌ Cancel` চাপুন।",
                reply_markup=cancel_reply_keyboard(),
            )
            return

        if not parsed_rows:
            await update.message.reply_text(
                "❌ আপলোড করা ফাইলে কোনো ডেটা পাওয়া যায়নি। অন্য ফাইল দিন বা `❌ Cancel` চাপুন।",
                reply_markup=cancel_reply_keyboard(),
            )
            return

        first_cell = str(parsed_rows[0][0]).strip().lower()
        if len(parsed_rows) > 1 and first_cell in ("account", "accounts", "meta ai", "number", "data", "id"):
            parsed_rows = parsed_rows[1:]

        if not parsed_rows:
            await update.message.reply_text(
                "❌ ফাইলে কোনো অ্যাকাউন্ট ডেটা পাওয়া যায়নি।",
                reply_markup=cancel_reply_keyboard(),
            )
            return

        formatted_items = [" | ".join(r) for r in parsed_rows]
        db["real_items"].extend(formatted_items)
        u_data["state"] = None
        save_data(db)

        await update.message.reply_text(
            f"✅ এক্সেল ফাইল থেকে *{len(formatted_items)} টি* Real Meta AI অ্যাকাউন্ট যুক্ত হয়েছে!\n"
            f"📦 মোট স্টক এখন: *{get_total_stock()} pcs* (Real: {len(db['real_items'])} | Number: {db['number_stock']})",
            parse_mode="Markdown",
            reply_markup=main_menu_keyboard(user.id),
        )
        return

    await update.message.reply_text(
        "নিচের মেনু থেকে প্রয়োজনীয় বাটন বেছে নিন:",
        reply_markup=main_menu_keyboard(user.id),
    )


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    u_data = ensure_user(user)
    uid = str(user.id)
    text = (update.message.text or "").strip()

    if text in ("❌ Cancel", "Cancel", "/cancel"):
        u_data["state"] = None
        u_data["temp_data"] = {}
        save_data(db)
        await update.message.reply_text(
            "❌ বাতিল করা হয়েছে। মেইন মেনুতে ফিরে এসেছেন।",
            reply_markup=main_menu_keyboard(user.id),
        )
        return

    if text in MENU_BUTTONS:
        u_data["state"] = None
        u_data["temp_data"] = {}
        save_data(db)
        await route_menu_button(update, context, text, u_data)
        return

    state = u_data.get("state")

    # --- অ্যাডমিন স্টেটসমূহ ---
    if user.id == ADMIN_ID and state:
        if state == "adm_add_num_stock":
            try:
                add_qty = int(text)
                if add_qty <= 0:
                    raise ValueError
            except ValueError:
                await update.message.reply_text(
                    "❌ সঠিক ধনাত্মক সংখ্যা লিখুন (যেমন: 1000):",
                    reply_markup=cancel_reply_keyboard(),
                )
                return
            db["number_stock"] = int(db.get("number_stock", 0) or 0) + add_qty
            u_data["state"] = None
            save_data(db)
            await update.message.reply_text(
                f"✅ {add_qty} pcs Number Stock যুক্ত হয়েছে!\n"
                f"📦 মোট স্টক এখন: *{get_total_stock()} pcs* (Real: {len(db['real_items'])} | Number: {db['number_stock']})",
                parse_mode="Markdown",
                reply_markup=main_menu_keyboard(user.id),
            )
            return

        if state == "adm_await_excel":
            await update.message.reply_text(
                "📄 অনুগ্রহ করে একটি `.xlsx` অথবা `.csv` ফাইল আপলোড করুন (বা বাতিল করতে `❌ Cancel` চাপুন)।",
                reply_markup=cancel_reply_keyboard(),
            )
            return

        if state == "adm_cut_real":
            try:
                cut_qty = int(text)
                if cut_qty <= 0:
                    raise ValueError
            except ValueError:
                await update.message.reply_text(
                    "❌ কমানোর জন্য সঠিক ধনাত্মক সংখ্যা লিখুন:",
                    reply_markup=cancel_reply_keyboard(),
                )
                return
            real_list = db.get("real_items", [])
            actual_cut = min(cut_qty, len(real_list))
            if actual_cut > 0:
                db["real_items"] = real_list[:-actual_cut]
            u_data["state"] = None
            save_data(db)
            await update.message.reply_text(
                f"✂️ Real Account স্টক থেকে *{actual_cut} pcs* কাটা হয়েছে।\n"
                f"📦 অবশিষ্ট Real Stock: *{len(db['real_items'])} pcs* | মোট স্টক: *{get_total_stock()} pcs*",
                parse_mode="Markdown",
                reply_markup=main_menu_keyboard(user.id),
            )
            return

        if state == "adm_cut_num":
            try:
                cut_qty = int(text)
                if cut_qty <= 0:
                    raise ValueError
            except ValueError:
                await update.message.reply_text(
                    "❌ কমানোর জন্য সঠিক ধনাত্মক সংখ্যা লিখুন:",
                    reply_markup=cancel_reply_keyboard(),
                )
                return
            cur_num = int(db.get("number_stock", 0) or 0)
            actual_cut = min(cut_qty, cur_num)
            db["number_stock"] = max(0, cur_num - cut_qty)
            u_data["state"] = None
            save_data(db)
            await update.message.reply_text(
                f"✂️ Number Stock থেকে *{actual_cut} pcs* কাটা হয়েছে।\n"
                f"📦 অবশিষ্ট Number Stock: *{db['number_stock']} pcs* | মোট স্টক: *{get_total_stock()} pcs*",
                parse_mode="Markdown",
                reply_markup=main_menu_keyboard(user.id),
            )
            return

        if state == "adm_set_price":
            try:
                price = float(text)
                if price <= 0:
                    raise ValueError
            except ValueError:
                await update.message.reply_text(
                    "❌ সঠিক দাম লিখুন (যেমন: 1.5):",
                    reply_markup=cancel_reply_keyboard(),
                )
                return
            db["price"] = price
            u_data["state"] = None
            save_data(db)
            await update.message.reply_text(
                f"✅ নতুন দাম সেট করা হয়েছে: *{db['price']:.1f} Tk* প্রতি পিস",
                parse_mode="Markdown",
                reply_markup=main_menu_keyboard(user.id),
            )
            return

        if state == "adm_set_min_dep":
            pm_name = u_data["temp_data"].get("min_dep_method")
            pm = db["payment_methods"].get(pm_name)
            if not pm:
                u_data["state"] = None
                u_data["temp_data"] = {}
                save_data(db)
                await update.message.reply_text(
                    "⚠️ পেমেন্ট মেথডটি পাওয়া যায়নি।",
                    reply_markup=main_menu_keyboard(user.id),
                )
                return
            try:
                new_min = float(text)
                if new_min <= 0 or new_min > float(pm.get("max", 10000.0)):
                    raise ValueError
            except ValueError:
                await update.message.reply_text(
                    f"❌ সঠিক মিনিমাম সংখ্যা লিখুন (Max সীমা {pm.get('max', 10000.0)} {pm.get('unit', 'TK')} এর কম হতে হবে):",
                    reply_markup=cancel_reply_keyboard(),
                )
                return

            pm["min"] = new_min
            u_data["state"] = None
            u_data["temp_data"] = {}
            save_data(db)
            await update.message.reply_text(
                f"✅ *{pm_name}* মেথডের মিনিমাম ডিপোজিট *{new_min} {pm.get('unit', 'TK')}* সেট করা হয়েছে!",
                parse_mode="Markdown",
                reply_markup=main_menu_keyboard(user.id),
            )
            return

        if state == "adm_lookup_user":
            info_text = format_user_details(text)
            if info_text.startswith("❌"):
                await update.message.reply_text(
                    info_text,
                    parse_mode="Markdown",
                    reply_markup=cancel_reply_keyboard(),
                )
                return
            u_data["state"] = None
            save_data(db)
            await update.message.reply_text(
                info_text,
                parse_mode="Markdown",
                reply_markup=main_menu_keyboard(user.id),
            )
            return

        if state == "adm_balance_input":
            parts = text.split()
            if len(parts) != 2:
                await update.message.reply_text(
                    "❌ ফরম্যাট ভুল। লিখুন: `UserID Amount`\nউদাহরণ: `7344393436 100` অথবা `7344393436 -50`",
                    parse_mode="Markdown",
                    reply_markup=cancel_reply_keyboard(),
                )
                return
            target_uid, amt_str = parts[0], parts[1]
            if target_uid not in db["users"]:
                await update.message.reply_text(
                    "❌ এই User ID পাওয়া যায়নি।",
                    reply_markup=cancel_reply_keyboard(),
                )
                return
            try:
                amt = float(amt_str)
            except ValueError:
                await update.message.reply_text(
                    "❌ টাকার পরিমাণ সঠিক সংখ্যায় লিখুন।",
                    reply_markup=cancel_reply_keyboard(),
                )
                return

            target_user = db["users"][target_uid]
            target_user["balance"] = max(0.0, target_user.get("balance", 0.0) + amt)
            u_data["state"] = None
            save_data(db)

            await update.message.reply_text(
                f"✅ ইউজার `{target_uid}`-এর ব্যালেন্স আপডেট হয়েছে। নতুন ব্যালেন্স: *{target_user['balance']:.1f} Tk*",
                parse_mode="Markdown",
                reply_markup=main_menu_keyboard(user.id),
            )
            try:
                await context.bot.send_message(
                    chat_id=int(target_uid),
                    text=f"💳 অ্যাডমিন আপনার ব্যালেন্স আপডেট করেছেন। বর্তমান ব্যালেন্স: *{target_user['balance']:.1f} Tk*।",
                    parse_mode="Markdown",
                )
            except Exception:
                pass
            return

        if state == "adm_pm_name":
            if len(text) < 2 or len(text) > 25:
                await update.message.reply_text(
                    "❌ মেথডের নাম ২ থেকে ২৫ অক্ষরের মধ্যে দিন (যেমন: `Binance Pay` বা `USDT`):",
                    parse_mode="Markdown",
                    reply_markup=cancel_reply_keyboard(),
                )
                return
            u_data["temp_data"] = {"pm_name": text}
            u_data["state"] = "adm_pm_address"
            save_data(db)
            await update.message.reply_text(
                f"🏷️ *{text}*-এর নম্বর / Binance ID / Wallet Address লিখুন:",
                parse_mode="Markdown",
                reply_markup=cancel_reply_keyboard(),
            )
            return

        if state == "adm_pm_address":
            u_data["temp_data"]["pm_address"] = text
            u_data["state"] = "adm_pm_config"
            save_data(db)
            await update.message.reply_text(
                "⚙️ নিচের ফরম্যাটে লিখুন: `Unit Min Max Rate`\n\n"
                "• টাকার মেথড হলে: `TK 100 10000 1`\n"
                "• USDT/Binance হলে (ধরুন 1 USDT = 125 TK): `USDT 1 500 125`",
                parse_mode="Markdown",
                reply_markup=cancel_reply_keyboard(),
            )
            return

        if state == "adm_pm_config":
            parts = text.split()
            if len(parts) != 4:
                await update.message.reply_text(
                    "❌ সঠিক ফরম্যাটে ৪টি তথ্য দিন। উদাহরণ:\n`USDT 1 500 125` অথবা `TK 100 10000 1`",
                    parse_mode="Markdown",
                    reply_markup=cancel_reply_keyboard(),
                )
                return
            unit = parts[0].upper()
            try:
                min_amt = float(parts[1])
                max_amt = float(parts[2])
                rate = float(parts[3])
                if min_amt <= 0 or max_amt < min_amt or rate <= 0:
                    raise ValueError
            except ValueError:
                await update.message.reply_text(
                    "❌ Min, Max এবং Rate অবশ্যই সঠিক ধনাত্মক সংখ্যা হতে হবে।",
                    reply_markup=cancel_reply_keyboard(),
                )
                return

            pm_name = u_data["temp_data"]["pm_name"]
            pm_addr = u_data["temp_data"]["pm_address"]
            db["payment_methods"][pm_name] = {
                "address": pm_addr,
                "min": min_amt,
                "max": max_amt,
                "unit": unit,
                "rate": rate,
            }
            u_data["state"] = None
            u_data["temp_data"] = {}
            save_data(db)
            await update.message.reply_text(
                f"✅ নতুন পেমেন্ট মেথড *{pm_name}* যুক্ত হয়েছে!\n"
                f"▪️ Address: `{pm_addr}`\n"
                f"▪️ Limit: {min_amt} - {max_amt} {unit}\n"
                f"▪️ Rate: 1 {unit} = {rate} TK",
                parse_mode="Markdown",
                reply_markup=main_menu_keyboard(user.id),
            )
            return

        if state == "adm_broadcast":
            u_data["state"] = None
            save_data(db)
            sent = 0
            for t_uid in list(db["users"].keys()):
                try:
                    await context.bot.send_message(chat_id=int(t_uid), text=text)
                    sent += 1
                except Exception:
                    continue
            await update.message.reply_text(
                f"📢 ব্রডকাস্ট সম্পন্ন হয়েছে। {sent} জন ইউজারের কাছে মেসেজ পৌঁছেছে।",
                reply_markup=main_menu_keyboard(user.id),
            )
            return

    # --- ইউজার কেনার পরিমাণ স্টেট ---
    if state == "awaiting_buy_qty":
        try:
            qty = int(text)
            if qty <= 0:
                raise ValueError
        except ValueError:
            await update.message.reply_text(
                "❌ কয়টি Meta AI নিতে চান তা সঠিক সংখ্যায় লিখুন (যেমন: 5):",
                reply_markup=cancel_reply_keyboard(),
            )
            return

        total_stock = get_total_stock()
        if total_stock <= 0:
            u_data["state"] = None
            save_data(db)
            await update.message.reply_text(
                "⚠️ Premium Products is currently unavailable!",
                reply_markup=main_menu_keyboard(user.id),
            )
            return

        if qty > total_stock:
            await update.message.reply_text(
                f"❌ স্টকে মাত্র *{total_stock} pcs* এভেলেবেল আছে। এর কম বা সমান সংখ্যা লিখুন:",
                parse_mode="Markdown",
                reply_markup=cancel_reply_keyboard(),
            )
            return

        unit_price = float(db.get("price", DEFAULT_PRICE) or DEFAULT_PRICE)
        total_cost = qty * unit_price
        cur_balance = float(u_data.get("balance", 0.0) or 0.0)

        if cur_balance < total_cost:
            await update.message.reply_text(
                f"❌ আপনার পর্যাপ্ত ব্যালেন্স নেই!\n"
                f"▪️ প্রয়োজন: *{total_cost:.1f} Tk* ({qty} × {unit_price:.1f} Tk)\n"
                f"▪️ আপনার ব্যালেন্স: *{cur_balance:.1f} Tk*\n"
                f"অন্য সংখ্যা লিখুন অথবা `❌ Cancel` চাপুন।",
                parse_mode="Markdown",
                reply_markup=cancel_reply_keyboard(),
            )
            return

        real_list = db.get("real_items", [])
        taken_real = []
        if len(real_list) > 0:
            take_r = min(qty, len(real_list))
            taken_real = real_list[:take_r]
            db["real_items"] = real_list[take_r:]

        rem_needed = qty - len(taken_real)
        if rem_needed > 0:
            db["number_stock"] = max(0, int(db.get("number_stock", 0) or 0) - rem_needed)

        u_data["balance"] = cur_balance - total_cost
        u_data["purchased"] = int(u_data.get("purchased", 0) or 0) + qty
        u_data["state"] = None
        save_data(db)

        await update.message.reply_text(
            f"✅ *{qty} pcs Meta AI* কেনা সফল হয়েছে!\n"
            f"💸 কাটা হয়েছে: *{total_cost:.1f} Tk*\n"
            f"💰 অবশিষ্ট ব্যালেন্স: *{u_data['balance']:.1f} Tk*\n"
            f"📦 অবশিষ্ট স্টক: *{get_total_stock()} pcs*",
            parse_mode="Markdown",
            reply_markup=main_menu_keyboard(user.id),
        )

        if taken_real:
            excel_stream = build_purchased_excel(taken_real, uid)
            await update.message.reply_document(
                document=InputFile(excel_stream, filename=excel_stream.name),
                caption=f"📄 আপনার কেনা {len(taken_real)} টি Meta AI অ্যাকাউন্টের Excel ফাইল।",
            )
        return

    # --- ইউজার ডিপোজিট স্টেটসমূহ ---
    if state == "awaiting_amount":
        method = u_data["temp_data"].get("method")
        pm = db["payment_methods"].get(method)
        if not pm:
            u_data["state"] = None
            save_data(db)
            await update.message.reply_text(
                "⚠️ পেমেন্ট মেথডটি পাওয়া যায়নি। আবার চেষ্টা করুন।",
                reply_markup=main_menu_keyboard(user.id),
            )
            return

        try:
            amount = float(text)
        except ValueError:
            await update.message.reply_text(
                f"❌ সঠিক সংখ্যায় পরিমাণ লিখুন (যেমন: {int(pm['min'])}):",
                reply_markup=cancel_reply_keyboard(),
            )
            return

        if amount < pm["min"] or amount > pm["max"]:
            await update.message.reply_text(
                f"❌ সীমা {pm['min']} {pm['unit']} থেকে {pm['max']} {pm['unit']} এর মধ্যে হতে হবে। আবার লিখুন:",
                reply_markup=cancel_reply_keyboard(),
            )
            return

        converted_tk = amount * pm["rate"]
        u_data["temp_data"]["amount"] = amount
        u_data["temp_data"]["converted_tk"] = converted_tk
        u_data["state"] = "awaiting_confirm"
        save_data(db)

        summary_text = (
            f"🧾 *Recharge Summary*\n\n"
            f"▪️ Method: *{method}*\n"
            f"▪️ Send To: `{pm['address']}`\n"
            f"▪️ Amount: *{amount} {pm['unit']}*\n"
            f"▪️ Converted: *{converted_tk:.1f} ৳*\n\n"
            f"_Do you want to confirm this request?_"
        )
        keyboard = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("✅ Confirm", callback_data="dep_confirm"),
                    InlineKeyboardButton("❌ Cancel", callback_data="cancel_action"),
                ]
            ]
        )
        await update.message.reply_text(summary_text, parse_mode="Markdown", reply_markup=keyboard)
        return

    if state == "awaiting_confirm":
        await update.message.reply_text(
            "⚠️ ওপরের *Confirm* অথবা *Cancel* বাটনে ক্লিক করুন।",
            parse_mode="Markdown",
            reply_markup=cancel_reply_keyboard(),
        )
        return

    if state == "awaiting_trxid":
        trx_id = text.strip().upper()
        if not TRX_PATTERN.match(trx_id):
            await update.message.reply_text(
                "❌ সঠিক Transaction ID / Order ID দিন (কমপক্ষে ৮ অক্ষরের হতে হবে এবং ইংরেজি অক্ষর ও সংখ্যা থাকতে হবে):",
                reply_markup=cancel_reply_keyboard(),
            )
            return

        for existing in db["deposits"].values():
            if existing.get("trx_id") == trx_id and existing.get("status") in ("pending", "approved"):
                await update.message.reply_text(
                    "❌ এই Transaction ID ইতিমধ্যে ব্যবহার করা হয়েছে। নতুন আসল ID দিন:",
                    reply_markup=cancel_reply_keyboard(),
                )
                return

        dep_info = u_data["temp_data"]
        amount = dep_info["amount"]
        converted_tk = dep_info["converted_tk"]
        method = dep_info["method"]
        pm = db["payment_methods"].get(method, {"unit": "TK"})
        dep_id = f"{uid}_{int(update.message.date.timestamp())}"

        db["deposits"][dep_id] = {
            "uid": uid,
            "name": u_data["name"],
            "username": u_data["username"],
            "method": method,
            "raw_amount": f"{amount} {pm['unit']}",
            "amount": converted_tk,
            "trx_id": trx_id,
            "status": "pending",
        }
        u_data["state"] = None
        u_data["temp_data"] = {}
        save_data(db)

        await update.message.reply_text(
            "✅ আপনার ডিপোজিট রিকুয়েস্ট অ্যাডমিনের কাছে পাঠানো হয়েছে। ভেরিফিকেশনের পর ব্যালেন্স যুক্ত হবে।",
            reply_markup=main_menu_keyboard(user.id),
        )

        admin_text = (
            f"🔔 *New Deposit Request*\n\n"
            f"👤 User: {u_data['name']} ({u_data['username']})\n"
            f"🆔 User ID: `{uid}`\n"
            f"💳 Method: *{method}*\n"
            f"💵 Paid: *{amount} {pm['unit']}*\n"
            f"💰 Credit Balance: *{converted_tk:.1f} TK*\n"
            f"🔖 TrxID: `{trx_id}`"
        )
        admin_kb = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("✅ Approve", callback_data=f"adm_app:{dep_id}"),
                    InlineKeyboardButton("❌ Reject", callback_data=f"adm_rej:{dep_id}"),
                ]
            ]
        )
        await context.bot.send_message(
            chat_id=ADMIN_ID,
            text=admin_text,
            parse_mode="Markdown",
            reply_markup=admin_kb,
        )
        return

    await update.message.reply_text(
        "নিচের মেনু বাটন থেকে একটি অপশন বেছে নিন:",
        reply_markup=main_menu_keyboard(user.id),
    )


async def route_menu_button(update: Update, context: ContextTypes.DEFAULT_TYPE, text: str, u_data: dict):
    user = update.effective_user
    uid = str(user.id)

    if text == "Buy Meta AI":
        stock = get_total_stock()
        price = float(db.get("price", DEFAULT_PRICE) or DEFAULT_PRICE)
        if stock <= 0:
            await update.message.reply_text(
                "⚠️ Premium Products is currently unavailable!",
                reply_markup=main_menu_keyboard(user.id),
            )
            return

        kb = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton(
                        f"🛒 Number Meta Ai 2fa ({price}Tk*{stock}pcs)",
                        callback_data="buy_meta_ask_qty",
                    )
                ],
                [InlineKeyboardButton("❌ Close", callback_data="close_msg")],
            ]
        )
        await update.message.reply_text(
            "Select a Package from Premium Products:", reply_markup=kb
        )

    elif text == "Add Money":
        methods = list(db["payment_methods"].keys())
        if not methods:
            await update.message.reply_text(
                "⚠️ বর্তমানে কোনো পেমেন্ট মেথড চালু নেই।",
                reply_markup=main_menu_keyboard(user.id),
            )
            return

        rows = []
        for i in range(0, len(methods), 2):
            row = [
                InlineKeyboardButton(m, callback_data=f"pay_method:{m}")
                for m in methods[i : i + 2]
            ]
            rows.append(row)
        rows.append([InlineKeyboardButton("❌ Cancel", callback_data="cancel_action")])

        await update.message.reply_text(
            "Select Payment Method:", reply_markup=InlineKeyboardMarkup(rows)
        )

    elif text == "Profile":
        ref_link = f"https://t.me/{context.bot.username}?start={uid}"
        profile_text = (
            f"👤 *Name:* {u_data['name']}\n"
            f"🔹 *Username:* {u_data['username']}\n"
            f"🆔 *User ID:* `{uid}`\n"
            f"💰 *Balance:* {u_data['balance']:.1f} Tk\n"
            f"🛒 *Total Bought:* {u_data['purchased']} pcs\n\n"
            f"🔗 *Ref Link:* `{ref_link}`"
        )
        await update.message.reply_text(
            profile_text,
            parse_mode="Markdown",
            reply_markup=main_menu_keyboard(user.id),
        )

    elif text == "Help":
        kb = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton(
                        "🎧 Support Admin", url=f"https://t.me/{SUPPORT_USERNAME}"
                    )
                ]
            ]
        )
        await update.message.reply_text(
            f"ℹ️ *Help & Support*\n\n"
            f"যেকোনো সমস্যা বা সাহায্যের জন্য নিচের Support Admin বাটনে ক্লিক করুন অথবা @{SUPPORT_USERNAME} এ মেসেজ দিন।",
            parse_mode="Markdown",
            reply_markup=kb,
        )

    elif text == "Admin Panel" and user.id == ADMIN_ID:
        await admin_cmd(update, context)


async def handle_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data
    user = query.from_user
    u_data = ensure_user(user)

    if data == "close_msg":
        try:
            await query.message.delete()
        except Exception:
            pass
        return

    if data == "cancel_action":
        u_data["state"] = None
        u_data["temp_data"] = {}
        save_data(db)
        try:
            await query.edit_message_text("❌ বাতিল করা হয়েছে।")
        except Exception:
            pass
        await query.message.reply_text(
            "মেইন মেনুতে ফিরে এসেছেন:",
            reply_markup=main_menu_keyboard(user.id),
        )
        return

    if data == "buy_meta_ask_qty":
        stock = get_total_stock()
        price = float(db.get("price", DEFAULT_PRICE) or DEFAULT_PRICE)
        if stock <= 0:
            await query.message.reply_text("⚠️ Premium Products is currently unavailable!")
            return
        u_data["state"] = "awaiting_buy_qty"
        save_data(db)
        await query.message.reply_text(
            f"🛒 কয়টি Meta AI নিতে চান তা সংখ্যায় লিখুন (Available: *{stock} pcs*, Price: *{price:.1f} Tk/pcs*):",
            parse_mode="Markdown",
            reply_markup=cancel_reply_keyboard(),
        )
        return

    if data.startswith("pay_method:"):
        method = data.split(":", 1)[1]
        pm = db["payment_methods"].get(method)
        if not pm:
            await query.message.reply_text("⚠️ এই মেথডটি আর সক্রিয় নেই।")
            return

        u_data["temp_data"] = {"method": method}
        u_data["state"] = "awaiting_amount"
        save_data(db)

        rate_info = ""
        if pm["unit"] != "TK":
            rate_info = f"💱 *Rate:* 1 {pm['unit']} = {pm['rate']} TK\n"

        msg = (
            f"📊 *Method:* {method}\n"
            f"🏷️ *Send To:* `{pm['address']}`\n"
            f"{rate_info}\n"
            f"*Deposit Limit:*\n"
            f"🔸 MIN - {pm['min']} {pm['unit']}\n"
            f"🔸 MAX - {pm['max']} {pm['unit']}\n\n"
            f"💵 *Enter Amount ({pm['unit']}):*"
        )
        await query.message.reply_text(
            msg,
            parse_mode="Markdown",
            reply_markup=cancel_reply_keyboard(),
        )

    elif data == "dep_confirm":
        if u_data.get("state") != "awaiting_confirm":
            return
        u_data["state"] = "awaiting_trxid"
        save_data(db)
        await query.message.reply_text(
            "✉️ *Please enter your Transaction ID (TrxID / Order ID):*",
            parse_mode="Markdown",
            reply_markup=cancel_reply_keyboard(),
        )

    # --- অ্যাডমিন Meta AI Add / Cut মেনু ---
    elif data == "adm_meta_menu":
        if user.id != ADMIN_ID:
            await query.answer("শুধুমাত্র অ্যাডমিন ব্যবহার করতে পারবেন।", show_alert=True)
            return
        num_cnt = int(db.get("number_stock", 0) or 0)
        real_cnt = len(db.get("real_items", []))
        await query.message.reply_text(
            f"📦 *Meta AI Stock Management*\n\n"
            f"📄 Real Accounts Stock: *{real_cnt} pcs*\n"
            f"🔢 Number Stock: *{num_cnt} pcs*\n"
            f"📊 Total Available: *{real_cnt + num_cnt} pcs*\n\n"
            f"নিচের অপশন থেকে বেছে নিন:",
            parse_mode="Markdown",
            reply_markup=meta_stock_options_keyboard(),
        )

    elif data == "adm_add_num_stock":
        if user.id != ADMIN_ID:
            return
        u_data["state"] = "adm_add_num_stock"
        save_data(db)
        await query.message.reply_text(
            "🔢 কত পিস Meta AI সংখ্যা দিয়ে যুক্ত করতে চান তা লিখুন (যেমন: 1000):",
            reply_markup=cancel_reply_keyboard(),
        )

    elif data == "adm_add_real_excel":
        if user.id != ADMIN_ID:
            return
        u_data["state"] = "adm_await_excel"
        save_data(db)
        await query.message.reply_text(
            "📄 Real Meta AI অ্যাকাউন্টের `.xlsx` (বা `.csv`) ফাইলটি এখন আপলোড করুন। ফাইলে যতগুলো আইটেম থাকবে ততগুলো স্টকে যুক্ত হবে।",
            reply_markup=cancel_reply_keyboard(),
        )

    elif data == "adm_cut_real":
        if user.id != ADMIN_ID:
            return
        u_data["state"] = "adm_cut_real"
        save_data(db)
        await query.message.reply_text(
            f"✂️ Real Account স্টক থেকে কয়টি কাট করতে চান তা সংখ্যায় লিখুন (বর্তমান Real Stock: *{len(db.get('real_items', []))} pcs*):",
            parse_mode="Markdown",
            reply_markup=cancel_reply_keyboard(),
        )

    elif data == "adm_cut_num":
        if user.id != ADMIN_ID:
            return
        u_data["state"] = "adm_cut_num"
        save_data(db)
        await query.message.reply_text(
            f"✂️ Number Stock থেকে কয়টি কাট করতে চান তা সংখ্যায় লিখুন (বর্তমান Number Stock: *{db.get('number_stock', 0)} pcs*):",
            parse_mode="Markdown",
            reply_markup=cancel_reply_keyboard(),
        )

    # --- নতুন অ্যাডমিন বাটনসমূহ: Deposit Requests, Set Min Deposit, User Details ---
    elif data == "adm_dep_reqs":
        if user.id != ADMIN_ID:
            await query.answer("শুধুমাত্র অ্যাডমিন ব্যবহার করতে পারবেন।", show_alert=True)
            return

        deps = list(db.get("deposits", {}).items())
        total_cnt = len(deps)
        pending_list = [(did, d) for did, d in deps if d.get("status") == "pending"]
        approved_cnt = sum(1 for _, d in deps if d.get("status") == "approved")
        rejected_cnt = sum(1 for _, d in deps if d.get("status") == "rejected")

        header = (
            f"📥 *Deposit Requests Summary*\n\n"
            f"📊 Total Requests: *{total_cnt}*\n"
            f"⏳ Pending: *{len(pending_list)}*\n"
            f"✅ Approved: *{approved_cnt}*\n"
            f"❌ Rejected: *{rejected_cnt}*"
        )
        await query.message.reply_text(header, parse_mode="Markdown")

        for did, d in pending_list[-10:]:
            req_text = (
                f"⏳ *Pending Deposit*\n"
                f"👤 {d.get('name')} ({d.get('username')}) | ID: `{d.get('uid')}`\n"
                f"💳 Method: *{d.get('method')}* | Amount: *{float(d.get('amount', 0)):.1f} TK*\n"
                f"🔖 TrxID: `{d.get('trx_id')}`"
            )
            kb = InlineKeyboardMarkup(
                [
                    [
                        InlineKeyboardButton("✅ Approve", callback_data=f"adm_app:{did}"),
                        InlineKeyboardButton("❌ Reject", callback_data=f"adm_rej:{did}"),
                    ]
                ]
            )
            await query.message.reply_text(req_text, parse_mode="Markdown", reply_markup=kb)

    elif data == "adm_min_dep_menu":
        if user.id != ADMIN_ID:
            await query.answer("শুধুমাত্র অ্যাডমিন ব্যবহার করতে পারবেন।", show_alert=True)
            return

        methods = list(db.get("payment_methods", {}).items())
        if not methods:
            await query.message.reply_text("⚠️ কোনো পেমেন্ট মেথড পাওয়া যায়নি।")
            return

        rows = []
        for m_name, m_info in methods:
            rows.append(
                [
                    InlineKeyboardButton(
                        f"{m_name} (Min: {m_info.get('min', 100)} {m_info.get('unit', 'TK')})",
                        callback_data=f"pick_min_dep:{m_name}",
                    )
                ]
            )
        rows.append([InlineKeyboardButton("❌ Cancel", callback_data="cancel_action")])
        await query.message.reply_text(
            "📉 কোন পেমেন্ট মেথডের মিনিমাম ডিপোজিট সেট করতে চান বেছে নিন:",
            reply_markup=InlineKeyboardMarkup(rows),
        )

    elif data.startswith("pick_min_dep:"):
        if user.id != ADMIN_ID:
            return
        m_name = data.split(":", 1)[1]
        pm = db["payment_methods"].get(m_name)
        if not pm:
            await query.message.reply_text("⚠️ মেথডটি পাওয়া যায়নি।")
            return
        u_data["state"] = "adm_set_min_dep"
        u_data["temp_data"] = {"min_dep_method": m_name}
        save_data(db)
        await query.message.reply_text(
            f"📉 *{m_name}*-এর নতুন মিনিমাম ডিপোজিট ({pm.get('unit', 'TK')}) লিখুন (বর্তমান Min: *{pm.get('min', 100)}*):",
            parse_mode="Markdown",
            reply_markup=cancel_reply_keyboard(),
        )

    elif data == "adm_user_lookup":
        if user.id != ADMIN_ID:
            await query.answer("শুধুমাত্র অ্যাডমিন ব্যবহার করতে পারবেন।", show_alert=True)
            return
        u_data["state"] = "adm_lookup_user"
        save_data(db)
        await query.message.reply_text(
            "👤 যে ইউজারের ডিটেইলস দেখতে চান তার `@username` অথবা User ID লিখুন:",
            parse_mode="Markdown",
            reply_markup=cancel_reply_keyboard(),
        )

    elif data in (
        "adm_set_price",
        "adm_balance",
        "adm_add_pm",
        "adm_del_pm",
        "adm_stats",
        "adm_broadcast",
    ):
        if user.id != ADMIN_ID:
            await query.answer("শুধুমাত্র অ্যাডমিন ব্যবহার করতে পারবেন।", show_alert=True)
            return

        if data == "adm_set_price":
            u_data["state"] = "adm_set_price"
            save_data(db)
            await query.message.reply_text(
                "💲 প্রতি পিস Meta AI-এর নতুন দাম লিখুন (যেমন: 1.0):",
                reply_markup=cancel_reply_keyboard(),
            )

        elif data == "adm_balance":
            u_data["state"] = "adm_balance_input"
            save_data(db)
            await query.message.reply_text(
                "💰 লিখুন: `UserID Amount`\nবাড়াতে: `7344393436 100`\nকমাতে: `7344393436 -50`",
                parse_mode="Markdown",
                reply_markup=cancel_reply_keyboard(),
            )

        elif data == "adm_add_pm":
            u_data["state"] = "adm_pm_name"
            u_data["temp_data"] = {}
            save_data(db)
            await query.message.reply_text(
                "💳 নতুন পেমেন্ট মেথডের নাম লিখুন (যেমন: `Binance Pay` বা `USDT (TRC20)`):",
                parse_mode="Markdown",
                reply_markup=cancel_reply_keyboard(),
            )

        elif data == "adm_del_pm":
            methods = list(db["payment_methods"].keys())
            if not methods:
                await query.message.reply_text("⚠️ ডিলিট করার মতো কোনো মেথড নেই।")
                return
            rows = [
                [InlineKeyboardButton(f"🗑️ {m}", callback_data=f"del_pm_do:{m}")]
                for m in methods
            ]
            rows.append([InlineKeyboardButton("❌ Cancel", callback_data="cancel_action")])
            await query.message.reply_text(
                "কোন পেমেন্ট মেথডটি ডিলিট করতে চান সিলেক্ট করুন:",
                reply_markup=InlineKeyboardMarkup(rows),
            )

        elif data == "adm_stats":
            total_bal = sum(u.get("balance", 0.0) for u in db["users"].values())
            num_cnt = int(db.get("number_stock", 0) or 0)
            real_cnt = len(db.get("real_items", []))
            await query.message.reply_text(
                f"📊 *Bot Statistics*\n\n"
                f"👥 Total Users: *{len(db['users'])}*\n"
                f"📦 Total Stock: *{num_cnt + real_cnt} pcs* (Real: {real_cnt} | Number: {num_cnt})\n"
                f"💲 Price: *{db['price']:.1f} Tk*\n"
                f"💰 Total User Balance: *{total_bal:.1f} Tk*",
                parse_mode="Markdown",
            )

        elif data == "adm_broadcast":
            u_data["state"] = "adm_broadcast"
            save_data(db)
            await query.message.reply_text(
                "📢 সব ইউজারকে পাঠানোর জন্য মেসেজটি লিখুন:",
                reply_markup=cancel_reply_keyboard(),
            )

    elif data.startswith("del_pm_do:"):
        if user.id != ADMIN_ID:
            return
        pm_name = data.split(":", 1)[1]
        if pm_name in db["payment_methods"]:
            del db["payment_methods"][pm_name]
            save_data(db)
            await query.edit_message_text(f"✅ পেমেন্ট মেথড *{pm_name}* ডিলিট করা হয়েছে।", parse_mode="Markdown")
        else:
            await query.edit_message_text("⚠️ মেথডটি পাওয়া যায়নি।")

    elif data.startswith("adm_app:") or data.startswith("adm_rej:"):
        if user.id != ADMIN_ID:
            await query.answer("শুধুমাত্র অ্যাডমিন এই বাটন ব্যবহার করতে পারবেন।", show_alert=True)
            return

        action, dep_id = data.split(":", 1)
        dep = db["deposits"].get(dep_id)
        if not dep or dep["status"] != "pending":
            await query.edit_message_text("⚠️ এই রিকুয়েস্টটি আগেই প্রসেস করা হয়েছে।")
            return

        target_u = db["users"].get(dep["uid"])
        if action == "adm_app":
            dep["status"] = "approved"
            if target_u:
                target_u["balance"] = target_u.get("balance", 0.0) + dep["amount"]
            save_data(db)
            await query.edit_message_text(
                query.message.text + f"\n\n✅ *Approved* by Admin (+{dep['amount']:.1f} TK)",
                parse_mode="Markdown",
            )
            new_bal = target_u["balance"] if target_u else dep["amount"]
            await context.bot.send_message(
                chat_id=int(dep["uid"]),
                text=f"✅ আপনার *{dep['amount']:.1f} TK* ডিপোজিট অ্যাপ্রুভ হয়েছে! নতুন ব্যালেন্স: *{new_bal:.1f} TK*।",
                parse_mode="Markdown",
            )
        else:
            dep["status"] = "rejected"
            save_data(db)
            await query.edit_message_text(
                query.message.text + "\n\n❌ *Rejected* by Admin",
                parse_mode="Markdown",
            )
            await context.bot.send_message(
                chat_id=int(dep["uid"]),
                text=f"❌ আপনার *{dep['amount']:.1f} TK* (TrxID: `{dep['trx_id']}`) ডিপোজিট রিকুয়েস্ট রিজেক্ট করা হয়েছে।",
                parse_mode="Markdown",
            )


web_app = Flask(__name__)


@web_app.route("/")
def index():
    return "Bot is running!"


def run_web():
    port = int(os.environ.get("PORT", 10000))
    web_app.run(host="0.0.0.0", port=port)


def main():
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    threading.Thread(target=run_web, daemon=True).start()
    app = Application.builder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", start_cmd))
    app.add_handler(CommandHandler("admin", admin_cmd))
    app.add_handler(CallbackQueryHandler(handle_callback))
    app.add_handler(MessageHandler(filters.Document.ALL, handle_document))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
