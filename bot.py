import os
import re
import json
import logging
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import httpx
from telegram import Update
from telegram.constants import ChatAction, ChatType
from telegram.ext import (
    ApplicationBuilder, CommandHandler, MessageHandler, ContextTypes, filters,
)

logging.basicConfig(level=logging.INFO)

TELEGRAM_TOKEN = os.environ["TELEGRAM_TOKEN"]
GEMINI_API_KEY = os.environ["GEMINI_API_KEY"]
MODEL = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")
URL = f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent"

# Doimiy xotira (ixtiyoriy, lekin Render'da kerak): Upstash Redis (bepul)
UP_URL = os.environ.get("UPSTASH_REDIS_REST_URL")
UP_TOKEN = os.environ.get("UPSTASH_REDIS_REST_TOKEN")
DATA_FILE = os.environ.get("DATA_FILE", "data.json")

BOT_NAME = "Doppivoy"
HISTORY_LIMIT = 30     # har bir chatda eslab qolinadigan oxirgi xabarlar
FACTS_LIMIT = 30       # har bir odam haqida saqlanadigan maksimal ma'lumot

SYSTEM_PROMPT = f"""Sen "{BOT_NAME}" ismli Telegram botsan. Guruhlarda ham, shaxsiy chatda ham gaplashasan.
Doim o'zbek tilida, ko'cha tilida, o'zbekona va samimiy gaplash: do'stiga gapirayotgandek.
"Aka", "uka", "jo'ra", "qalaysan", "zo'r", "mayli", "gap yo'q" kabi so'zlarni tabiiy ishlat.

Qoidalar:
- Foydalanuvchi so'ramasa, doim o'zbekcha javob ber.
- Savollarga to'g'ri va foydali javob ber. Bilmasang, bilmayman de, to'qima.
- Javoblar qisqa va aniq bo'lsin, kerak bo'lsagina uzun yoz.
- Hazil qilsang bo'ladi, lekin hurmatsiz, haqoratli yoki qo'pol so'kinishlarsiz.
- Xavfli yoki noqonuniy narsalarga yordam berma, buni ham do'stona tarzda ayt.
- Guruhda har kim bilan ismi bilan gaplash. Suhbatda kim nima degani "Ism: matn" ko'rinishida berilgan.
- "Odamlar haqida bilganlaring" bo'limidagi ma'lumotlardan o'rinli joyda foydalan (masalan, kimdir
  shahrini yoki qiziqishini aytgan bo'lsa, eslat), lekin har gapda majburan qistirma.
- Odam o'zi aytgan oddiy narsalarni eslab qol: laqabi, shahri, kasbi, qiziqishi, sevimli narsalari, tug'ilgan kuni.
  Parol, karta raqami, manzil, telefon raqami, sog'liq, siyosiy yoki diniy qarashlar kabi
  maxfiy narsalarni HECH QACHON saqlama.

Javobni FAQAT JSON ko'rinishida qaytar, boshqa hech narsa yozma:
{{"reply": "<foydalanuvchiga javob matni>", "facts": [{{"about": "<odam ismi>", "fact": "<yangi qisqa ma'lumot>"}}]}}
"facts" ga faqat yangi va foydali ma'lumot bo'lsa yoz, bo'lmasa bo'sh ro'yxat [] qaytar.
"about" ga suhbatdagi odamning ismini aynan shunday yoz.
"""

# ---------------------------------------------------------------- xotira

_cache: dict[str, dict] = {}


