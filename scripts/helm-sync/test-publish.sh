#!/usr/bin/env bash
set -euo pipefail
base=$(cd "$(dirname "$0")" && pwd)
t=$(mktemp -d)
echo "$t"
cd "$t"
export TEST="$t" PATH="$t:$PATH"
export GITHUB_RUN_ID=789 GITHUB_RUN_ATTEMPT=1 GITHUB_STEP_SUMMARY="$t/summary" GITHUB_SERVER_URL=https://example.com GITHUB_REPOSITORY=local/test
export GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null
git init -q --bare --initial-branch=main remote.git
git init -q --initial-branch=main work
cd work
git config user.name human
git config user.email human@example.com
git remote add origin "$t/remote.git"
mkdir -p charts/rustfs
echo untouched >charts/rustfs/manual
git add .
git commit -qm first
git push -q origin main
export GITHUB_SHA=$(git rev-parse HEAD)
cat >"$t/gh" <<'SH'
#!/usr/bin/env bash
set -eu
[[ $1 == api ]]
if [[ $2 == *state=open* ]]; then
  if [[ -f $TEST/pr ]]; then
    b=$(cat "$TEST/pr")
    h=$(git rev-parse "refs/remotes/origin/$b")
    echo "1 $b $h github-actions[bot] https://example.com/pr/1"
  fi
elif [[ $2 == --method ]]; then
  [[ $3 == PATCH && $4 == repos/local/test/pulls/1 ]]
  cp "${6#body=@}" "$TEST/body"
else
  [[ $3 == -f && $4 == head=* && ! -f $TEST/pr ]]
  echo "${4#head=}" > "$TEST/pr"
  cp "${10#body=@}" "$TEST/body"
  echo https://example.com/pr/1
fi
SH
chmod +x "$t/gh"
make_pkg() {
  local d="$t/$1-$2/upstream/$1"
  mkdir -p "$d"
  echo test-report > "$t/$1-$2/report.md"
  echo "$1-$2" > "$d/$1-$2.tgz"
  printf '{"chart":"%s","version":"%s","sha256":"%s"}\n' "$1" "$2" "$(sha256sum < "$d/$1-$2.tgz"| cut -d' ' -f1)" > "$d/source.json"
}
run() { bash "$base/publish.sh" "$t/$1"; }
run empty
[[ ! -e $t/pr ]]
make_pkg rustfs 1.0.6
run rustfs-1.0.6
b=origin/$(cat "$t/pr")
h=$(git rev-parse "$b")
git show "$b":upstream/rustfs/rustfs-1.0.6.tgz
grep -q 'test-report' "$t/body"
grep -q 'rustfs-1.0.6.tgz' "$t/body"
grep -q 'example.com/pr/1' "$t/summary"
run rustfs-1.0.6
[[ $h == "$(git rev-parse "$b")" ]]
echo 'PASS: empty, new PR, report, no duplicate'
make_pkg datakit-operator v1.10.5
run datakit-operator-v1.10.5
git show "$b":upstream/datakit-operator/datakit-operator-v1.10.5.tgz
git show "$b":upstream/rustfs/rustfs-1.0.6.tgz
echo "extra" >>charts/rustfs/manual
git commit -qam 'main update'
git push -q origin main
export GITHUB_SHA=$(git rev-parse HEAD)
make_pkg rustfs 1.1.0
run rustfs-1.1.0
git show "$b":upstream/datakit-operator/datakit-operator-v1.10.5.tgz
git show "$b":upstream/rustfs/rustfs-1.1.0.tgz
! git cat-file -e "$b":upstream/rustfs/rustfs-1.0.6.tgz 2>/dev/null || exit 1
git diff --exit-code "$GITHUB_SHA" "$b" -- charts
git diff --exit-code
git diff --cached --exit-code
echo 'PASS: partial, newer main, only one version, no worktree or custom chart changes'
h=$(git rev-parse "$b")
! run rustfs-1.0.6 2>"$t/err" || exit 1
grep -q "Version regression" "$t/err"
make_pkg redis 1.0.0
! run redis-1.0.0 2>"$t/err" || exit 1
grep -q "Unknown chart" "$t/err"
make_pkg launcher 1.0.0
echo tamper >>"$t/launcher-1.0.0/upstream/launcher/launcher-1.0.0.tgz"
! run launcher-1.0.0 2>"$t/err" || exit 1
grep -q "Invalid package" "$t/err"
[[ $h == "$(git rev-parse "$b")" ]]
echo 'PASS: unknown chart, tampered package'
c=$(git -c user.email=human@example.com commit-tree "$h^{tree}" -p "$h" -m manual)
git push -q origin "$c:refs/heads/${b#origin/}"
! run rustfs-1.0.6 2>"$t/err" || exit 1
grep -q "人工提交" "$t/err"
[[ $c == "$(git rev-parse "$b")" ]]
echo 'PASS: human changes preserved'
