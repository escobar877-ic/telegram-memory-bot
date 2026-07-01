from __future__ import annotations

import asyncio
import html
import logging
import os
import signal
import time
from pathlib import Path
from typing import Any

from .config import Config
from .mtproto import MTProtoDownloader
from .storage import Storage, StoredMessage
from .telegram import Telegram, TelegramError, resilient_sleep

log = logging.getLogger("dialog-spy")


def sender_label(message: dict[str, Any]) -> tuple[int | None, str]:
    sender = message.get("from") or message.get("sender_chat") or {}
    sender_id = sender.get("id")
    full_name = " ".join(
        part for part in (sender.get("first_name"), sender.get("last_name")) if part
    )
    name = full_name or sender.get("title") or sender.get("username") or "Неизвестный"
    if sender.get("username"):
        name += f" (@{sender['username']})"
    return sender_id, name


def message_text(message: dict[str, Any]) -> str:
    return message.get("text") or message.get("caption") or ""


def media_info(message: dict[str, Any]) -> tuple[str | None, str | None, str]:
    if message.get("photo"):
        return "photo", message["photo"][-1]["file_id"], ".jpg"
    for key, suffix in (
        ("video", ".mp4"),
        ("animation", ".mp4"),
        ("voice", ".ogg"),
        ("video_note", ".mp4"),
        ("audio", ".mp3"),
        ("document", ""),
        ("sticker", ".webp"),
    ):
        value = message.get(key)
        if value:
            filename = value.get("file_name", "")
            extension = Path(filename).suffix or suffix
            return key, value.get("file_id"), extension
    return None, None, ""


def describe(message: StoredMessage) -> str:
    text = html.escape(message.text) if message.text else "<i>без текста</i>"
    media = f"\nВложение: <b>{html.escape(message.media_type)}</b>" if message.media_type else ""
    return (
        f"От: <b>{html.escape(message.sender_name)}</b>\n"
        f"Чат: <code>{message.chat_id}</code>\n"
        f"Сообщение: <code>{message.message_id}</code>{media}\n\n{text}"
    )


