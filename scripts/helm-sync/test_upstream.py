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
    def test_repeated_release_keeps_only_matching_url_digests(self, read):
        entries = [{"version": "1.2.0", "urls": [path], "digest": digest}
                   for path, digest in [("x.tgz", "0" * 64), ("other.tgz", "1" * 64),
                                        ("x.tgz", self.digest)]]
        read.side_effect = [json.dumps({"entries": {"x": entries}}).encode(), b"chart", b"wrong"]
        meta = upstream.versions(self.source)["1.2.0"]
        self.assertEqual(meta["digests"], {"0" * 64, self.digest})
        self.assertEqual(upstream.fetch(self.source, meta, self.path), self.digest)
        with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
            upstream.fetch(self.source, meta, self.path)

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

    @patch("upstream._read", side_effect=RuntimeError("Unavailable"))
    @patch("upstream.subprocess.run")
    def test_helm_fallback(self, run, read):
        src = dict(type="oci", repository="oci://pubrepo.guance.com/guancedb", chart="guancedb")

        def pull(args, **kwargs):
            (Path(args[-1]) / "guancedb-1.3.0.tgz").write_bytes(b"chart")
            return upstream.subprocess.CompletedProcess(args, 0, "", "Digest: sha256:" + "1" * 64)

        run.side_effect = pull
        meta = upstream.versions(src)["1.3.0"]
        self.assertEqual(meta["manifest"], "sha256:" + "1" * 64)
        self.assertEqual(upstream.fetch(src, meta, self.path), self.digest)

    @patch("upstream._read")
    def test_public_harbor_api_falls_back_to_oci_tags(self, read):
        upstream._harbor.cache_clear()
        self.addCleanup(upstream._harbor.cache_clear)
        src = dict(type="oci", repository="oci://pubrepo.guance.com/guancedb", chart="guancedb")
        manifest = {
            "config": {"mediaType": "application/vnd.cncf.helm.config.v1+json"},
            "layers": [],
        }
        raw = json.dumps(manifest).encode()
        read.side_effect = [
            RuntimeError("pubrepo.guance.com /api... HTTP 404"),
            RuntimeError("pubrepo.jiagouyun.com /api... HTTP 404"),
            json.dumps({"token": "anonymous"}).encode(),
            json.dumps({"tags": ["1.3.0", "latest"]}).encode(),
            raw,
        ]
        meta = upstream.versions(src)["1.3.0"]
        self.assertEqual(meta["manifest"], "sha256:" + hashlib.sha256(raw).hexdigest())

    def test_redirect(self):
        req = Request("https://registry.example/x")
        req.add_unredirected_header("Authorization", "Bearer example")
        redirect = upstream._Redirect().redirect_request
        redirected = redirect(req, None, 302, "Found", {}, "https://cdn.example/blob")
        self.assertFalse(redirected.has_header("Authorization"))
        with self.assertRaises(ValueError):
            redirect(req, None, 302, "Found", {}, "http://cdn.example/blob")
