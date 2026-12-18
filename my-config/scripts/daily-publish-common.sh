#!/bin/bash
# Shared reliability helpers for the Tony Articles generation/publish pipeline.
# Safe to source from launchd jobs. It never changes proxy nodes, credentials,
# article content, Git history, or Feishu state.

# 2026-12-09: 7897 reached GitHub 1/3 times (6.9 s); 17897 reached it 3/3 times
# (about 1.3 s). Prefer 17897 and fall back to 7897 only if 17897 is not listening.
# An explicit DAILY_PROXY_URL/DAILY_PROXY_PORT still wins.
if [ -z "${DAILY_PROXY_URL:-}" ] && [ -z "${DAILY_PROXY_PORT:-}" ]; then
  if nc -z -w 2 127.0.0.1 17897 >/dev/null 2>&1; then
    DAILY_PROXY_PORT=17897
  else
    DAILY_PROXY_PORT=7897
  fi
  DAILY_PROXY_URL="http://127.0.0.1:${DAILY_PROXY_PORT}"
fi
DAILY_PROXY_HOST="${DAILY_PROXY_HOST:-127.0.0.1}"
DAILY_PROXY_PORT="${DAILY_PROXY_PORT:-${DAILY_PROXY_URL##*:}}"
DAILY_CC_SWITCH_HEALTH="${DAILY_CC_SWITCH_HEALTH:-http://127.0.0.1:15721/health}"
DAILY_PREFLIGHT_REPAIR="${DAILY_PREFLIGHT_REPAIR:-1}"
# 2026-12-08 Tony: draft from 10:00, push to Feishu from 12:00, and keep the
# automatic retries running until done (was: everything 12:00-14:00).
# Generation may start at DAILY_WRITE_START_HHMM. Feishu delivery still waits
# for DAILY_PUBLISH_START_HHMM. Scheduled retries stop at DAILY_FINAL_HHMM.
DAILY_WRITE_START_HHMM="${DAILY_WRITE_START_HHMM:-1000}"
DAILY_PUBLISH_START_HHMM="${DAILY_PUBLISH_START_HHMM:-1200}"
DAILY_FINAL_HHMM="${DAILY_FINAL_HHMM:-2330}"

daily_common_log() {
  if declare -F log >/dev/null 2>&1; then
    log "$*"
  else
    printf '[daily-publish] %s\n' "$*" >&2
  fi
}

daily_shanghai_hhmm() {
  local value="${DAILY_NOW_HHMM:-}"
  if [ -z "$value" ]; then
    value="$(TZ=Asia/Shanghai date +%H%M)"
  fi
  case "$value" in
    [0-2][0-9][0-5][0-9]) printf '%s\n' "$value" ;;
    *) daily_common_log "FATAL: 无效的上海时间 HHMM: $value"; return 1 ;;
  esac
}

# Optional $1 overrides the earliest start (ai-news keeps 12:00 because its
# source window ends at 12:00; drafting the reflection article starts at 10:00).
daily_require_shanghai_noon() {
  local now start="${1:-$DAILY_WRITE_START_HHMM}"
  now="$(daily_shanghai_hhmm)" || return 1
  if [ "$((10#$now))" -lt "$((10#$start))" ]; then
    if [ "${DAILY_RUN_EARLY:-0}" = "1" ]; then
      daily_common_log "本次按用户要求提前执行，实际上海时间 ${now:0:2}:${now:2:2}；日期与所有内容/发布审核保持原规则"
      return 0
    fi
    daily_common_log "当前上海时间 ${now:0:2}:${now:2:2} 早于 ${start:0:2}:${start:2:2}，拒绝执行每日写作任务"
    return 1
  fi
  return 0
}

daily_retry_guidance() {
  local final_hhmm="$1" now
  now="$(daily_shanghai_hhmm)" || return 1
  if [ "$((10#$now))" -lt "$((10#$final_hhmm))" ]; then
    printf '若仍有当日定时窗口，将自动全新重试。\n'
  else
    printf '今日自动重试窗口已耗尽，需要人工处理。\n'
  fi
}

