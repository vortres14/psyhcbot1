# Телеграм-бот психологической поддержки

## Структура
- bot.py — логика бота
- db.py — работа с SQLite
- requirements.txt — зависимости
- bot.db — создаётся автоматически при первом запуске

## Переменные окружения
- BOT_TOKEN — токен бота от @BotFather
- OWNER_ID — ваш Telegram ID (число)

## Локальный запуск
pip install -r requirements.txt
export BOT_TOKEN=xxx
export OWNER_ID=123456789
python bot.py

## Деплой на Koyeb / Railway
1. Создать репозиторий на GitHub, запушить эти файлы.
2. Подключить репозиторий в Koyeb или Railway.
3. Указать:
   - Build: pip install -r requirements.txt
   - Start: python bot.py
   - Python 3.11+
4. Добавить env: BOT_TOKEN, OWNER_ID.
5. Render НЕ использовать — засыпает и теряет SQLite.

## Команды
Пользователь: /start
Админ:        /user, /user <ID>, /close, /block <ID> <пункт> [причина]
Владелец:     /history <ID>, /all, /admins, /addadmin <ID>, /removeadmin <ID>,
              /blocked, /unblock <ID>, /broadcast <текст>, /news <текст>