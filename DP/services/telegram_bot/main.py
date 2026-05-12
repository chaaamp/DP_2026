from __future__ import annotations

import asyncio
import logging
import os
import re
from datetime import date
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
_card_wizard: dict[int, dict[str, Any]] = {}

BTN_USD_MINSK = "💵 USD · Минск"
BTN_EUR_MINSK = "💶 EUR · Минск"
BTN_RUB_MINSK = "💴 100₽ · Минск"
BTN_ALL_MINSK = "📊 Все валюты · Минск"
BTN_HELP = "❓ Помощь"
BTN_MENU = "🏠 Главное меню"
BTN_CLEAR = "🗑 Очистить историю"
BTN_MY_CARDS = "💳 Мои карты"
BTN_CARD_HELP = "➕ Как добавить карту"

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
                KeyboardButton(text=BTN_MENU),
                KeyboardButton(text=BTN_HELP),
            ],
            [
                KeyboardButton(text=BTN_CLEAR),
                KeyboardButton(text=BTN_MY_CARDS),
            ],
            [KeyboardButton(text=BTN_CARD_HELP)],
        ],
        resize_keyboard=True,
        input_field_placeholder="Курс в городе, привет или «❓ Помощь»",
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
    if text in (BTN_HELP, BTN_MENU, BTN_CLEAR, BTN_MY_CARDS, BTN_CARD_HELP):
        return None
    return None


HELP_TEXT = (
    "<b>Что умеет бот</b>\n\n"
    "Курсы <b>USD</b>, <b>EUR</b> и <b>100 RUB</b> по городам Беларуси "
    "(таблицы банков и НБРБ — данные myfin.by).\n\n"
    "<b>Как пользоваться</b>\n"
    "• Напишите запрос: «курс евро в Гродно», «доллар Могилёв», "
    "«сколько 200 долларов в белорусских рублях в Приорбанке».\n"
    "• Или нажмите валюту и город на клавиатуре.\n"
    "• «Покупает» / «продаёт» у банка — см. подсказку в ответе по курсам.\n\n"
    "<b>Команды</b>\n"
    "/start — приветствие и клавиатура\n"
    "/help — эта справка\n"
    "/rates [город] — быстрый запрос (см. подсказку к команде)\n"
    "/clear_history — очистить историю диалога в базе\n"
    "/add_card — добавить карту пошагово\n"
    "/my_cards — показать мои карты\n"
    "/remove_card ID — удалить карту\n"
    "/cancel_card — отменить добавление карты"
)


def _is_greeting_message(text: str) -> bool:
    """Короткое приветствие без запроса по курсам/банкам (чтобы не гонять в LLM)."""
    raw = text.strip()
    if not raw or len(raw) > 100:
        return False
    tl = raw.lower()
    if any(
        s in tl
        for s in (
            "курс",
            "$",
            "usd",
            "eur",
            "byn",
            "руб",
            "доллар",
            "евро",
            "банк",
            "конверт",
            "сколько",
            "прода",
            "купи",
            "нбрб",
            "myfin",
            "минск",
            "могил",
            "брест",
            "витебск",
            "гомел",
            "гродно",
            "пинск",
            "акци",
            "карт",
            "снять",
            "вклад",
        )
    ):
        return False
    core = re.sub(r'[!?.…,:;""«»]+', " ", tl)
    core = re.sub(r"\s+", " ", core).strip()
    if not core:
        return False
    one_word = {
        "привет",
        "приветик",
        "privet",
        "здравствуйте",
        "здравствуй",
        "здрасьте",
        "салют",
        "хай",
        "ку",
        "hello",
        "hey",
        "hi",
        "howdy",
        "hola",
        "ciao",
        "bonjour",
    }
    if core in one_word:
        return True
    if core in {"hi there", "hello there", "hey there"}:
        return True
    phrases = (
        "добрый день",
        "доброе утро",
        "добрый вечер",
        "доброго дня",
        "доброго утра",
        "доброго вечера",
        "добро пожаловать",
        "good morning",
        "good afternoon",
        "good evening",
    )
    for m in phrases:
        if core == m or (core.startswith(m + " ") and len(core) <= len(m) + 18):
            tail = core[len(m) :].strip()
            if tail in ("", "всем", "бот", "тебе", "вам", "друг", "друзья"):
                return True
    return False


