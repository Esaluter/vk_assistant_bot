from __future__ import annotations

import logging
import random
import re
import time
import unicodedata
import uuid
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Callable
from zoneinfo import ZoneInfo

import vk_api
import requests
from vk_api.bot_longpoll import VkBotEventType, VkBotLongPoll
from vk_api.keyboard import VkKeyboard, VkKeyboardColor

from sheets_client import GatewayError, SheetsClient

LOGGER = logging.getLogger(__name__)

EVENTS = "📅 События"
ADD_EVENT = "➕ Добавить событие"
QUOTE = "🐺 АУФ"
JOKE = "😂 Анекдот"
CANCEL = "Отмена"
ANNUAL = "Ежегодно"
ONCE = "Разово"
SKIP_MESSAGE = "-"

LEADING_GROUP_MENTION = re.compile(
    r"^(?:\[(?:club|public)\d+\|[^\]]+\]|@(?:club|public)\d+)\s*[,;:—-]?\s*",
    re.IGNORECASE,
)


def normalize_command(text: str) -> str:
    value = unicodedata.normalize("NFKC", str(text or ""))
    value = "".join(character for character in value if unicodedata.category(character) != "Cf")
    value = LEADING_GROUP_MENTION.sub("", value.strip())
    return " ".join(value.casefold().split())


def command_text_metadata(text: str, prefix: str, payload_present: bool) -> dict[str, Any]:
    """Безопасные признаки текста команды без самого текста."""
    raw = str(text or "")
    normalized = normalize_command(raw)
    return {
        "text_length": len(raw),
        "normalized_length": len(normalized),
        "starts_with_prefix": normalized.startswith(normalize_command(prefix)),
        "leading_group_mention": bool(LEADING_GROUP_MENTION.match(raw.strip())),
        "format_chars_removed": any(unicodedata.category(ch) == "Cf" for ch in raw),
        "payload_present": payload_present,
    }


def command_kind(text: str, prefix: str = "!") -> str | None:
    value = normalize_command(text)
    commands = {
        normalize_command(EVENTS): "events",
        normalize_command(ADD_EVENT): "add_event",
        normalize_command(QUOTE): "quote",
        normalize_command(JOKE): "joke",
        normalize_command(CANCEL): "cancel",
        normalize_command(ANNUAL): "annual",
        normalize_command(ONCE): "once",
        normalize_command(prefix + "меню"): "menu",
    }
    return commands.get(value)


def parse_user_date(value: str) -> date | None:
    try:
        return datetime.strptime(value.strip(), "%d.%m.%Y").date()
    except (ValueError, AttributeError):
        return None


def days_remaining(event_date: date, today: date) -> int:
    return (event_date - today).days


def normalize_repeat(value: Any) -> str:
    return "ежегодно" if str(value or "").strip().casefold() == "ежегодно" else "разово"


def annual_date_for_year(source_date: date, year: int) -> date:
    """29 февраля в невисокосный год отмечается 28 февраля."""
    try:
        return source_date.replace(year=year)
    except ValueError:
        if source_date.month == 2 and source_date.day == 29:
            return date(year, 2, 28)
        raise


def next_occurrence(source_date: date, repeat: str, today: date) -> date | None:
    if normalize_repeat(repeat) != "ежегодно":
        return source_date if source_date >= today else None
    occurrence = annual_date_for_year(source_date, today.year)
    if occurrence < today:
        occurrence = annual_date_for_year(source_date, today.year + 1)
    return occurrence


def main_keyboard() -> str:
    keyboard = VkKeyboard(one_time=False, inline=False)
    keyboard.add_button(EVENTS, color=VkKeyboardColor.PRIMARY)
    keyboard.add_button(ADD_EVENT, color=VkKeyboardColor.POSITIVE)
    keyboard.add_line()
    keyboard.add_button(QUOTE, color=VkKeyboardColor.SECONDARY)
    keyboard.add_button(JOKE, color=VkKeyboardColor.SECONDARY)
    return keyboard.get_keyboard()


def cancel_keyboard() -> str:
    keyboard = VkKeyboard(one_time=False, inline=False)
    keyboard.add_button(CANCEL, color=VkKeyboardColor.NEGATIVE)
    return keyboard.get_keyboard()


