"""Telegram Bot for the Official College FAQ Chatbot.

Features:
- Answers strictly from official college FAQ documents using multilingual sentence embeddings.
- Supports English, Telugu (తెలుగు), and Telugu-English mixed (Tenglish) queries.
- Replies "Please contact the office." when no confident official match is found.
- Blocks and warns against personal details (Aadhaar, passwords, OTPs, phone numbers, etc.).
- Adds anonymous "Was this helpful?" Yes/No buttons on every answer so staff can improve FAQs.
- Automatically hot-reloads whenever staff update data/faqs.json (plus optional /reload command).
"""

from __future__ import annotations

import html
import logging
from typing import List

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from config import (
    FALLBACK_MESSAGE,
    PRIVACY_WARNING,
    STAFF_TELEGRAM_IDS,
    TELEGRAM_BOT_TOKEN,
)
from faq_store import record_feedback, record_unanswered_query
from privacy import check_for_pii
from semantic_engine import SemanticFAQEngine

logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

engine = SemanticFAQEngine()


def _format_faq_html(faq: dict, score: float | None = None) -> str:
    question = html.escape(faq["question"])
    answer = html.escape(faq["answer"])
    source = html.escape(faq["source"])
    updated = html.escape(faq["last_updated"])
    category = html.escape(faq["category"])

    lines = [
        f"<b>{question}</b>",
        "",
        answer,
        "",
        f"<i>Category: {category}</i>",
        f"<i>Source: {source} (Updated: {updated})</i>",
    ]
    if score is not None:
        lines.append(f"<i>Match confidence: {score:.0%}</i>")
    return "\n".join(lines)


def _helpful_keyboard(faq_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("Was this helpful?  👍 Yes", callback_data=f"fb:yes:{faq_id}"),
                InlineKeyboardButton("👎 No", callback_data=f"fb:no:{faq_id}"),
            ],
            [
                InlineKeyboardButton("📂 Browse Categories", callback_data="nav:categories"),
            ],
        ]
    )


def _categories_keyboard() -> InlineKeyboardMarkup:
    categories = engine.get_categories()
    rows: List[List[InlineKeyboardButton]] = []
    for i in range(0, len(categories), 2):
        row = [
            InlineKeyboardButton(cat, callback_data=f"cat:{cat[:45]}")
            for cat in categories[i : i + 2]
        ]
        rows.append(row)
    return InlineKeyboardMarkup(rows)


def _category_faqs_keyboard(category: str) -> InlineKeyboardMarkup:
    faqs = engine.get_faqs_by_category(category)
    rows: List[List[InlineKeyboardButton]] = []
    for faq in faqs[:12]:
        label = faq["question"]
        if len(label) > 58:
            label = label[:55] + "..."
        rows.append([InlineKeyboardButton(label, callback_data=f"faq:{faq['id']}")])
    rows.append([InlineKeyboardButton("⬅️ Back to Categories", callback_data="nav:categories")])
    return InlineKeyboardMarkup(rows)


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    welcome = (
        "<b>Welcome to the Official College FAQ Bot!</b>\n\n"
        "Ask me any question about fees, timetables, exams, certificates, hostel rules, "
        "scholarships, or campus facilities — 24/7.\n\n"
        "You can ask in <b>English</b>, <b>Telugu (తెలుగు)</b>, or <b>mixed Telugu-English</b>.\n"
        "Example: <i>fee last date eppudu?</i> or <i>how to apply for bonafide certificate?</i>\n\n"
        "🔒 <b>Privacy note:</b> Never send Aadhaar numbers, passwords, OTPs, or personal details. "
        "This bot does not collect or store personal data.\n\n"
        "Tap a category below or simply type your question:"
    )
    await update.message.reply_text(
        welcome,
        parse_mode=ParseMode.HTML,
        reply_markup=_categories_keyboard(),
    )


async def cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    text = (
        "<b>How to use this bot</b>\n\n"
        "• Type your question in English, Telugu, or Tenglish.\n"
        "• /categories — Browse all official FAQ topics.\n"
        "• /privacy — Read how we protect your privacy.\n"
        "• Tap 👍 or 👎 after an answer so staff can keep answers clear and updated.\n\n"
        "If an answer is not in official college documents, the bot will reply: "
        f"<i>{html.escape(FALLBACK_MESSAGE)}</i>"
    )
    await update.message.reply_text(text, parse_mode=ParseMode.HTML)


