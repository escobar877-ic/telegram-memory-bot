from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import aiohttp


class TelegramError(RuntimeError):
    pass


class Telegram:
    def __init__(self, token: str):
        self.base_url = f"https://api.telegram.org/bot{token}"
        self.file_url = f"https://api.telegram.org/file/bot{token}"
        self.session: aiohttp.ClientSession | None = None

    async def __aenter__(self) -> "Telegram":
        timeout = aiohttp.ClientTimeout(total=70, connect=15)
        self.session = aiohttp.ClientSession(timeout=timeout)
        return self

    async def __aexit__(self, *args: object) -> None:
        if self.session:
            await self.session.close()

    async def call(self, method: str, **params: Any) -> Any:
        assert self.session
        async with self.session.post(f"{self.base_url}/{method}", json=params) as response:
            payload = await response.json()
        if not payload.get("ok"):
            raise TelegramError(f"{method}: {payload.get('description', payload)}")
        return payload["result"]

    async def get_updates(self, offset: int | None) -> list[dict[str, Any]]:
        params: dict[str, Any] = {
            "timeout": 50,
            "allowed_updates": [
                "message",
                "business_connection",
                "business_message",
                "edited_business_message",
                "deleted_business_messages",
            ],
        }
        if offset is not None:
            params["offset"] = offset
        return await self.call("getUpdates", **params)

    async def send_text(self, chat_id: int, text: str) -> None:
        await self.call(
            "sendMessage",
            chat_id=chat_id,
            text=text[:4096],
            parse_mode="HTML",
            link_preview_options={"is_disabled": True},
        )

    async def download(self, file_id: str, destination: Path) -> None:
        assert self.session
        file = await self.call("getFile", file_id=file_id)
        file_path = file["file_path"]
        destination.parent.mkdir(parents=True, exist_ok=True)
        async with self.session.get(f"{self.file_url}/{file_path}") as response:
            response.raise_for_status()
            with destination.open("wb") as target:
                async for chunk in response.content.iter_chunked(128 * 1024):
                    target.write(chunk)

    async def send_file(self, chat_id: int, path: Path, caption: str) -> None:
        assert self.session
        form = aiohttp.FormData()
        form.add_field("chat_id", str(chat_id))
        form.add_field("caption", caption[:1024])
        form.add_field("parse_mode", "HTML")
        form.add_field(
            "document",
            path.open("rb"),
            filename=path.name,
            content_type="application/octet-stream",
        )
        async with self.session.post(f"{self.base_url}/sendDocument", data=form) as response:
            payload = await response.json()
        if not payload.get("ok"):
            raise TelegramError(f"sendDocument: {json.dumps(payload, ensure_ascii=False)}")

    async def configure(self) -> None:
        await self.call(
            "setMyCommands",
            commands=[
                {"command": "start", "description": "Инструкция подключения"},
                {"command": "status", "description": "Статус подключения"},
                {"command": "stats", "description": "Статистика архива"},
                {"command": "delete_data", "description": "Удалить сохранённые данные"},
            ],
        )


async def resilient_sleep(seconds: float) -> None:
    await asyncio.sleep(seconds)
