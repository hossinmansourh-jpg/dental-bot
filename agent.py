import telebot
from google import genai
import time
import json
import os
import threading
import requests
from flask import Flask
from datetime import datetime, timezone, timedelta
import re

# ==========================================
# 1. إعداد Flask
# ==========================================
app = Flask(__name__)

@app.route('/')
def home():
    return "Bot is running", 200

def run_flask():
    port = int(os.environ.get("PORT", 10000))
    app.run(host='0.0.0.0', port=port)

# ==========================================
# 2. الإيقاظ الذاتي
# ==========================================
def keep_alive():
    url = "https://dental-bot-wdt4.onrender.com" 
    while True:
        try:
            requests.get(url, timeout=10)
        except Exception:
            pass
        time.sleep(600) 

# ==========================================
# 3. المفاتيح والإعدادات
# ==========================================
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")
DOCTOR_CHAT_ID = os.environ.get("DOCTOR_CHAT_ID")

client = genai.Client(api_key=GEMINI_API_KEY)
bot = telebot.TeleBot(TELEGRAM_TOKEN)

DB_FILE = "appointments.json"
ALL_SLOTS = ["4:00", "4:30", "5:00", "5:30", "6:00", "6:30", "7:00", "7:30", "8:00", "8:30"]

user_states = {} 

# ==========================================
# 4. دوال قاعدة البيانات
# ==========================================
def load_db():
    if not os.path.exists(DB_FILE):
        return {}
    with open(DB_FILE, "r", encoding="utf-8") as f:
        return json.load(f)

def save_db(data):
    with open(DB_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=4)

# ==========================================
# 5. أوامر الطبيب
# ==========================================
@bot.message_handler(commands=['reset'])
def reset_schedule(message):
    if str(message.chat.id) == str(DOCTOR_CHAT_ID):
        save_db({})
        bot.reply_to(message, "✅ تم مسح جميع المواعيد بنجاح.")
    else:
        bot.reply_to(message, "عذراً، هذا الأمر مخصص للطبيب فقط.")

# ==========================================
# 6. المحرك الرئيسي
# ==========================================
@bot.message_handler(func=lambda message: True)
def handle_message(message):
    user_id = message.chat.id
    text = message.text.strip()
    
    # فحص ساعات العمل
    syria_tz = timezone(timedelta(hours=3))
    now = datetime.now(syria_tz)
    if now.hour < 16 or now.hour >= 21:
        bot.reply_to(message, "عذراً، العيادة مغلقة حالياً. أوقات العمل من الساعة 4 عصراً حتى 9 مساءً.")
        return

    bot.send_chat_action(user_id, 'typing')
    db = load_db()
    available = [slot for slot in ALL_SLOTS if slot not in db]
    
    if user_id not in user_states:
        user_states[user_id] = {"name": None, "phone": None, "time": None, "step": "start"}

    state = user_states[user_id]

    # [الخطوة 1]: الترحيب
    if state["step"] == "start":
        slots_text = "\n".join(available) 
        bot.reply_to(message, f"أهلاً بك في عيادة الأسنان! 🦷\nالأوقات المتاحة اليوم:\n\n{slots_text}\n\nيرجى اختيار وقت وإرساله (مثال: 7:00)، وتزويدنا باسمك ورقم هاتفك.")
        state["step"] = "waiting_all"
        return

    # [الخطوة 2]: استخراج البيانات
    if state["step"] == "waiting_all":
        time_selected_now = False

        # 1. استخراج رقم الهاتف
        if not state["phone"] and re.search(r'\d{7,}', text):
            phone_match = re.search(r'\d{7,}', text)
            state["phone"] = phone_match.group()
            text = text.replace(state["phone"], "").strip() 

        # 2. استخراج الوقت (بشكل صارم)
        if not state["time"]:
            # إذا كتب المريض رقماً فقط (مثل 8)، نبحث عن الوقت المطابق (8:00)
            if text.isdigit() and len(text) <= 2:
                matched_slot = f"{text}:00"
                if matched_slot in available:
                    state["time"] = matched_slot
                    time_selected_now = True
                    text = "" # مسح النص لأنه كان وقتاً
                else:
                    # الوقت المطلوب محجوز
                    bot.reply_to(message, f"عذراً، الساعة {matched_slot} محجوزة بالفعل.\n\nالأوقات المتاحة:\n" + "\n".join(available) + "\n\nيرجى اختيار وقت آخر.")
                    return # يتوقف هنا ولا يكمل
            else:
                # إذا كتب الوقت بصيغة كاملة (مثل 8:00 أو 8.00)
                for slot in available:
                    if slot in text or slot.replace(":", ".") in text:
                        state["time"] = slot
                        time_selected_now = True
                        text = text.replace(slot, "").replace(slot.replace(":", "."), "").strip()
                        break

        # 3. استخراج الاسم
        if not state["name"] and len(text) > 2:
            if text not in ["مرحبا", "الو", "اهلا", "أهلا", "بدي احجز"]:
                state["name"] = text

        # [الخطوة 3]: اتخاذ القرار
        if state["name"] and state["phone"] and state["time"]:
            slot_time = state["time"]
            db[slot_time] = {"patient": state["name"], "phone": state["phone"], "chat_id": user_id}
            save_db(db)
            
            alert = f"🔔 طلب حجز جديد!\nالاسم: {state['name']}\nالهاتف: {state['phone']}\nالوقت: {slot_time}"
            bot.send_message(DOCTOR_CHAT_ID, alert)
            
            bot.reply_to(message, f"✅ شكراً لك {state['name']}!\nتم تسجيل حجزك بنجاح في الساعة {slot_time}.\nسيتواصل معك الطبيب للتأكيد.")
            
            del user_states[user_id]
            return

        # طلب الناقص
        missing = []
        if not state["name"]: missing.append("الاسم")
        if not state["phone"]: missing.append("رقم الهاتف")
        if not state["time"]: missing.append("الوقت")
        
        reply = ""
        if time_selected_now:
            reply = f"ممتاز! لقد اخترت الساعة {state['time']}. "
        elif state["name"]:
            reply = f"أهلاً {state['name']}. "
        else:
            reply = "شكراً لك. "

        if missing:
            reply += f"لإتمام الحجز، ما زلنا بحاجة إلى: {'، '.join(missing)}."
        
        # إذا كان لا يزال بحاجة لوقت (ولم يختره الآن)، نعرض الأوقات المتاحة
        if not state["time"]:
            slots_text = "\n".join(available)
            reply += f"\n\nالأوقات المتاحة:\n{slots_text}"

        bot.reply_to(message, reply)

# ==========================================
# 7. التشغيل الرئيسي
# ==========================================
print("البوت يعمل الآن...")

threading.Thread(target=keep_alive, daemon=True).start()
threading.Thread(target=run_flask, daemon=True).start()

while True:
    try:
        bot.infinity_polling(timeout=5, long_polling_timeout=3, skip_pending=True)
    except Exception as e:
        print(f"انقطع الاتصال... إعادة المحاولة")
        time.sleep(3)
