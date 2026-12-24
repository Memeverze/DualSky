import json
from pathlib import Path
import tempfile
import unittest

from installer.upgrade_config import activate


class InstallerMigrationTests(unittest.TestCase):
    def test_upgrade_switch_is_atomic_and_preserves_configuration(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            config = root / "config.json"
            previous = {"decoder_exe": "decoder/dump1090.exe", "receivers": [{"device_identity": {"serial":"00000001"}}], "mlat": {"port":30035}, "site":{"name":"my site"}}
            config.write_text(json.dumps(previous), encoding="utf-8")
            (root / "decoder").mkdir()
            (root / "decoder" / "dump1090-dualsky.exe").touch()
            (root / "data").mkdir()
            (root / "data" / "history.sqlite3").write_bytes(b"unchanged")
            activate(config)
            actual = json.loads(config.read_text(encoding="utf-8"))
            self.assertEqual(actual, {**previous, "decoder_exe":"decoder/dump1090-dualsky.exe"})
            backups = list(root.glob("config.before-decoder-*.json"))
            self.assertEqual(len(backups), 1)
            self.assertEqual(json.loads(backups[0].read_text()), previous)
            self.assertEqual((root / "data" / "history.sqlite3").read_bytes(), b"unchanged")
            activate(config)
            self.assertEqual(len(list(root.glob("config.before-decoder-*.json"))), 1)

    def test_custom_decoder_untouched(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "config.json"
            original = b'{"decoder_exe":"my/custom.exe"}'
            path.write_bytes(original)
            activate(path)
            self.assertEqual(path.read_bytes(), original)

    def test_missing_executable_leaves_config_untouched(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "config.json"
            original = b'{"decoder_exe":"decoder/dump1090.exe"}'
            path.write_bytes(original)
            with self.assertRaises(FileNotFoundError):
                activate(path)
            self.assertEqual(path.read_bytes(), original)

if __name__ == "__main__":
    unittest.main()
