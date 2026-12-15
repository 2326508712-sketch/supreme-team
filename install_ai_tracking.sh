#!/bin/sh
set -eu
cd "$(dirname "$0")"
git rev-parse --is-inside-work-tree >/dev/null 2>&1 || { echo '请先在项目根目录 git init 或 clone 仓库'; exit 1; }
[ "$(git rev-parse --show-prefix)" = '' ] || { echo '请放在仓库根目录'; exit 1; }
for key in core.hooksPath commit.template; do
  old=$(git config --get "$key" || true)
  case "$key:$old" in core.hooksPath:|core.hooksPath:.githooks|commit.template:|commit.template:.gitmessage) ;; *) echo "已有配置 $key=$old，请人工合并"; exit 1;; esac
done
chmod +x .githooks/commit-msg
git config --local core.hooksPath .githooks
git config --local commit.template .gitmessage
echo 'AI tracking configured locally.'
