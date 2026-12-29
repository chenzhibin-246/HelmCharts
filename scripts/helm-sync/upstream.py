"""Read public HTTPS Helm repositories and Guance's public Harbor registry."""

import hashlib
import json
import re
import time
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
    request = Request(_https(url), headers={"User-Agent": "HelmCharts/1.0", "Accept": accept})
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
                raise RuntimeError(f"{urlsplit(url).hostname} HTTP {error.code}") from None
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
        root, token = _harbor(repo, name)
        tags = json.loads(_read(root + "tags/list", token))["tags"]
        return {tag: {"version": tag} for tag in tags}
    if source["type"] != "helm":
        raise ValueError("Unknown upstream type")
    index = yaml.safe_load(_read(repo + "/index.yaml"))
    return {
        str(item["version"]): item for item in index["entries"][name]
        if not item.get("deprecated")
    }


def fetch(source: dict, meta: dict, dest: Path) -> str:
    """Verify the chart content digest before writing any package to disk."""
    repo = source["repository"].rstrip("/")
    token = None
    if source["type"] == "oci":
        root, token = _harbor(repo, source["chart"])
        url = root + "manifests/" + quote(meta["version"], safe="")
        manifest = json.loads(_read(url, token, "application/vnd.oci.image.manifest.v1+json"))
        if manifest["config"]["mediaType"] != "application/vnd.cncf.helm.config.v1+json":
            raise ValueError("Unexpected OCI chart config")
        layer, = [item for item in manifest["layers"] if
                  item["mediaType"] == "application/vnd.cncf.helm.chart.content.v1.tar+gzip"]
        digest = layer["digest"]
        url = root + "blobs/" + digest
    elif source["type"] == "helm":
        digest = meta["digest"]
        url = urljoin(repo + "/", meta["urls"][0])
    else:
        raise ValueError("Unknown upstream type")
    expected = digest.removeprefix("sha256:").lower()
    if not re.fullmatch("[0-9a-f]{64}", expected):
        raise ValueError("Missing or invalid chart SHA-256")
    content = _read(url, token)
    if hashlib.sha256(content).hexdigest() != expected:
        raise ValueError("Chart SHA-256 mismatch")
    dest.write_bytes(content)
    return expected
