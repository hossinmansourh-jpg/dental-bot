import telebot
from telebot import types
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
# 5. ميزة التذكير التلقائي
# ==========================================
def reminder_loop():
    while True:
        try:
            syria_tz = timezone(timedelta(hours=3))
            now = datetime.now(syria_tz)
            db = load_db()
            updated = False
            
            for slot, data in db.items():
                if data.get("reminded", False):
                    continue
                
                hour, minute = map(int, slot.split(':'))
                appointment_time = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
                diff_minutes = (appointment_time - now).total_seconds() / 60
                
                if 55 <= diff_minutes <= 60:
                    try:
                        bot.send_message(data['chat_id'], f"⏰ تذكير: موعدك في عيادة الأسنان بعد ساعة (الساعة {slot}). ننتظرك!")
                        db[slot]['reminded'] = True
                        updated = True
                    except Exception as e:
                        print(f"فشل إرسال التذكير: {e}")
                        
            if updated:
                save_db(db)
        except Exception as e:
            print(f"خطأ في التذكير: {e}")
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
# 7. دالة معالجة الرسائل الصوتية (جديدة)
# ==========================================
@bot.message_handler(content_types=['voice'])
def handle_voice(message):
    user_id = message.chat.id
    if str(user_id) == str(DOCTOR_CHAT_ID):
        return

    bot.send_chat_action(user_id, 'typing')
    bot.reply_to(message, "🎤 جاري الاستماع لرسالتك الصوتية...")

    try:
        # 1. تحميل الملف الصوتي من تيليغرام
        file_info = bot.get_file(message.voice.file_id)
        downloaded_file = bot.download_file(file_info.file_path)
        
        # 2. حفظ الملف مؤقتاً
        voice_path = f"voice_{user_id}.ogg"
        with open(voice_path, 'wb') as new_file:
            new_file.write(downloaded_file)

        # 3. رفع الملف إلى جوجل لتحويله إلى نص
        # ملاحظة: المكتبة الجديدة genai تدعم رفع الملفات
        uploaded_file = client.files.upload(file=voice_path)
        
        # 4. طلب من جوجل تفريغ النص
        response = client.models.generate_content(
            model='gemini-1.5-flash',
            contents=["قم بتفريغ هذه الرسالة الصوتية إلى نص عربي مكتوب، دون أي إضافات أو تعليقات. فقط النص:", uploaded_file]
        )
        
        transcribed_text = response.text.strip()
        
        # 5. حذف الملف المؤقت
        os.remove(voice_path)
        
        # 6. إرسال النص المكتوب للمريض (لتأكيد ما قاله)
        bot.reply_to(message, f"🗣️ سمعتك تقول: \"{transcribed_text}\"\n\nجاري معالجة طلبك...")
        
        # 7. تمرير النص المكتوب إلى دالة المحادثة الأصلية
        # ننشئ رسالة وهمية تحمل النص المكتوب ونمررها للمحرك الرئيسي
        message.text = transcribed_text
        handle_message(message)

    except Exception as e:
        bot.reply_to(message, "عذراً، لم أتمكن من فهم الرسالة الصوتية. يرجى كتابة طلبك نصاً.")
        print(f"خطأ في الصوت: {e}")

# ==========================================
# 8. المحرك الرئيسي (للمرضى)
# ==========================================
@bot.message_handler(func=lambda message: True)
def handle_message(message):
    user_id = message.chat.id
    
    if str(user_id) == str(DOCTOR_CHAT_ID):
        return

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
        user_states[user_id] = {"name": None, "phone": None, "time": None, "step": "start"}

    state = user_states[user_id]

    if state["step"] == "start":
        slots_text = "\n".join(available) 
        bot.reply_to(message, f"أهلاً بك في عيادة الأسنان! 🦷\nالأوقات المتاحة اليوم:\n\n{slots_text}\n\nيرجى اختيار وقت وإرساله (مثال: 7:00)، وتزويدنا باسمك ورقم هاتفك.")
        state["step"] = "waiting_all"
        return

    if state["step"] == "waiting_all":
        time_selected_now = False

        if not state["phone"] and re.search(r'\d{7,}', text):
            phone_match = re.search(r'\d{7,}', text)
            state["phone"] = phone_match.group()
            text = text.replace(state["phone"], "").strip() 

        if not state["time"]:
            if text.isdigit() and len(text) <= 2:
                matched_slot = f"{text}:00"
                if matched_slot in available:
                    state["time"] = matched_slot
                    time_selected_now = True
                    text = "" 
                else:
                    bot.reply_to(message, f"عذراً، الساعة {matched_slot} محجوزة بالفعل.\n\nالأوقات المتاحة:\n" + "\n".join(available) + "\n\nيرجى اختيار وقت آخر.")
                    return 
            else:
                for slot in available:
                    if slot in text or slot.replace(":", ".") in text:
                        state["time"] = slot
                        time_selected_now = True
                        text = text.replace(slot, "").replace(slot.replace(":", "."), "").strip()
                        break

        if not state["name"] and len(text) > 2:
            if text not in ["مرحبا", "الو", "اهلا", "أهلا", "بدي احجز"]:
                state["name"] = text

        if state["name"] and state["phone"] and state["time"]:
            slot_time = state["time"]
            db[slot_time] = {"patient": state["name"], "phone": state["phone"], "chat_id": user_id, "reminded": False}
            save_db(db)
            
            alert = f"🔔 طلب حجز جديد!\nالاسم: {state['name']}\nالهاتف: {state['phone']}\nالوقت: {slot_time}"
            
            markup = types.InlineKeyboardMarkup()
            btn_confirm = types.InlineKeyboardButton("✅ تأكيد الموعد", callback_data=f"confirm_{slot_time}_{user_id}")
            btn_cancel = types.InlineKeyboardButton("❌ إلغاء الموعد", callback_data=f"cancel_{slot_time}_{user_id}")
            markup.add(btn_confirm, btn_cancel)
            
            bot.send_message(DOCTOR_CHAT_ID, alert, reply_markup=markup)
            
            bot.reply_to(message, f"✅ شكراً لك {state['name']}!\nتم تسجيل حجزك مؤقتاً في الساعة {slot_time}.\nبانتظار تأكيد الطبيب.")
            
            del user_states[user_id]
            return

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
        
        if not state["time"]:
            slots_text = "\n".join(available)
            reply += f"\n\nالأوقات المتاحة:\n{slots_text}"

        bot.reply_to(message, reply)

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
        bot.edit_message_text(f"✅ تم تأكيد موعد المريض للساعة {slot_time}.", call.message.chat.id, call.message.message_id)
        
    elif action == "cancel":
        if slot_time in db:
            del db[slot_time]
            save_db(db)
        
        bot.send_message(patient_id, f"❌ عذراً، تم إلغاء موعدك للساعة {slot_time} من قبل الطبيب. يرجى مراسلتنا لاختيار وقت آخر.")
        bot.edit_message_text(f"❌ تم إلغاء الموعد للساعة {slot_time}، وتحرير الوقت للمرضى الآخرين.", call.message.chat.id, call.message.message_id)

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
    except Exception as e:
        print(f"انقطع الاتصال... إعادة المحاولة")
        time.sleep(3)
