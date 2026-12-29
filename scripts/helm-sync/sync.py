"""Produce verified upstream snapshots and a review report outside the checkout."""

import argparse
import hashlib
import json
import re
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

import yaml

import upstream
from merge_chart import Conflict, PREFIX, merge

ROOT = Path(__file__).resolve().parents[2]
CHARTS = ("guancedb", "datakit-operator", "launcher", "rustfs")
STABLE = re.compile(r"v?([0-9]+)\.([0-9]+)\.([0-9]+)")


def number(tag):
    match = STABLE.fullmatch(tag)
    if not match:
        raise ValueError("Invalid stable chart version")
    return tuple(map(int, match.groups()))


def select(available, current):
    stable = [tag for tag in available if STABLE.fullmatch(tag)]
    same_major = [tag for tag in stable if number(tag)[0] == number(current)[0]]
    if not same_major:
        raise ValueError("No stable version in the current major line")
    candidate = max(same_major, key=number)
    if number(candidate) < number(current):
        raise ValueError("Upstream is older than the tracked version, refusing downgrade")
    return candidate, max(stable, key=number)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def inventory(path, name, tag):
    """Validate every path and type before writing a single file in staging."""
    files = {}
    total = 0
    with tarfile.open(path, "r:gz") as archive:
        for entry in archive:
            total += entry.size
            if total > 64 * 1024 * 1024 or len(files) > 4096:
                raise ValueError("Chart exceeds scan limit")
            if entry.isdir():
                continue
            prefix, _, relative = entry.name.partition("/")
            if (not entry.isfile() or prefix != name or not relative
                    or any(not re.fullmatch(r"[A-Za-z0-9_.+-]+", s) or s.endswith(".")
                           or s.lower() in (".git", ".gitattributes", ".gitmodules") for s in relative.split("/"))
                    or "\\" in relative):
                raise ValueError("Unexpected chart member")
            data = archive.extractfile(entry).read()
            # GuanceDB ships identical copies of some vendored ScopeDB files.
            if files.setdefault(relative, data) != data:
                raise ValueError("Conflicting duplicate chart members")
            if relative == "Chart.yaml":
                meta = yaml.safe_load(data)
                if meta["name"] != name or number(str(meta["version"])) != number(tag):
                    raise ValueError("Chart name/version differs from the release")
    if "Chart.yaml" not in files or "values.yaml" not in files:
        raise ValueError("Incomplete chart archive")
    return files


def difference(title, before, after):
    changes = []
    for path in sorted(before.keys() | after.keys()):
        if before.get(path) != after.get(path):
            kind = "+" if path not in before else "-" if path not in after else "~"
            safe = re.sub(r"[^a-zA-Z0-9_./-]", "_", path)[:140]
            changes.append(f"{kind} {safe}")
    if not changes:
        return [f"- {title}，无文件差异"]
    return ["", f"<details><summary>{title}，共 {len(changes)} 个文件</summary>", "",
            "~~~text", *changes, "~~~", "", "</details>", ""]


def validate(name, chart, label, values):
    flags = []
    if name == "rustfs":
        flags = ["--set-string", "secret.existingSecret=render-test-only"]
    warnings = set()
    for profile, files in values.items():
        args = [str(chart), *(arg for f in files for arg in ("-f", str(f))), *flags]
        for action in (["lint"], ["template", name]):
            lint = action[0] == "lint"
            run = subprocess.run(["helm", *action, *args], timeout=60,
                                 stdout=subprocess.PIPE if lint else subprocess.DEVNULL,
                                 stderr=subprocess.PIPE, text=True)
            # Never log rendered manifests, inline credentials or arbitrary template messages.
            if run.returncode:
                raise ValueError(f"{label} {profile} helm {action[0]} failed")
            if lint and "[WARNING]" in run.stdout:
                reason = "版本号不符合 SemVerV2 格式" if "not a valid SemVerV2" in run.stdout else "请人工复核"
                warnings.add(f"{label} lint 警告，{reason}")
    return warnings


def read_tree(directory):
    result = {}
    for path in directory.rglob("*"):
        if path.is_symlink():
            raise ValueError("Symlink in chart directory")
        if path.is_file():
            result[path.relative_to(directory).as_posix()] = path.read_bytes()
    return result


def write_tree(directory, files):
    directory.mkdir(parents=True)
    for path, data in files.items():
        file = directory / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(data)


