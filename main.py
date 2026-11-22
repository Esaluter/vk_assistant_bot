import logging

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
    except GatewayError as exc:
        logging.error(
            "Настройки Google Sheets недоступны: %s. "
            "Long Poll будет запущен в безопасном режиме без ответов; "
            "после восстановления шлюза перезапустите процесс.",
            exc,
        )
        logic = BotLogic(sheets=sheets, target_peer_id=None)
    else:
        logging.info(
            "Настройки загружены: target_peer_id=%s, timezone=%s, bot_prefix=%r",
            logic.target_peer_id,
            logic.timezone.key,
            logic.prefix,
        )
    if logic.target_peer_id is None:
        logging.warning("target_peer_id не задан: включён безопасный режим диагностики без ответов")
    VkBotRunner(
        token=config.vk_group_token,
        group_id=config.vk_group_id,
        api_version=config.vk_api_version,
        logic=logic,
    ).run_forever()


if __name__ == "__main__":
    main()
    