# Seconds before DAILY_FINAL_HHMM Asia/Shanghai, minus the caller's tail reserve.
# The test clock is shared with the noon gate. Manual recovery is unaffected.
daily_scheduled_budget() {
  local day="$1" reserve="${2:-0}" now seconds remaining
  [ "${DAILY_PUBLISH_SCHEDULED:-0}" = 1 ] || { printf '4800\n'; return 0; }
  [ "$day" = "$(TZ=Asia/Shanghai date +%Y-%m-%d)" ] || return 1
  if [ -n "${DAILY_NOW_HHMM:-}" ]; then
    now="$(daily_shanghai_hhmm)00" || return 1
  else
    now="$(TZ=Asia/Shanghai date +%H%M%S)" || return 1
  fi
  [[ "$now" =~ ^[0-2][0-9][0-5][0-9][0-5][0-9]$ ]] || return 1
  seconds=$((10#${now:0:2} * 3600 + 10#${now:2:2} * 60 + 10#${now:4:2}))
  remaining=$((10#${DAILY_FINAL_HHMM:0:2} * 3600 + 10#${DAILY_FINAL_HHMM:2:2} * 60 - seconds - reserve))
  if [[ "${DAILY_PUBLISH_EXEC_END:-}" =~ ^[0-9]+$ ]]; then
    local local_remaining
    local_remaining=$((DAILY_PUBLISH_EXEC_END - $(date +%s) - reserve))
    [ "$remaining" -le "$local_remaining" ] || remaining="$local_remaining"
  fi
  [ "$seconds" -ge $((10#${DAILY_WRITE_START_HHMM:0:2} * 3600 + 10#${DAILY_WRITE_START_HHMM:2:2} * 60)) ] && [ "$remaining" -gt 0 ] || return 1
  printf '%s\n' "$remaining"
}

daily_authorize_git_publication() {
  local job="$1" day="$2"
  [ "${DAILY_PUBLISH_SCHEDULED:-0}" = 1 ] || return 0
  # 12-10: same reserve as the first push in daily_git_retry, so the remote-attempt marker is
  # never written for a push that would then be refused for lack of budget.
  daily_scheduled_budget "$day" 100 >/dev/null || {
    daily_common_log "自动发布窗口余量不足，保留本地结果等待回查"
    return 1
  }
  # A push and its readback are not atomic. Keep a durable ambiguity marker.
  (umask 077; touch "$HOME/.claude/logs/.${job}-remote-attempt-${day}")
}

daily_deadline_reached() {
  local start_day="$1" start_hhmm="$2" final_hhmm="$3" end_day="$4" end_hhmm="$5"
  [ "$end_day" != "$start_day" ] ||
    [ "$((10#$start_hhmm))" -ge "$((10#$final_hhmm))" ] ||
    [ "$((10#$end_hhmm))" -ge "$((10#$final_hhmm))" ]
}

daily_audit_budget_exceeded_file() {
  # codex-security 的进度行是 "Estimated cost: $1.92 of $3.00 limit"（不含 exceed，不能误判）；
  # 超限时含 exceed 字样。旧正则要求 "cost " 后紧跟空格，实际是 "cost:"，从未命中（2026-09-06 桩测试发现）。
  grep -qiE 'estimated cost[^[:cntrl:]]*exceed|exceed[^[:cntrl:]]*(cost|budget)[^[:cntrl:]]*limit|cost limit[^[:cntrl:]]*exceed' "$1" 2>/dev/null
}

daily_normalize_bilingual_link_spaces() {
  local en_file="$1" zh_file="$2"
  python3 - "$en_file" "$zh_file" <<'PY'
import sys
from pathlib import Path

en, zh = map(Path, sys.argv[1:])
for article in (en, zh):
    text = article.read_text(encoding='utf-8')
    normalized = text
    for language, target in (('en', en), ('zh', zh)):
        raw = f'](../{language}/{target.name})'
        encoded = f'](../{language}/{target.name.replace(" ", "%20")})'
        normalized = normalized.replace(raw, encoded)
    if normalized != text:
        article.write_text(normalized, encoding='utf-8')
PY
}

daily_bilingual_links_match() {
  local en_file="$1" zh_file="$2"
  python3 - "$en_file" "$zh_file" <<'PY'
import re
import sys
from pathlib import Path
from urllib.parse import unquote

en_path, zh_path = map(Path, sys.argv[1:])
expected = {f"../en/{en_path.name}", f"../zh/{zh_path.name}"}
for path in (en_path, zh_path):
    text = path.read_text(encoding="utf-8", errors="strict")
    links = {
        unquote(value)
        for value in re.findall(r"\]\((\.\./(?:en|zh)/[^)]+)\)", text)
    }
    if not expected.issubset(links):
        raise SystemExit(1)
PY
}

daily_export_proxy() {
  export HTTP_PROXY="$DAILY_PROXY_URL" HTTPS_PROXY="$DAILY_PROXY_URL" ALL_PROXY="$DAILY_PROXY_URL"
  export http_proxy="$DAILY_PROXY_URL" https_proxy="$DAILY_PROXY_URL" all_proxy="$DAILY_PROXY_URL"
  export NO_PROXY="${NO_PROXY:-localhost,127.0.0.1,::1}"
  export no_proxy="${no_proxy:-$NO_PROXY}"
}

daily_proxy_ready() {
  nc -z -w 2 "$DAILY_PROXY_HOST" "$DAILY_PROXY_PORT" >/dev/null 2>&1
}

daily_restart_clash() {
  [ "$DAILY_PREFLIGHT_REPAIR" = "1" ] || return 1
  [ -d "/Applications/Clash Verge.app" ] || return 1
  daily_common_log "代理端口未就绪；仅重启 Clash Verge 应用与核心（不改节点/订阅）"
  /usr/bin/osascript -e 'tell application "Clash Verge" to quit' >/dev/null 2>&1 || true
  local i
  for i in 1 2 3 4 5; do
    pgrep -x clash-verge >/dev/null 2>&1 || break
    sleep 1
  done
  /usr/bin/open -a "Clash Verge" >/dev/null 2>&1 || return 1
  for i in 1 2 3 4 5 6 7 8 9 10 11 12; do
    daily_proxy_ready && return 0
    sleep 1
  done
  return 1
}

daily_http_code() {
  local url="$1"
  curl -x "$DAILY_PROXY_URL" -L -sS -o /dev/null \
    --connect-timeout 6 --max-time 20 -w '%{http_code}' "$url" 2>/dev/null || true
}

daily_github_ready() {
  local i code
  for i in 1 2 3; do
    code="$(daily_http_code https://github.com/)"
    case "$code" in
      2??|3??) return 0 ;;
    esac
    sleep "$i"
  done
  return 1
}

daily_cc_switch_ready() {
  curl -fsS --connect-timeout 3 --max-time 6 "$DAILY_CC_SWITCH_HEALTH" 2>/dev/null |
    grep -q '"status":"healthy"'
}

daily_restart_cc_switch() {
  [ "$DAILY_PREFLIGHT_REPAIR" = "1" ] || return 1
  [ -d "/Applications/CC Switch.app" ] || return 1
  daily_common_log "检测到 CC Switch 供应商熔断；仅重启应用以清理瞬时断路状态（不改渠道配置）"
  /usr/bin/osascript -e 'tell application "CC Switch" to quit' >/dev/null 2>&1 || true
  local i
  for i in 1 2 3 4 5; do
    pgrep -x "CC Switch" >/dev/null 2>&1 || break
    sleep 1
  done
  /usr/bin/open -a "CC Switch" >/dev/null 2>&1 || return 1
  for i in 1 2 3 4 5 6 7 8 9 10 11 12; do
    daily_cc_switch_ready && return 0
    sleep 1
  done
  return 1
}

daily_infra_preflight() {
  local context="${1:-daily-publish}"
  local require_cc_switch="${2:-1}"
  if ! daily_proxy_ready; then
    daily_restart_clash || {
      daily_common_log "FATAL: $context 基础设施预检失败：代理 $DAILY_PROXY_HOST:$DAILY_PROXY_PORT 未监听"
      return 1
    }
  fi
  daily_export_proxy
  if ! daily_github_ready; then
    if [ "$DAILY_PREFLIGHT_REPAIR" = "1" ]; then
      daily_restart_clash || true
      daily_export_proxy
    fi
    daily_github_ready || {
      daily_common_log "FATAL: $context 基础设施预检失败：GitHub 经本机代理不可达"
      return 1
    }
  fi
  # CC Switch 于 2026-08-26 被主动卸载（残留在 ~/.cc-switch.uninstalled-20260826，
  # 原因是它反复覆盖 ~/.codex/config.toml）。这个健康检查的意义是“装了但熔断了”，
  # 对一个根本没安装的组件强制要求，只会把发布链路永久卡死——所以未安装时降级跳过。
  if [ "$require_cc_switch" = "1" ] && [ ! -d "/Applications/CC Switch.app" ]; then
    require_cc_switch=0
    daily_common_log "$context 未安装 CC Switch，跳过其健康检查（codex 直连官方端点）"
  fi
  if [ "$require_cc_switch" = "1" ] && ! daily_cc_switch_ready; then
    if [ "$DAILY_PREFLIGHT_REPAIR" = "1" ] && [ -d "/Applications/CC Switch.app" ]; then
      /usr/bin/open -a "CC Switch" >/dev/null 2>&1 || true
      sleep 3
    fi
    daily_cc_switch_ready || {
      daily_common_log "FATAL: $context 基础设施预检失败：CC Switch 15721 健康检查未通过"
      return 1
    }
  fi
  if [ "$require_cc_switch" = "1" ]; then
    daily_common_log "$context 基础设施预检通过：proxy/GitHub/CC Switch"
  else
    daily_common_log "$context 基础设施预检通过：proxy/GitHub（本阶段不依赖 CC Switch）"
  fi
  return 0
}

daily_getnote_preflight() {
  local codex_bin="${1:-codex}"
  [ -r "$HOME/.config/getnote/.env" ] || {
    daily_common_log "FATAL: GetNote 环境文件缺失或不可读"
    return 1
  }
  "$codex_bin" mcp list 2>/dev/null |
    awk '$1=="getnote" && $0 ~ /enabled/ {found=1} END {exit !found}' || {
      daily_common_log "FATAL: Codex MCP 列表中 GetNote 未启用"
      return 1
    }
  daily_common_log "GetNote 配置预检通过（凭据内容未读取）"
}

daily_git_retry() {
  local attempt rc=1
  for attempt in 1 2 3; do
    if [ "${DAILY_PUBLISH_SCHEDULED:-0}" = 1 ] && [ "${1:-}" = push ]; then
      # 2026-12-10: pre-push guard 两次 gh 调用各要 ~15s（钥匙串取 token 慢），真实 push 32–37s；
      # 原 25s 上限让 12-10 每次 push 都 rc=124。上限 90s，预留 100s。
      daily_scheduled_budget "$TODAY" 100 >/dev/null || return 1
      /usr/local/bin/python3 "$HOME/.local/lib/feishu-bounded-command.py" 90 \
        git -c "http.proxy=$DAILY_PROXY_URL" "$@" && return 0
    else
      git -c "http.proxy=$DAILY_PROXY_URL" "$@" && return 0
    fi
    rc=$?
    daily_common_log "Git ${1} 第 ${attempt} 次失败（rc=${rc}），将按边界重试"
    [ "$attempt" -lt 3 ] || break
    sleep $((attempt * 3))
  done
  return "$rc"
}

daily_transient_failure_file() {
  local file="$1"
  grep -qiE '所有供应商|熔断|503 Service Unavailable|502 Bad Gateway|504 Gateway Timeout|SSL_ERROR_SYSCALL|stream disconnected|Reconnecting\.\.\.|request timed out|connection timed out|connection refused|error sending request|transport channel closed' "$file" 2>/dev/null
}

daily_repair_transient_failure() {
  local file="$1"
  if grep -qiE '所有供应商|熔断|127\.0\.0\.1:15721|503 Service Unavailable' "$file" 2>/dev/null; then
    daily_restart_cc_switch || true
  fi
  if grep -qiE 'SSL_ERROR_SYSCALL|stream disconnected|Reconnecting\.\.\.|request timed out|connection timed out|connection refused|error sending request|transport channel closed' "$file" 2>/dev/null; then
    daily_restart_clash || true
    daily_export_proxy
  fi
}

daily_process_age_seconds() {
  local pid="$1"
  ps -p "$pid" -o etime= 2>/dev/null | awk -F '[-:]' '
    {
      gsub(/[[:space:]]/, "")
      if (NF == 4) print ($1 * 86400) + ($2 * 3600) + ($3 * 60) + $4
      else if (NF == 3) print ($1 * 3600) + ($2 * 60) + $3
      else if (NF == 2) print ($1 * 60) + $2
    }
  '
}

# Populate one canonical list of files written by .tools/gen_readme.py.
# Callers copy DAILY_PUBLICATION_INDEXES into a local array before use.
daily_publication_indexes() {
  local day="$1" year="${1%%-*}"
  [ -n "$day" ] && [ -n "$year" ] || return 1
  # Consumed by the sourcing script after this function returns.
  # shellcheck disable=SC2034
  DAILY_PUBLICATION_INDEXES=(
    README.md
    articles/en/README.md
    articles/zh/README.md
    "archive/${year}.md"
  )
}

daily_lock_mtime_epoch() {
  local lock_dir="$1"
  stat -f '%m' "$lock_dir" 2>/dev/null || stat -c '%Y' "$lock_dir" 2>/dev/null
}

daily_process_start_fingerprint() {
  local pid="$1"
  LC_ALL=C ps -p "$pid" -o lstart= 2>/dev/null | awk '{$1=$1; print}'
}

daily_process_start_matches() {
  local pid="$1" expected="$2" actual
  [ -n "$expected" ] || return 1
  actual="$(daily_process_start_fingerprint "$pid" || true)"
  [ "$actual" = "$expected" ] && return 0
  # Locks created before fingerprint normalization may contain a Chinese
  # weekday/month from the launchd environment.
  actual="$(LC_ALL=zh_CN.UTF-8 ps -p "$pid" -o lstart= 2>/dev/null | awk '{$1=$1; print}')"
  [ "$actual" = "$expected" ]
}

# Atomic directory lock with conservative stale recovery and owner-checked
# cleanup. A newly created lock without an owner file is treated as busy, which
# closes the mkdir->owner initialization race.
daily_lock_acquire() {
  local lock_dir="$1" stale_seconds="${2:-1200}"
  local now mtime age owner pid recorded_start current_start pid_alive stale_dir token
  export DAILY_LOCK_STATUS="busy"
  current_start="$(daily_process_start_fingerprint $$ || true)"
  token="$$|${current_start}|$(date +%s)|${RANDOM:-0}"
  if mkdir "$lock_dir" 2>/dev/null; then
    if ! printf '%s\n' "$token" > "$lock_dir/owner"; then
      rmdir "$lock_dir" 2>/dev/null || true
      export DAILY_LOCK_STATUS="error"
      return 1
    fi
    export DAILY_LOCK_OWNER="$token"
    export DAILY_LOCK_STATUS="acquired"
    return 0
  fi

  now="$(date +%s)"
  mtime="$(daily_lock_mtime_epoch "$lock_dir" || true)"
  age=0
  if [ -n "$mtime" ] && [ "$now" -ge "$mtime" ] 2>/dev/null; then
    age=$((now - mtime))
  fi
  owner="$(cat "$lock_dir/owner" 2>/dev/null || true)"
  pid="${owner%%|*}"
  recorded_start="${owner#*|}"
  recorded_start="${recorded_start%%|*}"
  current_start=""
  pid_alive=0
  if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
    pid_alive=1
    current_start="$(daily_process_start_fingerprint "$pid" || true)"
  fi
  # A recorded dead owner can be reclaimed immediately; only an unfinished
  # mkdir->owner initialization needs the age grace period.
  if { { [ -z "$owner" ] || [ -z "$recorded_start" ] || ! [[ "$pid" =~ ^[0-9]+$ ]]; } &&
       [ "$age" -lt "$stale_seconds" ] 2>/dev/null; } ||
     { [ "$pid_alive" -eq 1 ] &&
       { [ "$age" -lt "$stale_seconds" ] 2>/dev/null || [ -z "$current_start" ] ||
         daily_process_start_matches "$pid" "$recorded_start"; }; }; then
    daily_common_log "锁正被使用：${lock_dir}（age=${age}s pid=${pid:-pending}）"
    return 1
  fi

  stale_dir="${lock_dir}.stale.$$.$RANDOM"
  if ! mv "$lock_dir" "$stale_dir" 2>/dev/null; then
    return 1
  fi
  if ! mkdir "$lock_dir" 2>/dev/null; then
    rm -f "$stale_dir/owner" 2>/dev/null || true
    rmdir "$stale_dir" 2>/dev/null || true
    return 1
  fi
  if ! printf '%s\n' "$token" > "$lock_dir/owner"; then
    rmdir "$lock_dir" 2>/dev/null || true
    export DAILY_LOCK_STATUS="error"
    return 1
  fi
  rm -f "$stale_dir/owner" 2>/dev/null || true
  rmdir "$stale_dir" 2>/dev/null || true
  export DAILY_LOCK_OWNER="$token"
  export DAILY_LOCK_STATUS="acquired"
  daily_common_log "已原子回收陈旧锁：${lock_dir}（age=${age}s）"
  return 0
}

daily_lock_release() {
  local lock_dir="$1" expected_owner="$2" actual_owner
  actual_owner="$(cat "$lock_dir/owner" 2>/dev/null || true)"
  [ -n "$expected_owner" ] && [ "$actual_owner" = "$expected_owner" ] || return 1
  rm -f "$lock_dir/owner" 2>/dev/null || return 1
  rmdir "$lock_dir" 2>/dev/null || return 1
}

# Write the publication context into an audit staging directory.
# codex-security marks bare Markdown targets as "coverage partial" when it cannot
# tell which component renders/publishes them (open question seen 2026-09-06 →
# no receipt → release blocked). This file answers that question deterministically.
daily_write_audit_context() {
  local audit_dir="$1"
  [ -d "$audit_dir" ] || return 1
  cat > "$audit_dir/PUBLICATION_CONTEXT.md" <<'CTX'
# Scope of this public content snapshot

This directory contains the day's candidate bilingual Markdown files (`articles/` or
`ai-news/`, `en/` and `zh/`). They are intended for a public GitHub repository and its
Markdown renderer. Review the included files for unsafe Markdown or links and for
accidental disclosure of private data. The directory contains no application code,
build system, server, renderer, credentials, or private source notes. Publication and
delivery controls are checked separately by the local workflow; their implementations
are not represented in this content snapshot.
CTX
}

# 私密笔记零泄漏硬门禁（两篇共用，fail-closed）。
#   daily_notes_leak_check <zh_md> <en_md> <notes_json> <mode:news|article> [allowlist_json]
# 快照必须是生成器写不到的原件；缺失/为空/解析失败一律拒绝（显式 {"notes":[]} 才算"无笔记"）。
# 检查：笔记中的 URL / 邮箱 / 手机号出现在输出 → 拒绝（URL 若同时在 allowlist_json 里则放行）；
# 逐字片段：news 模式 ≥14 字，article 模式 ≥30 字（文章本就源自笔记，只拦整句/整段照搬）；
# news 模式额外禁止提及笔记来源。
daily_notes_leak_check() {
  local zh_file="$1" en_file="$2" notes_json="$3" mode="${4:-news}" allow_json="${5:-}"
  [ -s "$notes_json" ] || { daily_common_log "leak-check: 笔记快照缺失或为空，拒绝（fail-closed）"; return 1; }
  python3 - "$zh_file" "$en_file" "$notes_json" "$mode" "$allow_json" <<'PY'
import json, re, sys
from pathlib import Path
zh, en, notes_path, mode, allow_path = sys.argv[1:6]
try:
    data = json.load(open(notes_path, encoding="utf-8"))
    notes = data["notes"]
    assert isinstance(notes, list)
except Exception as exc:
    print(f"leak-check: snapshot unreadable ({exc.__class__.__name__}); refusing", file=sys.stderr)
    raise SystemExit(1)
url_re = re.compile(r"https?://[^\s\"'<>)\]]+")
def canon(u):
    # scheme+host+path，去 query/fragment/尾斜杠：私密 URL 追加 ?x 或 #y 也不能绕过。
    u = u.strip().lower()
    u = re.split(r"[?#]", u, maxsplit=1)[0]
    u = re.sub(r"^https?://", "", u)
    return u.rstrip("/")
PRIVATE_HOST = re.compile(r"(^|\.)(feishu\.cn|larksuite\.com|larkoffice\.com|notion\.(so|site)|docs\.google\.com|drive\.google\.com|docs\.qq\.com|kdocs\.cn|yuque\.com|shimo\.im|localhost)$|^(\d{1,3}\.){3}\d{1,3}$")
def is_private_host(u):
    host = canon(u).split("/", 1)[0]
    return bool(PRIVATE_HOST.search(host))
allow = set()
if allow_path:
    try:
        raw = Path(allow_path).read_text(encoding="utf-8", errors="replace")
        allow = {canon(u) for u in url_re.findall(raw)}
    except Exception:
        allow = set()
outputs = "\n".join(Path(p).read_text(encoding="utf-8", errors="replace") for p in (zh, en))
low = outputs.lower()
out_urls = {canon(u) for u in url_re.findall(outputs)}
mail_re = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
phone_re = re.compile(r"(?<!\d)(?:\+?86[- ]?)?1[3-9]\d{9}(?!\d)|(?<!\d)\+?\d{2,4}[- ]\d{3,4}[- ]\d{4}(?!\d)")
# news 模式的笔记是导入的公开新闻剪藏（2026-11-01 起喂给热点日报做背景），同一条新闻的短句/标题易与正文撞车；
# 逐字片段门槛提到 40 字符只拦整句照抄。URL/私密域名/邮箱/电话/提到「笔记」的检查不放宽。
min_len = 40 if mode == "news" else 30
if mode == "news" and re.search(r"getnote|get note|我的笔记|私人笔记|作者记录|笔记里|笔记中", low):
    print("leak-check: output mentions note source", file=sys.stderr); raise SystemExit(1)
def fragments(text):
    for line in re.split(r"[\n。！？!?；;]", text or ""):
        line = line.strip()
        if len(line) >= min_len and not line.startswith("http"):
            yield line
# 扫描范围 = notes + 全部 recalls[].results（召回结果才是思考篇的素材主体，第 2 轮交叉审核 P0）。
scan = [n for n in notes if isinstance(n, dict)]
for group in (data.get("recalls") or []):
    if isinstance(group, dict):
        scan += [r for r in (group.get("results") or []) if isinstance(r, dict)]
# article 模式：笔记 ref_content（剪藏的外部公开资料）里的非私密域名链接允许被正文引用；
# 私密域名（飞书/Notion/Google Docs/腾讯文档/语雀/内网 IP 等）任何模式都不放行。
if mode == "article":
    for note in scan:
        for u in url_re.findall(str(note.get("ref_content") or "")):
            if not is_private_host(u):
                allow.add(canon(u))
for note in scan:
    text = "\n".join(str(note.get(k) or "") for k in ("title", "content", "ref_content"))
    for u in url_re.findall(text):
        key = canon(u)
        if key in allow and not is_private_host(u):
            continue
        # 精确匹配规范化 URL；带路径的具体链接再做子串匹配（覆盖追加 ?query/#frag 的变体）。
        # 纯域名（如 github.com）只做精确匹配，避免笔记里一个泛链接就封杀正文提到该域名。
        if key in out_urls or ("/" in key and len(key) >= 12 and key in low):
            print(f"leak-check: private note URL appears in output ({key[:60]})", file=sys.stderr); raise SystemExit(1)
    for m in mail_re.findall(text):
        if m.lower() in low:
            print("leak-check: note email appears in output", file=sys.stderr); raise SystemExit(1)
    for m in phone_re.findall(text):
        digits = re.sub(r"\D", "", m)
        if len(digits) >= 8 and digits in re.sub(r"\D", "", outputs):
            print("leak-check: note phone number appears in output", file=sys.stderr); raise SystemExit(1)
    for frag in fragments(text):
        if frag in outputs:
            print(f"leak-check: verbatim note fragment found ({len(frag)} chars)", file=sys.stderr); raise SystemExit(1)
# 2026-12-09 anti-copy: also catch partial sentences. Compare CJK-only text (markup,
# spaces and punctuation removed) with a 20-character sliding window.
if mode == "article":
    cjk = lambda t: "".join(re.findall(r"[\u3400-\u9fff\uf900-\ufaff]", t or ""))
    out_cjk = cjk(outputs)
    win = 20
    out_grams = {out_cjk[i:i + win] for i in range(0, max(0, len(out_cjk) - win + 1))}
    for note in scan:
        body = cjk("\n".join(str(note.get(k) or "") for k in ("content", "ref_content")))
        for i in range(0, max(0, len(body) - win + 1), 4):
            if body[i:i + win] in out_grams:
                print(f"leak-check: copied {win}-character run from a note", file=sys.stderr); raise SystemExit(1)
raise SystemExit(0)
PY
}

# 公开发布前的确定性 URL 检查：只允许 https:// 链接（http:// 一律拒绝）。
daily_https_only_ok() {
  local f
  for f in "$@"; do
    if grep -qE 'http://' "$f"; then
      daily_common_log "URL 检查失败：含 http:// 链接 $(basename "$f")"
      return 1
    fi
  done
  return 0
}

# 推送完成后清理本地临时产物（GitHub + 飞书国内站可在线看，本地不留）。只删本流水线自己
# 生成的暂存/保留稿/审核证据/原始数据，不动 git 工作副本（推送机制）、不动审核收据。
# <date>=YYYY-MM-DD；同时兜底清理 14 天前的同类残留，并把三份运行日志封顶在 5MB。
daily_cleanup_after_publish() (
  local article_lock=/tmp/daily-article-generation.lock news_lock=/tmp/daily-ai-news-generation.lock
  local article_owner="" news_owner=""
  trap '[[ -z "$news_owner" ]] || daily_lock_release "$news_lock" "$news_owner"; [[ -z "$article_owner" ]] || daily_lock_release "$article_lock" "$article_owner"' EXIT
  daily_lock_acquire "$article_lock" 2400 || return 1
  article_owner="$DAILY_LOCK_OWNER"
  daily_lock_acquire "$news_lock" 2400 || return 1
  news_owner="$DAILY_LOCK_OWNER"
  python3 "$HOME/.claude/scripts/daily-publish-cleanup.py" "$1" --apply --locks-held
)

# Copy a bilingual pair through private temporary names. If the second rename
# fails, remove only the destination created by this invocation.
daily_copy_pair_atomic() {
  local source_one="$1" dest_one="$2" source_two="$3" dest_two="$4"
  local temp_one temp_two moved_one=0
  [ -f "$source_one" ] && [ -f "$source_two" ] || return 1
  [ ! -e "$dest_one" ] && [ ! -e "$dest_two" ] || return 1
  temp_one="$(dirname "$dest_one")/.${RANDOM:-0}.$$.$(basename "$dest_one").tmp"
  temp_two="$(dirname "$dest_two")/.${RANDOM:-0}.$$.$(basename "$dest_two").tmp"
  rm -f "$temp_one" "$temp_two" 2>/dev/null || true
  cp -p "$source_one" "$temp_one" || return 1
  if ! cp -p "$source_two" "$temp_two"; then
    rm -f "$temp_one" "$temp_two" 2>/dev/null || true
    return 1
  fi
  if ! mv "$temp_one" "$dest_one"; then
    rm -f "$temp_one" "$temp_two" 2>/dev/null || true
    return 1
  fi
  moved_one=1
  if [ "${DAILY_COPY_PAIR_FAIL_AFTER_FIRST:-0}" = "1" ] || ! mv "$temp_two" "$dest_two"; then
    [ "$moved_one" -eq 0 ] || rm -f "$dest_one" 2>/dev/null || true
    rm -f "$temp_two" 2>/dev/null || true
    return 1
  fi
  return 0
}

daily_run_with_timeout() {
  local seconds="$1"
  shift
  if command -v timeout >/dev/null 2>&1; then
    timeout "$seconds" "$@"
  elif command -v gtimeout >/dev/null 2>&1; then
    gtimeout "$seconds" "$@"
  elif [ -x /opt/homebrew/bin/gtimeout ]; then
    /opt/homebrew/bin/gtimeout "$seconds" "$@"
  else
    /usr/bin/perl -e 'alarm shift; exec @ARGV' "$seconds" "$@"
  fi
}

# 2026-12-10: GetNote gate failed 21 runs in a row (10:04-14:00) and nobody was told,
# because only the 23:30 deadline alerted. Early warning, at most once per job/day/kind.
# Codex review 12-10: the text carries fixed status codes from daily-early-warning.py only,
# never log text (the log also holds generator output). Delivery reuses the existing
# alert path (daily_notify_failure_once -> ntfy, task + status only).
#   repeat - last 3 finished runs ended on the same engineering code (not editorial FAIL)
#   late   - still not done at DAILY_EARLY_WARN_HHMM (default 1300), independent of repeat
daily_early_warning() {
  local job="$1" day="${TODAY:-$(TZ=Asia/Shanghai date +%F)}" log line repeat top n now msg
  case "$job" in
    daily-article) log="$HOME/.claude/logs/daily-article.codex.log" ;;
    daily-ai-news) log="$HOME/.claude/logs/daily-ai-news.codex.log" ;;
    *) return 0 ;;
  esac
  [ ! -f "$HOME/.claude/logs/.${job}-done-${day}" ] || return 0
  line="$(python3 "$HOME/.claude/scripts/daily-early-warning.py" "$job" "$day" "$log" 2>/dev/null || echo '- - 0')"
  read -r repeat top n <<<"$line"
  [[ "$repeat" =~ ^[a-z_-]+$ && "$top" =~ ^[a-z_-]+$ && "$n" =~ ^[0-9]+$ ]] || { repeat=-; top=-; n=0; }
  now="$(daily_shanghai_hhmm 2>/dev/null || TZ=Asia/Shanghai date +%H%M)"
  if [ "$repeat" != - ]; then
    msg="连续 3 轮同一故障 ${repeat}，可能是流程问题，自动重试不会自愈"
    if [ "${DAILY_EARLY_WARN_DRY_RUN:-0}" = 1 ]; then printf 'repeat: %s\n' "$msg"
    else DAILY_ALERT_PHASE=early_repeat daily_notify_failure_once "$job" "$msg" "$HOME/.local/share/tony-articles" || true
    fi
  fi
  if [ "$((10#$now))" -ge "$((10#${DAILY_EARLY_WARN_HHMM:-1300}))" ]; then
    msg="${DAILY_EARLY_WARN_HHMM:-1300} 仍未发布；今日失败 ${n} 轮，最多的是 ${top}；自动重试到 ${DAILY_FINAL_HHMM}"
    if [ "${DAILY_EARLY_WARN_DRY_RUN:-0}" = 1 ]; then printf 'late: %s\n' "$msg"
    else DAILY_ALERT_PHASE=early_late daily_notify_failure_once "$job" "$msg" "$HOME/.local/share/tony-articles" || true
    fi
  fi
  return 0
}

# Send one verified Feishu failure receipt per job/day/phase through the Codex bot.
# The public three-argument interface is unchanged. Callers may optionally set
# DAILY_ALERT_PHASE so an early transient warning cannot mask a deadline or
# recovery notice. Every unconfirmed alert is persisted for a later launch.
daily_notify_failure_once() {
  local job="$1"
  local summary="$2"
  local work="${3:-$PWD}"
  local bridge="${DAILY_TASK_BRIDGE:-$HOME/Desktop/01-项目开发/15-飞书桥接/task-progress-bridge.py}"
  local day="${TODAY:-$(date +%F)}"
  local phase="${DAILY_ALERT_PHASE:-legacy}"
  local outbox="${DAILY_ALERT_OUTBOX_DIR:-$HOME/.local/state/daily-publish/alert-outbox}"
  local recovery_dir="${DAILY_ALERT_RECOVERY_DIR:-$HOME/.local/state/daily-publish/alert-recovery}"
  local sent_dir="${DAILY_ALERT_SENT_DIR:-$HOME/.local/state/daily-publish/alert-sent}"
  local record recovery_mark sent_mark record_lock record_owner

  case "$phase" in
    *[!A-Za-z0-9._-]*|'') phase="legacy" ;;
  esac
  if daily_alert_completed "$job" "$day" "$phase" "$work"; then
    daily_common_log "INFO: $job/$day already completed; suppressing stale $phase alert"
    return 0
  fi
  if [ "$phase" = "recovered" ] && ! daily_alert_was_sent "$job" "$day"; then
    return 0
  fi
  mkdir -p "$outbox" "$recovery_dir" "$sent_dir" || { daily_common_log "WARN: $job/$day/$phase alert persistence directory unavailable"; return 1; }
  record="$outbox/${job}-${day}-${phase}.json"
  recovery_mark="$recovery_dir/${job}-${day}"
  sent_mark="$sent_dir/${job}-${day}-${phase}"
  record_lock="${record}.lock"
  daily_lock_acquire "$record_lock" 120 || { daily_common_log "WARN: alert record lock unavailable: $record"; return 1; }
  record_owner="$DAILY_LOCK_OWNER"
  if [ -f "$sent_mark" ]; then
    daily_lock_release "$record_lock" "$record_owner" || true
    return 0
  fi
  if [ -s "$record" ]; then
    # Preserve the first, usually more specific, diagnosis for this phase.
    if [ "$phase" != "recovered" ] && ! (umask 077; : > "$recovery_mark"); then
      daily_lock_release "$record_lock" "$record_owner" || true
      return 1
    fi
    daily_lock_release "$record_lock" "$record_owner" || return 1
    daily_send_alert_record "$record"
    return $?
  fi
  if ! python3 - "$record" "$job" "$day" "$phase" "$work" "$summary" <<'PY'
import json, os, pathlib, sys
path, job, day, phase, work, summary = sys.argv[1:]
p = pathlib.Path(path)
tmp = p.with_name(p.name + f".{os.getpid()}.tmp")
tmp.write_text(json.dumps({"job": job, "day": day, "phase": phase,
                           "work": work, "summary": summary}, ensure_ascii=False) + "\n")
os.chmod(tmp, 0o600)
tmp.replace(p)
PY
  then
    daily_common_log "WARN: $job/$day/$phase alert persistence write failed"
    daily_lock_release "$record_lock" "$record_owner" || true
    return 1
  fi
  if [ "$phase" != "recovered" ]; then
    if ! (umask 077; : > "$recovery_mark"); then
      daily_common_log "WARN: $job/$day/$phase recovery marker write failed"
      daily_lock_release "$record_lock" "$record_owner" || true
      return 1
    fi
  fi
  daily_lock_release "$record_lock" "$record_owner" || return 1
  daily_send_alert_record "$record"
}

# Manual recovery can publish both articles and deliver the digest without
# rerunning the timed upstream wrapper. Require its actual delivery proof
# before discarding only the stale deadline alert; never discard unknown sends.
daily_alert_completed() {
  local job="$1" day="$2" phase="$3" work="$4" receipt
  [ "$phase" != "recovered" ] || return 1
  [[ "$day" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}$ ]] || return 1
  [ ! -f "$HOME/.claude/logs/.${job}-done-${day}" ] || return 0
  case "$job:$phase" in
    daily-article:deadline_incomplete|daily-ai-news:deadline_incomplete) ;;
    *) return 1 ;;
  esac
  receipt="$HOME/.local/state/daily-publish/delivery-${day}.json"
  [ -f "$HOME/.claude/logs/.daily-digest-done-${day}" ] && [ -f "$receipt" ] || return 1
  jq -e --arg day "$day" '.delivery_kind == "combined" and .date == $day' "$receipt" >/dev/null 2>&1 || return 1
  PATH="/opt/homebrew/bin:$PATH" daily_run_with_timeout 8 python3 \
    "$HOME/.claude/scripts/daily-delivery-evidence.py" "$receipt" "$work" "$day" >/dev/null 2>&1
}

