import telebot
from telebot import types
from google import genai
from google.genai import types as genai_types
import time
import json
import os
import threading
import requests
from flask import Flask
from datetime import datetime, timezone, timedelta
import re
from groq import Groq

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
GROQ_API_KEY = os.environ.get("GROQ_API_KEY") # مفتاح Groq الجديد

client = genai.Client(api_key=GEMINI_API_KEY)
groq_client = Groq(api_key=GROQ_API_KEY)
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
# 5. التذكير التلقائي
# ==========================================
def reminder_loop():
    while True:
        try:
            syria_tz = timezone(timedelta(hours=3))
            now = datetime.now(syria_tz)
            db = load_db()
            updated = False
            
            for slot, data in db.items():
                if data.get("reminded", False): continue
                hour, minute = map(int, slot.split(':'))
                appointment_time = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
                diff_minutes = (appointment_time - now).total_seconds() / 60
                
                if 55 <= diff_minutes <= 60:
                    try:
                        bot.send_message(data['chat_id'], f"⏰ تذكير: موعدك في عيادة الأسنان بعد ساعة (الساعة {slot}). ننتظرك!")
                        db[slot]['reminded'] = True
                        updated = True
                    except Exception:
                        pass
            if updated: save_db(db)
        except Exception:
            pass
        time.sleep(300) 

# ==========================================
# 6. أوامر الطبيب
# ==========================================
@bot.message_handler(commands=['reset'])
def reset_schedule(message):
    if str(message.chat.id) == str(DOCTOR_CHAT_ID):
        save_db({})
        bot.reply_to(message, "✅ تم مسح جميع المواعيد بنجاح.")
    else:
        bot.reply_to(message, "عذراً، هذا الأمر مخصص للطبيب فقط.")

# ==========================================
# 7. معالجة الصوت (باستخدام Groq - مضمون 100%)
# ==========================================
@bot.message_handler(content_types=['voice'])
def handle_voice(message):
    user_id = message.chat.id
    if str(user_id) == str(DOCTOR_CHAT_ID): return

    bot.send_chat_action(user_id, 'typing')
    msg = bot.reply_to(message, "🎤 جاري الاستماع...")

    try:
        file_info = bot.get_file(message.voice.file_id)
        downloaded_file = bot.download_file(file_info.file_path)
        
        # حفظ الملف مؤقتاً لتمريره لـ Groq
        temp_file = f"temp_{user_id}.ogg"
        with open(temp_file, "wb") as f:
            f.write(downloaded_file)

        # استخدام Whisper من Groq
        with open(temp_file, "rb") as file:
            transcription = groq_client.audio.transcriptions.create(
                file=(temp_file, file.read()),
                model="whisper-large-v3",
                language="ar",
            )
        
        transcribed_text = transcription.text.strip()
        os.remove(temp_file) # مسح الملف المؤقت
        
        bot.edit_message_text(f"🗣️ سمعتك تقول: \"{transcribed_text}\"\n\nجاري المعالجة...", chat_id=user_id, message_id=msg.message_id)
        
        message.text = transcribed_text
        handle_message(message)

    except Exception as e:
        bot.edit_message_text("❌ عذراً، لم أتمكن من فهم الصوت. تأكد من وضوحه أو اكتب نصاً.", chat_id=user_id, message_id=msg.message_id)
        print(f"خطأ Groq: {e}")