def repeat_keyboard() -> str:
    keyboard = VkKeyboard(one_time=False, inline=False)
    keyboard.add_button(ANNUAL, color=VkKeyboardColor.PRIMARY)
    keyboard.add_button(ONCE, color=VkKeyboardColor.SECONDARY)
    keyboard.add_line()
    keyboard.add_button(CANCEL, color=VkKeyboardColor.NEGATIVE)
    return keyboard.get_keyboard()


@dataclass
class Reply:
    text: str
    keyboard: str | None = None


class BotLogic:
    def __init__(
        self,
        sheets: SheetsClient,
        target_peer_id: int | None,
        timezone: str = "Asia/Yekaterinburg",
        prefix: str = "!",
        quotes_enabled: bool = True,
        jokes_enabled: bool = True,
        today_provider: Callable[[], date] | None = None,
    ) -> None:
        self.sheets = sheets
        self.target_peer_id = target_peer_id
        self.timezone = ZoneInfo(timezone)
        self.prefix = prefix
        self.quotes_enabled = quotes_enabled
        self.jokes_enabled = jokes_enabled
        self.states: dict[int, dict[str, str]] = {}
        self.today_provider = today_provider or (lambda: datetime.now(self.timezone).date())

    def accepts(self, peer_id: int, from_id: int, out: bool = False) -> bool:
        return bool(
            self.target_peer_id is not None
            and peer_id == self.target_peer_id
            and peer_id >= 2_000_000_000
            and from_id > 0
            and not out
        )

    def handle(self, peer_id: int, user_id: int, text: str, out: bool = False) -> list[Reply]:
        if not self.accepts(peer_id, user_id, out):
            return []
        command = command_kind(text, self.prefix)
        if command == "cancel":
            if self.states.pop(user_id, None) is not None:
                return [Reply("Добавление события отменено.", main_keyboard())]
            return [Reply("Сейчас нет активного диалога.", main_keyboard())]

        state = self.states.get(user_id)
        if state:
            return self._continue_add_event(peer_id, user_id, text, state)

        if command == "menu":
            return [Reply("Меню ЕНОТКОРП 🦝", main_keyboard())]
        if command == "events":
            return [Reply(self._events_text(), main_keyboard())]
        if command == "quote":
            return [Reply(self._random_text("quote"), main_keyboard())]
        if command == "joke":
            return [Reply(self._random_text("joke"), main_keyboard())]
        if command == "add_event":
            self.states[user_id] = {"step": "name", "event_id": str(uuid.uuid4())}
            return [Reply("Как называется событие?", cancel_keyboard())]
        return []

    def _continue_add_event(
        self, peer_id: int, user_id: int, text: str, state: dict[str, str]
    ) -> list[Reply]:
        value = text.strip()
        if state["step"] == "name":
            if not value:
                return [Reply("Название не должно быть пустым. Введите название:", cancel_keyboard())]
            state.update(step="date", name=value[:200])
            return [Reply("Введите дату в формате ДД.ММ.ГГГГ, например 31.12.2026:", cancel_keyboard())]

        if state["step"] == "date":
            event_date = parse_user_date(value)
            if event_date is None:
                return [Reply("Не удалось распознать дату. Введите её в формате ДД.ММ.ГГГГ:", cancel_keyboard())]
            state.update(step="repeat", date=event_date.isoformat())
            return [Reply("Событие повторяется ежегодно или происходит один раз?", repeat_keyboard())]

        if state["step"] == "repeat":
            command = command_kind(value, self.prefix)
            if command not in {"annual", "once"}:
                return [Reply("Выберите «Ежегодно» или «Разово».", repeat_keyboard())]
            repeat = "ежегодно" if command == "annual" else "разово"
            event_date = date.fromisoformat(state["date"])
            if repeat == "разово" and event_date < self.today_provider():
                state["step"] = "date"
                return [Reply("Разовая дата уже прошла. Введите сегодняшнюю или будущую дату:", cancel_keyboard())]
            state.update(step="message", repeat=repeat)
            return [Reply("Введите текст поздравления или «-», чтобы пропустить:", cancel_keyboard())]

        event_date = date.fromisoformat(state["date"])
        greeting = "" if value == SKIP_MESSAGE else value[:2000]
        occurrence = next_occurrence(event_date, state["repeat"], self.today_provider())
        if occurrence is None:
            state["step"] = "date"
            return [Reply("Дата уже прошла. Введите сегодняшнюю или будущую дату:", cancel_keyboard())]
        try:
            self.sheets.add_event(
                state["name"],
                event_date.isoformat(),
                peer_id,
                user_id,
                state["repeat"],
                greeting,
                state["event_id"],
            )
        except GatewayError as exc:
            return [Reply(f"Не удалось сохранить событие: {exc}. Попробуйте ещё раз или нажмите «Отмена».", cancel_keyboard())]
        self.states.pop(user_id, None)
        return [Reply(
            f"Событие «{state['name']}» добавлено: {event_date:%d.%m.%Y}, "
            f"{state['repeat']}. Ближайшее наступление: {occurrence:%d.%m.%Y} "
            f"(осталось {days_remaining(occurrence, self.today_provider())} дн.).",
            main_keyboard(),
        )]

    def _events_text(self) -> str:
        try:
            events = self.sheets.get_events()
        except GatewayError as exc:
            return f"Не удалось получить события: {exc}. Попробуйте позже."
        today = self.today_provider()
        upcoming: list[tuple[date, str]] = []
        for item in events:
            item_peer = str(item.get("peer_id", item.get("беседа_id", ""))).strip()
            if item_peer and item_peer != str(self.target_peer_id):
                continue
            try:
                raw_date = item.get("date", item.get("дата"))
                event_date = date.fromisoformat(str(raw_date)[:10])
            except (KeyError, ValueError):
                continue
            repeat = item.get("repeat", item.get("повтор", "разово"))
            occurrence = next_occurrence(event_date, str(repeat), today)
            if occurrence is not None:
                remaining = days_remaining(occurrence, today)
                suffix = "Сегодня! 🎉" if remaining == 0 else f"через {remaining} дн."
                name = item.get("name", item.get("название", "Без названия"))
                upcoming.append((occurrence, f"• {name} — {occurrence:%d.%m.%Y} ({suffix})"))
        if not upcoming:
            return "Активных будущих событий пока нет."
        upcoming.sort(key=lambda row: row[0])
        return "Ближайшие события:\n" + "\n".join(text for _, text in upcoming)

    def _random_text(self, kind: str) -> str:
        enabled = self.quotes_enabled if kind == "quote" else self.jokes_enabled
        if not enabled:
            return "Эта функция отключена в настройках."
        try:
            rows = self.sheets.get_quotes() if kind == "quote" else self.sheets.get_jokes()
        except GatewayError as exc:
            return f"Не удалось обратиться к коллекции: {exc}. Попробуйте позже."
        texts = [
            str(row.get("text", row.get("текст", ""))).strip()
            for row in rows
            if row.get("text", row.get("текст"))
        ]
        return random.choice(texts) if texts else "Активных записей пока нет."


