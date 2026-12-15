from datetime import date
import logging
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import ANY, Mock, patch

import pytest
import requests

from sheets_client import GatewayError, SheetsClient
from diagnose_vk import message_metadata
from vk_api.bot_longpoll import VkBotEvent, VkBotEventType

from vk_bot import (
    ADD_EVENT,
    ANNUAL,
    EVENTS,
    JOKE,
    ONCE,
    QUOTE,
    BotLogic,
    VkBotRunner,
    command_kind,
    command_text_metadata,
    days_remaining,
    next_occurrence,
    parse_user_date,
)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (EVENTS, "events"),
        (ADD_EVENT, "add_event"),
        (QUOTE, "quote"),
        (JOKE, "joke"),
        ("  !МЕНЮ  ", "menu"),
        ("что нового", None),
    ],
)
def test_button_recognition(text, expected):
    assert command_kind(text) == expected


def test_startup_recovers_gateway_and_poll_without_logging_secrets(caplog):
    from main import main

    poll = Mock()
    event = SimpleNamespace(type=VkBotEventType.MESSAGE_NEW,
                            message={"peer_id": 2000000123, "from_id": 42, "text": "!меню"})
    poll.check.side_effect = [requests.Timeout("private-key"), [], [event], KeyboardInterrupt]
    with patch("main.Config.from_env"), patch("main.SheetsClient") as client, \
            patch("vk_bot.vk_api.VkApi") as vk, patch("vk_bot.VkBotLongPoll", return_value=poll), \
            patch("vk_bot.time.sleep") as sleep, patch("vk_bot.time.monotonic", side_effect=range(0, 500, 31)):
        client.return_value.get_settings.side_effect = [
            GatewayError("private-key"), GatewayError("private-key"), {"target_peer_id": "2000000123"}
        ]
        main()
        sleep.assert_any_call(2)
        vk.return_value.get_api.return_value.messages.send.assert_called_once()
        assert "private-key" not in caplog.text


@pytest.mark.parametrize("button", [QUOTE, JOKE])
def test_collection_recovers_after_timeout(button):
    sheets = Mock(spec=SheetsClient)
    read = sheets.get_quotes if button == QUOTE else sheets.get_jokes
    read.side_effect = [GatewayError("timeout"), [{"текст": "Готово"}]]
    logic = make_logic(sheets)
    assert "Попробуйте позже" in logic.handle(2000000123, 42, button)[0].text
    assert logic.handle(2000000123, 42, button)[0].text == "Готово"


@pytest.mark.parametrize(
    "text",
    [
        "\ufeff!меню",
        "\u200b!меню",
        "[club243555806|ЕНОТКОРП | ИИ песочница], !меню",
        "@club243555806 !меню",
    ],
)
def test_menu_recognition_tolerates_vk_mention_and_invisible_format_chars(text):
    assert command_kind(text) == "menu"


@pytest.mark.parametrize("value", ["31.12.2026", "29.02.2028", "01.01.2000"])
def test_valid_date(value):
    assert parse_user_date(value) is not None


@pytest.mark.parametrize("value", ["31.02.2026", "2026-12-31", "", "завтра"])
def test_invalid_date(value):
    assert parse_user_date(value) is None


def test_days_remaining():
    assert days_remaining(date(2026, 12, 31), date(2026, 12, 1)) == 30
    assert days_remaining(date(2026, 12, 1), date(2026, 12, 1)) == 0


def test_one_off_and_annual_occurrences():
    today = date(2026, 11, 22)
    assert next_occurrence(date(2026, 12, 31), "разово", today) == date(2026, 12, 31)
    assert next_occurrence(date(2026, 1, 1), "разово", today) is None
    assert next_occurrence(date(2020, 12, 31), "ежегодно", today) == date(2026, 12, 31)


def test_annual_occurrence_crosses_new_year():
    assert next_occurrence(date(2020, 1, 5), "ежегодно", date(2026, 12, 31)) == date(2027, 1, 5)