def _welcome_html(first_name: str, *, with_rates_hint: bool) -> str:
    name = html_escape(first_name or "друг", quote=False)
    lines = [
        f"Здравствуйте, <b>{name}</b>!",
        "",
        "Я помогаю с <b>курсами USD, EUR и 100 RUB</b> по банкам Беларуси и НБРБ "
        "(данные myfin.by), с подсказками по выгодной покупке и продаже валюты.",
        "",
        "<b>С чего начать</b>",
        "• Нажмите валюту и город на клавиатуре ниже.",
        "• Или напишите запрос: «курс доллара в Витебске», «евро Гродно».",
    ]
    if with_rates_hint:
        lines += [
            "",
            f"<b>Команда</b> <code>/rates</code> или <code>/rates {DEFAULT_CITY_SLUG}</code> — "
            "полный срез по городу. Список городов в подсказке к <code>/start</code>.",
        ]
    lines += [
        "",
        "Карты: <code>/add_card</code> · <code>/my_cards</code>. "
        "Справка по кнопке «❓ Помощь» или <code>/start</code>.",
    ]
    return "\n".join(lines)


async def _send_welcome(message: Message, *, with_rates_hint: bool) -> None:
    if not message.from_user:
        return
    tid = message.from_user.id
    fn = message.from_user.first_name or "друг"
    async with aiohttp.ClientSession(timeout=HTTP_TIMEOUT) as session:
        await _register(session, tid, message.from_user.username)
    text = _welcome_html(fn, with_rates_hint=with_rates_hint)
    if with_rates_hint:
        cities = ", ".join(sorted(set(myfin_city_list())))
        text += f"\n\n<b>Города для аргумента /rates:</b>\n<i>{html_escape(cities, quote=False)}</i>"
    await message.answer(text, parse_mode=ParseMode.HTML, reply_markup=main_reply_keyboard())


