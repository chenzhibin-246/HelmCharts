#!/usr/bin/env bash
# No network, credentials, or edits to the repository under test.
set -euo pipefail
base=$(cd "$(dirname "$0")" && pwd)
t=$(mktemp -d)
cd "$t"
t=$PWD
export TEST="$t" PATH="$t:$PATH"
export GITHUB_RUN_ID=789 GITHUB_RUN_ATTEMPT=1 GITHUB_STEP_SUMMARY="$t/summary" GITHUB_SERVER_URL=https://example.com GITHUB_REPOSITORY=local/test
export GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null
unset GH_TOKEN GITHUB_TOKEN GIT_AUTHOR_NAME GIT_AUTHOR_EMAIL GIT_COMMITTER_NAME GIT_COMMITTER_EMAIL
git init -q --bare --initial-branch=main remote.git
git init -q --initial-branch=main work
cd work
git config user.name human
git config user.email human@example.com
git remote add origin "$t/remote.git"
for name in rustfs datakit-operator; do
  d="charts/$name"
  mkdir -p "$d/secrets"
  printf 'name: %s\nversion: 1.0.0\n' "$name" > "$d/Chart.yaml"
  echo "{}" > "$d/values.yaml"
  echo old > "$d/obsolete.yaml"
  echo encrypted > "$d/secrets/test.sops.yaml"
  echo local > "$d/values-local.yaml"
done
git add .
advance_main() {
  git commit -qam "base $1"
  git push -q origin main
  export GITHUB_SHA=$(git rev-parse HEAD)
}
advance_main first

# Exercise the actual jq filter over a simulated GitHub API response.
cat > "$t/gh" <<'SH'
#!/usr/bin/env bash
set -eu
[[ $1 == api ]]
if [[ $2 == *state=open* ]]; then
  [[ $4 == --jq ]]
  for id in 1 2; do
    if [[ -f $TEST/pr$id ]]; then
      b=$(cat "$TEST/pr$id")
      h=$(git rev-parse "refs/remotes/origin/$b")
      jq -nc --arg b "$b" --arg sha "$h" --arg id "$id" '{
        head:{repo:{full_name:"local/test"},ref:$b,sha:$sha},base:{repo:{full_name:"local/test"}},
        user:{login:"github-actions[bot]"},number:$id,html_url:("https://example.com/pr/"+$id)}'
    fi
  done | jq -sr "$5"
elif [[ $2 == --method ]]; then
  [[ $3 == PATCH && $4 == repos/local/test/pulls/* ]]
  cp "${6#body=@}" "$TEST/body${4##*/}"
else
  [[ $3 == -f && $4 == head=* ]]
  case "$4" in
    head=automation/helm-upstream-*) id=1 ;;
    head=automation/helm-charts-*)   id=2 ;;
    *) exit 1 ;;
  esac
  [[ ! -f $TEST/pr$id ]]
  echo "${4#head=}" > "$TEST/pr$id"
  cp "${10#body=@}" "$TEST/body$id"
  echo https://example.com/pr/$id
fi
SH
chmod +x "$t/gh"