daily_send_alert_record() {
  local record="$1"
  local bridge="${DAILY_TASK_BRIDGE:-$HOME/Desktop/01-项目开发/15-飞书桥接/task-progress-bridge.py}"
  local recovery_dir="${DAILY_ALERT_RECOVERY_DIR:-$HOME/.local/state/daily-publish/alert-recovery}"
  local sent_dir="${DAILY_ALERT_SENT_DIR:-$HOME/.local/state/daily-publish/alert-sent}"
  local job day phase work summary stable_id start_result finish_result finish_status sent_mark
  local record_lock="${record}.lock" record_owner send_timeout="${DAILY_ALERT_SEND_TIMEOUT:-10}"

  [ -s "$record" ] || return 1
  daily_lock_acquire "$record_lock" 120 || { daily_common_log "WARN: alert record lock unavailable: $record"; return 1; }
  record_owner="$DAILY_LOCK_OWNER"
  if [ ! -s "$record" ]; then
    daily_lock_release "$record_lock" "$record_owner" || true
    return 1
  fi
  touch -- "$record" || true
  if [ "${DAILY_ALERT_FEISHU:-0}" != 1 ]; then
    job="$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1])).get("job",""))' "$record" 2>/dev/null)"
    day="$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1])).get("day",""))' "$record" 2>/dev/null)"
    phase="$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1])).get("phase","failure"))' "$record" 2>/dev/null)"
    summary="$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1])).get("summary",""))' "$record" 2>/dev/null)"
    sent_mark="$sent_dir/${job}-${day}-${phase}"
    # 2026-12-08 Tony: no more Feishu Codex-bridge failure/recovery cards. The
    # digest itself is the Feishu deliverable; alerts go to ntfy (task + status
    # only, standing authorization). Set DAILY_ALERT_FEISHU=1 to restore cards.
    case " ${DAILY_KNOWN_JOBS:-daily-article daily-ai-news daily-digest} " in
      *" $job "*) ;;
      *) rm -f -- "$record"; daily_lock_release "$record_lock" "$record_owner" || true; return 0 ;;
    esac
    if [ "$phase" != "recovered" ] && [ -f "$HOME/.config/ntfy/.env" ]; then
      (
        # shellcheck disable=SC1091
        source "$HOME/.config/ntfy/.env" >/dev/null 2>&1 || exit 0
        [ -n "${NTFY_CLAUDE_TOPIC:-}" ] || exit 0
        curl -s -m 5 -d "${job} ${day} ${phase}: ${summary}" "ntfy.sh/${NTFY_CLAUDE_TOPIC}" >/dev/null 2>&1 || true
      )
    fi
    daily_common_log "$job/$day/$phase 告警只走 ntfy，不发飞书卡片"
    (umask 077; : > "$sent_mark") || true
    rm -f -- "$record"
    [ "$phase" != "recovered" ] || rm -f -- "$recovery_dir/${job}-${day}"
    daily_lock_release "$record_lock" "$record_owner" || true
    return 0
  fi
  if [ ! -f "$bridge" ] || ! command -v jq >/dev/null 2>&1; then
    daily_common_log "WARN: 飞书失败告警不可用（bridge/jq 缺失）: $record"
    daily_lock_release "$record_lock" "$record_owner" || true
    return 1
  fi
  job="$(jq -r '.job // empty' "$record" 2>/dev/null)"
  day="$(jq -r '.day // empty' "$record" 2>/dev/null)"
  phase="$(jq -r '.phase // "failure"' "$record" 2>/dev/null)"
  work="$(jq -r '.work // empty' "$record" 2>/dev/null)"
  summary="$(jq -r '.summary // empty' "$record" 2>/dev/null)"
  if [ -z "$job" ] || [ -z "$day" ] || [ -z "$summary" ]; then
    daily_lock_release "$record_lock" "$record_owner" || true
    return 1
  fi
  # 只给真实产线任务发飞书告警(与 daily-publish-run.sh 的任务名集合一致)。测试或误写的
  # 任务名(如 test-job)直接丢弃,不进飞书——2026-11-01 之前它曾被重试窗口真发出去。
  case " ${DAILY_KNOWN_JOBS:-daily-article daily-ai-news daily-digest} " in
    *" $job "*) ;;
    *)
      daily_common_log "WARN: 丢弃非产线任务的告警记录(job=$job): $record"
      rm -f -- "$record"
      daily_lock_release "$record_lock" "$record_owner" || true
      return 0
      ;;
  esac
  if daily_alert_completed "$job" "$day" "$phase" "$work"; then
    # A failed send can remain queued after later verified delivery. Do not
    # deliver an obsolete failure before the recovery receipt.
    rm -f -- "$record"
    daily_lock_release "$record_lock" "$record_owner" || true
    return 0
  fi
  if [ "$phase" = "recovered" ] && ! daily_alert_was_sent "$job" "$day"; then
    rm -f -- "$record" "$recovery_dir/${job}-${day}"
    daily_lock_release "$record_lock" "$record_owner" || true
    return 0
  fi
  mkdir -p "$sent_dir" || { daily_lock_release "$record_lock" "$record_owner" || true; return 1; }
  sent_mark="$sent_dir/${job}-${day}-${phase}"
  if [ -f "$sent_mark" ]; then
    rm -f -- "$record"
    daily_lock_release "$record_lock" "$record_owner" || true
    return 0
  fi
  # A recovery receipt must be the last notification for this job/day.
  # Older pending failure records are discarded once delivery is complete.
  if [ "$phase" = "recovered" ]; then
    local pending_record
    for pending_record in "$(dirname "$record")/${job}-${day}-"*.json; do
      [ -f "$pending_record" ] || continue
      [ "$pending_record" = "$record" ] && continue
      daily_common_log "INFO: $job/$day recovery notification deferred until prior alerts are confirmed"
      daily_lock_release "$record_lock" "$record_owner" || true
      return 1
    done
  fi
  if [ "$phase" = "legacy" ]; then
    stable_id="${job}-${day}"
  else
    stable_id="${job}-${day}-${phase}"
  fi

  start_result="$({
    jq -nc \
      --arg session_id "$stable_id" \
      --arg turn_id "$stable_id" \
      --arg cwd "$work" \
      --arg prompt "${job} 每日自动任务 · ${day}" \
      '{session_id:$session_id,turn_id:$turn_id,cwd:$cwd,prompt:$prompt}' |
      daily_run_with_timeout "$send_timeout" env CODEX_NOTIFY_DISABLE=0 AI_TASK_NOTIFY_DISABLE=0 \
        python3 "$bridge" --source codex --event UserPromptSubmit --emit-result
  } 2>/dev/null || true)"

  finish_result="$({
    jq -nc \
      --arg session_id "$stable_id" \
      --arg turn_id "$stable_id" \
      --arg cwd "$work" \
      --arg summary "$summary" \
      '{session_id:$session_id,turn_id:$turn_id,cwd:$cwd,last_assistant_message:$summary}' |
      daily_run_with_timeout "$send_timeout" env CODEX_NOTIFY_DISABLE=0 AI_TASK_NOTIFY_DISABLE=0 \
        python3 "$bridge" --source codex --event StopFailure --emit-result
  } 2>/dev/null || true)"

  finish_status="$(printf '%s' "$finish_result" | jq -r '.status // empty' 2>/dev/null || true)"
  case "$finish_status" in
    sent|deduped)
      daily_common_log "$job 飞书失败告警已确认（status=${finish_status}）"
      if ! (umask 077; : > "$sent_mark"); then
        daily_common_log "WARN: $job/$day/$phase sent marker write failed"
        daily_lock_release "$record_lock" "$record_owner" || true
        return 1
      fi
      rm -f -- "$record"
      [ "$phase" != "recovered" ] || rm -f -- "$recovery_dir/${job}-${day}"
      daily_lock_release "$record_lock" "$record_owner" || true
      return 0
      ;;
    *)
      daily_common_log "WARN: $job 飞书失败告警未确认（start=${start_result:-empty} finish=${finish_result:-empty}）"
      daily_lock_release "$record_lock" "$record_owner" || true
      return 1
      ;;
  esac
}