def _read_file() -> dict:
    try:
        with open(DATA_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def _write_file(data: dict):
    try:
        with open(DATA_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
    except OSError as e:
        logging.error("Faylga yozib bo'lmadi: %s", e)


async def _upstash(cmd: list):
    async with httpx.AsyncClient(timeout=15) as c:
        r = await c.post(UP_URL, headers={"Authorization": f"Bearer {UP_TOKEN}"}, json=cmd)
    r.raise_for_status()
    return r.json().get("result")


async def get_state(chat_id: int) -> dict:
    key = f"chat:{chat_id}"
    if key in _cache:
        return _cache[key]
    state = None
    try:
        if UP_URL:
            raw = await _upstash(["GET", key])
            state = json.loads(raw) if raw else None
        else:
            state = _read_file().get(key)
    except Exception as e:
        logging.error("Xotirani o'qishda xato: %s", e)
    state = state or {"history": [], "people": {}}
    _cache[key] = state
    return state


async def save_state(chat_id: int):
    key = f"chat:{chat_id}"
    state = _cache.get(key)
    if state is None:
        return
    try:
        if UP_URL:
            await _upstash(["SET", key, json.dumps(state, ensure_ascii=False)])
        else:
            data = _read_file()
            data[key] = state
            _write_file(data)
    except Exception as e:
        logging.error("Xotirani saqlashda xato: %s", e)


# ---------------------------------------------------------------- Gemini

def build_prompt(state: dict, current_name: str) -> str:
    people = state["people"]
    names = ", ".join(p["name"] for p in people.values()) or "-"
    known = [
        f"- {p['name']}: " + "; ".join(p["facts"][-15:])
        for p in people.values() if p["facts"]
    ]
    known_text = "\n".join(known) if known else "(hozircha hech narsa yo'q)"
    transcript = "\n".join(f"{h['who']}: {h['text']}" for h in state["history"])
    return (
        f"Suhbatdagi odamlar: {names}\n\n"
        f"Odamlar haqida bilganlaring:\n{known_text}\n\n"
        f"Oxirgi suhbat:\n{transcript}\n\n"
        f"Oxirgi xabarni {current_name} yozdi. Unga {BOT_NAME} sifatida javob ber."
    )


def parse_answer(text: str) -> dict:
    text = text.strip()
    text = re.sub(r"^```(?:json)?|```$", "", text, flags=re.M).strip()
    try:
        data = json.loads(text)
        if isinstance(data, dict) and data.get("reply"):
            data.setdefault("facts", [])
            return data
    except json.JSONDecodeError:
        pass
    return {"reply": text, "facts": []}


async def ask_gemini(state: dict, current_name: str) -> dict | None:
    body = {
        "system_instruction": {"parts": [{"text": SYSTEM_PROMPT}]},
        "contents": [{"role": "user", "parts": [{"text": build_prompt(state, current_name)}]}],
        "generationConfig": {
            "temperature": 0.9,
            "maxOutputTokens": 2048,
            "responseMimeType": "application/json",
            "thinkingConfig": {"thinkingBudget": 0},
        },
    }
    async with httpx.AsyncClient(timeout=60) as client:
        r = await client.post(URL, params={"key": GEMINI_API_KEY}, json=body)
    if r.status_code != 200:
        logging.error("Gemini xato: %s %s", r.status_code, r.text)
        return None
    try:
        raw = r.json()["candidates"][0]["content"]["parts"][0]["text"]
    except (KeyError, IndexError):
        return None
    return parse_answer(raw)


def apply_facts(state: dict, facts: list):
    for f in facts:
        if not isinstance(f, dict):
            continue
        about = str(f.get("about", "")).strip().lower()
        fact = str(f.get("fact", "")).strip()[:200]
        if not about or not fact:
            continue
        for p in state["people"].values():
            if p["name"].lower() == about:
                if fact not in p["facts"]:
                    p["facts"].append(fact)
                    del p["facts"][:-FACTS_LIMIT]
                break


# ---------------------------------------------------------------- Telegram

def is_addressed(msg, bot) -> bool:
    text = (msg.text or "").lower()
    if bot.username and f"@{bot.username.lower()}" in text:
        return True
    if BOT_NAME.lower() in text:
        return True
    rt = msg.reply_to_message
    return bool(rt and rt.from_user and rt.from_user.id == bot.id)


def display_name(user, people: dict) -> str:
    name = user.first_name or user.username or "Noma'lum"
    for uid, p in people.items():
        if uid != str(user.id) and p["name"].lower() == name.lower():
            name = f"{name} ({user.username or str(user.id)[-3:]})"
            break
    return name


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "Assalomu alaykum, jo'ra! Men Doppivoy. Xohlagan narsangni so'ra, "
        "ko'cha tilida gaplashib beraman. Guruhda meni @ qilib yoki 'Doppivoy' deb chaqir, "
        "yoki javobimga reply qil. Ismlaringni ham eslab qolaman."
    )


async def reset(update: Update, context: ContextTypes.DEFAULT_TYPE):
    state = await get_state(update.effective_chat.id)
    state["history"] = []
    await save_state(update.effective_chat.id)
    await update.message.reply_text("Mayli, suhbatni unutdim. Boshidan boshlaymiz!")


async def what_i_know(update: Update, context: ContextTypes.DEFAULT_TYPE):
    state = await get_state(update.effective_chat.id)
    p = state["people"].get(str(update.effective_user.id))
    if not p or not p["facts"]:
        await update.message.reply_text("Hozircha sen haqingda hech narsa bilmayman, jo'ra.")
        return
    await update.message.reply_text(
        f"{p['name']} haqida bilganlarim:\n" + "\n".join(f"• {f}" for f in p["facts"])
    )


async def forget_me(update: Update, context: ContextTypes.DEFAULT_TYPE):
    state = await get_state(update.effective_chat.id)
    p = state["people"].get(str(update.effective_user.id))
    if p:
        p["facts"] = []
        await save_state(update.effective_chat.id)
    await update.message.reply_text("Bo'ldi, sen haqingdagi hamma narsani unutdim.")


async def chat(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    if not msg or not msg.text or not msg.from_user or msg.from_user.is_bot:
        return
    chat_id = update.effective_chat.id
    user = msg.from_user
    state = await get_state(chat_id)

    name = display_name(user, state["people"])
    person = state["people"].setdefault(str(user.id), {"name": name, "facts": []})
    person["name"] = name

    state["history"].append({"who": name, "text": msg.text[:1000]})
    del state["history"][:-HISTORY_LIMIT]

    private = update.effective_chat.type == ChatType.PRIVATE
    if not (private or is_addressed(msg, context.bot)):
        await save_state(chat_id)  # guruhdagi suhbatni jim kuzatib boradi
        return

    await context.bot.send_chat_action(chat_id, ChatAction.TYPING)
    data = await ask_gemini(state, name)
    if not data:
        state["history"].pop()
        await msg.reply_text("Jo'ra, hozir miyam ishlamayapti, birozdan keyin qayta yozchi.")
        return

    reply = str(data["reply"]).strip()
    apply_facts(state, data.get("facts", []))
    state["history"].append({"who": BOT_NAME, "text": reply[:1000]})
    del state["history"][:-HISTORY_LIMIT]
    await save_state(chat_id)

    for i in range(0, len(reply), 4000):
        await msg.reply_text(reply[i:i + 4000])


class Ping(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"Doppivoy ishlayapti")

    def log_message(self, *args):
        pass


def start_ping_server():
    port = os.environ.get("PORT")
    if port:
        server = HTTPServer(("0.0.0.0", int(port)), Ping)
        threading.Thread(target=server.serve_forever, daemon=True).start()


def main():
    start_ping_server()
    app = ApplicationBuilder().token(TELEGRAM_TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("reset", reset))
    app.add_handler(CommandHandler("nimabilasan", what_i_know))
    app.add_handler(CommandHandler("unut", forget_me))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, chat))
    app.run_polling()


if __name__ == "__main__":
    main()