def test_february_29_uses_february_28_in_non_leap_year():
    assert next_occurrence(date(2024, 2, 29), "ежегодно", date(2026, 1, 1)) == date(2026, 2, 28)
    assert next_occurrence(date(2024, 2, 29), "ежегодно", date(2028, 1, 1)) == date(2028, 2, 29)


def make_logic(sheets=None, target_peer_id=2_000_000_123):
    return BotLogic(
        sheets=sheets or Mock(spec=SheetsClient),
        target_peer_id=target_peer_id,
        today_provider=lambda: date(2026, 11, 21),
    )


def test_add_event_dialog():
    sheets = Mock(spec=SheetsClient)
    sheets.add_event.return_value = {"id": "1"}
    logic = make_logic(sheets)

    assert "Как называется" in logic.handle(2_000_000_123, 42, ADD_EVENT)[0].text
    assert "Введите дату" in logic.handle(2_000_000_123, 42, "Новый год")[0].text
    assert "Не удалось распознать" in logic.handle(2_000_000_123, 42, "31 февраля")[0].text
    assert "повторяется" in logic.handle(2_000_000_123, 42, "31.12.2026")[0].text
    assert "текст поздравления" in logic.handle(2_000_000_123, 42, ANNUAL)[0].text
    reply = logic.handle(2_000_000_123, 42, "С Новым годом!")[0]

    assert "добавлено" in reply.text
    sheets.add_event.assert_called_once_with(
        "Новый год",
        "2026-12-31",
        2_000_000_123,
        42,
        "ежегодно",
        "С Новым годом!",
        ANY,
    )
    assert 42 not in logic.states


def test_add_one_off_event_without_greeting():
    sheets = Mock(spec=SheetsClient)
    logic = make_logic(sheets)
    logic.handle(2_000_000_123, 7, ADD_EVENT)
    logic.handle(2_000_000_123, 7, "Встреча")
    logic.handle(2_000_000_123, 7, "01.12.2026")
    logic.handle(2_000_000_123, 7, ONCE)
    reply = logic.handle(2_000_000_123, 7, "-")[0]
    assert "разово" in reply.text
    assert sheets.add_event.call_args.args[5] == ""


def test_add_event_retry_reuses_idempotency_id():
    sheets = Mock(spec=SheetsClient)
    sheets.add_event.side_effect = [GatewayError("timeout"), {"id": "ok", "duplicate": True}]
    logic = make_logic(sheets)
    for text in (ADD_EVENT, "День енота", "30.11.2026", ONCE):
        logic.handle(2_000_000_123, 9, text)
    first = logic.handle(2_000_000_123, 9, "Ура!")[0]
    second = logic.handle(2_000_000_123, 9, "Ура!")[0]
    assert "Не удалось" in first.text
    assert "добавлено" in second.text
    first_id = sheets.add_event.call_args_list[0].args[6]
    second_id = sheets.add_event.call_args_list[1].args[6]
    assert first_id == second_id


def test_dialog_state_is_per_user_and_cancel_works():
    logic = make_logic()
    logic.handle(2_000_000_123, 1, ADD_EVENT)
    logic.handle(2_000_000_123, 2, ADD_EVENT)
    logic.handle(2_000_000_123, 1, "Отмена")
    assert 1 not in logic.states
    assert 2 in logic.states


@pytest.mark.parametrize(
    ("peer_id", "from_id", "out", "accepted"),
    [
        (2_000_000_123, 42, False, True),
        (2_000_000_999, 42, False, False),
        (12345, 42, False, False),
        (2_000_000_123, -100, False, False),
        (2_000_000_123, 42, True, False),
    ],
)
def test_peer_filter(peer_id, from_id, out, accepted):
    assert make_logic().accepts(peer_id, from_id, out) is accepted


def test_no_target_peer_means_safe_diagnostic_mode():
    assert make_logic(target_peer_id=None).handle(2_000_000_123, 42, EVENTS) == []