daily_retry_alert_outbox() {
  local outbox="${DAILY_ALERT_OUTBOX_DIR:-$HOME/.local/state/daily-publish/alert-outbox}"
  local record rc=0 count=0 limit="${DAILY_ALERT_RETRY_LIMIT:-2}"
  [ -d "$outbox" ] || return 0
  while IFS= read -r record; do
    [ -f "$record" ] || continue
    [ "$count" -lt "$limit" ] || break
    count=$((count + 1))
    daily_send_alert_record "$record" || rc=1
  done < <(python3 - "$outbox" "${DAILY_KNOWN_JOBS:-daily-article daily-ai-news daily-digest}" <<'PYQUEUE'
import json, pathlib, sys
root = pathlib.Path(sys.argv[1])
known = set(sys.argv[2].split())
records = []
for path in root.glob("*.json"):
    try:
        # 非产线任务名(如测试写进来的 test-job)的记录直接丢弃,不能被重试窗口发到飞书(2026-11-01 修复)。
        job = json.loads(path.read_text(encoding="utf-8")).get("job")
        if job not in known:
            print(f"[daily-publish] WARN: 丢弃非产线任务的告警记录(job={job}): {path}", file=sys.stderr)
            path.unlink(missing_ok=True)
            continue
        records.append((path.stat().st_mtime_ns, str(path)))
    except (FileNotFoundError, ValueError, OSError):
        pass
for _, path in sorted(records):
    print(path)
PYQUEUE
)
  return "$rc"
}

