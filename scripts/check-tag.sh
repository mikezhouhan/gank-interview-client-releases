#!/usr/bin/env bash
set -euo pipefail
[[ "$1" =~ ^v(0|[1-9][0-9]*)\.[0-9]\.[0-9]$ ]]
tags=$(gh api --paginate "repos/$GITHUB_REPOSITORY/releases?per_page=100" --jq '.[].tag_name')
refs=$(gh api "repos/$GITHUB_REPOSITORY/git/matching-refs/tags/$1" --jq '.[].ref')
if grep -Fxq "$1" <<<"$tags" || grep -Fxq "refs/tags/$1" <<<"$refs"; then
  echo "Tag or release $1 already exists. Select a new version." >&2
  exit 1
fi
