"""Изолированная диагностика VK Bots Long Poll без Google Sheets."""

from __future__ import annotations

import argparse
import logging
import os
import random
import time
from dataclasses import dataclass
from typing import Any

import vk_api
from dotenv import load_dotenv
from vk_api.bot_longpoll import VkBotEventType, VkBotLongPoll

LOGGER = logging.getLogger("diagnose_vk")


@dataclass(frozen=True)
class VkDiagnosticConfig:
    token: str
    group_id: int
    api_version: str

    @classmethod
    def from_env(cls) -> "VkDiagnosticConfig":
        load_dotenv()
        token = os.getenv("VK_GROUP_TOKEN", "").strip()
        raw_group_id = os.getenv("VK_GROUP_ID", "").strip()
        if not token or not raw_group_id:
            raise ValueError("Для диагностики нужны VK_GROUP_TOKEN и VK_GROUP_ID в .env")
        try:
            group_id = int(raw_group_id)
        except ValueError as exc:
            raise ValueError("VK_GROUP_ID должен быть целым числом") from exc
        return cls(
            token=token,
            group_id=group_id,
            api_version=os.getenv("VK_API_VERSION", "5.199").strip() or "5.199",
        )


def message_metadata(message: Any, group_id: int) -> dict[str, Any]:
    peer_id = int(message.get("peer_id", 0))
    text = str(message.get("text", ""))
    mention_markers = (f"[club{group_id}|", f"@club{group_id}")
    return {
        "peer_id": peer_id,
        "from_id": int(message.get("from_id", 0)),
        "conversation_message_id": message.get("conversation_message_id"),
        "has_group_mention": any(marker.lower() in text.lower() for marker in mention_markers),
        "is_chat": peer_id >= 2_000_000_000,
        "out": bool(message.get("out", False)),
    }


def describe_event(event: Any, group_id: int) -> None:
    LOGGER.info("Событие: type=%s", event.type)
    if event.type != VkBotEventType.MESSAGE_NEW:
        return
    message = getattr(event, "message", None)
    if message is None:
        LOGGER.warning("message_new не содержит объекта message")
        return
    metadata = message_metadata(message, group_id)
    LOGGER.info(
        "message_new: peer_id=%s, from_id=%s, conversation_message_id=%s, "
        "упоминание=%s, беседа=%s, исходящее=%s",
        metadata["peer_id"],
        metadata["from_id"],
        metadata["conversation_message_id"],
        metadata["has_group_mention"],
        metadata["is_chat"],
        metadata["out"],
    )


def send_test_message(api: Any, peer_id: int) -> None:
    if peer_id < 2_000_000_000:
        raise ValueError("Тестовая отправка разрешена только в беседу (peer_id >= 2000000000)")
    confirmation = input(f"Для отправки в peer_id={peer_id} введите этот peer_id ещё раз: ").strip()
    if confirmation != str(peer_id):
        LOGGER.warning("Тестовая отправка отменена")
        return
    message_id = api.messages.send(
        peer_id=peer_id,
        message="ЕНОТКОРП: тест отправки VK API",
        random_id=random.randint(1, 2_147_483_647),
    )
    LOGGER.info("Тестовое сообщение отправлено: peer_id=%s, message_id=%s", peer_id, message_id)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Диагностика VK Bots Long Poll без Google Sheets")
    parser.add_argument("--wait", type=int, default=10, help="таймаут одного опроса, 1–25 секунд")
    parser.add_argument(
        "--send-test",
        type=int,
        metavar="PEER_ID",
        help="после подтверждения отправить одно тестовое сообщение в указанную беседу",
    )
    return parser.parse_args()


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    args = parse_args()
    if not 1 <= args.wait <= 25:
        raise SystemExit("--wait должен быть от 1 до 25 секунд")
    config = VkDiagnosticConfig.from_env()
    session = vk_api.VkApi(token=config.token, api_version=config.api_version)
    api = session.get_api()

    api.groups.getById(group_id=config.group_id)
    server = api.groups.getLongPollServer(group_id=config.group_id)
    LOGGER.info(
        "VK API доступен: group_id=%s, api_version=%s, Long Poll server/key/ts получены=%s",
        config.group_id,
        config.api_version,
        all(server.get(key) for key in ("server", "key", "ts")),
    )

    if args.send_test is not None:
        send_test_message(api, args.send_test)

    delay = 2
    while True:
        try:
            longpoll = VkBotLongPoll(session, config.group_id, wait=args.wait)
            LOGGER.info("Long Poll подключён; начинаю явные опросы check()")
            while True:
                events = longpoll.check()
                LOGGER.info("Опрос завершён: событий=%s, ts=%s", len(events), longpoll.ts)
                for event in events:
                    describe_event(event, config.group_id)
                delay = 2
        except KeyboardInterrupt:
            LOGGER.info("Диагностика остановлена пользователем")
            return
        except Exception as exc:
            LOGGER.error("Ошибка Long Poll (%s), повтор через %s сек.", type(exc).__name__, delay)
            time.sleep(delay)
            delay = min(delay * 2, 60)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        raise SystemExit(f"Ошибка диагностики ({type(exc).__name__})") from None
