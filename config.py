from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv


@dataclass(frozen=True)
class Config:
    vk_group_token: str
    vk_group_id: int
    vk_api_version: str
    gas_web_app_url: str
    gateway_secret: str

    @classmethod
    def from_env(cls) -> "Config":
        load_dotenv()
        values = {
            "VK_GROUP_TOKEN": os.getenv("VK_GROUP_TOKEN", "").strip(),
            "VK_GROUP_ID": os.getenv("VK_GROUP_ID", "").strip(),
            "GAS_WEB_APP_URL": os.getenv("GAS_WEB_APP_URL", "").strip(),
            "GATEWAY_SECRET": os.getenv("GATEWAY_SECRET", "").strip(),
        }
        missing = [name for name, value in values.items() if not value]
        if missing:
            raise ValueError("Не заданы переменные окружения: " + ", ".join(missing))
        try:
            group_id = int(values["VK_GROUP_ID"])
        except ValueError as exc:
            raise ValueError("VK_GROUP_ID должен быть целым числом") from exc
        return cls(
            vk_group_token=values["VK_GROUP_TOKEN"],
            vk_group_id=group_id,
            vk_api_version=os.getenv("VK_API_VERSION", "5.199").strip() or "5.199",
            gas_web_app_url=values["GAS_WEB_APP_URL"],
            gateway_secret=values["GATEWAY_SECRET"],
        )