def make_runner(logic):
    with patch("vk_bot.vk_api.VkApi") as vk_api_class:
        vk_api_class.return_value.get_api.return_value = Mock()
        return VkBotRunner("fake-token", 123, "5.199", logic)


def test_diagnostic_logs_chat_peer_before_sender_filter(caplog):
    runner = make_runner(make_logic(target_peer_id=None))
    event = SimpleNamespace(
        type=VkBotEventType.MESSAGE_NEW,
        message={"peer_id": 2_000_000_123, "from_id": 0, "text": "секретный текст"},
    )

    with caplog.at_level(logging.WARNING, logger="vk_bot"):
        runner.process_event(event)

    log_text = caplog.text
    assert "peer_id=2000000123" in log_text
    assert "секретный текст" not in log_text
    runner.api.messages.send.assert_not_called()


def test_diagnostic_does_not_log_private_or_outgoing_messages(caplog):
    runner = make_runner(make_logic(target_peer_id=None))
    events = [
        SimpleNamespace(
            type=VkBotEventType.MESSAGE_NEW,
            message={"peer_id": 12345, "from_id": 12345, "text": "личное"},
        ),
        SimpleNamespace(
            type=VkBotEventType.MESSAGE_NEW,
            message={"peer_id": 2_000_000_123, "from_id": -123, "out": 1, "text": "исходящее"},
        ),
    ]

    with caplog.at_level(logging.WARNING, logger="vk_bot"):
        for event in events:
            runner.process_event(event)

    assert "peer_id=" not in caplog.text
    assert "личное" not in caplog.text
    assert "исходящее" not in caplog.text
    runner.api.messages.send.assert_not_called()


def test_matching_menu_event_reaches_messages_send():
    runner = make_runner(make_logic(target_peer_id=2_000_000_059))
    runner.api.messages.send.return_value = 321
    event = SimpleNamespace(
        type=VkBotEventType.MESSAGE_NEW,
        message={
            "peer_id": 2_000_000_059,
            "from_id": 42,
            "conversation_message_id": 17,
            "text": "!меню",
        },
    )

    runner.process_event(event)

    runner.api.messages.send.assert_called_once()
    params = runner.api.messages.send.call_args.kwargs
    assert params["peer_id"] == 2_000_000_059
    assert params["message"] == "Меню ЕНОТКОРП 🦝"
    assert isinstance(params["random_id"], int)
    assert params["keyboard"]


@pytest.mark.parametrize(
    "event_text",
    [
        "!меню",
        "[club243555806|ЕНОТКОРП | ИИ песочница], \u200b!меню",
    ],
)
def test_real_vk_api_11_message_new_event_reaches_messages_send(event_text):
    """Регрессия использует VkBotEvent и реальную структуру vk-api 11.10.1."""
    runner = make_runner(make_logic(target_peer_id=2_000_000_002))
    runner.api.messages.send.return_value = 654
    event = VkBotEvent(
        {
            "type": "message_new",
            "object": {
                "message": {
                    "date": 1_795_260_000,
                    "from_id": 42,
                    "id": 0,
                    "out": 0,
                    "peer_id": 2_000_000_002,
                    "text": event_text,
                    "conversation_message_id": 17,
                    "random_id": 0,
                    "attachments": [],
                    "important": False,
                    "is_hidden": False,
                },
                "client_info": {"button_actions": ["text"]},
            },
            "group_id": 243_555_806,
            "event_id": "test-event-id",
            "v": "5.199",
        }
    )

    assert event.type == VkBotEventType.MESSAGE_NEW
    assert event.message["text"]
    runner.process_event(event)

    runner.api.messages.send.assert_called_once()
    params = runner.api.messages.send.call_args.kwargs
    assert params["peer_id"] == 2_000_000_002
    assert params["message"] == "Меню ЕНОТКОРП 🦝"
    assert isinstance(params["random_id"], int)


def test_command_metadata_never_contains_text():
    metadata = command_text_metadata("\u200b!меню", "!", payload_present=True)
    assert metadata == {
        "text_length": 6,
        "normalized_length": 5,
        "starts_with_prefix": True,
        "leading_group_mention": False,
        "format_chars_removed": True,
        "payload_present": True,
    }
    assert "text" not in metadata


