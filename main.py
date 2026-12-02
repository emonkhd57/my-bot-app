import asyncio
import json
import os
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
MIN_DEPOSIT = 100.0
MAX_DEPOSIT = 10000.0
META_AI_PRICE = 1.0  # প্রতি পিস টাকার রেট (প্রয়োজনে বদলাবেন)

DATA_FILE = "bot_data.json"


def load_data():
    if os.path.exists(DATA_FILE):
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return {"users": {}, "stock": 0, "deposits": {}}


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
            "pending_deposit": {},
        }
        save_data(db)
    else:
        db["users"][uid]["name"] = user.full_name or db["users"][uid]["name"]
        db["users"][uid]["username"] = (
            f"@{user.username}" if user.username else db["users"][uid]["username"]
        )
        save_data(db)
    return db["users"][uid]


def main_menu_keyboard():
    return ReplyKeyboardMarkup(
        [
            ["Buy Meta AI", "Add Money"],
            ["Profile", "Help"],
        ],
        resize_keyboard=True,
    )


async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    ensure_user(update.effective_user)
    await update.message.reply_text(
        "স্বাগতম! নিচের মেনু থেকে আপনার প্রয়োজনীয় অপশন বেছে নিন।",
        reply_markup=main_menu_keyboard(),
    )


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    u_data = ensure_user(user)
    uid = str(user.id)
    text = (update.message.text or "").strip()

    # --- স্টেট হ্যান্ডলিং (Amount ও TrxID ইনপুট) ---
    state = u_data.get("state")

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

        method = u_data["pending_deposit"].get("method", "Bkash")
        number = BKASH_NUMBER if method == "Bkash" else NAGAD_NUMBER
        u_data["pending_deposit"]["amount"] = amount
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

    if state == "awaiting_trxid":
        trx_id = text.strip()
        if len(trx_id) < 4:
            await update.message.reply_text("❌ সঠিক Transaction ID (TrxID) লিখুন:")
            return

        dep_info = u_data["pending_deposit"]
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
        u_data["pending_deposit"] = {}
        save_data(db)

        await update.message.reply_text(
            "✅ আপনার ডিপোজিট রিকুয়েস্ট অ্যাডমিনের কাছে পাঠানো হয়েছে। ভেরিফিকেশনের পর ব্যালেন্স যুক্ত হবে।",
            reply_markup=main_menu_keyboard(),
        )

        # অ্যাডমিনের কাছে রিকুয়েস্ট পাঠানো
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

    # --- ৪টি মেইন মেনু বাটন ---
    if text == "Buy Meta AI":
        stock = db.get("stock", 0)
        if stock <= 0:
            await update.message.reply_text("⚠️ Premium Products is currently unavailable!")
            return

        kb = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton(
                        f"🛒 Number Meta Ai ({META_AI_PRICE}Tk*{stock}pcs)",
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
        u_data["pending_deposit"] = {}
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
        await update.message.reply_text(
            "ℹ️ *Help & Support*\n\n"
            "• ডিপোজিট করতে *Add Money* চাপুন (মিনিমাম ১০০ টাকা)।\n"
            "• পেমেন্ট শেষে সঠিক *TrxID* দিলে অ্যাডমিন চেক করে ব্যালেন্স অ্যাড করবে।\n"
            "• কোনো সমস্যা হলে অ্যাডমিনের সাথে যোগাযোগ করুন।",
            parse_mode="Markdown",
        )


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
        u_data["pending_deposit"] = {"method": method}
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
        await query.message.reply_text("✉️ *Please enter your Transaction ID (TrxID):*", parse_mode="Markdown")

    elif data == "dep_cancel":
        u_data["state"] = None
        u_data["pending_deposit"] = {}
        save_data(db)
        await query.edit_message_text("❌ ডিপোজিট রিকুয়েস্ট বাতিল করা হয়েছে।")

    elif data == "buy_meta_1":
        stock = db.get("stock", 0)
        if stock <= 0:
            await query.message.reply_text("⚠️ Premium Products is currently unavailable!")
            return
        if u_data["balance"] < META_AI_PRICE:
            await query.message.reply_text(
                f"❌ আপনার পর্যাপ্ত ব্যালেন্স নেই। প্রয়োজন {META_AI_PRICE:.1f} Tk, বর্তমান ব্যালেন্স {u_data['balance']:.1f} Tk।"
            )
            return

        u_data["balance"] -= META_AI_PRICE
        u_data["purchased"] += 1
        db["stock"] = stock - 1
        save_data(db)
        await query.message.reply_text(
            f"✅ ১ পিস Meta AI কেনা সফল হয়েছে! অবশিষ্ট ব্যালেন্স: {u_data['balance']:.1f} Tk।"
        )

    elif data.startswith("adm_app:") or data.startswith("adm_rej:"):
        if query.from_user.id != ADMIN_ID:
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
                target_u["balance"] += dep["amount"]
            save_data(db)
            await query.edit_message_text(
                query.message.text + f"\n\n✅ *Approved* by Admin (+{dep['amount']:.1f} TK)",
                parse_mode="Markdown",
            )
            await context.bot.send_message(
                chat_id=int(dep["uid"]),
                text=f"✅ আপনার *{dep['amount']:.1f} TK* ডিপোজিট অ্যাপ্রুভ হয়েছে! নতুন ব্যালেন্স: *{target_u['balance']:.1f} TK*।",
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


# --- অ্যাডমিনের জন্য স্টক ও ব্যালেন্স কমান্ড ---
async def setstock_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID:
        return
    try:
        qty = int(context.args[0])
        db["stock"] = max(0, qty)
        save_data(db)
        await update.message.reply_text(f"✅ Meta AI স্টক সেট করা হয়েছে: {db['stock']} pcs")
    except (IndexError, ValueError):
        await update.message.reply_text("ব্যবহার: `/setstock 50`", parse_mode="Markdown")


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
    app.add_handler(CommandHandler("setstock", setstock_cmd))
    app.add_handler(CallbackQueryHandler(handle_callback))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()

