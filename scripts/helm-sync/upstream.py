"""Read public HTTPS Helm repositories and Guance's public Harbor registry."""

import hashlib
import json
import re
import time
import subprocess
import tempfile
from functools import lru_cache
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote, urlencode, urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

import yaml


def _https(url):
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or parts.username is not None:
        raise ValueError("A public HTTPS URL is required")
    return url


class _Redirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return super().redirect_request(req, fp, code, msg, headers, _https(newurl))


def _read(url, token=None, accept="*/*"):
    # Do not use stale registry challenges, anonymous tokens or cached chart indexes.
    if urlsplit(url).hostname in ("pubrepo.guance.com", "pubrepo.jiagouyun.com"):
        url += ("&" if "?" in url else "?") + "sync=" + str(time.time_ns())
    request = Request(_https(url), headers={"User-Agent": "HelmCharts/1.0", "Accept": accept,
                                           "Cache-Control": "no-cache"})
    if token:
        # urllib must never forward the bearer token to a blob storage redirect.
        request.add_unredirected_header("Authorization", "Bearer " + token)
    limit = 32 * 1024 * 1024
    for attempt in range(3):
        try:
            with build_opener(_Redirect).open(request, timeout=20) as response:
                data = response.read(limit + 1)
                if len(data) > limit:
                    raise ValueError("Upstream response exceeds 32 MiB")
                return data
        except HTTPError as error:
            if error.code not in (408, 429, 500, 502, 503, 504) or attempt == 2:
                raise RuntimeError(f"{urlsplit(url).hostname} {urlsplit(url).path} HTTP {error.code}") from None
        except (OSError, HTTPException):
            if attempt == 2:
                raise RuntimeError(f"{urlsplit(url).hostname} download failed") from None
        time.sleep(2**attempt)


@lru_cache(maxsize=8)
def _harbor(repository, chart):
    # Both Guance registry names advertise this anonymous Harbor token endpoint.
    registry = urlsplit(repository)
    if registry.scheme != "oci" or registry.netloc not in (
        "pubrepo.guance.com", "pubrepo.jiagouyun.com"
    ):
        raise ValueError("Unsupported public Harbor registry")
    name = registry.path.strip("/") + "/" + chart
    query = urlencode({"service": "harbor-registry", "scope": f"repository:{name}:pull"})
    auth = json.loads(_read("https://pubrepo.jiagouyun.com/service/token?" + query))
    return f"https://{registry.netloc}/v2/{name}/", auth["token"]


def versions(source: dict) -> dict:
    """Return the published chart versions, preserving any leading v."""
    repo, name = source["repository"].rstrip("/"), source["chart"]
    if source["type"] == "oci":
        # Harbor exposes chart metadata separately from its authenticated blob API.
        if repo != "oci://pubrepo.guance.com/guancedb" or name != "guancedb":
            raise ValueError("Unsupported OCI source")
        url = "https://pubrepo.guance.com/api/v2.0/projects/guancedb/repositories/guancedb/artifacts"
        result = {}
        for page in range(1, 101):
            items = json.loads(_read(f"{url}?page={page}&page_size=100&with_tag=true"))
            for item in items:
                if item.get("type") != "CHART":
                    continue
                for tag in item.get("tags") or []:
                    version = tag["name"]
                    result[version] = {"version": version, "manifest": item["digest"]}
            if len(items) < 100:
                return result
        raise RuntimeError("Harbor pagination limit exceeded")
    if source["type"] != "helm":
        raise ValueError("Unknown upstream type")
    index = yaml.safe_load(_read(repo + "/index.yaml"))
    return {
        str(item["version"]): item for item in index["entries"][name]
        if not item.get("deprecated")
    }


def _pull_oci(source, meta):
    expected = meta["manifest"]
    if not re.fullmatch("sha256:[0-9a-f]{64}", expected):
        raise ValueError("Invalid Harbor manifest digest")
    # Try both public registry names. Fallback only for network or auth errors.
    name = source["chart"]
    repo = source["repository"]
    last_error = None
    for registry in (repo, repo.replace("pubrepo.guance.com", "pubrepo.jiagouyun.com")):
        try:
            root, token = _harbor(registry, name)
            url = root + "manifests/" + quote(meta["version"], safe="")
            raw = _read(url, token, "application/vnd.oci.image.manifest.v1+json")
            if "sha256:" + hashlib.sha256(raw).hexdigest() != expected:
                raise ValueError("Manifest differs from the Harbor digest")
            manifest = json.loads(raw)
            if manifest["config"]["mediaType"] != "application/vnd.cncf.helm.config.v1+json":
                raise ValueError("Unexpected OCI chart config")
            layer, = [item for item in manifest["layers"] if
                      item["mediaType"] == "application/vnd.cncf.helm.chart.content.v1.tar+gzip"]
            digest = layer["digest"]
            if not re.fullmatch("sha256:[0-9a-f]{64}", digest):
                raise ValueError("Invalid layer digest")
            return _read(root + "blobs/" + digest, token), digest
        except RuntimeError as error:
            last_error = error
    # Helm negotiates a fresh registry challenge and verifies layer hashes itself.
    with tempfile.TemporaryDirectory() as tmp:
        run = subprocess.run(["helm", "pull", f"{repo}/{name}", "--version", meta["version"],
                              "--destination", tmp], capture_output=True, text=True, timeout=90)
        if run.returncode:
            raise last_error
        if expected not in (run.stdout + run.stderr).split():
            raise ValueError("Helm pull did not confirm the Harbor manifest digest")
        package, = Path(tmp).glob("*.tgz")
        content = package.read_bytes()
        return content, hashlib.sha256(content).hexdigest()


def fetch(source: dict, meta: dict, dest: Path) -> str:
    """Verify the chart content digest before writing any package to disk."""
    repo = source["repository"].rstrip("/")
    if source["type"] == "oci":
        content, digest = _pull_oci(source, meta)
    elif source["type"] == "helm":
        digest = meta["digest"]
        url = urljoin(repo + "/", meta["urls"][0])
        if urlsplit(url).hostname not in {urlsplit(repo).hostname, "pubrepo.jiagouyun.com"}:
            raise ValueError("Unexpected chart download host")
        content = _read(url, None)
    else:
        raise ValueError("Unknown upstream type")
    expected = digest.removeprefix("sha256:").lower()
    if not re.fullmatch("[0-9a-f]{64}", expected):
        raise ValueError("Missing or invalid chart SHA-256")
    if hashlib.sha256(content).hexdigest() != expected:
        raise ValueError("Chart SHA-256 mismatch")
    dest.write_bytes(content)
    return expected