async def _send_short_greeting(message: Message) -> None:
    if not message.from_user:
        return
    tid = message.from_user.id
    name = html_escape(message.from_user.first_name or "друг", quote=False)
    async with aiohttp.ClientSession(timeout=HTTP_TIMEOUT) as session:
        await _register(session, tid, message.from_user.username)
    await message.answer(
        f"Здравствуйте, <b>{name}</b>! Рады вас видеть.\n\n"
        "Выберите валюту и город на клавиатуре или напишите вопрос по курсам. "
        "Кнопка «❓ Помощь» — все возможности и команды.",
        parse_mode=ParseMode.HTML,
        reply_markup=main_reply_keyboard(),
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


async def _get_cards(session: aiohttp.ClientSession, token: str) -> list[dict[str, Any]]:
    url = f"{GATEWAY_URL}/banking/cards"
    async with session.get(url, headers={"Authorization": f"Bearer {token}"}) as resp:
        if resp.status == 401:
            raise PermissionError("jwt expired")
        if resp.status >= 400:
            body = await resp.text()
            raise RuntimeError(f"get cards {resp.status}: {body}")
        payload = await resp.json()
        return payload.get("cards") or []


async def _get_expiring_cards(session: aiohttp.ClientSession, token: str) -> list[dict[str, Any]]:
    url = f"{GATEWAY_URL}/banking/cards/expiring-soon?only_unnotified=true"
    async with session.get(url, headers={"Authorization": f"Bearer {token}"}) as resp:
        if resp.status == 401:
            raise PermissionError("jwt expired")
        if resp.status >= 400:
            body = await resp.text()
            raise RuntimeError(f"expiring cards {resp.status}: {body}")
        payload = await resp.json()
        return payload.get("cards") or []


async def _mark_expiry_notified(session: aiohttp.ClientSession, token: str, card_id: int) -> None:
    url = f"{GATEWAY_URL}/banking/cards/{card_id}/mark-expiry-notified"
    async with session.post(url, headers={"Authorization": f"Bearer {token}"}) as resp:
        if resp.status == 401:
            raise PermissionError("jwt expired")
        if resp.status not in (200, 204):
            body = await resp.text()
            raise RuntimeError(f"mark expiry notified {resp.status}: {body}")


async def _add_card(
    session: aiohttp.ClientSession,
    token: str,
    *,
    bank_name: str,
    card_network: str,
    card_type: str | None,
    expires_at: str | None,
) -> dict[str, Any]:
    url = f"{GATEWAY_URL}/banking/cards"
    payload: dict[str, Any] = {
        "bank_name": bank_name,
        "card_network": card_network,
        "card_type": card_type,
        "expires_at": expires_at,
    }
    async with session.post(url, json=payload, headers={"Authorization": f"Bearer {token}"}) as resp:
        if resp.status == 401:
            raise PermissionError("jwt expired")
        if resp.status >= 400:
            body = await resp.text()
            raise RuntimeError(f"add card {resp.status}: {body}")
        return await resp.json()


async def _delete_card(session: aiohttp.ClientSession, token: str, card_id: int) -> None:
    url = f"{GATEWAY_URL}/banking/cards/{card_id}"
    async with session.delete(url, headers={"Authorization": f"Bearer {token}"}) as resp:
        if resp.status == 401:
            raise PermissionError("jwt expired")
        if resp.status not in (200, 204):
            body = await resp.text()
            raise RuntimeError(f"delete card {resp.status}: {body}")


def _format_cards(cards: list[dict[str, Any]]) -> str:
    if not cards:
        return "У вас пока нет сохранённых карт."
    lines = ["<b>Ваши карты</b>", ""]
    for c in cards:
        card_id = c.get("id")
        bank = html_escape(str(c.get("bank_name", "")), quote=False)
        network = html_escape(str(c.get("card_network", "")), quote=False)
        ctype = c.get("card_type")
        expires = c.get("expires_at")
        extra = f" · {html_escape(str(ctype), quote=False)}" if ctype else ""
        exp = f" · до {html_escape(str(expires), quote=False)}" if expires else ""
        lines.append(f"• ID {card_id}: {bank} · {network}{extra}{exp}")
    return "\n".join(lines)


def _parse_add_card_command(text: str) -> tuple[str, str, str | None, str | None]:
    payload = text.split(maxsplit=1)[1].strip()
    parts = [p.strip() for p in payload.split(";")]
    if len(parts) < 2:
        raise ValueError("Нужно минимум: банк;сеть")
    bank_name = parts[0]
    network = parts[1]
    card_type = parts[2] if len(parts) >= 3 and parts[2] else None
    expires_at = parts[3] if len(parts) >= 4 and parts[3] else None
    if expires_at:
        date.fromisoformat(expires_at)
    return bank_name, network, card_type, expires_at


def _wizard_start(tid: int) -> None:
    _card_wizard[tid] = {"step": "bank_name", "bank_name": None, "card_network": None, "card_type": None}


def _wizard_cancel(tid: int) -> None:
    _card_wizard.pop(tid, None)


def _wizard_step(tid: int) -> str | None:
    st = _card_wizard.get(tid)
    if not st:
        return None
    step = st.get("step")
    return str(step) if isinstance(step, str) else None


async def _expiry_notifier_loop(bot: Bot) -> None:
    while True:
        try:
            async with aiohttp.ClientSession(timeout=HTTP_TIMEOUT) as session:
                for tid, token in list(_tokens.items()):
                    try:
                        cards = await _get_expiring_cards(session, token)
                    except PermissionError:
                        _tokens.pop(tid, None)
                        continue
                    except Exception:
                        logger.exception("Expiring check failed for %s", tid)
                        continue
                    if not cards:
                        continue
                    text = (
                        "Напоминание: срок действия карты скоро закончится (до 2 месяцев).\n\n"
                        + _format_cards(cards)
                    )
                    await bot.send_message(chat_id=tid, text=text, parse_mode=ParseMode.HTML)
                    for c in cards:
                        cid = int(c.get("id", 0))
                        if cid > 0:
                            await _mark_expiry_notified(session, token, cid)
        except Exception:
            logger.exception("Expiry notifier loop failed")
        await asyncio.sleep(6 * 60 * 60)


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
        await _send_welcome(message, with_rates_hint=True)

    @dp.message(Command("help"))
    async def cmd_help(message: Message) -> None:
        await message.answer(
            HELP_TEXT,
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

    @dp.message(Command("add_card"))
    async def cmd_add_card(message: Message) -> None:
        if not message.from_user or not message.text:
            return
        tid = message.from_user.id
        if message.text.strip() == "/add_card":
            _wizard_start(tid)
            await message.answer(
                "Добавляем карту.\n\nШаг 1/4: введите название банка.",
                reply_markup=main_reply_keyboard(),
            )
            return
        try:
            bank_name, network, card_type, expires_at = _parse_add_card_command(message.text)
            async with aiohttp.ClientSession(timeout=HTTP_TIMEOUT) as session:
                token = await _register(session, tid, message.from_user.username)
                card = await _add_card(
                    session,
                    token,
                    bank_name=bank_name,
                    card_network=network,
                    card_type=card_type,
                    expires_at=expires_at,
                )
            await message.answer(
                "Карта добавлена:\n" + _format_cards([card]),
                parse_mode=ParseMode.HTML,
                reply_markup=main_reply_keyboard(),
            )
        except Exception:
            await message.answer(
                "Для пошагового режима просто отправьте /add_card\n"
                "Или старый формат: /add_card банк;сеть;тип;YYYY-MM-DD",
                reply_markup=main_reply_keyboard(),
            )

    @dp.message(Command("cancel_card"))
    async def cmd_cancel_card(message: Message) -> None:
        if not message.from_user:
            return
        tid = message.from_user.id
        _wizard_cancel(tid)
        await message.answer("Добавление карты отменено.", reply_markup=main_reply_keyboard())

    @dp.message(Command("my_cards"))
    async def cmd_my_cards(message: Message) -> None:
        if not message.from_user:
            return
        tid = message.from_user.id
        async with aiohttp.ClientSession(timeout=HTTP_TIMEOUT) as session:
            token = await _register(session, tid, message.from_user.username)
            cards = await _get_cards(session, token)
        await message.answer(_format_cards(cards), parse_mode=ParseMode.HTML, reply_markup=main_reply_keyboard())

    @dp.message(Command("remove_card"))
    async def cmd_remove_card(message: Message) -> None:
        if not message.from_user or not message.text:
            return
        parts = message.text.split(maxsplit=1)
        if len(parts) < 2 or not parts[1].strip().isdigit():
            await message.answer("Формат: /remove_card ID", reply_markup=main_reply_keyboard())
            return
        card_id = int(parts[1].strip())
        tid = message.from_user.id
        async with aiohttp.ClientSession(timeout=HTTP_TIMEOUT) as session:
            token = await _register(session, tid, message.from_user.username)
            await _delete_card(session, token, card_id)
        await message.answer("Карта удалена.", reply_markup=main_reply_keyboard())

    @dp.message(F.text)
    async def on_text(message: Message) -> None:
        if not message.from_user or not message.text:
            return
        raw = message.text.strip()
        tid = message.from_user.id
        step = _wizard_step(tid)
        if step:
            state = _card_wizard.get(tid) or {}
            if step == "bank_name":
                if len(raw) < 2:
                    await message.answer("Название банка слишком короткое, попробуйте ещё раз.")
                    return
                state["bank_name"] = raw
                state["step"] = "card_network"
                _card_wizard[tid] = state
                await message.answer(
                    "Шаг 2/4: укажите платёжную систему (например: Visa, Mastercard, Белкарт).",
                    reply_markup=main_reply_keyboard(),
                )
                return
            if step == "card_network":
                if len(raw) < 2:
                    await message.answer("Платёжная система слишком короткая, попробуйте ещё раз.")
                    return
                state["card_network"] = raw
                state["step"] = "card_type"
                _card_wizard[tid] = state
                await message.answer(
                    "Шаг 3/4: тип карты (например Classic/Gold) или '-' чтобы пропустить.",
                    reply_markup=main_reply_keyboard(),
                )
                return
            if step == "card_type":
                state["card_type"] = None if raw == "-" else raw
                state["step"] = "expires_at"
                _card_wizard[tid] = state
                await message.answer(
                    "Шаг 4/4: срок действия в формате YYYY-MM-DD или '-' чтобы пропустить.",
                    reply_markup=main_reply_keyboard(),
                )
                return
            if step == "expires_at":
                expires_at: str | None = None
                if raw != "-":
                    try:
                        date.fromisoformat(raw)
                    except ValueError:
                        await message.answer("Неверная дата. Используйте формат YYYY-MM-DD или '-'.")
                        return
                    expires_at = raw
                async with aiohttp.ClientSession(timeout=HTTP_TIMEOUT) as session:
                    token = await _register(session, tid, message.from_user.username)
                    card = await _add_card(
                        session,
                        token,
                        bank_name=str(state.get("bank_name") or ""),
                        card_network=str(state.get("card_network") or ""),
                        card_type=state.get("card_type"),
                        expires_at=expires_at,
                    )
                _wizard_cancel(tid)
                await message.answer(
                    "Карта добавлена:\n" + _format_cards([card]),
                    parse_mode=ParseMode.HTML,
                    reply_markup=main_reply_keyboard(),
                )
                return
        if raw == BTN_MENU:
            await _send_welcome(message, with_rates_hint=False)
            return
        if raw == BTN_HELP:
            await message.answer(
                HELP_TEXT,
                parse_mode=ParseMode.HTML,
                reply_markup=main_reply_keyboard(),
            )
            return
        if _is_greeting_message(raw):
            await _send_short_greeting(message)
            return
        if raw == BTN_CARD_HELP:
            await message.answer(
                "Рекомендуемый вариант: просто отправьте <code>/add_card</code>.\n"
                "Бот задаст 4 коротких вопроса и сам добавит карту.\n\n"
                "Можно и в одну строку:\n"
                "<code>/add_card Belarusbank;Mastercard;Gold;2028-04-15</code>",
                parse_mode=ParseMode.HTML,
                reply_markup=main_reply_keyboard(),
            )
            return
        if raw == BTN_MY_CARDS:
            async with aiohttp.ClientSession(timeout=HTTP_TIMEOUT) as session:
                token = await _register(session, tid, message.from_user.username)
                cards = await _get_cards(session, token)
            await message.answer(
                _format_cards(cards),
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
    notifier = asyncio.create_task(_expiry_notifier_loop(bot))
    try:
        await dp.start_polling(bot)
    finally:
        notifier.cancel()


if __name__ == "__main__":
    import asyncio

    asyncio.run(main())
