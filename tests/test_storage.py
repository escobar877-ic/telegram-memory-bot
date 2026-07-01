import tempfile
import unittest
from pathlib import Path

from app.storage import Storage, StoredMessage


class StorageTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.storage = Storage(Path(self.temp.name) / "test.sqlite3")

    def tearDown(self):
        self.temp.cleanup()

    def message(self, text: str) -> StoredMessage:
        return StoredMessage(
            connection_id="connection",
            chat_id=10,
            message_id=20,
            sender_id=30,
            sender_name="Test User",
            text=text,
            media_type=None,
            media_path=None,
            date=100,
            raw={"text": text},
        )

    def test_saves_previous_value_as_revision(self):
        self.assertIsNone(self.storage.save_message(self.message("old"), 101))
        previous = self.storage.save_message(self.message("new"), 102)

        self.assertEqual(previous.text, "old")
        self.assertEqual(self.storage.get_message("connection", 10, 20).text, "new")
        self.assertEqual(self.storage.stats(), (1, 0, 1))

    def test_marks_message_deleted(self):
        self.storage.save_message(self.message("saved"), 101)
        found = self.storage.mark_deleted("connection", 10, [20], 103)

        self.assertEqual(found[0].text, "saved")
        self.assertEqual(self.storage.stats(), (1, 1, 0))

    def test_only_enabled_owner_connection_is_authorized(self):
        connection = {
            "id": "connection",
            "user": {"id": 42},
            "is_enabled": True,
            "rights": {"can_reply": False},
        }
        self.storage.save_connection(connection, 100)

        self.assertTrue(self.storage.connection_is_authorized("connection", 42))
        self.assertFalse(self.storage.connection_is_authorized("connection", 99))
        self.assertFalse(self.storage.connection_is_authorized("unknown", 42))

    def test_forget_media_keeps_message_metadata(self):
        message = self.message("saved")
        message.media_type = "photo"
        message.media_path = "/tmp/photo.jpg"
        self.storage.save_message(message, 101)

        self.storage.forget_media("connection", 10, 20)

        saved = self.storage.get_message("connection", 10, 20)
        self.assertEqual(saved.text, "saved")
        self.assertIsNone(saved.media_path)


if __name__ == "__main__":
    unittest.main()
