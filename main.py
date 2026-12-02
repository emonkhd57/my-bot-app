import asyncio
import json
import os
import re
import threading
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

# --- কনফিগারেশন (Render Environment Variables থেকে নেওয়া হবে) ---
BOT_TOKEN = os.environ.get("BOT_TOKEN", "YOUR_BOT_TOKEN_HERE")
ADMIN_ID = int(os.environ.get("ADMIN_ID", "123456789"))
BKASH_NUMBER = os.environ.get("BKASH_NUMBER", "01XXXXXXXXX")
NAGAD_NUMBER = os.environ.get("NAGAD_NUMBER", "01XXXXXXXXX")
SUPPORT_USERNAME = os.environ.get("SUPPORT_USERNAME", "help100k").lstrip("@")

MIN_DEPOSIT = 100.0
MAX_DEPOSIT = 10000.0
DEFAULT_PRICE = 1.0

DATA_FILE = "bot_data.json"
TRX_PATTERN = re.compile(r"^(?=.*[A-Za-z])(?=.*\d)[A-Za-z0-9]{8,20}$")


def load_data():
    if os.path.exists(DATA_FILE):
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
    else:
        data = {}
    data.setdefault("users", {})
    data.setdefault("stock", 0)
    data.setdefault("price", DEFAULT_PRICE)
    data.setdefault("deposits", {})
    return data


def save_data(data):
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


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
                InlineKeyboardButton("📊 Stats", callback_data="adm_stats"),
                InlineKeyboardButton("📢 Broadcast", callback_data="adm_broadcast"),
            ],
        ]
    )


async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    ensure_user(user)
    await update.message.reply_text(
        "স্বাগতম! নিচের মেনু থেকে আপনার প্রয়োজনীয় অপশন বেছে নিন।",
        reply_markup=main_menu_keyboard(user.id),
    )


