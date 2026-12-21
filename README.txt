DOPPIVOY BOT

1) Telegramda @BotFather -> /newbot -> nom: Doppivoy -> TOKEN oling
2) https://aistudio.google.com/apikey -> bepul Gemini API kalit oling
3) Kompyuterda:
   pip install -r requirements.txt
   (Windows)  set TELEGRAM_TOKEN=... && set GEMINI_API_KEY=... && python bot.py
   (Mac/Linux) TELEGRAM_TOKEN=... GEMINI_API_KEY=... python bot.py

Bepul hosting (Render): New > Web Service > GitHub repo
   Build: pip install -r requirements.txt
   Start: python bot.py
   Environment: TELEGRAM_TOKEN va GEMINI_API_KEY ni qo'shing

GURUH UCHUN
1) @BotFather -> /mybots -> Doppivoy -> Bot Settings -> Group Privacy -> Turn off
   (shunda bot guruhdagi hamma xabarni ko'radi va ismlarni yodlaydi)
2) Botni guruhga qo'shing. Bot @ qilinsa, "Doppivoy" deyilsa yoki uning xabariga reply qilinsa javob beradi.
3) DOIMIY XOTIRA (Render uchun shart): upstash.com -> bepul Redis yarating -> REST URL va TOKEN ni oling.
   Render Environment ga qo'shing:
   UPSTASH_REDIS_REST_URL va UPSTASH_REDIS_REST_TOKEN

Buyruqlar: /reset (suhbatni tozalash), /nimabilasan (men haqimda nima biladi), /unut (men haqimda unutsin)
