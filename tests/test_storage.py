import json
from pathlib import Path
import tempfile
import unittest

from core.storage import load_last_update_id, read_json, save_last_update_id, write_json_atomic


class StorageTests(unittest.TestCase):
    def test_atomic_json_roundtrip_leaves_no_temp_files(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "nested" / "report.json"
            payload = {"status": "ok", "findings": [{"detector": "AWS"}]}

            write_json_atomic(path, payload)

            self.assertEqual(read_json(path), payload)
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), payload)
            self.assertEqual(list(path.parent.glob("*.tmp")), [])

    def test_offset_roundtrip_and_corrupt_file_handling(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            state_dir = Path(temp_dir)
            self.assertIsNone(load_last_update_id(state_dir))

            save_last_update_id(state_dir, 12345)
            self.assertEqual(load_last_update_id(state_dir), 12345)

            (state_dir / "telegram_offset.json").write_text("not-json", encoding="utf-8")
            self.assertIsNone(load_last_update_id(state_dir))

    def test_invalid_offset_types_are_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            state_dir = Path(temp_dir)
            path = state_dir / "telegram_offset.json"
            path.write_text(json.dumps({"last_update_id": True}), encoding="utf-8")
            self.assertIsNone(load_last_update_id(state_dir))
            path.write_text(json.dumps([1, 2, 3]), encoding="utf-8")
            self.assertIsNone(load_last_update_id(state_dir))


if __name__ == "__main__":
    unittest.main()
