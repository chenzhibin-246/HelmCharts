"""Offline transport tests. Run with python -m unittest discover -s scripts/helm-sync."""

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.request import Request

import upstream


class UpstreamTests(unittest.TestCase):
    def setUp(self):
        self.source = {"type": "helm", "repository": "https://charts.example/a", "chart": "x"}
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / "x.tgz"
        self.digest = hashlib.sha256(b"chart").hexdigest()

    @patch("upstream._read")
    def test_index(self, read):
        index = {"entries": {"x": [{"version": "v1.0.0", "urls": ["charts/x.tgz"],
                                    "digest": self.digest}]}}
        read.side_effect = [json.dumps(index).encode(), b"chart", b"wrong"]
        meta = upstream.versions(self.source)["v1.0.0"]
        self.assertEqual(upstream.fetch(self.source, meta, self.path), self.digest)
        read.assert_called_with("https://charts.example/a/charts/x.tgz", None)
        with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
            upstream.fetch(self.source, meta, self.path)
        self.assertEqual(self.path.read_bytes(), b"chart")

    @patch("upstream._read")
    def test_public_harbor(self, read):
        upstream._harbor.cache_clear()
        self.addCleanup(upstream._harbor.cache_clear)
        src = dict(type="oci", repository="oci://pubrepo.guance.com/guancedb", chart="guancedb")
        content = "application/vnd.cncf.helm.chart.content.v1.tar+gzip"
        manifest = {"config": {"mediaType": "application/vnd.cncf.helm.config.v1+json"},
                    "layers": [{"mediaType": content, "digest": "sha256:" + self.digest}]}
        raw = json.dumps(manifest).encode()
        index = [{"type": "CHART", "tags": [{"name": "1.0.0"}],
                  "digest": "sha256:" + hashlib.sha256(raw).hexdigest()}]
        read.side_effect = [json.dumps(index).encode(), b'{"token":"anonymous"}', raw, b"chart"]
        meta = upstream.versions(src)["1.0.0"]
        self.assertEqual(upstream.fetch(src, meta, self.path), self.digest)
        self.assertEqual(self.path.read_bytes(), b"chart")

        read.side_effect = [raw + b" "]
        with self.assertRaisesRegex(ValueError, "Manifest differs"):
            upstream.fetch(src, meta, self.path)

    def test_redirect(self):
        req = Request("https://registry.example/x")
        req.add_unredirected_header("Authorization", "Bearer example")
        redirect = upstream._Redirect().redirect_request
        redirected = redirect(req, None, 302, "Found", {}, "https://cdn.example/blob")
        self.assertFalse(redirected.has_header("Authorization"))
        with self.assertRaises(ValueError):
            redirect(req, None, 302, "Found", {}, "http://cdn.example/blob")
