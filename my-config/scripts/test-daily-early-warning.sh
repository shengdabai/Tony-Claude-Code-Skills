#!/usr/bin/env bash
# daily_early_warning + daily-early-warning.py (dry run, no network).
set -euo pipefail
cd "$(dirname "$0")"
T="$(mktemp -d)"; trap 'rm -rf "$T"' EXIT
D=2026-12-10
mkdir -p "$T/home/.claude/logs" "$T/home/.claude/scripts"
cp daily-early-warning.py "$T/home/.claude/scripts/"
L="$T/home/.claude/logs/daily-article.codex.log"
B="===== 开始每日原创文章任务 $D ====="
run() {
  HOME="$T/home" TODAY="$D" DAILY_NOW_HHMM="$1" DAILY_EARLY_WARN_DRY_RUN=1 \
    bash -c 'source ./daily-publish-common.sh >/dev/null 2>&1; daily_early_warning daily-article'
}
expect() {  # expect <fixed substrings separated by |, empty = no output> <actual> <label>
  local pat="$1" got="$2" part
  if [ -z "$pat" ]; then [ -z "$got" ] || { echo "FAIL: $3 -> [$got]" >&2; exit 1; }; return 0; fi
  IFS='|' read -r -a parts <<<"$pat"
  for part in "${parts[@]}"; do
    grep -Fq -- "$part" <<<"$got" || { echo "FAIL: $3 -> [$got] missing [$part]" >&2; exit 1; }
  done
}
banner() { printf '[%s %s] %s\n' "$D" "$1" "$B"; }
line() { printf '[%s %s] %s\n' "$D" "$1" "$2"; }

{ banner 10:00:00; line 10:04:00 "FATAL: GetNote 只读证据不足"; line 10:04:01 "FATAL: GetNote 只读证据不足"; line 10:04:02 "FATAL: GetNote 只读证据不足"; } >"$L"
expect "" "$(run 1100)" "three identical lines in ONE run are not 3 runs"

{ banner 10:10:00; line 10:14:00 "FATAL: GetNote 只读证据不足"; banner 10:20:00; line 10:24:00 "FATAL: GetNote 只读证据不足"; } >>"$L"
expect "repeat: 连续 3 轮同一故障 getnote_evidence" "$(run 1100)" "3 runs with the same engineering failure"

{ banner 10:30:00; line 10:34:00 "Editorial decision: FAIL; nonpassing=facts"; } >>"$L"
expect "" "$(run 1100)" "a different last run breaks the repeat"

: >"$L"
for t in 10:00 10:10 10:20; do { banner "$t:00"; line "$t:30" "Editorial decision: FAIL; nonpassing=facts"; } >>"$L"; done
expect "" "$(run 1100)" "editorial FAILs are content, not an engineering repeat"
expect "late: 1300 仍未发布|今日失败 3 轮|editorial_fail" "$(run 1305)" "late warning after 13:00"

{ banner 10:30:00; line 10:34:00 "FATAL: GetNote 只读证据不足"; banner 10:40:00; line 10:44:00 "FATAL: GetNote 只读证据不足"; banner 10:50:00; line 10:54:00 "FATAL: GetNote 只读证据不足"; } >>"$L"
got="$(run 1305)"
expect "repeat: |late: " "$got" "repeat does not hide late"

: >"$L"
expect "late: 1300 仍未发布|今日失败 0 轮" "$(run 1305)" "late fires even with no matching log lines"

: >"$L"
{ banner 10:00:00; line 10:04:00 "FATAL: 私密笔记原文 SECRET-TEXT"; banner 10:10:00; line 10:14:00 "FATAL: 私密笔记原文 SECRET-TEXT"; banner 10:20:00; line 10:24:00 "FATAL: 私密笔记原文 SECRET-TEXT"; } >"$L"
got="$(run 1305)"
expect "other_fatal" "$got" "unknown FATAL maps to a fixed code"
case "$got" in *SECRET-TEXT*|*私密*) echo "FAIL: log text leaked into alert -> [$got]" >&2; exit 1 ;; esac

printf '[%s 09:00:00] %s\n[%s 09:04:00] FATAL: x\n' 2026-12-09 "$B" 2026-12-09 >"$L"
expect "" "$(run 1100)" "other days are ignored"

touch "$T/home/.claude/logs/.daily-article-done-$D"
expect "" "$(run 1400)" "finished job never alerts"
echo "daily early warning tests passed"