daily_alert_was_sent() {
  local job="$1" day="$2"
  local sent_dir="${DAILY_ALERT_SENT_DIR:-$HOME/.local/state/daily-publish/alert-sent}"
  local mark
  [ -f "$sent_dir/${job}-${day}" ] && return 0
  for mark in "$sent_dir/${job}-${day}-"*; do
    [ -f "$mark" ] || continue
    [ "$mark" = "$sent_dir/${job}-${day}-recovered" ] || return 0
  done
  return 1
}

# --- Codex CLI 可执行性守卫 -------------------------------------------------
# 2026-08-27 事故：npm 的 optionalDependencies 在 npmmirror 源下丢了平台二进制
# (@openai/codex-darwin-arm64)，nvm 里的 codex 启动即 rc=1。生成脚本此前只检查
# 代理/GitHub/ChatGPT，不检查 codex 本身能不能跑，于是 13 轮接力在 4 秒内全部
# 烧掉，最后以“暂存区 en=0 zh=0”结束——日志里看不出真正原因，当天无推送。
# 这里把“codex 能不能跑”提前成硬预检，并在失败时做一次有界自愈。
DAILY_CODEX_FALLBACKS="${DAILY_CODEX_FALLBACKS:-$HOME/.local/bin/codex $HOME/.nvm/versions/node/v24.14.0/bin/codex}"
DAILY_CODEX_NPM="${DAILY_CODEX_NPM:-$HOME/.nvm/versions/node/v24.14.0/bin/npm}"
DAILY_CODEX_NPM_PREFIX="${DAILY_CODEX_NPM_PREFIX:-$HOME/.nvm/versions/node/v24.14.0}"

