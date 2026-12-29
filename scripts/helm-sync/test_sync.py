import io
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import sync


class SyncTests(unittest.TestCase):
    def test_stable_and_major_boundary(self):
        versions = ["v1.2.9", "v1.10.0", "v1.11.0-rc.1", "v2.0.0", "latest"]
        self.assertEqual(sync.select(versions, "v1.2.9"), ("v1.10.0", "v2.0.0"))
        with self.assertRaises(ValueError):
            sync.select(versions, "v1.11.0")

    def test_no_checkout_output(self):
        with patch("sys.argv", ["sync", "--output", str(sync.ROOT / "charts")]):
            with self.assertRaises(SystemExit), patch("sys.stderr", io.StringIO()):
                sync.main()

    def test_only_requested_names(self):
        expected = {"guancedb", "datakit-operator", "launcher", "rustfs"}
        self.assertEqual(set(sync.CHARTS), expected)
        config = sync.yaml.safe_load((sync.ROOT / "config/chart-sources.yaml").read_bytes())
        self.assertEqual(set(config), expected)

    def test_archive(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "example.tgz"
            files = {"Chart.yaml": b"name: launcher\nversion: 1.0.0\n", "values.yaml": b"{}"}

            def pack():
                with tarfile.open(path, "w:gz") as archive:
                    for name, data in files.items():
                        item = tarfile.TarInfo("launcher/" + name)
                        item.size = len(data)
                        archive.addfile(item, io.BytesIO(data))

            pack()
            self.assertEqual(set(sync.inventory(path, "launcher", "1.0.0")), set(files))
            with self.assertRaises(ValueError):
                sync.inventory(path, "launcher", "2.0.0")
            with self.assertRaises(ValueError):
                sync.inventory(path, "rustfs", "1.0.0")
            files["../../charts/launcher/values.yaml"] = b"unsafe"
            pack()
            with self.assertRaises(ValueError):
                sync.inventory(path, "launcher", "1.0.0")