# ==========================================
# 8. المحرك الرئيسي (خطوة بخطوة)
# ==========================================
@bot.message_handler(func=lambda message: True)
def handle_message(message):
    user_id = message.chat.id
    if str(user_id) == str(DOCTOR_CHAT_ID): return

    text = message.text.strip()
    
    syria_tz = timezone(timedelta(hours=3))
    now = datetime.now(syria_tz)
    if now.hour < 16 or now.hour >= 21:
        bot.reply_to(message, "عذراً، العيادة مغلقة حالياً. أوقات العمل من الساعة 4 عصراً حتى 9 مساءً.")
        return

    bot.send_chat_action(user_id, 'typing')
    db = load_db()
    available = [slot for slot in ALL_SLOTS if slot not in db]
    
    if user_id not in user_states:
        user_states[user_id] = {"name": None, "phone": None, "time": None, "step": "ask_time"}

    state = user_states[user_id]

    # الخطوة 1: طلب الوقت
    if state["step"] == "ask_time":
        slots_text = "\n".join(available) 
        bot.reply_to(message, f"أهلاً بك! 🦷\nيرجى إرسال الوقت الذي يناسبك من القائمة:\n\n{slots_text}")
        state["step"] = "check_time"
        return

    # الخطوة 2: التحقق من الوقت (تم إصلاح النقطة)
    if state["step"] == "check_time":
        # تحويل الفاصلة والنقطة إلى نقطتين رأسيتين
        clean_text = text.replace(".", ":").replace(",", ":").replace(" ", "")
        
        if clean_text.isdigit() and len(clean_text) <= 2:
            matched_slot = f"{clean_text}:00"
            if matched_slot in available:
                state["time"] = matched_slot
                state["step"] = "ask_name"
                bot.reply_to(message, f"ممتاز، اخترت {matched_slot}. الآن يرجى إرسال **اسمك** فقط:")
            else:
                bot.reply_to(message, f"عذراً، الساعة {matched_slot} غير متاحة.\nاختر من:\n" + "\n".join(available))
        elif clean_text in available:
            state["time"] = clean_text
            state["step"] = "ask_name"
            bot.reply_to(message, f"ممتاز، اخترت {clean_text}. الآن يرجى إرسال **اسمك** فقط:")
        else:
            bot.reply_to(message, "الرجاء إرسال الوقت بالصيغة الصحيحة (مثال: 7 أو 7:00) من القائمة.")
        return

    # الخطوة 3: التحقق من الاسم
    if state["step"] == "ask_name":
        if re.search(r'\d', text) or len(text) < 2:
            bot.reply_to(message, "الرجاء إرسال اسم صحيح (بدون أرقام).")
            return
        state["name"] = text
        state["step"] = "ask_phone"
        bot.reply_to(message, f"أهلاً {state['name']}. الآن يرجى إرسال **رقم هاتفك** (7 أرقام على الأقل):")
        return

    # الخطوة 4: التحقق من الهاتف وإتمام الحجز
    if state["step"] == "ask_phone":
        if not re.search(r'\d{7,}', text):
            bot.reply_to(message, "الرجاء إرسال رقم هاتف صحيح (7 أرقام على الأقل).")
            return
            
        state["phone"] = re.search(r'\d{7,}', text).group()
        slot_time = state["time"]
        
        db[slot_time] = {"patient": state["name"], "phone": state["phone"], "chat_id": user_id, "reminded": False}
        save_db(db)
        
        alert = f"🔔 طلب حجز جديد!\nالاسم: {state['name']}\nالهاتف: {state['phone']}\nالوقت: {slot_time}"
        markup = types.InlineKeyboardMarkup()
        markup.add(types.InlineKeyboardButton("✅ تأكيد", callback_data=f"confirm_{slot_time}_{user_id}"), 
                   types.InlineKeyboardButton("❌ إلغاء", callback_data=f"cancel_{slot_time}_{user_id}"))
        bot.send_message(DOCTOR_CHAT_ID, alert, reply_markup=markup)
        
        bot.reply_to(message, f"✅ شكراً {state['name']}!\nتم تسجيل حجزك في {slot_time}.\nبانتظار تأكيد الطبيب.")
        
        del user_states[user_id]
        return

# ==========================================
# 9. التفاعل مع أزرار الطبيب
# ==========================================
@bot.callback_query_handler(func=lambda call: True)
def callback_handler(call):
    if str(call.from_user.id) != str(DOCTOR_CHAT_ID):
        bot.answer_callback_query(call.id, "عذراً، هذا الزر مخصص للطبيب فقط.")
        return

    action, slot_time, patient_id = call.data.split("_")
    db = load_db()

    if action == "confirm":
        bot.send_message(patient_id, f"✅ تم تأكيد موعدك من قبل الطبيب للساعة {slot_time}. ننتظرك!")
        bot.send_message(call.message.chat.id, f"✅ [تم التأكيد] المريض {patient_id} للساعة {slot_time}.")
        
    elif action == "cancel":
        if slot_time in db:
            del db[slot_time]
            save_db(db)
        bot.send_message(patient_id, f"❌ عذراً، تم إلغاء موعدك للساعة {slot_time}. يرجى مراسلتنا لاختيار وقت آخر.")
        bot.send_message(call.message.chat.id, f"❌ [تم الإلغاء] المريض {patient_id} للساعة {slot_time}. تم تحرير الوقت.")

# ==========================================
# 10. التشغيل الرئيسي
# ==========================================
print("البوت يعمل الآن...")

threading.Thread(target=keep_alive, daemon=True).start()
threading.Thread(target=run_flask, daemon=True).start()
threading.Thread(target=reminder_loop, daemon=True).start()

while True:
    try:
        bot.infinity_polling(timeout=5, long_polling_timeout=3, skip_pending=True)
    except Exception:
        time.sleep(3)
