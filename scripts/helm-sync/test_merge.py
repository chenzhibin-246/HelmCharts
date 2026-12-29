"""Offline regression tests for protected customizations and independent reviews."""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml

import sync
from merge_chart import Conflict, PREFIX, merge, merge_yaml, text_merge


class MergeTests(unittest.TestCase):
    def test_custom_image_policy_and_comments_survive(self):
        old = b'image:\n  repository: "official/1"\n  tag: ""\n'
        ours = b'image:\n  repository: official/1  # keep\n  tag: pinned\nstorage: nfs\n'
        new = old.replace(b"official/1", b"official/2")
        self.assertEqual(merge_yaml(old, ours, new), ours.replace(b"official/1", b"official/2"))
        with self.assertRaises(Conflict):
            merge_yaml(old, ours.replace(b"official/1", b"custom"), new)

    def test_non_overlapping_text_edits(self):
        base = b"one\nA\nB\nC\ntwo\n"
        ours = base.replace(b"one", b"1")
        self.assertEqual(text_merge(base, ours, base.replace(b"two", b"2")), ours.replace(b"two", b"2"))
        with self.assertRaises(Conflict):
            text_merge(base, ours, base.replace(b"one", b"3"))

    def test_add_delete_and_collision(self):
        def apply(a, b, c):
            return merge("rustfs", a, b, c, "1.0.0", "1.1.0", "a"*64, "b"*64)

        a = {"old": b"1", "kept": b"same"}
        b = dict(a, local=b"mine", kept=b"custom")
        c = {"kept": b"same", "new": b"added"}
        self.assertEqual(apply(a, b, c), {"kept": b"custom", "new": b"added", "local": b"mine"})
        for incoming in [dict(c, local=b"different"), dict(c, **{"secrets/k": b"test"}), {}]:
            with self.assertRaises(Conflict):
                apply(a, b, incoming)
        with self.assertRaises(Conflict):
            apply(a, dict(b, old=b"changed"), c)
        with self.assertRaises(Conflict):
            apply(a, {}, dict(c, kept=b"changed"))

    def test_custom_version_and_pinned_source(self):
        old = {"Chart.yaml": b"name: launcher\nappVersion: old\nversion: 1.0.0\n"}
        new = {"Chart.yaml": b"name: launcher\nappVersion: new\nversion: 1.1.0\n"}
        local = {"Chart.yaml": old["Chart.yaml"].replace(b"1.0.0", b"1.0.0+helmcharts.3")}
        result = merge("launcher", old, local, new, "1.0.0", "1.1.0", "a"*64, "b"*64)
        chart = yaml.safe_load(result["Chart.yaml"])
        self.assertEqual(chart["version"], "1.1.0+helmcharts.3")
        self.assertEqual(chart["annotations"][PREFIX + "sha256"], "b"*64)
        with self.assertRaises(Conflict):
            merge("launcher", old, local, new, "1.0.1", "1.1.0", "a"*64, "b"*64)

    def test_conflict_is_atomic_and_does_not_stage_a_partial_chart(self):
        with tempfile.TemporaryDirectory() as tmp, patch("sync.baseline") as prior:
            root = Path(tmp)
            chart = root / "charts/rustfs"
            chart.mkdir(parents=True)
            original = b"name: rustfs\nversion: 1.0.0\n"
            (chart / "Chart.yaml").write_bytes(original)
            (chart / "values.yaml").write_bytes(b"image: private\n")
            prior.return_value = {"Chart.yaml": original, "values.yaml": b"image: old\n"}
            data = ({"version": "1.1.0", "sha256": "b"*64},
                    {"Chart.yaml": original.replace(b"1.0.0", b"1.1.0"),
                     "values.yaml": b"image: new\n", "new": b"file"}, {})
            src = {"chart": "rustfs", "baseline": "1.0.0", "baseline_sha256": "a"*64}
            with patch.object(sync, "ROOT", root), self.assertRaisesRegex(Conflict, "values.yaml"):
                sync.upgrade(src, data, root/"work", root/"out", [])
            self.assertFalse((root/"out/charts/rustfs").exists())
            self.assertEqual((chart/"Chart.yaml").read_bytes(), original)

    def test_no_change_after_both_reviews(self):
        src = {"chart": "rustfs", "baseline": "1.0.0", "baseline_sha256": "a"*64}
        meta = {"version": "1.1.0", "sha256": "b"*64}
        with tempfile.TemporaryDirectory() as tmp, patch("sync.validate", return_value=set()):
            root = Path(tmp)
            chart = root / "charts/rustfs"
            chart.mkdir(parents=True)
            ann = {PREFIX+"version": "1.1.0", PREFIX+"sha256": "b"*64}
            (chart/"Chart.yaml").write_text(json.dumps({"version":"1.1.0", "annotations":ann}))
            with patch.object(sync, "ROOT", root):
                sync.upgrade(src, (meta, {}, {}), root/"work", root/"out", [])
                self.assertFalse((root/"out").exists())
                with self.assertRaises(Conflict):
                    sync.upgrade(src, (dict(meta, sha256="c"*64), {}, {}), root/"work", root/"out", [])

    def test_bad_baseline_rejected(self):
        with tempfile.TemporaryDirectory() as tmp, patch("sync.ROOT", Path(tmp)):
            source = {"chart": "rustfs"}
            package = Path(tmp)/"upstream/rustfs/rustfs-1.0.0.tgz"
            package.parent.mkdir(parents=True)
            package.write_bytes(b"tamper")
            with self.assertRaises(Conflict):
                sync.baseline(source, "1.0.0", hashlib.sha256(b"old").hexdigest(), {}, Path(tmp))
