# Telegram Memory Bot

[Русский](README.md) · [English](README.en.md)

A private message archive for a single Telegram account owner. The bot connects
through Telegram Business, stores new messages, and notifies the owner when a
message is edited or deleted.

> This project is intended for personal use. Respect the privacy of conversation
> participants and all applicable laws.

## Features

- Stores message text, captions, and supported media.
- Reports deleted messages.
- Shows the previous and current versions of edited text.
- Keeps metadata in a local SQLite database.
- Restricts commands to one `OWNER_TELEGRAM_ID`.
- Provides `/status`, `/stats`, and complete archive removal with `/delete_data`.
- Deletes local media after successfully delivering it to the owner.
- Experimentally handles protected and one-time media exposed through
  `reply_to_message`.

## Limitations

- The bot cannot read chat history from before it was connected.
- It receives only the private chats explicitly allowed by the owner.
- A deletion event contains message identifiers, not the deleted content. Only
  messages previously captured by the bot can be recovered.
- Telegram may reject downloads of one-time or protected media even after someone
  replies to it. This feature depends on Telegram's current behavior and is not
  guaranteed.
- Paid media and some protected content are unavailable.
- The project uses long polling. A webhook cannot be active at the same time.

## Architecture

```text
Telegram Business updates
          |
          v
   Python application
     |           |
     v           v
 SQLite       media/
 metadata     temporary files
     |
     v
Owner's private bot chat
```

The main event flow uses the HTTP Bot API. An additional MTProto client is used
only as a fallback for downloading special file types.

## Requirements

- Docker with Compose, or Python 3.12+.
- A bot created through [@BotFather](https://t.me/BotFather).
- **Business Mode / Secretary Mode** enabled for the bot.
- An `API_ID` and `API_HASH` from
  [my.telegram.org](https://my.telegram.org).

## Quick start

Create your environment file:

```bash
cp .env.example .env
```

Configure these values:

| Variable | Required | Purpose |
|---|---:|---|
| `BOT_TOKEN` | yes | Token issued by BotFather |
| `OWNER_TELEGRAM_ID` | yes | Numeric Telegram ID of the owner |
| `OWNER_CHAT_ID` | no | Notification chat; defaults to the owner ID |
| `TELEGRAM_API_ID` | for MTProto | Application ID from my.telegram.org |
| `TELEGRAM_API_HASH` | for MTProto | Application hash from my.telegram.org |
| `DATA_DIR` | no | Data directory; defaults to `./data` |
| `LOG_LEVEL` | no | Logging level; defaults to `INFO` |

Start the service:

```bash
docker compose up -d --build
docker compose logs -f
```

Then:

1. Send `/start` to your bot.
2. Open Telegram → **Settings → Telegram Business**.
3. Select **Chatbots / Chat Automation**.
4. Connect the bot and choose the chats it may access.

## Running without Docker

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m app.main
```

## Verification

```bash
PYTHONPATH=. python -m unittest discover -s tests -v
python -m compileall -q app tests
```

## Data and backups

Runtime data is stored under `data/`:

- `archive.sqlite3` contains messages and metadata.
- `media/` contains temporary downloaded files.
- `mtproto.session` contains the authorized MTProto session.

The directory is excluded from Git. Do not publish it or copy it to untrusted
devices. Use `/delete_data` to remove the archive. The command keeps the session
file because it is required for MTProto.

## Security

- Never commit `.env`, `data/`, bot tokens, API hashes, or session files.
- Restrict access to the host and its backups.
- Revoke and regenerate the bot token immediately if it is exposed.
- Read [SECURITY.md](SECURITY.md) and [PRIVACY.md](PRIVACY.md) before a public
  deployment.

## License

[MIT](LICENSE)