class App:
    def __init__(
        self,
        config: Config,
        telegram: Telegram,
        mtproto: MTProtoDownloader | None = None,
    ):
        self.config = config
        self.telegram = telegram
        self.storage = Storage(config.data_dir / "archive.sqlite3")
        self.media_dir = config.data_dir / "media"
        self.mtproto = mtproto
        self.running = True

    def stop(self) -> None:
        self.running = False

    async def run(self) -> None:
        await self.telegram.configure()
        offset: int | None = None
        backoff = 1.0
        while self.running:
            try:
                updates = await self.telegram.get_updates(offset)
                for update in updates:
                    offset = update["update_id"] + 1
                    try:
                        await self.handle(update)
                    except Exception:
                        log.exception("Failed to handle update %s", update.get("update_id"))
                backoff = 1.0
            except (TelegramError, OSError, asyncio.TimeoutError):
                log.exception("Polling failed; retrying in %.1fs", backoff)
                await resilient_sleep(backoff)
                backoff = min(backoff * 2, 30)

    async def handle(self, update: dict[str, Any]) -> None:
        if connection := update.get("business_connection"):
            await self.handle_connection(connection)
        elif message := update.get("business_message"):
            await self.handle_business_message(message, edited=False)
        elif message := update.get("edited_business_message"):
            await self.handle_business_message(message, edited=True)
        elif deleted := update.get("deleted_business_messages"):
            await self.handle_deleted(deleted)
        elif message := update.get("message"):
            await self.handle_command(message)

    async def handle_connection(self, connection: dict[str, Any]) -> None:
        if int(connection["user"]["id"]) != self.config.owner_id:
            log.warning("Ignoring connection belonging to user %s", connection["user"]["id"])
            return
        self.storage.save_connection(connection, int(time.time()))
        state = "подключён ✅" if connection.get("is_enabled") else "отключён ⚠️"
        await self.telegram.send_text(
            self.config.owner_chat_id,
            f"<b>Business-бот {state}</b>\nТеперь события чатов будут сохраняться.",
        )

    async def handle_business_message(
        self, message: dict[str, Any], edited: bool
    ) -> None:
        connection_id = message.get("business_connection_id")
        if not connection_id or not self.storage.connection_is_authorized(
            connection_id, self.config.owner_id
        ):
            log.warning("Ignoring message from unauthorized connection %s", connection_id)
            return

        replied = message.get("reply_to_message") or {}
        if replied.get("has_protected_content") and media_info(replied)[1]:
            await self.handle_protected_reply(connection_id, replied)

        sender_id, sender_name = sender_label(message)
        media_type, file_id, extension = media_info(message)
        chat_id = int(message["chat"]["id"])
        message_id = int(message["message_id"])
        media_path: str | None = None

        if file_id:
            destination = (
                self.media_dir
                / connection_id
                / str(chat_id)
                / f"{message_id}_{int(time.time())}{extension}"
            )
            try:
                await self.telegram.download(file_id, destination)
                media_path = str(destination)
            except Exception:
                log.exception("Could not download media for %s/%s", chat_id, message_id)

        stored = StoredMessage(
            connection_id=connection_id,
            chat_id=chat_id,
            message_id=message_id,
            sender_id=sender_id,
            sender_name=sender_name,
            text=message_text(message),
            media_type=media_type,
            media_path=media_path,
            date=int(message.get("date", time.time())),
            raw=message,
        )
        previous = self.storage.save_message(stored, int(time.time()))
        if edited and previous and (
            previous.text != stored.text or previous.media_type != stored.media_type
        ):
            body = (
                f"✏️ <b>Сообщение изменено</b>\n"
                f"От: <b>{html.escape(stored.sender_name)}</b>\n\n"
                f"<b>Было:</b>\n{html.escape(previous.text) or '<i>без текста</i>'}\n\n"
                f"<b>Стало:</b>\n{html.escape(stored.text) or '<i>без текста</i>'}"
            )
            await self.telegram.send_text(self.config.owner_chat_id, body)

    async def handle_protected_reply(
        self, connection_id: str, replied: dict[str, Any]
    ) -> None:
        """Save protected/one-time media exposed only inside reply_to_message."""
        chat_id = int(replied["chat"]["id"])
        message_id = int(replied["message_id"])
        existing = self.storage.get_message(connection_id, chat_id, message_id)

        if existing and existing.media_path and Path(existing.media_path).is_file():
            existing_path = Path(existing.media_path)
            await self.telegram.send_file(
                self.config.owner_chat_id,
                existing_path,
                "🔥 <b>Одноразовое медиа сохранено</b>\n" + describe(existing),
            )
            self.cleanup_delivered_media(existing, existing_path)
            return

        media_type, file_id, extension = media_info(replied)
        if not file_id:
            return
        destination = (
            self.media_dir
            / connection_id
            / str(chat_id)
            / f"{message_id}_protected{extension}"
        )
        sender_id, sender_name = sender_label(replied)
        try:
            try:
                await self.telegram.download(file_id, destination)
            except Exception:
                if not self.mtproto:
                    raise
                await self.mtproto.download(file_id, destination)
        except Exception:
            log.exception(
                "Could not download protected media for %s/%s", chat_id, message_id
            )
            await self.telegram.send_text(
                self.config.owner_chat_id,
                "⚠️ Telegram показал одноразовое медиа в ответе, "
                "но не разрешил скачать файл.",
            )
            return

        stored = StoredMessage(
            connection_id=connection_id,
            chat_id=chat_id,
            message_id=message_id,
            sender_id=sender_id,
            sender_name=sender_name,
            text=message_text(replied),
            media_type=media_type,
            media_path=str(destination),
            date=int(replied.get("date", time.time())),
            raw=replied,
        )
        self.storage.save_message(stored, int(time.time()))
        await self.telegram.send_file(
            self.config.owner_chat_id,
            destination,
            "🔥 <b>Одноразовое медиа сохранено</b>\n" + describe(stored),
        )
        self.cleanup_delivered_media(stored, destination)

    def cleanup_delivered_media(self, message: StoredMessage, path: Path) -> None:
        try:
            path.unlink(missing_ok=True)
            self.storage.forget_media(
                message.connection_id, message.chat_id, message.message_id
            )
            log.info(
                "Removed delivered media for %s/%s",
                message.chat_id,
                message.message_id,
            )
        except OSError:
            log.exception("Could not clean up delivered media %s", path)

    async def handle_deleted(self, deleted: dict[str, Any]) -> None:
        connection_id = deleted["business_connection_id"]
        if not self.storage.connection_is_authorized(
            connection_id, self.config.owner_id
        ):
            log.warning("Ignoring deletion from unauthorized connection %s", connection_id)
            return
        chat_id = int(deleted["chat"]["id"])
        ids = [int(value) for value in deleted["message_ids"]]
        messages = self.storage.mark_deleted(
            connection_id, chat_id, ids, int(time.time())
        )
        if not messages:
            await self.telegram.send_text(
                self.config.owner_chat_id,
                f"🗑 <b>Удалено {len(ids)} сообщ.</b>\n"
                "Копии нет: сообщения появились до подключения бота.",
            )
            return

        for message in messages:
            title = "🗑 <b>Удалённое сообщение</b>\n" + describe(message)
            path = Path(message.media_path) if message.media_path else None
            if path and path.is_file():
                await self.telegram.send_file(self.config.owner_chat_id, path, title)
                self.cleanup_delivered_media(message, path)
            else:
                await self.telegram.send_text(self.config.owner_chat_id, title)

    async def handle_command(self, message: dict[str, Any]) -> None:
        sender = message.get("from") or {}
        if int(sender.get("id", 0)) != self.config.owner_id:
            return
        text = (message.get("text") or "").split("@", 1)[0].split(maxsplit=1)[0]
        if text == "/start":
            await self.telegram.send_text(
                self.config.owner_chat_id,
                "<b>Личный архив сообщений готов.</b>\n\n"
                "1. Откройте Telegram → Настройки → Telegram Business.\n"
                "2. Выберите «Чат-боты» или «Автоматизация чатов».\n"
                "3. Добавьте этого бота и разрешите ему доступ к нужным личным чатам.\n\n"
                "После подключения бот сообщит об этом здесь.",
            )
        elif text == "/status":
            count = self.storage.active_connections()
            await self.telegram.send_text(
                self.config.owner_chat_id,
                f"Подключений активно: <b>{count}</b>\nХранилище: <code>локальное</code>",
            )
        elif text == "/stats":
            messages, deleted, revisions = self.storage.stats()
            await self.telegram.send_text(
                self.config.owner_chat_id,
                f"<b>Архив</b>\nСообщений: {messages}\n"
                f"Удалено: {deleted}\nИзменений: {revisions}",
            )
        elif text == "/delete_data":
            paths = self.storage.clear()
            removed = 0
            for item in paths:
                try:
                    Path(item).unlink(missing_ok=True)
                    removed += 1
                except OSError:
                    log.exception("Could not remove %s", item)
            await self.telegram.send_text(
                self.config.owner_chat_id,
                f"Архив очищен. Удалено файлов: <b>{removed}</b>.",
            )


async def async_main() -> None:
    config = Config.from_env()
    config.data_dir.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=getattr(logging, config.log_level, logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    async with Telegram(config.bot_token) as telegram:
        mtproto: MTProtoDownloader | None = None
        if config.telegram_api_id and config.telegram_api_hash:
            mtproto = MTProtoDownloader(
                config.data_dir / "mtproto",
                config.telegram_api_id,
                config.telegram_api_hash,
                config.bot_token,
            )
            await mtproto.start()
            log.info("MTProto downloader enabled")
        try:
            app = App(config, telegram, mtproto)
            loop = asyncio.get_running_loop()
            for signame in (signal.SIGINT, signal.SIGTERM):
                loop.add_signal_handler(signame, app.stop)
            await app.run()
        finally:
            if mtproto:
                await mtproto.close()


if __name__ == "__main__":
    try:
        asyncio.run(async_main())
    except (KeyboardInterrupt, ValueError) as error:
        if isinstance(error, ValueError):
            raise SystemExit(str(error)) from error
