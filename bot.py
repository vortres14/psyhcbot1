"""
bot.py — Телеграм-бот психологической поддержки v2
===================================================
Запускает:
  1) Telegram-бот (polling)
  2) Flask-сервер для мини-аппа (в отдельном потоке)

Переменные окружения:
  BOT_TOKEN      — токен от @BotFather (обязательно)
  OWNER_ID       — ID владельца (обязательно)
  CO_OWNER_ID    — ID совладельца (опционально)
  SUPERGROUP_ID  — ID супергруппы с темами (опционально, но нужно для бота-помощника)
  WEBAPP_URL     — URL мини-аппа (https://...)
  PORT           — порт для Flask (по умолчанию 5000)
"""

import os
import json
import logging
import threading
from datetime import datetime

from flask import Flask, render_template, jsonify, request
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo
from telegram.error import TelegramError
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    CallbackQueryHandler,
    filters,
    ContextTypes,
)

import db

# ==================== ЛОГИ ====================
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

# ==================== КОНФИГ ====================
BOT_TOKEN = os.environ.get("8523441311:AAE0oKcq-YUSpV35FZrUTnA_sL_KyH56YpY", "").strip()
OWNER_ID = int(os.environ.get("8831698845", "0"))
CO_OWNER_ID_RAW = os.environ.get("CO_OWNER_ID", "").strip()
CO_OWNER_ID = int(CO_OWNER_ID_RAW) if CO_OWNER_ID_RAW else None
SUPERGROUP_ID_RAW = os.environ.get("SUPERGROUP_ID", "").strip()
SUPERGROUP_ID = int(SUPERGROUP_ID_RAW) if SUPERGROUP_ID_RAW else None
WEBAPP_URL = os.environ.get("WEBAPP_URL", "").strip()
PORT = int(os.environ.get("PORT", "5000"))

if not BOT_TOKEN:
    raise RuntimeError("BOT_TOKEN не задан в переменных окружения")
if not OWNER_ID:
    raise RuntimeError("OWNER_ID не задан в переменных окружения")

logger.info("Конфиг: OWNER_ID=%s, CO_OWNER_ID=%s, SUPERGROUP_ID=%s",
            OWNER_ID, CO_OWNER_ID, SUPERGROUP_ID)

# ==================== FLASK (мини-апп) ====================
flask_app = Flask(__name__, template_folder="templates")


@flask_app.route("/")
def webapp_index():
    """Главная страница мини-аппа: правила + список админов."""
    admins = db.list_admins()
    for a in admins:
        a["schedule"] = json.loads(a["schedule_json"] or "{}")
    return render_template("index.html", admins=admins, webapp_url=WEBAPP_URL)


@flask_app.route("/api/admins")
def api_admins():
    """API: список админов с фильтром по категории."""
    category = request.args.get("category", "все")
    if category == "все":
        admins = db.list_admins()
    else:
        admins = db.list_admins_by_category(category)
    result = []
    for a in admins:
        result.append({
            "admin_id": a["admin_id"],
            "category": a["category"],
            "description": a["description"],
            "schedule": json.loads(a["schedule_json"] or "{}"),
        })
    return jsonify(result)


def run_flask():
    """Запуск Flask-сервера."""
    logger.info("Flask запускается на порту %s", PORT)
    flask_app.run(host="0.0.0.0", port=PORT, use_reloader=False)


# ==================== ХЕЛПЕРЫ ====================
def get_role(user_id: int) -> str | None:
    """Возвращает роль: 'owner' | 'admin' | None."""
    return db.get_role(user_id, OWNER_ID, CO_OWNER_ID)


def is_super_admin(user_id: int) -> bool:
    """Владелец или совладелец — видят всё."""
    return db.is_owner(user_id, OWNER_ID, CO_OWNER_ID)


async def safe_send(chat_id, text, context: ContextTypes.DEFAULT_TYPE, **kwargs):
    """Отправка сообщения с защитой от ошибок (пользователь заблокировал бота и т.д.)."""
    try:
        return await context.bot.send_message(chat_id=chat_id, text=text, **kwargs)
    except TelegramError as e:
        logger.warning("Не удалось отправить в %s: %s", chat_id, e)
        return None
    except Exception as e:
        logger.error("Ошибка отправки в %s: %s", chat_id, e)
        return None


