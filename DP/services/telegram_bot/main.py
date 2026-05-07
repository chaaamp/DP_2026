from __future__ import annotations

import logging
import os
from html import escape as html_escape
from typing import Any

import aiohttp
from aiogram import Bot, Dispatcher, F
from aiogram.enums import ParseMode
from aiogram.filters import Command
from aiogram.types import KeyboardButton, Message, ReplyKeyboardMarkup

from shared.myfin_cities import DEFAULT_CITY_SLUG, default_currency_user_message, myfin_city_list

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

GATEWAY_URL = os.getenv("GATEWAY_URL", "http://localhost:8000").rstrip("/")
BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")

# Лимит Telegram чуть ниже 4096
TELEGRAM_MAX_MESSAGE = 4000

HTTP_TIMEOUT = aiohttp.ClientTimeout(total=120, connect=30)

_tokens: dict[int, str] = {}

BTN_USD_MINSK = "💵 USD · Минск"
BTN_EUR_MINSK = "💶 EUR · Минск"
BTN_RUB_MINSK = "💴 100₽ · Минск"
BTN_ALL_MINSK = "📊 Все валюты · Минск"
BTN_HELP = "❓ Помощь"
BTN_CLEAR = "🗑 Очистить историю"

CITY_BUTTONS: dict[str, str] = {
    "🏙 Могилёв": "mogilev",
    "🏙 Брест": "brest",
    "🏙 Витебск": "vitebsk",
    "🏙 Гомель": "gomel",
    "🏙 Гродно": "grodno",
    "🏙 Пинск": "pinsk",
}


def main_reply_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [
                KeyboardButton(text=BTN_USD_MINSK),
                KeyboardButton(text=BTN_EUR_MINSK),
                KeyboardButton(text=BTN_RUB_MINSK),
            ],
            [KeyboardButton(text=BTN_ALL_MINSK)],
            [
                KeyboardButton(text="🏙 Могилёв"),
                KeyboardButton(text="🏙 Брест"),
                KeyboardButton(text="🏙 Витебск"),
            ],
            [
                KeyboardButton(text="🏙 Гомель"),
                KeyboardButton(text="🏙 Гродно"),
                KeyboardButton(text="🏙 Пинск"),
            ],
            [
                KeyboardButton(text=BTN_HELP),
                KeyboardButton(text=BTN_CLEAR),
            ],
        ],
        resize_keyboard=True,
        input_field_placeholder="Например: курс евро в Витебске",
    )


def button_text_to_query(text: str) -> str | None:
    """Текст кнопки → запрос к ассистенту. None — обработать отдельно (помощь / очистка)."""
    mapping: dict[str, str] = {
        BTN_USD_MINSK: "курс доллара в минске",
        BTN_EUR_MINSK: "курс евро в минске",
        BTN_RUB_MINSK: "курс российского рубля в минске",
        BTN_ALL_MINSK: default_currency_user_message("minsk"),
    }
    if text in mapping:
        return mapping[text]
    slug = CITY_BUTTONS.get(text)
    if slug:
        return default_currency_user_message(slug)
    if text in (BTN_HELP, BTN_CLEAR):
        return None
    return None


HELP_TEXT = (
    "<b>Что умеет бот</b>\n\n"
    "Курсы <b>USD</b>, <b>EUR</b> и <b>100 RUB</b> по городам Беларуси "
    "(таблицы банков и НБРБ — данные myfin.by).\n\n"
    "<b>Как пользоваться</b>\n"
    "• Напишите запрос своими словами: «курс евро в Гродно», «доллар Могилёв».\n"
    "• Или выберите город и валюту кнопками ниже.\n\n"
    "<b>Команды</b>\n"
    "/start — приветствие и клавиатура\n"
    "/rates [город] — быстрый запрос (см. подсказку к команде)\n"
    "/clear_history — очистить историю диалога в базе"
)


def _split_reply(text: str, limit: int = TELEGRAM_MAX_MESSAGE) -> list[str]:
    if len(text) <= limit:
        return [text]
    chunks: list[str] = []
    rest = text
    while rest:
        if len(rest) <= limit:
            chunks.append(rest)
            break
        cut = rest.rfind("\n", 0, limit)
        if cut < limit // 2:
            cut = limit
        chunks.append(rest[:cut])
        rest = rest[cut:].lstrip()
    return chunks


async def _register(session: aiohttp.ClientSession, telegram_id: int, username: str | None) -> str:
    if telegram_id in _tokens:
        return _tokens[telegram_id]
    url = f"{GATEWAY_URL}/auth/register"
    payload: dict[str, Any] = {"telegram_id": telegram_id}
    if username:
        payload["username"] = username
    async with session.post(url, json=payload) as resp:
        text = await resp.text()
        if resp.status not in (200, 201):
            raise RuntimeError(f"register failed {resp.status}: {text}")
        data = await resp.json()
    token = data["access_token"]
    _tokens[telegram_id] = token
    return token


async def _call_assistant(session: aiohttp.ClientSession, token: str, text: str) -> dict[str, Any]:
    url = f"{GATEWAY_URL}/assistant/chat"
    async with session.post(
        url,
        json={"message": text},
        headers={"Authorization": f"Bearer {token}"},
    ) as resp:
        if resp.status == 401:
            raise PermissionError("jwt expired")
        if resp.status >= 400:
            t = await resp.text()
            raise RuntimeError(f"assistant {resp.status}: {t}")
        return await resp.json()


