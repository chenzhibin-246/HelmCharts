"""Three-way merge of one chart. A conflict discards the entire chart candidate."""

import json
import re
import subprocess
import tempfile
from pathlib import Path

import yaml

PREFIX = "helmcharts.guance/upstream-"


class Conflict(Exception):
    """Only include paths and reason codes, never file contents."""


def text_merge(base, ours, theirs):
    if any(b"\0" in part for part in (base, ours, theirs)):
        raise Conflict("二进制文件双方修改")
    with tempfile.TemporaryDirectory() as d:
        paths = [Path(d) / key for key in ("ours", "base", "theirs")]
        for path, data in zip(paths, (ours, base, theirs)):
            path.write_bytes(data)
        result = subprocess.run(["git", "merge-file", "-p", "--diff3", *paths],
                                capture_output=True, timeout=30)
        if result.returncode:
            raise Conflict("同一位置双方修改")
        return result.stdout


def merge_yaml(base, ours, theirs, *, version=None):
    """Apply disjoint scalar edits to the original text, keeping comments and order.

    For a customized file, structural changes (including lists) require review.
    Only the declared version convention is normalized before comparison.
    """
    local = ours.decode()
    old, current, new = (yaml.safe_load(v) for v in (base, ours, theirs))
    if version:
        old["version"], new["version"] = current["version"], version
    edits = []

    def visit(a, b, c, node, keys):
        if a == c or b == c:
            return
        reason = ".".join(map(str, keys)) or "YAML"
        if all(isinstance(x, dict) for x in (a, b, c)):
            fields = {k.value: v for k, v in node.value if isinstance(k, yaml.ScalarNode)}
            if len(fields) != len(node.value) or fields.keys() != b.keys():
                raise Conflict(f"{reason} 存在重复键、合并键或特殊键")
            for key in a.keys() | c.keys():
                if key not in a or key not in c:
                    raise Conflict(f"{reason}.{key} 结构变化")
                if a[key] == c[key]:
                    continue
                if key not in b:
                    raise Conflict(f"{reason}.{key} 本地删除且官方修改")
                visit(a[key], b[key], c[key], fields[key], keys + [key])
            return
        if b != a or type(b) is not type(a):
            raise Conflict(f"{reason} 双方修改")
        if not isinstance(node, yaml.ScalarNode) or not isinstance(c, (str, int, bool, float)):
            raise Conflict(f"{reason} 结构变化")
        start, end = node.start_mark.index, node.end_mark.index
        literal = json.dumps(c, ensure_ascii=False, allow_nan=False)
        if isinstance(c, str) and not node.style and re.fullmatch(r"[\w./+:-]+", c) and yaml.safe_load(c) == c:
            literal = c
        if node.style in ("|", ">") or "\n" in local[start:end] or local[start:end].startswith("&"):
            raise Conflict(f"{reason} 多行值或锚点")
        edits.append((start, end, literal, keys))

    visit(old, current, new, yaml.compose(local, Loader=yaml.SafeLoader), [])
    for start, end, literal, keys in sorted(edits, reverse=True):
        local = local[:start] + literal + local[end:]
        obj = current
        for key in keys[:-1]:
            obj = obj[key]
        obj[keys[-1]] = json.loads(literal) if literal.startswith('"') else yaml.safe_load(literal)
    if yaml.safe_load(local) != current:
        raise Conflict("合并结果与预期字段不一致")
    return local.encode()


def chart_metadata(base, ours, theirs, old_tag, tag, digest, manifest):
    current = yaml.safe_load(ours)
    # Keep the local Helm 4 version style and any existing downstream suffix.
    suffix = str(current["version"]).removeprefix(old_tag.lstrip("v"))
    if not re.fullmatch(r"(\+helmcharts\.\d+|-helm4\.\d+)?", suffix):
        raise Conflict("本地版本与定制基准不一致")
    version = tag.lstrip("v") + suffix
    content = merge_yaml(base, ours, theirs, version=version).decode()
    fields = {PREFIX + "version": tag, PREFIX + "sha256": digest}
    if manifest:
        fields[PREFIX + "oci-digest"] = manifest
    if "annotations" not in current:
        content = content.rstrip("\n") + "\nannotations:\n"
    for key, value in fields.items():
        if key in current.get("annotations", {}):
            content, n = re.subn(r"(?m)^(  " + re.escape(key) + r":[ \t]*)[^#\n]*",
                                 lambda m: m[1] + json.dumps(value) + (" " if "#" in content[m.end():m.end()+1] else ""),
                                 content)
        else:
            content, n = re.subn(r"(?m)^annotations:[ \t]*$",
                                 lambda m: m[0] + f"\n  {key}: " + json.dumps(value), content)
        if n != 1:
            raise Conflict("上游注解格式需人工处理")
    meta = yaml.safe_load(content)
    if meta["version"] != version or not fields.items() <= meta["annotations"].items():
        raise Conflict("版本或摘要标记不一致")
    return content.encode()


def update_references(name, result, local, old_tag, tag, old_digest, digest):
    # Only update known provenance lines. Never rewrite user overrides or examples.
    if name == "launcher":
        path = "README.md"
        prefixes = ("基于[官方 Launcher Chart ",)
    elif name == "datakit-operator":
        path = "README.zh-CN.md"
        prefixes = ("- 为兼容 Helm 4 严格校验", "- 本目录以[官方 Helm ")
    else:
        return
    if not result.get(path) or result[path] != local.get(path):
        return
    before = yaml.safe_load(local["Chart.yaml"])
    after = yaml.safe_load(result["Chart.yaml"])
    replacements = [(old_tag, tag), (old_tag.lstrip("v"), tag.lstrip("v")),
                    (str(before["appVersion"]), str(after["appVersion"])), (old_digest, digest)]
    lines = result[path].decode().splitlines(keepends=True)
    for i, line in enumerate(lines):
        if line.startswith(prefixes):
            for old, new in replacements:
                if old:
                    line = line.replace(old, new)
            lines[i] = line
    result[path] = "".join(lines).encode()


def merge(name, base, local, new, old_tag, tag, old_digest, digest, manifest=None):
    result = dict(local)
    conflicts = []
    for path in sorted(base.keys() | new.keys()):
        a, b, c = base.get(path), local.get(path), new.get(path)
        try:
            if path == "Chart.yaml":
                result[path] = chart_metadata(a, b, c, old_tag, tag, digest, manifest)
            elif a == c or b == c:
                continue
            elif (path.startswith(("secrets/", "examples/", "values-")) or
                  path.endswith(".sops.yaml")):
                raise Conflict("受保护的附加配置")
            elif a == b:
                if c is None:
                    result.pop(path)
                else:
                    result[path] = c
            elif a is None:
                raise Conflict("双方新增同名文件")
            elif b is None or c is None:
                raise Conflict("一方删除且另一方修改")
            elif path == "values.yaml":
                result[path] = merge_yaml(a, b, c)
            else:
                result[path] = text_merge(a, b, c)
        except Conflict as error:
            conflicts.append(f"{path} ({error})")
    if conflicts:
        raise Conflict("、".join(conflicts))
    update_references(name, result, local, old_tag, tag, old_digest, digest)
    return result