async def admin_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID:
        return
    ensure_user(update.effective_user)
    await update.message.reply_text(
        f"🛠️ *Admin Control Panel*\n\n"
        f"📦 Current Stock: *{db['stock']} pcs*\n"
        f"💲 Current Price: *{db['price']:.1f} Tk/pcs*\n"
        f"👥 Total Users: *{len(db['users'])}*",
        parse_mode="Markdown",
        reply_markup=admin_panel_keyboard(),
    )


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    u_data = ensure_user(user)
    uid = str(user.id)
    text = (update.message.text or "").strip()
    state = u_data.get("state")

    # --- অ্যাডমিন স্টেটসমূহ ---
    if user.id == ADMIN_ID and state:
        if state == "adm_add_stock":
            try:
                add_qty = int(text)
                if add_qty <= 0:
                    raise ValueError
            except ValueError:
                await update.message.reply_text("❌ সঠিক ধনাত্মক সংখ্যা লিখুন (যেমন: 1000):")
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
                await update.message.reply_text("❌ ০ বা তার বেশি সংখ্যা লিখুন:")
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
                await update.message.reply_text("❌ সঠিক দাম লিখুন (যেমন: 1.5):")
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
                )
                return
            target_uid, amt_str = parts[0], parts[1]
            if target_uid not in db["users"]:
                await update.message.reply_text("❌ এই User ID পাওয়া যায়নি।")
                return
            try:
                amt = float(amt_str)
            except ValueError:
                await update.message.reply_text("❌ টাকার পরিমাণ সঠিক সংখ্যায় লিখুন।")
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
        try:
            amount = float(text)
        except ValueError:
            await update.message.reply_text("❌ সঠিক সংখ্যায় টাকার পরিমাণ লিখুন (যেমন: 100):")
            return

        if amount < MIN_DEPOSIT or amount > MAX_DEPOSIT:
            await update.message.reply_text(
                f"❌ ডিপোজিট সীমা {MIN_DEPOSIT} TK থেকে {MAX_DEPOSIT} TK এর মধ্যে হতে হবে। আবার পরিমাণ লিখুন:"
            )
            return

        method = u_data["temp_data"].get("method", "Bkash")
        number = BKASH_NUMBER if method == "Bkash" else NAGAD_NUMBER
        u_data["temp_data"]["amount"] = amount
        u_data["state"] = "awaiting_confirm"
        save_data(db)

        summary_text = (
            f"🧾 *Recharge Summary*\n\n"
            f"▪️ Method: *{method}*\n"
            f"▪️ Send To: `{number}`\n"
            f"▪️ Amount: *{amount:.1f} ৳*\n"
            f"▪️ Converted: *{amount:.1f} ৳*\n\n"
            f"_Do you want to confirm this request?_"
        )
        keyboard = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("✅ Confirm", callback_data="dep_confirm"),
                    InlineKeyboardButton("❌ Cancel", callback_data="dep_cancel"),
                ]
            ]
        )
        await update.message.reply_text(summary_text, parse_mode="Markdown", reply_markup=keyboard)
        return

    if state == "awaiting_confirm":
        await update.message.reply_text(
            "⚠️ অনুগ্রহ করে ওপরের *Confirm* অথবা *Cancel* বাটনে ক্লিক করুন।",
            parse_mode="Markdown",
        )
        return

    if state == "awaiting_trxid":
        trx_id = text.strip().upper()
        # বিকাশ/নগদ TrxID ফরম্যাট যাচাই: ৮-২০ অক্ষর, ইংরেজি অক্ষর ও সংখ্যা থাকতে হবে
        if not TRX_PATTERN.match(trx_id):
            await update.message.reply_text(
                "❌ সঠিক বিকাশ বা নগদ Transaction ID (TrxID) লিখুন (যেমন: `8A9K2L5M1N` - কমপক্ষে ৮ অক্ষরের হতে হবে এবং সংখ্যা ও অক্ষর থাকতে হবে):"
            )
            return

        # একই TrxID আগে ব্যবহৃত হয়েছে কি না চেক
        for existing in db["deposits"].values():
            if existing.get("trx_id") == trx_id and existing.get("status") in ("pending", "approved"):
                await update.message.reply_text(
                    "❌ এই Transaction ID (TrxID) ইতিমধ্যে ব্যবহার করা হয়েছে। আসল নতুন TrxID দিন:"
                )
                return

        dep_info = u_data["temp_data"]
        amount = dep_info["amount"]
        method = dep_info["method"]
        dep_id = f"{uid}_{int(update.message.date.timestamp())}"

        db["deposits"][dep_id] = {
            "uid": uid,
            "name": u_data["name"],
            "username": u_data["username"],
            "method": method,
            "amount": amount,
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
            f"💰 Amount: *{amount:.1f} TK*\n"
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

    # --- ৪টি মেইন মেনু বাটন + Admin Panel ---
    if text == "Buy Meta AI":
        stock = db.get("stock", 0)
        price = db.get("price", DEFAULT_PRICE)
        if stock <= 0:
            await update.message.reply_text("⚠️ Premium Products is currently unavailable!")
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
        u_data["state"] = None
        u_data["temp_data"] = {}
        save_data(db)

        kb = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("Bkash", callback_data="pay_method:Bkash"),
                    InlineKeyboardButton("Nagad", callback_data="pay_method:Nagad"),
                ]
            ]
        )
        await update.message.reply_text("Select Payment Method:", reply_markup=kb)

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
        await update.message.reply_text(profile_text, parse_mode="Markdown")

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
            f"সাহায্যের জন্য নিচের Support Admin বাটনে ক্লিক করুন অথবা @{SUPPORT_USERNAME} এ যোগাযোগ করুন।",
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
    uid = str(user.id)

    if data == "close_msg":
        await query.message.delete()
        return

    if data.startswith("pay_method:"):
        method = data.split(":", 1)[1]
        number = BKASH_NUMBER if method == "Bkash" else NAGAD_NUMBER
        u_data["temp_data"] = {"method": method}
        u_data["state"] = "awaiting_amount"
        save_data(db)

        msg = (
            f"📊 *Method:* {method}\n"
            f"🏷️ *Send To:* `{number}`\n\n"
            f"*Deposit Limit:*\n"
            f"🔸 MIN - {MIN_DEPOSIT} TK\n"
            f"🔸 MAX - {MAX_DEPOSIT} TK\n\n"
            f"💵 *Enter Amount (BDT):*"
        )
        await query.message.reply_text(msg, parse_mode="Markdown")

    elif data == "dep_confirm":
        if u_data.get("state") != "awaiting_confirm":
            return
        u_data["state"] = "awaiting_trxid"
        save_data(db)
        await query.message.reply_text(
            "✉️ *Please enter your Transaction ID (TrxID):*", parse_mode="Markdown"
        )

    elif data == "dep_cancel":
        u_data["state"] = None
        u_data["temp_data"] = {}
        save_data(db)
        await query.edit_message_text("❌ ডিপোজিট রিকুয়েস্ট বাতিল করা হয়েছে।")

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
            f"✅ ১ পিস Meta AI কেনা সফল হয়েছে! অবশিষ্ট ব্যালেন্স: {u_data['balance']:.1f} Tk।"
        )

    # --- অ্যাডমিন প্যানেল অ্যাকশনসমূহ ---
    elif data in (
        "adm_add_stock",
        "adm_set_stock",
        "adm_set_price",
        "adm_balance",
        "adm_stats",
        "adm_broadcast",
    ):
        if user.id != ADMIN_ID:
            await query.answer("শুধুমাত্র অ্যাডমিন ব্যবহার করতে পারবেন।", show_alert=True)
            return

        if data == "adm_add_stock":
            u_data["state"] = "adm_add_stock"
            save_data(db)
            await query.message.reply_text("➕ কত পিস Meta AI যুক্ত করতে চান তা সংখ্যায় লিখুন (যেমন: 1000):")

        elif data == "adm_set_stock":
            u_data["state"] = "adm_set_stock"
            save_data(db)
            await query.message.reply_text("📦 নতুন মোট স্টক সংখ্যা লিখুন (যেমন: 500):")

        elif data == "adm_set_price":
            u_data["state"] = "adm_set_price"
            save_data(db)
            await query.message.reply_text("💲 প্রতি পিস Meta AI-এর নতুন দাম লিখুন (যেমন: 1.0):")

        elif data == "adm_balance":
            u_data["state"] = "adm_balance_input"
            save_data(db)
            await query.message.reply_text(
                "💰 লিখুন: `UserID Amount`\nবাড়াতে: `7344393436 100`\nকমাতে: `7344393436 -50`",
                parse_mode="Markdown",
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
            await query.message.reply_text("📢 সব ইউজারকে পাঠানোর জন্য মেসেজটি লিখুন:")

    # --- ডিপোজিট Approve / Reject ---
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


# --- Render Free Web Service Alive রাখার জন্য ছোট Flask সার্ভার ---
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