def baseline(source, tag, digest, available, work):
    """Resolve only the exact pinned bytes, even if the upstream PR merged first."""
    name = source["chart"]
    number(tag)
    if not digest or not re.fullmatch("[a-f0-9]{64}", digest):
        raise Conflict("定制基准缺少固定摘要")
    rel = f"upstream/{name}/{name}-{tag}.tgz"
    package = work / f"base-{name}.tgz"
    if (ROOT / rel).is_file():
        package.write_bytes((ROOT / rel).read_bytes())
    else:
        history = subprocess.check_output(
            ["git", "log", "-1", "--diff-filter=AM", "--format=%H", "HEAD", "--", rel],
            cwd=ROOT, text=True).strip()
        if history:
            package.write_bytes(subprocess.check_output(["git", "show", f"{history}:{rel}"], cwd=ROOT))
        elif source["type"] == "helm":
            # Initial downstream bases predate the archive. Mirrors can serve different
            # bytes for the same tag. Accept only the exact pre-pinned SHA, never latest.
            filename = f"{name}-{tag}.tgz"
            path = filename if name == "rustfs" else "charts/" + filename
            url = source["repository"].rstrip("/") + "/" + path
            run = subprocess.run(["curl", "-q", "-fsSL", "--proto", "=https", "--proto-redir",
                                  "=https", "--max-filesize", "33554432", "--connect-timeout", "10",
                                  "--max-time", "30", "--retry", "1", "-o", str(package), url],
                                 capture_output=True, timeout=80)
            if run.returncode or sha(package.read_bytes()) != digest:
                if tag not in available:
                    raise Conflict("无法验证原始基准包")
                upstream.fetch(source, available[tag], package)
        else:
            raise Conflict("找不到已核实版本的历史包")
    if sha(package.read_bytes()) != digest:
        raise Conflict("定制基准摘要不符")
    return inventory(package, name, tag)


def profiles(name, directory):
    values = {"values.yaml": []}
    for f in sorted(directory.glob("values-*.yaml")) + sorted(directory.glob("examples/values-*.yaml")):
        values[f.name] = [f]
    if name == "guancedb":
        values["logs + node22"] = [directory / "values-logs.yaml", directory / "values-node22.yaml"]
    return values


def snapshot(source, work, output, notes):
    name = source["chart"]
    previous = ROOT / "upstream" / name
    old = json.loads((previous / "source.json").read_bytes())
    base = old["version"]
    number(base)
    prior = previous / f"{name}-{base}.tgz"
    if old["chart"] != name or sha(prior.read_bytes()) != old["sha256"]:
        raise ValueError("Repository snapshot integrity failure")
    prior_files = inventory(prior, name, base)
    available = upstream.versions(source)
    tag, latest = select(available, base)
    if number(latest)[0] > number(base)[0]:
        notes.append(f"- 检测到跨主版本 {latest}，仅提醒。")
    package = work / f"{name}-{tag}.tgz"
    digest = upstream.fetch(source, available[tag], package)
    if number(base) == number(tag) and digest != old["sha256"]:
        raise ValueError("Same version republished with a different SHA-256")
    count = len(available[tag].get("digests", ()))
    if count > 1:
        notes.append(f"- 同版本同地址存在 {count} 条官方摘要，下载包已匹配其中一条。")
    files = inventory(package, name, tag)
    notes.append(f"- {package.name}，SHA-256 {digest}")
    options = profiles(name, ROOT / "charts" / name)
    warnings = validate(name, package, "官方包", options)
    notes.extend("- " + warning for warning in sorted(warnings))
    metadata = dict(old)
    if number(tag) > number(base):
        metadata.update(version=tag, sha256=digest)
        if source["type"] == "oci":
            metadata["manifest"] = available[tag]["manifest"]
        notes += difference(f"官方 {base} → {tag}", prior_files, files)
    status = "已同步"
    # A previously archived version still needs its initial source/ tree.
    extracted = read_tree(previous / "source")
    if extracted and extracted != prior_files:
        raise ValueError("Existing source differs from the archived package")
    if not extracted or number(tag) > number(base):
        status = "补齐官方源码" if number(tag) == number(base) else "更新原包和源码"
        target = work / "official" / name
        write_tree(target / "source", files)
        (target / "source.json").write_text(json.dumps(metadata, indent=2) + "\n")
        (target / package.name).write_bytes(package.read_bytes())
        (output / "upstream").mkdir(exist_ok=True)
        target.rename(output / "upstream" / name)
    row = f"| {name} | {base} | {tag} | {len(files)} | {len(options)} 组通过 | {status} |"
    return row, (metadata, files, available)


