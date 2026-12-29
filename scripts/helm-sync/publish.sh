#!/usr/bin/env bash
# Build the PR tree in a separate index. Never check out the PR or write to charts/.
set -euo pipefail
shopt -s nullglob dotglob
result=${1:?missing result directory}
main=${GITHUB_SHA:?}
api=repos/${GITHUB_REPOSITORY:?}/pulls
tmp=$(mktemp -d)
die() { echo "::error::$*" >&2; exit 1; }
git_auth() { git -c credential.helper= -c 'credential.helper=!gh auth git-credential' "$@"; }
summary() { echo "同步 PR · $1" >> "$GITHUB_STEP_SUMMARY"; }

[[ ! -L $result/upstream ]] || die "Unexpected upstream link"
dirs=("$result"/upstream/*)
((${#dirs[@]})) || exit 0
[[ $(git_auth ls-remote origin refs/heads/main | cut -f1) == "$main" ]] || die "main 已变更，请重新运行"
pr=$(gh api "$api?state=open&base=main&per_page=100" --paginate --jq '
  .[] | select(.head.repo.full_name == .base.repo.full_name and
    (.head.ref | startswith("automation/helm-upstream-"))) |
    [.number, .head.ref, .head.sha, .user.login, .html_url] | @tsv')
export GIT_INDEX_FILE="$tmp/index"
branch="automation/helm-upstream-$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT"
parents=(-p "$main")
if [[ -n $pr ]]; then
  [[ $pr != *$'\n'* ]] || die "Multiple sync PRs"
  read -r number branch head author url <<< "$pr"
  [[ $author == 'github-actions[bot]' && $branch =~ ^automation/helm-upstream-[0-9]+-[0-9]+$ ]] || die "非机器人 PR"
  git_auth fetch --no-tags origin "refs/heads/$branch"
  [[ $(git rev-parse FETCH_HEAD) == "$head" ]] || die "PR 已变更"
  authors=$(git log --format=%ae "$main..$head" | sort -u)
  [[ $authors == '41898282+github-actions[bot]@users.noreply.github.com' ]] || die "PR 有人工提交，停止更新"
  git read-tree -i -m "$(git merge-base "$head" "$main")" "$head" "$main"
  parents=(-p "$head")
  if ! git merge-base --is-ancestor "$main" "$head"; then parents+=(-p "$main"); fi
else
  git read-tree "$main"
fi
before=$(git write-tree) # fails on merge conflicts
for dir in "${dirs[@]}"; do
  chart=${dir##*/}
  case "$chart" in
    guancedb|datakit-operator|launcher|rustfs) ;;
    *) die "Unknown chart: $chart" ;;
  esac
  files=("$dir"/*)
  [[ -d $dir && ! -L $dir && ${#files[@]} == 2 ]] || die "Invalid directory: $chart"
  for file in "${files[@]}"; do [[ -f $file && ! -L $file ]] || die "Invalid package file"; done
  meta="$dir/source.json"
  version=$(jq -er --arg name "$chart" 'select(.chart == $name) | .version' "$meta")
  sha=$(jq -er '.sha256' "$meta")
  pkg="$dir/$chart-$version.tgz"
  [[ $version =~ ^v?[0-9]+\.[0-9]+\.[0-9]+$ && -f $pkg && $sha == "$(sha256sum < "$pkg" | cut -d' ' -f1)" ]] || die "Invalid package: $chart"
  path="upstream/$chart"
  # A pending PR can be newer than main. Do not downgrade or replace a retagged archive.
  if git cat-file -e "$before:$path/source.json" 2>/dev/null; then
    git show "$before:$path/source.json" | jq -e --arg v "$version" --arg sha "$sha" '
      def semver: ltrimstr("v") | split(".") | map(tonumber);
      (.version | semver) < ($v | semver) or
      ((.version | semver) == ($v | semver) and .sha256 == $sha)
    ' >/dev/null || die "Version regression or digest change: $chart"
  fi
  git ls-files -z -- "$path/" | git update-index -z --force-remove --stdin
  for file in "${files[@]}"; do
    git update-index --add --cacheinfo "100644,$(git hash-object -w --stdin < "$file"),$path/${file##*/}"
  done
done
tree=$(git write-tree)
if [[ $tree == "$before" ]]; then
  if [[ -n $pr ]]; then summary "$url"; fi
  exit 0
fi
paths=$(git diff --name-only --no-renames "$main" "$tree")
while read -r file; do
  [[ $file =~ ^upstream/(guancedb|datakit-operator|launcher|rustfs)/(source\.json|[a-z-]+-v?[0-9]+\.[0-9]+\.[0-9]+\.tgz)$ ]] || die "Unexpected path: $file"
done <<< "$paths"
title='chore(helm): 同步官方 Chart 原包'
export GIT_AUTHOR_NAME='github-actions[bot]' GIT_AUTHOR_EMAIL='41898282+github-actions[bot]@users.noreply.github.com'
export GIT_COMMITTER_NAME="$GIT_AUTHOR_NAME" GIT_COMMITTER_EMAIL="$GIT_AUTHOR_EMAIL"
commit=$(git commit-tree "$tree" "${parents[@]}" -m "$title")
{
  echo '以下为全部待审原包。现有 `charts/` 及自定义配置保持不变。'
  echo
  git diff --name-only --diff-filter=AM --no-renames "$main" "$tree" -- 'upstream/*/*.tgz' | sed 's/^/- /'
  echo
  echo "### [本次检查]($GITHUB_SERVER_URL/$GITHUB_REPOSITORY/actions/runs/$GITHUB_RUN_ID)"
  echo
  cat "$result/report.md"
} > "$tmp/body"
git_auth push origin "$commit:refs/heads/$branch"
if [[ -n $pr ]]; then
  gh api --method PATCH "$api/$number" -F body=@"$tmp/body" --silent
else
  url=$(gh api "$api" -f head="$branch" -f base=main -f title="$title" -F body=@"$tmp/body" --jq .html_url)
fi
summary "$url"