async def check_blocked(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """
    Middleware: если пользователь заблокирован — отвечает и возвращает True.
    Работает и для message, и для callback_query.
    """
    user = update.effective_user
    if not user:
        return False
    status = db.get_user_status(user.id)
    if status == "blocked":
        info = db.get_block_info(user.id)
        text = "🚫 Вы заблокированы в данном боте."
        if info:
            text += f"\nПричина: нарушение правил, пункт {info['reason_point']}"
            if info.get("reason_text"):
                text += f" ({info['reason_text']})"

        if update.message:
            await safe_send(user.id, text, context)
        elif update.callback_query:
            try:
                await update.callback_query.answer(text, show_alert=True)
            except Exception:
                pass
        return True
    return False


def mention(user) -> str:
    if not user:
        return "—"
    return f"@{user.username}" if user.username else (user.first_name or str(user.id))


def day_name_ru(day: str) -> str:
    mapping = {
        "monday": "Пн", "tuesday": "Вт", "wednesday": "Ср",
        "thursday": "Чт", "friday": "Пт", "saturday": "Сб", "sunday": "Вс",
    }
    return mapping.get(day, day)


def format_schedule(schedule: dict) -> str:
    """Форматирует график в читаемый вид."""
    if not schedule:
        return "круглосуточно"
    parts = []
    for day in ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]:
        if day in schedule:
            s = schedule[day]
            parts.append(f"{day_name_ru(day)}: {s.get('start', '—')}–{s.get('end', '—')}")
    return "\n".join(parts) if parts else "не задан"


# ==================== /START ====================
async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if await check_blocked(update, context):
        return

    user = update.effective_user
    db.upsert_user(user.id, user.username, user.first_name)

    webapp_btn = InlineKeyboardButton(
        "📱 Открыть мини-апп (правила и админы)",
        web_app=WebAppInfo(url=WEBAPP_URL) if WEBAPP_URL else None,
    ) if WEBAPP_URL else None

    text = (
        f"👋 Привет, {mention(user)}!\n\n"
        "Это служба психологической поддержки.\n\n"
        "📜 Правила:\n"
        "1.1 Уважайте собеседника. Оскорбления и угрозы запрещены.\n"
        "1.2 Не распространяйте спам, рекламу и запрещённый контент.\n"
        "1.3 Не выдавайте себя за другого человека.\n"
        "1.4 За нарушение правил следует блокировка.\n\n"
        "🤍 Мы — команда волонтёров. Мы не заменяем профессиональную помощь, "
        "но постараемся быть рядом.\n\n"
        "👇 Выберите категорию админа, с которым хотите общаться:"
    )

    keyboard = [
        [
            InlineKeyboardButton("💬 Общение", callback_data="cat_общение"),
            InlineKeyboardButton("🛟 Поддержка", callback_data="cat_поддержка"),
            InlineKeyboardButton("🌟 Универсал", callback_data="cat_универсал"),
        ],
    ]
    if webapp_btn:
        keyboard.append([webapp_btn])

    await update.message.reply_text(text, reply_markup=InlineKeyboardMarkup(keyboard))