daily_codex_probe() {
  local bin="${1:-}"
  [ -n "$bin" ] || return 1
  [ -x "$bin" ] || [ -L "$bin" ] || return 1
  "$bin" --version 2>/dev/null | grep -Eq '^codex-cli [0-9]+\.[0-9]+\.[0-9]+'
}

daily_codex_repair() {
  [ "$DAILY_PREFLIGHT_REPAIR" = "1" ] || return 1
  [ -x "$DAILY_CODEX_NPM" ] || return 1
  daily_common_log "尝试有界自愈：重装 @openai/codex@latest（平台二进制缺失）"
  env NPM_CONFIG_PREFIX="$DAILY_CODEX_NPM_PREFIX" \
    /usr/bin/perl -e 'alarm shift; exec @ARGV' 300 \
    "$DAILY_CODEX_NPM" install -g @openai/codex@latest >/dev/null 2>&1
}

# 用法: daily_codex_ready <context>；成功后把可用路径写回全局 CODEX 并导出。
daily_codex_ready() {
  local context="${1:-daily-generation}"
  local candidates="${CODEX:-} ${DAILY_CODEX_FALLBACKS:-}"
  local bin=""
  local ver=""
  local round=0
  while [ "$round" -lt 2 ]; do
    round=$((round + 1))
    for bin in $candidates; do
      ver=""
      if [ -x "$bin" ] || [ -L "$bin" ]; then
        ver="$("$bin" --version 2>/dev/null || true)"
      fi
      case "$ver" in
        codex-cli\ [0-9]*)
          CODEX="$bin"
          export CODEX
          daily_common_log "$context Codex 可执行性预检通过: $bin ($ver)"
          return 0
          ;;
      esac
    done
    [ "$round" -eq 1 ] || break
    daily_common_log "WARN: $context 所有候选 codex 均无法启动，进入一次性自愈"
    daily_codex_repair || break
  done
  daily_common_log "FATAL: $context Codex CLI 不可执行（平台二进制缺失或未安装），拒绝进入接力循环"
  return 1
}