async def cmd_categories(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    await update.message.reply_text(
        "<b>Browse Official FAQ Categories</b>",
        parse_mode=ParseMode.HTML,
        reply_markup=_categories_keyboard(),
    )


async def cmd_privacy(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    text = (
        "<b>Privacy Guarantee</b>\n\n"
        "• This bot <b>never asks for</b> Aadhaar numbers, passwords, OTPs, bank details, or phone numbers.\n"
        "• If you accidentally type sensitive info, it is blocked and never saved.\n"
        "• Your Telegram user ID, name, and username are <b>never stored</b> with feedback or unanswered queries.\n"
        "• Feedback buttons only increment anonymous Yes/No counters per FAQ."
    )
    await update.message.reply_text(text, parse_mode=ParseMode.HTML)


async def cmd_reload(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_user:
        return
    if STAFF_TELEGRAM_IDS and update.effective_user.id not in STAFF_TELEGRAM_IDS:
        await update.message.reply_text("Unauthorized. Only configured staff accounts can run /reload.")
        return
    if not STAFF_TELEGRAM_IDS:
        await update.message.reply_text(
            "Note: STAFF_TELEGRAM_IDS is not configured in .env. "
            "Set it to restrict /reload to authorized staff.\n"
            "Use the Staff Web Admin Panel to update documents safely."
        )
        return

    count = engine.reload()
    await update.message.reply_text(f"Official FAQ index rebuilt successfully ({count} FAQs loaded).")


async def handle_question(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.message.text:
        return

    query = update.message.text.strip()
    if not query:
        return

    # Limitation 04: Strict privacy check before any matching or logging
    pii_check = check_for_pii(query)
    if pii_check.contains_pii:
        types_list = ", ".join(pii_check.detected_types)
        await update.message.reply_text(
            f"⚠️ <b>Personal information detected ({html.escape(types_list)}).</b>\n\n"
            f"{html.escape(PRIVACY_WARNING)}\n\n"
            "Please re-ask your question without personal details.",
            parse_mode=ParseMode.HTML,
        )
        return

    # Limitation 01 & 03: Multilingual semantic search grounded strictly in official FAQs
    result = engine.search(query)

    if result.matched and result.faq is not None:
        await update.message.reply_text(
            _format_faq_html(result.faq, score=result.score),
            parse_mode=ParseMode.HTML,
            reply_markup=_helpful_keyboard(result.faq["id"]),
        )
        return

    # Record PII-scrubbed anonymous unanswered query so staff know which FAQs to add
    record_unanswered_query(query)

    # Exact required fallback when not confident
    await update.message.reply_text(FALLBACK_MESSAGE)


async def handle_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query or not query.data:
        return
    await query.answer()

    data = query.data

    if data == "nav:categories":
        await query.message.reply_text(
            "<b>Browse Official FAQ Categories</b>",
            parse_mode=ParseMode.HTML,
            reply_markup=_categories_keyboard(),
        )
        return

    if data.startswith("cat:"):
        cat_prefix = data[4:]
        matching_cat = next(
            (c for c in engine.get_categories() if c.startswith(cat_prefix)),
            None,
        )
        if not matching_cat:
            await query.message.reply_text(FALLBACK_MESSAGE)
            return
        await query.message.reply_text(
            f"<b>{html.escape(matching_cat)}</b>\nTap a question below:",
            parse_mode=ParseMode.HTML,
            reply_markup=_category_faqs_keyboard(matching_cat),
        )
        return

    if data.startswith("faq:"):
        faq_id = data[4:]
        faq = engine.get_faq_by_id(faq_id)
        if not faq:
            await query.message.reply_text(FALLBACK_MESSAGE)
            return
        await query.message.reply_text(
            _format_faq_html(faq),
            parse_mode=ParseMode.HTML,
            reply_markup=_helpful_keyboard(faq["id"]),
        )
        return

    if data.startswith("fb:"):
        parts = data.split(":", 2)
        if len(parts) != 3:
            return
        _, vote, faq_id = parts
        helpful = vote == "yes"
        record_feedback(faq_id, helpful=helpful)

        if helpful:
            status_text = "Thank you for your feedback! 👍 Glad this helped."
        else:
            status_text = f"Thanks for letting us know! 👎 We will review this answer. {FALLBACK_MESSAGE}"

        # Replace feedback buttons with confirmation so the user cannot spam the same answer
        updated_markup = InlineKeyboardMarkup(
            [[InlineKeyboardButton(status_text[:60], callback_data="noop")]]
        )
        try:
            await query.edit_message_reply_markup(reply_markup=updated_markup)
        except Exception:
            pass
        if not helpful:
            await query.message.reply_text(FALLBACK_MESSAGE)
        return

    if data == "noop":
        return


def main() -> None:
    if not TELEGRAM_BOT_TOKEN or TELEGRAM_BOT_TOKEN == "your_telegram_bot_token_here":
        raise SystemExit(
            "TELEGRAM_BOT_TOKEN is missing! Copy .env.example to .env and add your token from @BotFather.\n"
            "To test without Telegram first, run: python cli_test.py"
        )

    logger.info("Warming up official FAQ embedding index...")
    count = engine.ensure_loaded()
    logger.info("Ready with %d official FAQs.", count)

    app = Application.builder().token(TELEGRAM_BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("help", cmd_help))
    app.add_handler(CommandHandler("categories", cmd_categories))
    app.add_handler(CommandHandler("privacy", cmd_privacy))
    app.add_handler(CommandHandler("reload", cmd_reload))
    app.add_handler(CallbackQueryHandler(handle_callback))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_question))

    logger.info("College FAQ Telegram bot is polling...")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