async def _save_history(
    session: aiohttp.ClientSession,
    token: str,
    user_msg: str,
    assistant_msg: str,
) -> None:
    url = f"{GATEWAY_URL}/banking/chat/history"
    async with session.post(
        url,
        json={"user_message": user_msg, "assistant_message": assistant_msg},
        headers={"Authorization": f"Bearer {token}"},
    ) as resp:
        if resp.status >= 400:
            body = await resp.text()
            logger.warning("save history failed: %s %s", resp.status, body)


async def _clear_history(session: aiohttp.ClientSession, token: str) -> None:
    url = f"{GATEWAY_URL}/banking/chat/history"
    async with session.delete(url, headers={"Authorization": f"Bearer {token}"}) as resp:
        if resp.status not in (200, 204):
            body = await resp.text()
            raise RuntimeError(f"clear history {resp.status}: {body}")


async def _run_chat_pipeline(
    message: Message,
    user_text: str,
    *,
    save_user_text: str | None = None,
) -> None:
    if not message.from_user:
        return
    tid = message.from_user.id
    save_as = save_user_text if save_user_text is not None else user_text
    kb = main_reply_keyboard()
    async with aiohttp.ClientSession(timeout=HTTP_TIMEOUT) as session:
        try:
            token = await _register(session, tid, message.from_user.username)
            try:
                data = await _call_assistant(session, token, user_text)
            except PermissionError:
                _tokens.pop(tid, None)
                token = await _register(session, tid, message.from_user.username)
                data = await _call_assistant(session, token, user_text)
            reply = data.get("reply_markdown", "")
            reply_fmt = data.get("reply_format") or "plain"
            parse_mode = ParseMode.HTML if reply_fmt == "html" else None
            await _save_history(session, token, save_as, reply)
        except Exception as e:
            logger.exception("Chat pipeline failed")
            await message.answer(f"Ошибка сервиса: {e!s}", reply_markup=kb)
            return
    for i, part in enumerate(_split_reply(reply)):
        kwargs: dict[str, Any] = {"reply_markup": kb if i == 0 else None}
        if parse_mode:
            kwargs["parse_mode"] = parse_mode
        await message.answer(part, **kwargs)


def setup_handlers(dp: Dispatcher) -> None:
    @dp.message(Command("start"))
    async def cmd_start(message: Message) -> None:
        if not message.from_user:
            return
        tid = message.from_user.id
        name = html_escape(message.from_user.first_name or "друг", quote=False)
        async with aiohttp.ClientSession(timeout=HTTP_TIMEOUT) as session:
            await _register(session, tid, message.from_user.username)
        cities = ", ".join(sorted(set(myfin_city_list())))
        await message.answer(
            f"Здравствуйте, <b>{name}</b>!\n\n"
            "Я подскажу актуальные курсы <b>USD</b>, <b>EUR</b> и <b>100 RUB</b> "
            "в банках и по НБРБ — по данным myfin.by.\n\n"
            "Выберите валюту и город кнопками ниже или напишите запрос текстом "
            "(например: «курс евро в Витебске»).\n\n"
            f"<b>Быстрая команда:</b> <code>/rates</code> или "
            f"<code>/rates mogilev</code> — города: <i>{cities}</i>.",
            parse_mode=ParseMode.HTML,
            reply_markup=main_reply_keyboard(),
        )

    @dp.message(Command("rates"))
    async def cmd_rates(message: Message) -> None:
        if not message.from_user or not message.text:
            return
        parts = message.text.split(maxsplit=1)
        arg = parts[1].strip().lower() if len(parts) > 1 else ""
        allowed = set(myfin_city_list())
        if arg in allowed:
            q = default_currency_user_message(arg)
        elif arg:
            q = f"актуальные курсы доллара евро рубля НБРБ и банков, город {arg}"
        else:
            q = default_currency_user_message(DEFAULT_CITY_SLUG)
        await _run_chat_pipeline(message, q, save_user_text=message.text or q)

    @dp.message(Command("clear_history"))
    async def cmd_clear(message: Message) -> None:
        if not message.from_user:
            return
        tid = message.from_user.id
        async with aiohttp.ClientSession(timeout=HTTP_TIMEOUT) as session:
            token = await _register(session, tid, message.from_user.username)
            await _clear_history(session, token)
        await message.answer(
            "История чата в базе очищена.",
            reply_markup=main_reply_keyboard(),
        )

    @dp.message(F.text)
    async def on_text(message: Message) -> None:
        if not message.from_user or not message.text:
            return
        raw = message.text.strip()
        if raw == BTN_HELP:
            await message.answer(
                HELP_TEXT,
                parse_mode=ParseMode.HTML,
                reply_markup=main_reply_keyboard(),
            )
            return
        if raw == BTN_CLEAR:
            tid = message.from_user.id
            async with aiohttp.ClientSession(timeout=HTTP_TIMEOUT) as session:
                token = await _register(session, tid, message.from_user.username)
                await _clear_history(session, token)
            await message.answer(
                "История чата в базе очищена.",
                reply_markup=main_reply_keyboard(),
            )
            return
        mapped = button_text_to_query(raw)
        if mapped is not None:
            await _run_chat_pipeline(message, mapped, save_user_text=raw)
            return
        await _run_chat_pipeline(message, raw)


async def main() -> None:
    if not BOT_TOKEN:
        raise RuntimeError("Set TELEGRAM_BOT_TOKEN")
    bot = Bot(BOT_TOKEN)
    dp = Dispatcher()
    setup_handlers(dp)
    await dp.start_polling(bot)


if __name__ == "__main__":
    import asyncio

    asyncio.run(main())