def test_mismatched_chat_event_never_reaches_messages_send():
    runner = make_runner(make_logic(target_peer_id=2_000_000_059))
    event = SimpleNamespace(
        type=VkBotEventType.MESSAGE_NEW,
        message={"peer_id": 2_000_000_060, "from_id": 42, "text": "!меню"},
    )

    runner.process_event(event)

    runner.api.messages.send.assert_not_called()


def test_vk_diagnostic_metadata_does_not_include_message_text():
    metadata = message_metadata(
        {
            "peer_id": 2_000_000_059,
            "from_id": 42,
            "conversation_message_id": 17,
            "text": "[club243555806|ЕНОТКОРП] секретный текст",
        },
        group_id=243_555_806,
    )

    assert metadata == {
        "peer_id": 2_000_000_059,
        "from_id": 42,
        "conversation_message_id": 17,
        "has_group_mention": True,
        "is_chat": True,
        "out": False,
    }
    assert "text" not in metadata


def test_gateway_error_becomes_user_friendly_reply():
    sheets = Mock(spec=SheetsClient)
    sheets.get_events.side_effect = GatewayError("временно недоступен")
    reply = make_logic(sheets).handle(2_000_000_123, 42, EVENTS)[0]
    assert "Попробуйте позже" in reply.text


def test_events_hide_past_and_other_chat():
    sheets = Mock(spec=SheetsClient)
    sheets.get_events.return_value = [
        {"название": "Прошлое", "дата": "2026-01-01", "беседа_id": "2000000123"},
        {"название": "Наше", "дата": "2026-11-22", "беседа_id": "2000000123"},
        {"название": "Чужое", "дата": "2026-12-01", "беседа_id": "2000000999"},
    ]
    text = make_logic(sheets).handle(2_000_000_123, 42, EVENTS)[0].text
    assert "Наше" in text
    assert "Прошлое" not in text
    assert "Чужое" not in text


def test_events_sort_by_next_occurrence_and_support_old_rows():
    sheets = Mock(spec=SheetsClient)
    sheets.get_events.return_value = [
        {"название": "Январь", "дата": "2020-01-05", "беседа_id": "2000000123", "повтор": "ежегодно"},
        {"название": "Старая строка", "дата": "2026-12-15", "беседа_id": "2000000123"},
        {"название": "Декабрь", "дата": "2020-12-01", "беседа_id": "2000000123", "повтор": "ежегодно"},
    ]
    text = make_logic(sheets).handle(2_000_000_123, 42, EVENTS)[0].text
    assert text.index("Декабрь") < text.index("Старая строка") < text.index("Январь")


def test_apps_script_contains_deactivation_and_digest_dedup_guards():
    source = (Path(__file__).parents[1] / "apps_script" / "Code.gs").read_text(encoding="utf-8")
    assert "setValue(false)" in source
    assert "function shouldDeactivateEvent_" in source
    assert "LockService.getScriptLock()" in source
    assert "['sending', 'sent', 'uncertain']" in source
    assert "function testDailyDigest()" in source
    assert "function createDailyTrigger()" in source
    assert "createDailyTrigger();" not in source
    assert "error_code=" in source
    assert "error_msg=" in source
    assert "http_status=" in source
    assert "safeVkErrorMessage_" in source
    assert "contentType: 'application/x-www-form-urlencoded'" in source
    assert "Number.MAX_SAFE_INTEGER" in source
    assert "randomIdForDigestState_" in source
    assert "random_id: normalizedRandomId" in source


def test_sheets_client_wraps_transport_errors(monkeypatch):
    def fail(*args, **kwargs):
        raise requests.ConnectionError("network")

    monkeypatch.setattr("requests.post", fail)
    with pytest.raises(GatewayError, match="временно недоступен"):
        SheetsClient("https://example.invalid", "secret").get_events()
