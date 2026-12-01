import telebot
from google import genai
import time
import json
import os
from http.server import BaseHTTPRequestHandler, HTTPServer
import threading

# دالة لفتح منفذ وهمي لإرضاء Render
def run_dummy_server():
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"Bot is running")
    port = int(os.environ.get("PORT", 10000))
    server = HTTPServer(('0.0.0.0', port), Handler)
    server.serve_forever()

# تشغيل المنفذ في خيط منفصل
threading.Thread(target=run_dummy_server, daemon=True).start()

# قراءة المفاتيح من إعدادات الخادم (Render)
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")
DOCTOR_CHAT_ID = os.environ.get("DOCTOR_CHAT_ID")

client = genai.Client(api_key=GEMINI_API_KEY)
bot = telebot.TeleBot(TELEGRAM_TOKEN)

# 2. إدارة الذاكرة (قاعدة البيانات)
DB_FILE = "appointments.json"
ALL_SLOTS = ["4:00", "4:30", "5:00", "5:30", "6:00", "6:30", "7:00", "7:30", "8:00", "8:30"]

def load_db():
    if not os.path.exists(DB_FILE):
        return {}
    with open(DB_FILE, "r", encoding="utf-8") as f:
        return json.load(f)

def save_db(data):
    with open(DB_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=4)

# 3. أوامر الطبيب (مسح المواعيد)
@bot.message_handler(commands=['reset'])
def reset_schedule(message):
    if str(message.chat.id) == str(DOCTOR_CHAT_ID):
        save_db({}) # حفظ ملف فارغ
        bot.reply_to(message, "✅ تم مسح جميع المواعيد بنجاح. العيادة فارغة الآن.")
    else:
        bot.reply_to(message, "عذراً، هذا الأمر مخصص للطبيب فقط.")

# 4. التعامل مع رسائل المرضى
@bot.message_handler(func=lambda message: True)
def handle_message(message):
    bot.send_chat_action(message.chat.id, 'typing')
    
    db = load_db()
    available = [slot for slot in ALL_SLOTS if slot not in db]
    
    # تجهيز التعليمات مع الأوقات المتاحة
    system_prompt = f"""
أنت مساعد عيادة أسنان ذكي. الأوقات المتاحة للطبيب اليوم هي: {available}.
إذا طلب المريض الحجز، اعرض عليه هذه الأوقات المتاحة فقط.
إذا اختار المريض وقتاً، تأكد أنه ضمن القائمة المتاحة.
إذا أعطاك المريض (اسمه، رقم هاتفه، والوقت من القائمة المتاحة)، اشكره وقل له: "تم تسجيل طلبك مؤقتاً وسيتواصل الطبيب للتأكيد." ثم اكتب في سطر جديد الكلمة المفتاحية: [BOOK_SLOT: الوقت]
مثال: [BOOK_SLOT: 5:30]
لا تقدم استشارات طبية.
"""
    
    models_to_try = ['gemini-3.5-flash-lite', 'gemini-2.5-flash', 'gemini-2.5-flash-lite']
    response_text = None
    
    for model_name in models_to_try:
        try:
            response = client.models.generate_content(
                model=model_name, 
                contents=f"{system_prompt}\n\nرسالة المريض: {message.text}"
            )
            response_text = response.text
            break
        except Exception:
            time.sleep(0.5)
            continue
    
    if response_text:
        # إرسال الرد للمريض
        bot.reply_to(message, response_text)
        
        # البحث عن الكلمة المفتاحية لحفظ الحجز
        if "[BOOK_SLOT:" in response_text:
            try:
                # استخراج الوقت من النص
                slot_time = response_text.split("[BOOK_SLOT:")[1].split("]")[0].strip()
                
                # حفظ الحجز في الملف
                db[slot_time] = {"patient": message.text, "chat_id": message.chat.id}
                save_db(db)
                
                # إرسال إشعار للطبيب
                alert = f"🔔 طلب حجز جديد!\nالوقت: {slot_time}\nرسالة المريض: {message.text}\nرقم حساب المريض: {message.chat.id}"
                bot.send_message(DOCTOR_CHAT_ID, alert)
            except Exception as e:
                print(f"خطأ في حفظ الحجز: {e}")
    else:
        bot.reply_to(message, "الخدمة مزدحمة حاليًا، يرجى المحاولة لاحقًا.")

print("البوت يعمل الآن...")
while True:
    try:
        bot.infinity_polling(timeout=5, long_polling_timeout=3, skip_pending=True)
    except Exception:
        time.sleep(3)
