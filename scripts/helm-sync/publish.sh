#!/usr/bin/env bash
# Assemble a fast-forward PR in an isolated index, never in the checkout.
set -euo pipefail
shopt -s nullglob dotglob
result=${1:?missing result directory}
kind=${2:?expected upstream or charts}
main=${GITHUB_SHA:?}
api=repos/${GITHUB_REPOSITORY:?}/pulls
die() { echo "::error::$*" >&2; exit 1; }
git_auth() { git -c credential.helper= -c 'credential.helper=!gh auth git-credential' "$@"; }
summary() { echo "$kind 同步 PR · $1" >> "$GITHUB_STEP_SUMMARY"; }

case "$kind" in
  upstream) title='chore(helm): 同步官方 Chart 原包及源码' ;;
  charts)   title='chore(helm): 合并上游 Chart 更新并保留定制配置' ;;
  *) die "Unknown PR type" ;;
esac
[[ ! -L $result && ! -L $result/$kind ]] || die "Unexpected result link"
dirs=("$result"/"$kind"/*)
((${#dirs[@]})) || exit 0
[[ -f $result/$kind.md && ! -L $result/$kind.md ]] || die "Missing report"
[[ $(git_auth ls-remote origin refs/heads/main | cut -f1) == "$main" ]] || die "main 已变更，请重新运行"
prefix="automation/helm-$kind-"
pr=$(gh api "$api?state=open&base=main&per_page=100" --paginate --jq "
  .[] | select(.head.repo.full_name == .base.repo.full_name and
    (.head.ref | startswith(\"$prefix\"))) |
    [.number, .head.ref, .head.sha, .user.login, .html_url] | @tsv")
tmp=$(mktemp -d)
export GIT_INDEX_FILE="$tmp/index"
export GIT_AUTHOR_NAME='github-actions[bot]' GIT_AUTHOR_EMAIL='41898282+github-actions[bot]@users.noreply.github.com'
export GIT_COMMITTER_NAME="$GIT_AUTHOR_NAME" GIT_COMMITTER_EMAIL="$GIT_AUTHOR_EMAIL"
branch="$prefix$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT"
head=$main
parents=(-p "$main")
if [[ -n $pr ]]; then
  [[ $pr != *$'\n'* ]] || die "Multiple sync PRs"
  read -r number branch head author url <<< "$pr"
  [[ $author == "$GIT_AUTHOR_NAME" && $branch =~ ^${prefix}[0-9]+-[0-9]+$ ]] || die "非机器人 PR"
  git_auth fetch --no-tags origin "refs/heads/$branch"
  [[ $(git rev-parse FETCH_HEAD) == "$head" ]] || die "PR 已变更"
  authors=$(git log --format='%ae %ce' "$main..$head" | sort -u)
  [[ $authors == "$GIT_AUTHOR_EMAIL $GIT_AUTHOR_EMAIL" ]] || die "PR 有人工提交，停止更新"
  parents=(-p "$head")
  if ! git merge-base --is-ancestor "$main" "$head"; then parents+=(-p "$main"); fi
fi

git read-tree "$main"
python3 -B - "$result" "$kind" "$main" "$head" > "$tmp/list" <<'PY'
import hashlib, json, re, subprocess, sys, tarfile
from pathlib import Path
import yaml

result, kind, main, head = sys.argv[1:]
root = Path(result)
allowed = {"guancedb", "datakit-operator", "launcher", "rustfs"}

def check(ok, message):
    if not ok:
        sys.exit("::error::" + message)

def git(*args, data=None):
    return subprocess.check_output(["git", *args], input=data)

def safe(path):
    return all(re.fullmatch(r"[A-Za-z0-9_.+-]+", p) and not p.endswith(".") and
               p.lower() not in (".git", ".gitattributes", ".gitmodules") for p in path.split("/"))

def changed(old, new):
    paths = git("diff", "--name-only", "--no-renames", "-z", old, new).decode().split("\0")[:-1]
    names = set()
    for path in paths:
        parts = path.split("/")
        check(len(parts) >= 3 and parts[0] == kind and parts[1] in allowed and safe(path), "Unexpected PR path")
        names.add(parts[1])
    return names

def files(ref, prefix):
    out = {}
    for line in git("ls-tree", "-rz", ref, "--", prefix).decode().split("\0")[:-1]:
        info, path = line.split("\t", 1)
        mode, typ, blob = info.split()
        check(path.startswith(prefix) and safe(path) and typ == "blob" and mode in ("100644","100755"), "Unsafe Git entry")
        out[path[len(prefix):]] = (mode, blob)
    return out

def number(version):
    check(isinstance(version, str) and re.fullmatch(r"v?[0-9]+\.[0-9]+\.[0-9]+", version), "Invalid version")
    return tuple(map(int, version.lstrip("v").split(".")))

def metadata(data, old=False):
    if kind == "upstream":
        item = json.loads(data)
        check(item["chart"] == name, "Incorrect source name")
        return item["version"], item["sha256"]
    item = yaml.safe_load(data)
    check(item["name"] == name, "Incorrect Chart name")
    annotations = item.get("annotations", {})
    version = annotations.get("helmcharts.guance/upstream-version")
    if old and not version:
        version = re.split(r"[-+]", str(item["version"]))[0]
    return version, annotations.get("helmcharts.guance/upstream-sha256")

def candidate(directory, current, pending):
    paths = {}
    for file in directory.rglob("*"):
        rel = file.relative_to(directory).as_posix()
        check(safe(rel) and not file.is_symlink() and (file.is_file() or file.is_dir()), "Unsafe candidate path")
        if file.is_file():
            paths[rel] = file
    meta = "source.json" if kind == "upstream" else "Chart.yaml"
    version, sha = metadata(paths[meta].read_bytes())
    v = number(version)
    check(re.fullmatch("[0-9a-f]{64}", sha or ""), "Invalid digest")
    for prior in (current, pending):
        if prior:
            old, digest = metadata(git("cat-file", "blob", prior[meta][1]), old=True)
            check(v > number(old) or (v == number(old) and (not digest or digest == sha)),
                  "Version regression or digest change: " + name)
    if kind == "upstream":
        archive = f"{name}-{version}.tgz"
        check(archive in paths and hashlib.sha256(paths[archive].read_bytes()).hexdigest() == sha, "Invalid package")
        expected = {archive, meta}
        with tarfile.open(paths[archive], "r:gz") as tar:
            for entry in tar:
                if entry.isdir():
                    continue
                chart, _, rel = entry.name.partition("/")
                target = "source/" + rel
                check(entry.isfile() and chart == name and target in paths and
                      entry.size == paths[target].stat().st_size and
                      tar.extractfile(entry).read() == paths[target].read_bytes(), "Source differs from archive")
                expected.add(target)
        check(paths.keys() == expected and "source/Chart.yaml" in paths, "Invalid source tree")
        check(all(p == meta or p.startswith("source/") or re.fullmatch(name + r"-v?\d+\.\d+\.\d+\.tgz", p)
                  for p in current), "Unexpected existing upstream file")
    else:
        deletes = root / "deletions" / (name + ".json")
        check(not deletes.parent.is_symlink() and not deletes.is_symlink(), "Invalid deletion list")
        approved = json.loads(deletes.read_bytes()) if deletes.exists() else []
        check(isinstance(approved, list) and current.keys() - paths.keys() == set(approved), "Unapproved deletion")
        check("values.yaml" in paths and current, "Incomplete custom Chart")
    hashes = git("hash-object", "-w", "--no-filters", "--", *map(str, paths.values())).decode().splitlines()
    entries = {p: (current.get(p, ("100644",))[0], h) for p,h in zip(paths, hashes)}
    if kind == "charts":
        for p in current.keys() | paths.keys():
            if p.startswith("secrets/") or ".sops." in p:
                check(entries.get(p) == current.get(p), "Protected secrets changed")
    return entries

dirs = {p.name:p for p in (root/kind).iterdir()}
check(dirs.keys() <= allowed, "Unknown chart")
check(all(not p.is_symlink() and p.is_dir() for p in dirs.values()), "Unsafe candidate directory")
check(not git("ls-files", "--others", "--", *("charts/" + n for n in allowed)), "Untracked chart file")
base = git("merge-base", head, main).decode().strip()
pending = changed(base, head)
modified = False
for name in sorted(dirs.keys() | pending):
    prefix = f"{kind}/{name}/"
    current = files(main, prefix)
    previous = files(head, prefix) if name in pending else current
    if name in dirs:
        new = candidate(dirs[name], current, previous)
        modified |= new != previous
    else:
        # Only carry forward other pending components if main still matches their original base.
        check(current == previous or current == files(base, prefix), "Pending component changed on main: " + name)
        new = previous
    if new != current:
        changes = [f"0 {'0'*40}\t{prefix}{p}\0" for p in current.keys() - new.keys()]
        changes += [f"{mode} {blob}\t{prefix}{p}\0" for p,(mode,blob) in new.items()]
        git("update-index", "-z", "--index-info", data="".join(changes).encode())
tree = git("write-tree").decode().strip()
updated = changed(main, tree)
if modified:
    for name in sorted(updated):
        print(f"- `{kind}/{name}/`")
PY

if [[ ! -s $tmp/list ]]; then
  if [[ -n $pr ]]; then summary "$url"; fi
  exit 0
fi
commit=$(git commit-tree "$(git write-tree)" "${parents[@]}" -m "$title")
{
  echo '本 PR 包含以下待审目录，未自动合并或部署。'
  echo
  cat "$tmp/list"
  echo
  echo "### [本次检查]($GITHUB_SERVER_URL/$GITHUB_REPOSITORY/actions/runs/$GITHUB_RUN_ID)"
  echo
  cat "$result/$kind.md"
} > "$tmp/body"
git_auth push origin "$commit:refs/heads/$branch"
if [[ -n $pr ]]; then
  gh api --method PATCH "$api/$number" -F body=@"$tmp/body" --silent
else
  url=$(gh api "$api" -f head="$branch" -f base=main -f title="$title" -F body=@"$tmp/body" --jq .html_url)
fi
summary "$url"