def upgrade(source, snapshot_data, work, output, notes):
    meta, new, available = snapshot_data
    name = source["chart"]
    directory = ROOT / "charts" / name
    local = read_tree(directory)
    current = yaml.safe_load(local["Chart.yaml"])
    annotations = current.get("annotations", {})
    old_tag = annotations.get(PREFIX + "version", source["baseline"])
    pinned = annotations.get(PREFIX + "sha256")
    if old_tag == source["baseline"] and not pinned:
        pinned = source.get("baseline_sha256")
    tag = meta["version"]
    if number(old_tag)[0] != number(tag)[0] or number(old_tag) > number(tag):
        raise Conflict("跨主版本或回退，需人工审核")
    before = current["version"]
    if number(tag) == number(old_tag):
        if pinned != meta["sha256"]:
            raise Conflict("同版本摘要与定制基准不符")
        if annotations.get(PREFIX + "oci-digest", meta.get("manifest")) != meta.get("manifest"):
            raise Conflict("OCI 清单摘要与基准不符")
        options = profiles(name, directory)
        warnings = validate(name, directory, "定制版", options)
        after, status = before, "基准已同步，保留定制源码"
    else:
        original = baseline(source, old_tag, pinned, available, work)
        result = merge(name, original, local, new, old_tag, tag, pinned, meta["sha256"], meta.get("manifest"))
        target = work / "merged" / name
        write_tree(target, result)
        options = profiles(name, target)
        warnings = validate(name, target, "合并版", options)
        after, status = yaml.safe_load(result["Chart.yaml"])["version"], "待审核"
        notes.append(f"- 已校验官方基准 {old_tag} → {tag}，目标包 SHA-256 {meta['sha256']}")
        notes += difference("定制源码变化", local, result)
        removed = sorted(local.keys() - result.keys())
        if removed:
            (output / "deletions").mkdir(exist_ok=True)
            (output / "deletions" / f"{name}.json").write_text(json.dumps(removed))
        (output / "charts").mkdir(exist_ok=True)
        target.rename(output / "charts" / name)
    notes.append("- 渲染配置为 " + "、".join(options))
    notes.extend("- " + warning for warning in sorted(warnings))
    return f"| {name} | {before} | {after} | {len(options)} 组通过 | {status} |"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--chart", choices=("all", *CHARTS), default="all")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    out = args.output.resolve()
    if ROOT == out or ROOT in out.parents:
        parser.error("Output must be outside the checkout")
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        parser.error("Output directory must be empty")
    config = yaml.safe_load((ROOT / "config/chart-sources.yaml").read_bytes())
    if set(config) != set(CHARTS):
        parser.error("Unexpected chart configuration")
    official = ["## 官方包与解压源码", "", "仅更新 upstream/，按文件与原包比对。", "",
                "| Chart | 原包版本 | 官方版本 | 源码文件 | lint 与 template | 结果 |",
                "| --- | --- | --- | --- | --- | --- |"]
    custom = ["## 定制源码升级", "", "仅更新 charts/。发生冲突的组件整体跳过。", "",
              "| Chart | 当前版本 | 候选版本 | lint 与 template | 结果 |",
              "| --- | --- | --- | --- | --- |"]
    details = {"upstream": [], "charts": []}
    problems = []
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        for name in CHARTS if args.chart == "all" else [args.chart]:
            source = dict(config[name], chart=name)
            for values in details.values():
                values.extend(["", f"### {name}", ""])
            kind = "upstream"
            try:
                row, data = snapshot(source, Path(tmp), out, details[kind])
                official.append(row)
                print(row, flush=True)
                kind = "charts"
                row = upgrade(source, data, Path(tmp), out, details[kind])
                custom.append(row)
                print(row, flush=True)
            except Exception as error:
                msg = str(error) if type(error) in (Conflict, ValueError, RuntimeError) else type(error).__name__
                msg = re.sub(r"[^a-zA-Z0-9\u4e00-\u9fff .,/_+()、，-]", "_", msg)[:1800]
                details[kind].append(f"- 已阻止 {name} 的变更，{msg}")
                print(f"::warning::{kind}/{name} {msg}", flush=True)
                if kind == "upstream":
                    official.append(f"| {name} | — | — | — | — | 未通过校验 |")
                status = "合并冲突" if isinstance(error, Conflict) else "验证失败"
                custom.append(f"| {name} | — | — | — | {status}，已跳过 |")
                if not isinstance(error, Conflict):
                    problems.append(f"{kind}/{name}")
    reports = []
    for kind, rows in (("upstream", official), ("charts", custom)):
        report = "\n".join(rows + details[kind]) + "\n"
        (out / f"{kind}.md").write_text(report)
        reports.append(report)
    (out / "report.md").write_text("\n".join(reports))
    # Verified components can still be proposed when an unrelated component fails.
    if problems:
        (out / "failures.txt").write_text("\n".join(problems) + "\n")
    return int(bool(problems))


if __name__ == "__main__":
    sys.exit(main())
