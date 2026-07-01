from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Config:
    bot_token: str
    owner_id: int
    owner_chat_id: int
    data_dir: Path
    log_level: str
    telegram_api_id: int | None
    telegram_api_hash: str | None

    @classmethod
    def from_env(cls) -> "Config":
        token = os.getenv("BOT_TOKEN", "").strip()
        owner = os.getenv("OWNER_TELEGRAM_ID", "").strip()
        if not token:
            raise ValueError("BOT_TOKEN is required")
        if not owner or not owner.lstrip("-").isdigit():
            raise ValueError("OWNER_TELEGRAM_ID must be an integer")

        owner_id = int(owner)
        chat = os.getenv("OWNER_CHAT_ID", "").strip()
        owner_chat_id = int(chat) if chat else owner_id
        data_dir = Path(os.getenv("DATA_DIR", "./data")).expanduser().resolve()
        api_id_value = os.getenv("TELEGRAM_API_ID", "").strip()
        api_hash = os.getenv("TELEGRAM_API_HASH", "").strip() or None
        api_id = int(api_id_value) if api_id_value else None
        if bool(api_id) != bool(api_hash):
            raise ValueError(
                "TELEGRAM_API_ID and TELEGRAM_API_HASH must be configured together"
            )
        return cls(
            bot_token=token,
            owner_id=owner_id,
            owner_chat_id=owner_chat_id,
            data_dir=data_dir,
            log_level=os.getenv("LOG_LEVEL", "INFO").upper(),
            telegram_api_id=api_id,
            telegram_api_hash=api_hash,
        )