fixture() {
  local name=$1 version=$2 label=$3
  local out="$t/$label" d="$t/$label/upstream/$name" c="$t/$label/charts/$name"
  mkdir -p "$d/source/templates" "$out/charts"
  echo source-report > "$out/upstream.md"
  echo custom-report > "$out/charts.md"
  printf 'name: %s\nversion: %s\n' "$name" "$version" > "$d/source/Chart.yaml"
  echo "{}" > "$d/source/values.yaml"
  echo ignore > "$d/source/.helmignore"
  echo "$label" > "$d/source/templates/_helpers.tpl"
  python3 - "$d" "$name" "$version" <<'PY'
import hashlib, json, sys, tarfile
from pathlib import Path
root, name, version = sys.argv[1:]
d = Path(root)
pkg = d/f"{name}-{version}.tgz"
with tarfile.open(pkg, "w:gz") as f:
    f.add(d/"source", name)
(d/"source.json").write_text(json.dumps(dict(chart=name, version=version, sha256=hashlib.sha256(pkg.read_bytes()).hexdigest())))
PY
  cp -R "charts/$name" "$c"
  cp -R "$d/source/." "$c/"
  printf 'annotations:\n  helmcharts.guance/upstream-version: "%s"\n  helmcharts.guance/upstream-sha256: "%s"\n' "$version" "$(jq -r .sha256 "$d/source.json")" >> "$c/Chart.yaml"
}
run() { bash "$base/publish.sh" "$t/$1" "$2"; }
reject() {
  local old
  old=$(git ls-remote origin)
  if run "$1" "$2" 2>"$t/err"; then echo "Unexpected success: $1 $2"; exit 1; fi
  grep -q "$3" "$t/err" || { cat "$t/err"; exit 1; }
  [[ $old == "$(git ls-remote origin)" ]]
}
run empty upstream
run empty charts
[[ ! -e $t/pr1 && ! -e $t/pr2 ]]
fixture rustfs 1.0.6 first
run first upstream
run first charts
u=origin/$(cat "$t/pr1")
c=origin/$(cat "$t/pr2")
grep -q 'source-report' "$t/body1"
grep -q 'custom-report' "$t/body2"
grep -q 'example.com/pr/1' "$t/summary"
grep -q 'example.com/pr/2' "$t/summary"
git diff --exit-code main "$u" -- charts
git diff --exit-code main "$c" -- upstream
git cat-file -e "$u":upstream/rustfs/source/.helmignore
git cat-file -e "$u":upstream/rustfs/rustfs-1.0.6.tgz
git cat-file -e "$c":charts/rustfs/templates/_helpers.tpl
old=$(git ls-remote origin)
run first upstream
run first charts
[[ $old == "$(git ls-remote origin)" ]]
echo 'PASS: separate PRs, reports, paths, dotfiles and idempotence'

fixture datakit-operator v1.10.5 second
run second upstream
run second charts
echo local-update >>charts/rustfs/values-local.yaml
advance_main local
fixture rustfs 1.1.0 third
mv "$t/third/charts/rustfs/obsolete.yaml" "$t/obsolete"
reject third charts "Unapproved deletion"
mkdir -p "$t/third/deletions"
echo '["obsolete.yaml"]' > "$t/third/deletions/rustfs.json"
run third upstream
run third charts
git cat-file -e "$u":upstream/datakit-operator/datakit-operator-v1.10.5.tgz
git cat-file -e "$c":charts/datakit-operator/templates/_helpers.tpl
git cat-file -e "$u":upstream/rustfs/rustfs-1.1.0.tgz
if git cat-file -e "$u":upstream/rustfs/rustfs-1.0.6.tgz 2>/dev/null; then exit 1; fi
if git cat-file -e "$c":charts/rustfs/obsolete.yaml 2>/dev/null; then exit 1; fi
git diff --exit-code main "$c" -- charts/rustfs/secrets charts/rustfs/values-local.yaml
git diff --exit-code
git diff --cached --exit-code
echo 'PASS: partial selection, current custom files, allowed upstream deletion and single archive'

fixture rustfs 1.1.0 retag
for kind in upstream charts; do
  reject first "$kind" "Version regression"
  reject retag "$kind" "digest change"
done
fixture rustfs 1.2.0 fourth
echo tamper >> "$t/fourth/charts/rustfs/secrets/test.sops.yaml"
reject fourth charts "Protected secrets"
echo changed >> "$t/fourth/upstream/rustfs/source/Chart.yaml"
reject fourth upstream "Source differs"
echo tamper >> "$t/fourth/upstream/rustfs/rustfs-1.2.0.tgz"
reject fourth upstream "Invalid package"
ln -s /dev/null "$t/fourth/charts/rustfs/linked"
reject fourth charts "Unsafe candidate"
mkdir "$t/fourth/upstream/rustfs/.git"
reject fourth upstream "Unsafe candidate"
mkdir "$t/fourth/charts/redis"
reject fourth charts "Unknown chart"
echo local >charts/rustfs/untracked.yaml
reject third charts "Untracked chart"
mv charts/rustfs/untracked.yaml "$t/untracked"
echo 'PASS: version regression, retag, tamper, secrets, symlink, .git, unknown and untracked files'

echo manual >> charts/datakit-operator/values-local.yaml
advance_main newer
reject third charts "Pending component changed"
h=$(git rev-parse "$u")
manual=$(git commit-tree "$h^{tree}" -p "$h" -m manual)
git push -q origin "$manual:refs/heads/${u#origin/}"
reject third upstream "人工提交"
echo 'PASS: unselected stale component and human PR commits protected'
