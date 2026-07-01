from __future__ import annotations

import base64
import struct
from io import BytesIO
from pathlib import Path

from telethon import TelegramClient, types
from telethon.utils import resolve_bot_file_id


def _rle_decode(value: bytes) -> bytes:
    result = bytearray()
    zero = False
    for byte in value:
        if byte == 0:
            zero = True
        elif zero:
            result.extend(b"\0" * byte)
            zero = False
        else:
            result.append(byte)
    return bytes(result)


def _read_tl_bytes(buffer: BytesIO) -> bytes:
    first = buffer.read(1)[0]
    if first < 254:
        length = first
        header = 1
    else:
        raw_length = buffer.read(3)
        length = int.from_bytes(raw_length, "little")
        header = 4
    value = buffer.read(length)
    padding = -(header + length) % 4
    if padding:
        buffer.read(padding)
    return value


def resolve_protected_file_id(file_id: str):
    """Decode Bot API 9 self-destructing media types unsupported by Telethon."""
    padded = file_id + "=" * (-len(file_id) % 4)
    decoded = _rle_decode(base64.urlsafe_b64decode(padded))
    if len(decoded) < 34:
        return None

    major = decoded[-1]
    body = decoded[:-2] if major >= 4 else decoded[:-1]
    buffer = BytesIO(body)
    encoded_type, dc_id = struct.unpack("<ii", buffer.read(8))
    has_file_reference = bool(encoded_type & (1 << 25))
    file_type = encoded_type & ~((1 << 24) | (1 << 25))
    if file_type not in (22, 23) or not 1 <= dc_id <= 5:
        return None

    file_reference = _read_tl_bytes(buffer) if has_file_reference else b""
    media_id, access_hash = struct.unpack("<qq", buffer.read(16))
    if file_type == 22:
        # The final integer is the Bot API thumbnail-size character (usually "y").
        tail = buffer.read()
        size_type = chr(struct.unpack("<i", tail[-4:])[0]) if len(tail) >= 4 else "y"
        return types.Photo(
            id=media_id,
            access_hash=access_hash,
            file_reference=file_reference,
            date=None,
            sizes=[types.PhotoSize(type=size_type, w=0, h=0, size=0)],
            dc_id=dc_id,
            has_stickers=False,
        )

    return types.Document(
        id=media_id,
        access_hash=access_hash,
        file_reference=file_reference,
        date=None,
        mime_type="video/mp4",
        size=0,
        thumbs=None,
        dc_id=dc_id,
        attributes=[
            types.DocumentAttributeVideo(
                duration=0,
                w=0,
                h=0,
                round_message=False,
                supports_streaming=True,
            )
        ],
    )


class MTProtoDownloader:
    def __init__(
        self,
        session_path: Path,
        api_id: int,
        api_hash: str,
        bot_token: str,
    ):
        self.client = TelegramClient(str(session_path), api_id, api_hash)
        self.bot_token = bot_token

    async def start(self) -> None:
        await self.client.start(bot_token=self.bot_token)

    async def close(self) -> None:
        await self.client.disconnect()

    async def download(self, file_id: str, destination: Path) -> None:
        media = resolve_bot_file_id(file_id) or resolve_protected_file_id(file_id)
        if media is None:
            raise ValueError("Telegram file_id could not be decoded")
        destination.parent.mkdir(parents=True, exist_ok=True)
        result = await self.client.download_media(media, file=str(destination))
        if not result or not destination.is_file():
            raise RuntimeError("MTProto returned no downloaded file")