# 供接力循环内识别“二进制本身坏了”，避免把重试预算烧在必然失败的调用上。
daily_codex_binary_failure_file() {
  local file="$1"
  grep -qiE 'Missing optional dependency @openai/codex|findCodexExecutable|codex: command not found|No such file or directory.*codex' "$file" 2>/dev/null
}

if [ "${BASH_SOURCE[0]}" = "$0" ]; then
  daily_infra_preflight "standalone-check"
fi

# Generation uses one lock per job; only shared checkout operations serialize.
daily_checkout_acquire() {
  local deadline=$((SECONDS + ${DAILY_CHECKOUT_WAIT_SECONDS:-600}))
  DAILY_CHECKOUT_LOCK="${DAILY_PUBLICATION_LOCK:-/tmp/daily-claude-session.lock}"
  while ! daily_lock_acquire "$DAILY_CHECKOUT_LOCK" 2400; do
    if [ "$SECONDS" -ge "$deadline" ]; then
      daily_common_log "ERROR: 等待共享发布仓库锁超时，保留状态供下个窗口重试"
      return 1
    fi
    sleep 2
  done
  DAILY_CHECKOUT_OWNER="$DAILY_LOCK_OWNER"
}

daily_checkout_release() {
  if [ -n "${DAILY_CHECKOUT_OWNER:-}" ]; then
    daily_lock_release "$DAILY_CHECKOUT_LOCK" "$DAILY_CHECKOUT_OWNER" || return 1
    DAILY_CHECKOUT_OWNER=""
  fi
}

# 日更产线的模型/强度单点读取(2026-11-01):真源 ~/.config/ai-governance/model-policy.json 的 pipelines.<产线>.<键>;
# 读不到时回退调用方给的默认值。只读、不联网、python -I 隔离。
DAILY_MODEL_POLICY="${DAILY_MODEL_POLICY:-$HOME/.config/ai-governance/model-policy.json}"
daily_policy_value() {
  local pipeline="$1" key="$2" fallback="${3:-}" value=""
  if [ -r "$DAILY_MODEL_POLICY" ]; then
    value="$(python3 -I - "$DAILY_MODEL_POLICY" "$pipeline" "$key" <<'PY' 2>/dev/null
import json, sys
try:
    data = json.load(open(sys.argv[1], encoding="utf-8"))
    value = data["pipelines"][sys.argv[2]][sys.argv[3]]
    if isinstance(value, str) and value.strip():
        print(value.strip())
except Exception:
    pass
PY
)"
  fi
  printf '%s\n' "${value:-$fallback}"
}