# ==================== ВЫБОР КАТЕГОРИИ ====================
async def callback_category(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if await check_blocked(update, context):
        return
    query = update.callback_query
    await query.answer()

    user = query.from_user
    category = query.data.replace("cat_", "")
    db.upsert_user(user.id, user.username, user.first_name, category=category)

    await query.edit_message_text(
        f"✅ Вы выбрали категорию: *{category}*\n\n"
        f"Опишите вашу проблему одним сообщением — мы подберём подходящего админа.",
        parse_mode="Markdown",
    )


# ==================== СООБЩЕНИЯ ОТ ПОЛЬЗОВАТЕЛЯ ====================
async def on_user_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Обработка обычных сообщений от пользователей."""
    if await check_blocked(update, context):
        return

    user = update.effective_user
    text = update.message.text

    # Если пишет админ/владелец в личку — пропускаем (это не пользовательский сценарий)
    role = get_role(user.id)
    if role:
        return

    # Анти-спам: 5 одинаковых сообщений подряд → блок
    if db.check_spam(user.id, text):
        db.block_user(user.id, "1.2", "спам (5+ одинаковых сообщений)", blocked_by=0)
        await safe_send(user.id, "🚫 Вы заблокированы. Причина: спам (пункт 1.2).", context)
        return

    db.upsert_user(user.id, user.username, user.first_name)
    u = db.get_user(user.id)
    category = u.get("category") or "универсал"

    # Сохраняем сообщение в БД
    db.save_message(user_id=user.id, admin_id=None, sender="user", text=text)

    # Если пользователь уже в диалоге — пересылаем админу (в тему или личку)
    if u["status"] == "in_dialog" and u.get("assigned_admin"):
        if u.get("topic_id") and SUPERGROUP_ID:
            await safe_send(
                SUPERGROUP_ID,
                f"💬 от пользователя {mention(user)} (id {user.id}):\n{text}",
                context,
                message_thread_id=u["topic_id"],
            )
        else:
            await safe_send(
                u["assigned_admin"],
                f"💬 от пользователя {mention(user)} (id {user.id}):\n{text}",
                context,
            )
        return

    # НОВЫЙ пользователь или закрытый диалог — создаём тему и уведомляем
    if u["status"] in ("free", "closed"):
        # Проверяем, есть ли работающие админы нужной категории
        working_admins = db.get_working_admins_by_category(category)

        if not working_admins:
            # Автоответчик
            await safe_send(
                user.id,
                f"🌙 Сейчас нерабочее время для категории «{category}».\n"
                f"Админы ответят позже, как только будут онлайн. "
                f"Ваше обращение сохранено.",
                context,
            )

        db.set_user_status(user.id, "free")

        # Создаём тему в супергруппе (если она настроена)
        topic_id = None
        if SUPERGROUP_ID:
            try:
                topic = await context.bot.create_forum_topic(
                    chat_id=SUPERGROUP_ID,
                    name=f"Пользователь {user.id} ({category})",
                )
                topic_id = topic.message_thread_id
                db.create_topic_record(topic_id, user.id, category)
                db.set_user_status(user.id, "free", topic_id=topic_id)
            except TelegramError as e:
                logger.warning("Не удалось создать тему: %s", e)

        # Уведомление в общую тему супергруппы
        if SUPERGROUP_ID:
            topic_id_str = str(topic_id) if topic_id else "—"
            notify_text = (
                f"👤 Появился новый пользователь\n\n"
                f"📝 Имя: {mention(user)}\n"
                f"🆔 ID темы: {topic_id_str}\n"
                f"🏷 Категория: {category}\n\n"
                f"✅ Можно брать в работу!"
            )
            keyboard = []
            if topic_id:
                keyboard = [
                    [InlineKeyboardButton(
                        "✅ Взять пользователя",
                        callback_data=f"take_{topic_id}_{user.id}",
                    )]
                ]
            await safe_send(
                SUPERGROUP_ID,
                notify_text,
                context,
                reply_markup=InlineKeyboardMarkup(keyboard) if keyboard else None,
            )
        else:
            # Fallback: уведомление всем админам в личку
            notify_text = (
                f"🆕 Новое обращение от {mention(user)} (id {user.id}).\n"
                f"Категория: {category}\n"
                f"[{update.message.date.strftime('%d.%m.%Y %H:%M')}] {mention(user)}: {text}\n\n"
                f"Ответьте пользователю в личку или настройте SUPERGROUP_ID."
            )
            targets = set(db.all_admin_ids())
            targets.add(OWNER_ID)
            for aid in targets:
                await safe_send(aid, notify_text, context)


async def on_user_photo(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Обработка фото от пользователей."""
    if await check_blocked(update, context):
        return
    user = update.effective_user
    role = get_role(user.id)
    if role:
        return

    db.upsert_user(user.id, user.username, user.first_name)
    db.save_message(user_id=user.id, admin_id=None, sender="user", text="[фото]")

    u = db.get_user(user.id)
    if u["status"] == "in_dialog" and u.get("assigned_admin"):
        if u.get("topic_id") and SUPERGROUP_ID:
            try:
                await context.bot.forward_message(
                    chat_id=SUPERGROUP_ID,
                    message_thread_id=u["topic_id"],
                    from_chat_id=user.id,
                    message_id=update.message.message_id,
                )
            except Exception as e:
                logger.warning("forward photo failed: %s", e)
        else:
            try:
                await context.bot.forward_message(
                    chat_id=u["assigned_admin"],
                    from_chat_id=user.id,
                    message_id=update.message.message_id,
                )
            except Exception as e:
                logger.warning("forward photo failed: %s", e)


# ==================== ВЗЯТЬ ПОЛЬЗОВАТЕЛЯ (кнопка в супергруппе) ====================
async def callback_take_user(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if await check_blocked(update, context):
        return
    query = update.callback_query
    await query.answer()

    admin = query.from_user
    role = get_role(admin.id)
    if not role:
        await query.edit_message_text("⛔ У вас нет прав админа.")
        return

    # parse: take_<topic_id>_<user_id>
    parts = query.data.replace("take_", "").split("_")
    if len(parts) != 2:
        await query.edit_message_text("⚠️ Неверный формат кнопки.")
        return
    try:
        topic_id, user_id = int(parts[0]), int(parts[1])
    except ValueError:
        await query.edit_message_text("⚠️ Ошибка в данных.")
        return

    db.assign_topic(topic_id, admin.id)

    await query.edit_message_text(
        f"✅ Админ {mention(admin)} (id {admin.id}) взял пользователя {user_id}.\n"
        f"Пишите в этой теме — сообщения пойдут пользователю.\n"
        f"Для закрытия: /close"
    )

    await safe_send(
        user_id,
        "✅ Ваш диалог принят в работу. Админ скоро ответит.",
        context,
    )


# ==================== АДМИН ПИШЕТ В ТЕМЕ ====================
async def on_admin_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Обработка сообщений от админов в темах супергруппы."""
    if await check_blocked(update, context):
        return
    user = update.effective_user
    role = get_role(user.id)
    if not role:
        return

    # Проверяем, что сообщение в теме супергруппы
    if not update.message or not update.message.message_thread_id:
        return

    topic_id = update.message.message_thread_id
    topic = db.get_topic(topic_id)
    if not topic or topic.get("closed"):
        return

    # Обычный админ может писать только в свою тему
    if not is_super_admin(user.id) and topic.get("admin_id") != user.id:
        await update.message.reply_text("⛔ Это не ваш диалог.")
        return

    text = update.message.text
    user_id = topic["user_id"]

    db.save_message(
        user_id=user_id, admin_id=user.id, sender="admin", text=text, topic_id=topic_id
    )

    await safe_send(user_id, text, context)


# ==================== КОМАНДЫ АДМИНА ====================
async def cmd_close(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if await check_blocked(update, context):
        return
    user = update.effective_user
    role = get_role(user.id)
    if not role:
        return

    if not update.message or not update.message.message_thread_id:
        await update.message.reply_text("Эта команда работает только в теме диалога.")
        return

    topic_id = update.message.message_thread_id
    topic = db.get_topic(topic_id)
    if not topic:
        await update.message.reply_text("Тема не найдена.")
        return

    if not is_super_admin(user.id) and topic.get("admin_id") != user.id:
        await update.message.reply_text("⛔ Это не ваш диалог.")
        return

    db.close_topic(topic_id)
    await update.message.reply_text(f"🔒 Диалог с пользователем {topic['user_id']} закрыт.")


async def cmd_block(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if await check_blocked(update, context):
        return
    user = update.effective_user
    role = get_role(user.id)
    if not role:
        return

    if len(context.args) < 2:
        await update.message.reply_text("Использование: /block <ID> <пункт> [текст причины]")
        return
    try:
        target_id = int(context.args[0])
    except ValueError:
        await update.message.reply_text("ID должен быть числом.")
        return
    reason_point = context.args[1]
    reason_text = " ".join(context.args[2:]) if len(context.args) > 2 else ""

    target = db.get_user(target_id)
    if not target:
        await update.message.reply_text("Пользователь не найден.")
        return

    db.block_user(target_id, reason_point, reason_text, blocked_by=user.id)
    db.reset_spam(target_id)

    await update.message.reply_text(
        f"🚫 Пользователь {target_id} заблокирован.\n"
        f"Пункт: {reason_point}" + (f"\nПричина: {reason_text}" if reason_text else "")
    )


# ==================== КОМАНДЫ ВЛАДЕЛЬЦА ====================
async def owner_only_handler(update: Update, context: ContextTypes.DEFAULT_TYPE, func):
    """Обёртка: пропускает только владельца/совладельца."""
    if await check_blocked(update, context):
        return
    if not is_super_admin(update.effective_user.id):
        return
    await func(update, context)


async def cmd_history(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("Использование: /history <ID>")
        return
    try:
        target_id = int(context.args[0])
    except ValueError:
        await update.message.reply_text("ID должен быть числом.")
        return

    history = db.get_history(target_id)
    if not history:
        await update.message.reply_text("Переписки нет.")
        return

    lines = [f"📚 История с пользователем {target_id}:"]
    for m in history:
        if m["sender"] == "user":
            who = "пользователь"
        else:
            who = f"админ {m['admin_id']}"
        lines.append(f"[{m['timestamp']}] {who}: {m['text']}")
    text = "\n".join(lines)
    for i in range(0, len(text), 4000):
        await update.message.reply_text(text[i:i + 4000])


async def cmd_all(update: Update, context: ContextTypes.DEFAULT_TYPE):
    conn = db.get_conn()
    rows = conn.execute(
        "SELECT t.*, u.username, u.first_name FROM topics t "
        "LEFT JOIN users u ON u.user_id=t.user_id WHERE t.closed=0"
    ).fetchall()
    conn.close()
    if not rows:
        await update.message.reply_text("Нет активных диалогов.")
        return
    lines = ["🟢 Активные диалоги:"]
    for r in rows:
        name = r["username"] or r["first_name"] or "—"
        admin_str = f"админ {r['admin_id']}" if r["admin_id"] else "не назначен"
        lines.append(
            f"• тема {r['topic_id']} | {admin_str} ↔ пользователь {r['user_id']} "
            f"({name}) | {r['category']}"
        )
    await update.message.reply_text("\n".join(lines))


async def cmd_admins(update: Update, context: ContextTypes.DEFAULT_TYPE):
    rows = db.list_admins()
    if not rows:
        await update.message.reply_text("Админов нет.")
        return
    lines = ["👮 Админы:"]
    for r in rows:
        sched = format_schedule(json.loads(r["schedule_json"] or "{}"))
        lines.append(
            f"• id {r['admin_id']} | {r['category']} | {r['description'] or '—'}\n"
            f"  график: {sched}"
        )
    await update.message.reply_text("\n".join(lines))


async def cmd_addadmin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if len(context.args) < 1:
        await update.message.reply_text(
            "Использование: /addadmin <ID> [категория] [описание]"
        )
        return
    try:
        aid = int(context.args[0])
    except ValueError:
        await update.message.reply_text("ID должен быть числом.")
        return
    category = context.args[1] if len(context.args) > 1 else "универсал"
    description = " ".join(context.args[2:]) if len(context.args) > 2 else ""
    db.add_admin(
        aid,
        added_by=update.effective_user.id,
        category=category,
        description=description,
    )
    await update.message.reply_text(f"✅ Админ {aid} добавлен (категория: {category}).")


async def cmd_removeadmin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("Использование: /removeadmin <ID>")
        return
    try:
        aid = int(context.args[0])
    except ValueError:
        await update.message.reply_text("ID должен быть числом.")
        return
    db.remove_admin(aid)
    await update.message.reply_text(f"🗑 Админ {aid} удалён.")


async def cmd_blocked(update: Update, context: ContextTypes.DEFAULT_TYPE):
    rows = db.list_blocked()
    if not rows:
        await update.message.reply_text("Нет заблокированных.")
        return
    lines = ["🚫 Заблокированные:"]
    for r in rows:
        name = r["username"] or r["first_name"] or "—"
        lines.append(
            f"• id {r['user_id']} ({name}) | п. {r['reason_point']}"
            + (f" ({r['reason_text']})" if r.get("reason_text") else "")
            + f" | заблок: {r['blocked_by']} | {r['blocked_at']}"
        )
    await update.message.reply_text("\n".join(lines))


async def cmd_unblock(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("Использование: /unblock <ID>")
        return
    try:
        uid = int(context.args[0])
    except ValueError:
        await update.message.reply_text("ID должен быть числом.")
        return
    db.unblock_user(uid)
    db.reset_spam(uid)
    await update.message.reply_text(f"✅ Пользователь {uid} разблокирован.")


async def cmd_broadcast(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("Использование: /broadcast <текст>")
        return
    text = " ".join(context.args)
    targets = db.list_all_users_not_blocked()
    sent = 0
    for uid in targets:
        if await safe_send(uid, f"📢 Рассылка:\n{text}", context):
            sent += 1
    db.save_broadcast(update.effective_user.id, text, sent)
    await update.message.reply_text(f"📤 Отправлено {sent} из {len(targets)}.")


async def cmd_news(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("Использование: /news <текст>")
        return
    text = " ".join(context.args)
    targets = db.list_all_users_not_blocked()
    sent = 0
    for uid in targets:
        if await safe_send(uid, f"📰 Новость:\n{text}", context):
            sent += 1
    db.save_broadcast(update.effective_user.id, text, sent)
    await update.message.reply_text(f"📤 Новость у {sent} из {len(targets)} пользователей.")


async def cmd_schedule(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    /schedule <admin_id> <день> <начало> <конец>
    Пример: /schedule 12345 monday 09:00 21:00
    """
    if len(context.args) < 4:
        await update.message.reply_text(
            "Использование: /schedule <admin_id> <день> <начало> <конец>\n"
            "Дни: monday, tuesday, wednesday, thursday, friday, saturday, sunday\n"
            "Пример: /schedule 12345 monday 09:00 21:00"
        )
        return
    try:
        aid = int(context.args[0])
    except ValueError:
        await update.message.reply_text("ID должен быть числом.")
        return
    day = context.args[1].lower()
    start = context.args[2]
    end = context.args[3]

    profile = db.get_admin_profile(aid)
    if not profile:
        await update.message.reply_text("Админ не найден.")
        return

    schedule = json.loads(profile["schedule_json"] or "{}")
    schedule[day] = {"start": start, "end": end}
    conn = db.get_conn()
    conn.execute(
        "UPDATE admins SET schedule_json=? WHERE admin_id=?",
        (json.dumps(schedule), aid),
    )
    conn.commit()
    conn.close()

    await update.message.reply_text(
        f"✅ График админа {aid} обновлён.\n"
        f"{day_name_ru(day)}: {start}–{end}\n\n"
        f"Полный график:\n{format_schedule(schedule)}"
    )


# ==================== MAIN ====================
def register_handlers(app: Application):
    """Регистрация всех хендлеров."""
    # Команды
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("close", cmd_close))
    app.add_handler(CommandHandler("block", cmd_block))
    app.add_handler(CommandHandler("history", lambda u, c: owner_only_handler(u, c, cmd_history)))
    app.add_handler(CommandHandler("all", lambda u, c: owner_only_handler(u, c, cmd_all)))
    app.add_handler(CommandHandler("admins", lambda u, c: owner_only_handler(u, c, cmd_admins)))
    app.add_handler(CommandHandler("addadmin", lambda u, c: owner_only_handler(u, c, cmd_addadmin)))
    app.add_handler(CommandHandler("removeadmin", lambda u, c: owner_only_handler(u, c, cmd_removeadmin)))
    app.add_handler(CommandHandler("blocked", lambda u, c: owner_only_handler(u, c, cmd_blocked)))
    app.add_handler(CommandHandler("unblock", lambda u, c: owner_only_handler(u, c, cmd_unblock)))
    app.add_handler(CommandHandler("broadcast", lambda u, c: owner_only_handler(u, c, cmd_broadcast)))
    app.add_handler(CommandHandler("news", lambda u, c: owner_only_handler(u, c, cmd_news)))
    app.add_handler(CommandHandler("schedule", lambda u, c: owner_only_handler(u, c, cmd_schedule)))

    # Callback-кнопки
    app.add_handler(CallbackQueryHandler(callback_category, pattern="^cat_"))
    app.add_handler(CallbackQueryHandler(callback_take_user, pattern="^take_"))

    # Сообщения: сначала админы в темах (group=0), потом обычные пользователи (group=1)
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_admin_text), group=0)
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_user_text), group=1)
    app.add_handler(MessageHandler(filters.PHOTO, on_user_photo))


def main():
    """Локальный запуск: Flask в потоке + polling бота."""
    db.init_db()

    flask_thread = threading.Thread(target=run_flask, daemon=True)
    flask_thread.start()
    logger.info("Flask запущен локально на порту %s", PORT)

    app = Application.builder().token(BOT_TOKEN).build()
    register_handlers(app)

    logger.info("Bot started (локальный режим).")
    app.run_polling(drop_pending_updates=True)


def start_both():
    """Запуск для Railway: Flask в потоке + polling бота."""
    db.init_db()

    flask_thread = threading.Thread(target=run_flask, daemon=True)
    flask_thread.start()
    logger.info("Flask запущен на порту %s", PORT)

    app = Application.builder().token(BOT_TOKEN).build()
    register_handlers(app)

    logger.info("Bot started (Railway режим).")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    # На Railway есть переменная PORT или RAILWAY_ENVIRONMENT
    is_railway = bool(os.environ.get("RAILWAY_ENVIRONMENT") or os.environ.get("PORT"))
    if is_railway:
        start_both()
    else:
        main()