def _as_bool(value: Any, default: bool = True) -> bool:
    if value is None or value == "":
        return default
    return str(value).strip().lower() in {"1", "true", "yes", "да", "on"}


def build_logic(sheets: SheetsClient) -> BotLogic:
    settings = sheets.get_settings()
    raw_peer = str(settings.get("target_peer_id", "")).strip()
    target_peer_id = int(raw_peer) if raw_peer else None
    return BotLogic(
        sheets=sheets,
        target_peer_id=target_peer_id,
        timezone=settings.get("timezone", "Asia/Yekaterinburg"),
        prefix=settings.get("bot_prefix", "!"),
        quotes_enabled=_as_bool(settings.get("quotes_enabled")),
        jokes_enabled=_as_bool(settings.get("jokes_enabled")),
    )


class VkSession(requests.Session):
    def request(self, method, url, **kwargs):
        kwargs.setdefault("timeout", 20)
        return super().request(method, url, **kwargs)


class VkBotRunner:
    def __init__(self, token: str, group_id: int, api_version: str, logic: BotLogic) -> None:
        self.group_id = group_id
        self.logic = logic
        self.session = vk_api.VkApi(token=token, api_version=api_version, session=VkSession())
        self.api = self.session.get_api()

    def process_event(self, event: Any) -> None:
        """Обрабатывает одно событие Long Poll без журналирования текста сообщения."""
        if event.type != VkBotEventType.MESSAGE_NEW:
            return

        # VkBotEvent предоставляет message напрямую. Запасной путь оставлен для
        # совместимости с близкими версиями vk-api.
        message = getattr(event, "message", None)
        if message is None:
            event_object = getattr(event, "object", None)
            message = getattr(event_object, "message", None)
        if message is None:
            LOGGER.warning("Получен message_new без объекта message; событие пропущено")
            return

        peer_id = int(message.get("peer_id", 0))
        user_id = int(message.get("from_id", 0))
        is_outgoing = bool(message.get("out", False))

        if self.logic.target_peer_id is None:
            # В диагностике фиксируем только ID беседы. Личные сообщения,
            # отправителя и текст намеренно не журналируем.
            if peer_id >= 2_000_000_000 and not is_outgoing:
                LOGGER.warning(
                    "Диагностика Long Poll: входящее сообщение из беседы, peer_id=%s; ответ не отправлен",
                    peer_id,
                )
            return

        if peer_id >= 2_000_000_000 and not is_outgoing:
            peer_matches = peer_id == self.logic.target_peer_id
            LOGGER.info(
                "Получен message_new из беседы: peer_id=%s, target_peer_id=%s, совпадает=%s",
                peer_id,
                self.logic.target_peer_id,
                peer_matches,
            )
            if not peer_matches:
                LOGGER.warning(
                    "Сообщение не обработано: peer_id беседы не совпадает с target_peer_id"
                )

        replies = self.logic.handle(
            peer_id, user_id, message.get("text", ""), is_outgoing
        )
        if (
            peer_id == self.logic.target_peer_id
            and not is_outgoing
            and not replies
        ):
            reason = (
                "отправитель не является пользователем"
                if user_id <= 0
                else "команда не распознана или не требует ответа"
            )
            LOGGER.info("Ответ не сформирован: %s", reason)
            if user_id > 0:
                metadata = command_text_metadata(
                    message.get("text", ""),
                    self.logic.prefix,
                    payload_present=bool(message.get("payload")),
                )
                LOGGER.info(
                    "Безопасная диагностика команды: text_length=%s, "
                    "normalized_length=%s, starts_with_prefix=%s, "
                    "leading_group_mention=%s, format_chars_removed=%s, "
                    "payload_present=%s",
                    metadata["text_length"],
                    metadata["normalized_length"],
                    metadata["starts_with_prefix"],
                    metadata["leading_group_mention"],
                    metadata["format_chars_removed"],
                    metadata["payload_present"],
                )
        for reply in replies:
            params: dict[str, Any] = {
                "peer_id": peer_id,
                "message": reply.text,
                "random_id": random.randint(1, 2_147_483_647),
            }
            if reply.keyboard:
                params["keyboard"] = reply.keyboard
            message_id = self.api.messages.send(**params)
            LOGGER.info(
                "Ответ VK отправлен: peer_id=%s, message_id=%s",
                peer_id,
                message_id,
            )

    def run_forever(self, retry_settings: bool = False) -> None:
        delay = 2
        retry_at = time.monotonic() + 30
        while True:
            try:
                longpoll = VkBotLongPoll(self.session, self.group_id)
                LOGGER.info(
                    "Long Poll подключён для сообщества %s; ожидаю события message_new",
                    self.group_id,
                )
                while True:
                    if retry_settings and time.monotonic() >= retry_at:
                        try:
                            self.logic = build_logic(self.logic.sheets)
                        except GatewayError:
                            retry_at = time.monotonic() + 30
                            LOGGER.warning("Шлюз недоступен. Повтор через 30 секунд.")
                        else:
                            retry_settings = False
                            LOGGER.info("Настройки загружены: target_peer_id=%s", self.logic.target_peer_id)
                    started = time.monotonic()
                    events = longpoll.check()
                    delay = 2
                    if not events and time.monotonic() - started < 1:
                        time.sleep(1)
                    for event in events:
                        try:
                            self.process_event(event)
                        except Exception as exc:
                            LOGGER.error("Ошибка обработки события (%s)", type(exc).__name__)
            except KeyboardInterrupt:
                LOGGER.info("Бот остановлен пользователем")
                return
            except Exception as exc:
                LOGGER.error("Ошибка Long Poll (%s), повтор через %s сек.", type(exc).__name__, delay)
                time.sleep(delay)
                delay = min(delay * 2, 60)
