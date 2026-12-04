import telebot
from google import genai
import time
import json
import os
import threading
import requests
from flask import Flask
from datetime import datetime, timezone, timedelta

# ==========================================
# 1. إعداد Flask (لإرضاء Render)
# ==========================================
app = Flask(__name__)

@app.route('/')
def home():
    return "Bot is running", 200

def run_flask():
    port = int(os.environ.get("PORT", 10000))
    app.run(host='0.0.0.0', port=port)

# ==========================================
# 2. الإيقاظ الذاتي (لمنع Render من النوم)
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

# --- الذاكرة المؤقتة للمحادثات (هذا هو الحل السحري) ---
user_histories = {}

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
# 6. التعامل مع رسائل المرضى (مع الذاكرة)
# ==========================================
@bot.message_handler(func=lambda message: True)
def handle_message(message):
    user_id = message.chat.id
    
    # --- فحص ساعات العمل ---
    syria_tz = timezone(timedelta(hours=3))
    now = datetime.now(syria_tz)
    current_hour = now.hour
    
    if current_hour < 16 or current_hour >= 21:
        bot.reply_to(message, "عذراً، العيادة مغلقة حالياً. أوقات العمل من الساعة 4 عصراً حتى 9 مساءً.")
        return

    bot.send_chat_action(user_id, 'typing')
    
    db = load_db()
    available = [slot for slot in ALL_SLOTS if slot not in db]
    
    system_prompt = f"""
أنت مساعد عيادة أسنان ذكي وودود.
الأوقات المتاحة للطبيب اليوم هي: {available}.
إذا طلب المريض الحجز، اعرض عليه الأوقات المتاحة بشكل جميل ومرتب.
إذا اختار المريض وقتاً، تأكد أنه ضمن القائمة.
إذا أعطاك المريض (اسمه، رقم هاتفه، والوقت)، اشكره وقل له: "تم تسجيل طلبك مؤقتاً وسيتواصل الطبيب للتأكيد." ثم اكتب في سطر جديد الكلمة المفتاحية: [BOOK_SLOT: الوقت]
لا تقدم استشارات طبية.
"""

    # --- إدارة الذاكرة (حفظ سجل المريض) ---
    if user_id not in user_histories:
        user_histories[user_id] = []
    
    # إضافة رسالة المريض الحالية إلى السجل
    user_histories[user_id].append(f"المريض: {message.text}")
    
    # الاحتفاظ بآخر 6 رسائل فقط (لتوفير الذاكرة)
    if len(user_histories[user_id]) > 6:
        user_histories[user_id] = user_histories[user_id][-6:]
        
    full_conversation = "\n".join(user_histories[user_id])

    models_to_try = ['gemini-3.5-flash-lite', 'gemini-2.5-flash', 'gemini-2.5-flash-lite']
    response_text = None
    
    for model_name in models_to_try:
        try:
            response = client.models.generate_content(
                model=model_name, 
                contents=f"{system_prompt}\n\nسجل المحادثة:\n{full_conversation}\n\nالمساعد:"
            )
            response_text = response.text
            break
        except Exception:
            time.sleep(0.5)
            continue
    
    if response_text:
        # إضافة رد البوت إلى السجل
        user_histories[user_id].append(f"المساعد: {response_text}")
        
        clean_reply = response_text.split("[BOOK_SLOT:")[0].strip()
        bot.reply_to(message, clean_reply)
        
        if "[BOOK_SLOT:" in response_text:
            try:
                slot_time = response_text.split("[BOOK_SLOT:")[1].split("]")[0].strip()
                db[slot_time] = {"patient": message.text, "chat_id": user_id}
                save_db(db)
                
                # مسح ذاكرة المريض بعد نجاح الحجز (ليبدأ من جديد في المستقبل)
                user_histories[user_id] = [] 
                
                alert = f"🔔 طلب حجز جديد!\nالوقت: {slot_time}\nرسالة المريض: {message.text}\nرقم حساب المريض: {user_id}"
                bot.send_message(DOCTOR_CHAT_ID, alert)
            except Exception as e:
                print(f"خطأ في حفظ الحجز: {e}")
    else:
        bot.reply_to(message, "الخدمة مزدحمة حاليًا، يرجى المحاولة لاحقًا.")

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
