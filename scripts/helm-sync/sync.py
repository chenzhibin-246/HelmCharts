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
    """Hash files in memory. Never extract upstream paths to the working tree."""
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
                    or any(s in ("", ".", "..") for s in relative.split("/"))
                    or "\\" in relative):
                raise ValueError("Unexpected chart member")
            data = archive.extractfile(entry).read()
            digest = sha(data)
            # GuanceDB ships identical copies of some vendored ScopeDB files.
            if files.setdefault(relative, digest) != digest:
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


def snapshot(source, work, output, notes):
    name = source["chart"]
    local = ROOT / "charts" / name
    custom_version = str(yaml.safe_load((local / "Chart.yaml").read_bytes())["version"])
    previous = ROOT / "upstream" / name
    record = previous / "source.json"
    old = json.loads(record.read_text()) if record.exists() else None
    base = old["version"] if old else source["baseline"]
    available = upstream.versions(source)
    tag, latest = select(available, base)
    if number(latest)[0] > number(base)[0]:
        notes.append(f"- 检测到跨主版本 {latest}，仅提醒。")
    package = work / f"{name}-{tag}.tgz"
    digest = upstream.fetch(source, available[tag], package)
    count = len(available[tag].get("digests", ()))
    if count > 1:
        notes.append(f"- 官方索引为同一版本和地址列出 {count} 个不同摘要，下载包精确匹配其中一条。")
    new_files = inventory(package, name, tag)
    notes.append(f"- 官方包 {package.name}，SHA-256 {digest}")
    if old:
        prior = previous / f"{name}-{base}.tgz"
        if old["chart"] != name or sha(prior.read_bytes()) != old["sha256"]:
            raise ValueError("Repository snapshot integrity failure")
        old_files = inventory(prior, name, base)
    else:
        old_files = None
    if number(base) == number(tag):
        expected = old["sha256"] if old else source.get("baseline_sha256")
        if expected and digest != expected:
            raise ValueError("Same version republished with a different SHA-256")
    elif old_files is None:
        try:
            baseline = work / f"base-{name}.tgz"
            base_sha = upstream.fetch(source, available[base], baseline)
            if source.get("baseline_sha256", base_sha) != base_sha:
                raise ValueError("Baseline SHA-256 changed")
            old_files = inventory(baseline, name, base)
        except (KeyError, ValueError, RuntimeError, tarfile.TarError):
            notes.append(f"- 旧版 {base} 无法获取或校验，已跳过官方版本间对比。以下保留与定制目录的对比。")
    values = {"values.yaml": []}
    for value in sorted(local.glob("values-*.yaml")) + sorted(local.glob("examples/values-*.yaml")):
        values[value.name] = [value]
    if name == "guancedb":
        values["logs + node22"] = [local / "values-logs.yaml", local / "values-node22.yaml"]
    warnings = validate(name, local, "定制版", values)
    warnings.update(validate(name, package, "官方包", values))
    checks = f"两版各 {len(values)} 组通过"
    if warnings:
        checks += "，lint 有警告"
        notes.extend("- " + warning for warning in sorted(warnings))
    notes.append("- 渲染配置为 " + "、".join(values))
    if old_files is not None and base != tag:
        notes += difference(f"官方 {base} → 官方 {tag}", old_files, new_files)
    local_files = {str(p.relative_to(local)): sha(p.read_bytes())
                   for p in local.rglob("*") if p.is_file() and not p.is_symlink()}
    notes += difference(f"定制目录 → 官方 {tag}（仅供对照）", local_files, new_files)
    status = "已同步"
    if not old or number(tag) > number(base):
        status = "首次收录" if not old else "更新"
        target = output / "upstream" / name
        target.mkdir(parents=True)
        metadata = {k: source[k] for k in ("chart", "type", "repository")}
        metadata.update(version=tag, sha256=digest)
        if source["type"] == "oci":
            metadata["manifest"] = available[tag]["manifest"]
        (target / "source.json").write_text(json.dumps(metadata, indent=2) + "\n")
        package.replace(target / package.name)
    return f"| {name} | {custom_version} | {base} | {tag} | {checks} | {status} |"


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
    rows = ["## 官方 Helm Chart 同步检查", "",
            "只收录 upstream/ 下的官方原包。定制目录保持原样，未部署到集群。", "",
            "| Chart | 定制版本 | 上次收录或基准 | 候选版本 | lint 与 template | 结果 |",
            "| --- | --- | --- | --- | --- | --- |"]
    details = ["", "文件差异中 + 表示新增，- 表示删除，~ 表示内容变化。仅列出文件名。"]
    failed = False
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        for name in CHARTS if args.chart == "all" else [args.chart]:
            print(f"Checking {name}", flush=True)
            details += ["", f"### {name}", ""]
            try:
                row = snapshot(dict(config[name], chart=name), Path(tmp), out, details)
            except Exception as error:
                failed = True
                msg = str(error) if type(error) in (ValueError, RuntimeError) else type(error).__name__
                msg = re.sub(r"[^a-zA-Z0-9\u4e00-\u9fff .,/_-]", "_", msg)[:160]
                print(f"{name} failed: {msg}", flush=True)
                details.append(f"- 检查失败，{msg}")
                row = f"| {name} | — | — | — | 检查失败 | 未发布 |"
            rows.append(row)
            print(row, flush=True)
    (out / "report.md").write_text("\n".join(rows + details) + "\n")
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
