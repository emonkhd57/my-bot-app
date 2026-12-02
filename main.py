import asyncio
import json
import os
import re
import threading
import firebase_admin
from firebase_admin import credentials, firestore
from flask import Flask
from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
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
        "stock": 0,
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
    data.setdefault("stock", 0)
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
                InlineKeyboardButton("➕ Add Meta AI", callback_data="adm_add_stock"),
                InlineKeyboardButton("📦 Set Stock", callback_data="adm_set_stock"),
            ],
            [
                InlineKeyboardButton("💲 Set Price", callback_data="adm_set_price"),
                InlineKeyboardButton("💰 Add/Cut Balance", callback_data="adm_balance"),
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

    methods_list = ", ".join(db["payment_methods"].keys()) or "None"
    await update.message.reply_text(
        f"🛠️ *Admin Control Panel*\n\n"
        f"📦 Current Stock: *{db['stock']} pcs*\n"
        f"💲 Current Price: *{db['price']:.1f} Tk/pcs*\n"
        f"💳 Payment Methods: *{methods_list}*\n"
        f"👥 Total Users: *{len(db['users'])}*",
        parse_mode="Markdown",
        reply_markup=admin_panel_keyboard(),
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

    # --- অ্যাডমিন ইনপুট স্টেটসমূহ ---
    if user.id == ADMIN_ID and state:
        if state == "adm_add_stock":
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
            db["stock"] += add_qty
            u_data["state"] = None
            save_data(db)
            await update.message.reply_text(
                f"✅ {add_qty} pcs Meta AI যুক্ত হয়েছে! মোট স্টক এখন: *{db['stock']} pcs*",
                parse_mode="Markdown",
                reply_markup=main_menu_keyboard(user.id),
            )
            return

        if state == "adm_set_stock":
            try:
                qty = int(text)
                if qty < 0:
                    raise ValueError
            except ValueError:
                await update.message.reply_text(
                    "❌ ০ বা তার বেশি সংখ্যা লিখুন:",
                    reply_markup=cancel_reply_keyboard(),
                )
                return
            db["stock"] = qty
            u_data["state"] = None
            save_data(db)
            await update.message.reply_text(
                f"✅ Meta AI স্টক সেট করা হয়েছে: *{db['stock']} pcs*",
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
        stock = db.get("stock", 0)
        price = db.get("price", DEFAULT_PRICE)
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
                        f"🛒 Number Meta Ai ({price}Tk*{stock}pcs)",
                        callback_data="buy_meta_1",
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

    elif data == "buy_meta_1":
        stock = db.get("stock", 0)
        price = db.get("price", DEFAULT_PRICE)
        if stock <= 0:
            await query.message.reply_text("⚠️ Premium Products is currently unavailable!")
            return
        if u_data["balance"] < price:
            await query.message.reply_text(
                f"❌ আপনার পর্যাপ্ত ব্যালেন্স নেই। প্রয়োজন {price:.1f} Tk, বর্তমান ব্যালেন্স {u_data['balance']:.1f} Tk।"
            )
            return

        u_data["balance"] -= price
        u_data["purchased"] += 1
        db["stock"] = stock - 1
        save_data(db)
        await query.message.reply_text(
            f"✅ ১ পিস Meta AI কেনা সফল হয়েছে! অবশিষ্ট ব্যালেন্স: {u_data['balance']:.1f} Tk।",
            reply_markup=main_menu_keyboard(user.id),
        )

    elif data in (
        "adm_add_stock",
        "adm_set_stock",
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

        if data == "adm_add_stock":
            u_data["state"] = "adm_add_stock"
            save_data(db)
            await query.message.reply_text(
                "➕ কত পিস Meta AI যুক্ত করতে চান তা সংখ্যায় লিখুন (যেমন: 1000):",
                reply_markup=cancel_reply_keyboard(),
            )

        elif data == "adm_set_stock":
            u_data["state"] = "adm_set_stock"
            save_data(db)
            await query.message.reply_text(
                "📦 নতুন মোট স্টক সংখ্যা লিখুন (যেমন: 500):",
                reply_markup=cancel_reply_keyboard(),
            )

        elif data == "adm_set_price":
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
            await query.message.reply_text(
                f"📊 *Bot Statistics*\n\n"
                f"👥 Total Users: *{len(db['users'])}*\n"
                f"📦 Available Stock: *{db['stock']} pcs*\n"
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
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
