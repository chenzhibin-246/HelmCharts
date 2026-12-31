"""Regression tests for the standalone manifests and the existing-volume path."""
import base64
import contextlib
import io
import json
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml

import backfill

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


class Manifests(unittest.TestCase):
    def setUp(self):
        self.docs = {}
        for prefix, db in [("0", "mysql"), ("2", "postgresql")]:
            raw = (ROOT / "yaml" / f"{prefix}_{db}-statefulset.yaml").read_text(encoding="utf-8")
            self.docs[db] = list(yaml.safe_load_all(raw))

    def test_credentials(self):
        for db, docs in self.docs.items():
            with self.subTest(engine=db):
                self.assertEqual([obj["metadata"]["namespace"] for obj in docs], ["middleware"] * 6)
                secrets = {s["metadata"]["name"]: s for s in docs if s["kind"] == "Secret"}
                name, key = backfill.SECRET[db]
                self.assertEqual(set(secrets), {db + "-auth", name})
                self.assertTrue(secrets[name]["stringData"][key].startswith("CHANGE_ME_"))
                for secret in secrets.values():
                    self.assertEqual(secret["metadata"]["labels"]["app.kubernetes.io/component"], "credentials")
                if db == "mysql":
                    self.assertEqual(secrets[name]["stringData"]["metadataMySQLUsername"], "guance_meta")

    def test_executable_hooks_and_exact_sources(self):
        for db, docs in self.docs.items():
            with self.subTest(engine=db):
                config = next(o for o in docs if o["kind"] == "ConfigMap")
                data = config["data"]
                pod = docs[-1]["spec"]["template"]["spec"]
                init, main = pod["initContainers"][0], pod["containers"][0]
                self.assertEqual(init["image"], main["image"])
                self.assertNotIn("data", [m["name"] for m in init["volumeMounts"]])
                self.assertIn("CHANGE_ME", init["args"][0])
                self.assertTrue(pod["securityContext"]["runAsNonRoot"])
                self.assertFalse(pod["automountServiceAccountToken"])
                hook, source = "20-guancedb.sh", f"init-{db}.sh"
                self.assertEqual(data[source].encode(), (HERE / source).read_bytes())
                self.assertIn("exec bash /opt/guancedb/" + source, data[hook])
                self.assertIn(backfill.OPTIONS[db], data[hook])
                cm = next(v["configMap"] for v in pod["volumes"] if v["name"] == "config")
                self.assertEqual(cm["name"], config["metadata"]["name"])
                files = {item["path"]: item for item in cm["items"]}
                self.assertEqual(files[hook]["mode"], 0o555)
                mounts = {m["mountPath"]: m for m in main["volumeMounts"] if m["name"] == "config"}
                for path in ("/docker-entrypoint-initdb.d/" + hook, "/opt/guancedb/" + source):
                    self.assertTrue(mounts[path]["readOnly"])
                    key = files[mounts[path]["subPath"]]["key"]
                    self.assertEqual(key, Path(path).name)
                    subprocess.run(["bash", "-n"], input=data[key].encode(), check=True)
                if db == "postgresql":
                    self.assertIn("/docker-entrypoint-initdb.d/10-app.sql", mounts)
                self.assertIn("guance_meta" if db == "mysql" else "scopedb_meta",
                              main["readinessProbe"]["exec"]["command"][-1])

    def test_literal_mysql_schema_name(self):
        sql = (HERE / "init-mysql.sh").read_text(encoding="utf-8")
        self.assertIn(r"ON `guance\_meta`.*", sql)


class ExistingVolume(unittest.TestCase):
    def test_conflicts_block_all_writes(self):
        with patch.object(sys, "argv", ["backfill.py", "-n", "test", "--apply"]), \
                patch.object(backfill, "counts", side_effect=[["0", "0"], ["0", "1"]]), \
                patch.object(backfill, "password_from_secret", return_value=None), \
                patch.object(backfill, "initialize") as init:
            with self.assertRaisesRegex(RuntimeError, "conflicting"):
                backfill.main()
            init.assert_not_called()

    def test_preexisting_account_requires_matching_secret(self):
        for state in (["1", "1"], ["1", "0"], ["2", "1"]):
            with self.subTest(state=state), patch.object(backfill, "counts", return_value=state), \
                    patch.object(backfill, "password_from_secret", return_value=None):
                with self.assertRaises(RuntimeError):
                    backfill.inspect("test", "mysql")

    def test_dry_run_and_rerun_never_write(self):
        for flags, state in [([], "missing"), (["--apply"], "verified")]:
            with patch.object(sys, "argv", ["backfill.py", "-n", "test"] + flags), \
                    patch.object(backfill, "inspect", return_value=(state, None)), \
                    patch.object(backfill, "initialize") as init, contextlib.redirect_stdout(io.StringIO()):
                backfill.main()
                init.assert_not_called()

    def test_bad_secret_rejected(self):
        for value in (b"", b"CHANGE_ME_SCOPEDB", b"a\nb", b"a\rb", b"a\x00b"):
            obj = {"data": {"SCOPEDB_DB_PASSWORD": base64.b64encode(value).decode()}}
            with patch.object(backfill, "kubectl", return_value=json.dumps(obj)):
                with self.assertRaises(RuntimeError):
                    backfill.password_from_secret("test", "postgresql")

    def test_password_never_in_exec_arguments(self):
        password = b"example'\\$!%#"
        for db in backfill.SECRET:
            with patch.object(backfill, "counts", return_value=["0", "0"]), \
                    patch.object(backfill, "password_from_secret", return_value=password), \
                    patch.object(backfill, "inspect", return_value=("verified", password)), \
                    patch.object(backfill, "kubectl", return_value="") as kubectl:
                backfill.initialize("test", db, password)
                args, kwargs = kubectl.call_args
                self.assertNotIn(password.decode(), " ".join(args))
                self.assertEqual(kwargs["data"], password + b"\n" + (HERE / f"init-{db}.sh").read_bytes())


if __name__ == "__main__":
    unittest.main()
