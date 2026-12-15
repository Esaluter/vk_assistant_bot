import logging
import signal

from config import Config
from sheets_client import GatewayError, SheetsClient
from vk_bot import BotLogic, VkBotRunner, build_logic


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    config = Config.from_env()
    sheets = SheetsClient(config.gas_web_app_url, config.gateway_secret)
    logging.info("Загружаю настройки бота через Google Apps Script")
    try:
        logic = build_logic(sheets)
    except GatewayError:
        logging.error("Шлюз недоступен. Повтор загрузки настроек через 30 секунд.")
        logic = BotLogic(sheets=sheets, target_peer_id=None)
        retry_settings = True
    else:
        retry_settings = False
        logging.info(
            "Настройки загружены: target_peer_id=%s, timezone=%s",
            logic.target_peer_id,
            logic.timezone.key,
        )
    if logic.target_peer_id is None:
        logging.warning("target_peer_id не задан: включён безопасный режим диагностики без ответов")
    VkBotRunner(
        token=config.vk_group_token,
        group_id=config.vk_group_id,
        api_version=config.vk_api_version,
        logic=logic,
    ).run_forever(retry_settings=retry_settings)


def stop_bot(signum, frame):
    raise SystemExit(0)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, stop_bot)
    try:
        main()
    except KeyboardInterrupt:
        pass
    except Exception as exc:
        raise SystemExit(f"Ошибка запуска ({type(exc).__name__}). Проверьте переменные и настройки.") from None
    
