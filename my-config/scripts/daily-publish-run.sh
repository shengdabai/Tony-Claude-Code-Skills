#!/bin/bash
# Scheduler boundary: record every launch, including failures before job logging starts.
set -uo pipefail
job="${1:-}"
case "$job" in daily-article|daily-ai-news|daily-digest) ;; *) exit 2 ;; esac
# The launchd PATH prefers Apple's Git shim. After a system update it can exit
# for an unaccepted Xcode license while the installed Homebrew Git still works.
if [ -x /opt/homebrew/bin/git ]; then
  export PATH="/opt/homebrew/bin:$PATH"
fi
current_day="$(TZ=Asia/Shanghai date +%Y-%m-%d)"
TODAY="$current_day"
case "$job" in
  daily-article) TODAY="${DAILY_ARTICLE_DATE:-$current_day}" ;;
  daily-digest) TODAY="${DAILY_DIGEST_DATE:-$current_day}" ;;
esac
if [ "$TODAY" != "$current_day" ]; then
  python3 -c 'import datetime,sys; day=datetime.date.fromisoformat(sys.argv[1]); sys.exit(day.isoformat()!=sys.argv[1] or day>=datetime.date.fromisoformat(sys.argv[2]))' "$TODAY" "$current_day" || exit 2
fi
state_dir="$HOME/.local/state/daily-publish"
mkdir -p "$state_dir"
state_file="$state_dir/${job}-${TODAY}.json"
started_at="$(python3 -c 'import datetime; print(datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="microseconds"))')"
write_state() {
  python3 - "$state_file" "$job" "$TODAY" "$started_at" "$1" "${2:-0}" "$HOME/.claude/logs/.${job}-done-${TODAY}" <<'PY'
import datetime,fcntl,json,os,pathlib,sys
path,job,day,started,phase,code,done_mark=sys.argv[1:]
p=pathlib.Path(path)
lock=os.open(str(p)+'.lock',os.O_CREAT|os.O_RDWR,0o600)
try:
    fcntl.flock(lock,fcntl.LOCK_EX)
    try:
        old=json.loads(p.read_text())
    except (FileNotFoundError,ValueError):
        old={}
    if pathlib.Path(done_mark).is_file():
        phase,code='completed','0'
    if old.get('date')==day:
        try:
            old_start=datetime.datetime.fromisoformat(old['startedAt'].replace('Z','+00:00'))
            this_start=datetime.datetime.fromisoformat(started)
        except (KeyError,TypeError,ValueError):
            old_start=None
            this_start=None
        if old_start and this_start and old_start>this_start and phase!='completed':
            raise SystemExit(0)  # An older overlapping launch cannot roll state back.
        if old.get('phase')=='completed':
            raise SystemExit(0)  # Keep the first verified completion timestamp.
        terminal={'blocked','manual_delivery_unknown','deadline_delivery_unknown','deadline_publication_unconfirmed','deadline_incomplete'}
        interim={'running','failed','pending','waiting_dependency','partial_delivered'}
        if old.get('phase') in terminal and phase in interim:
            raise SystemExit(0)
    tmp=p.with_name(p.name+'.'+str(os.getpid())+'.tmp')
    tmp.write_text(json.dumps(dict(job=job,date=day,startedAt=started,phase=phase,exitCode=int(code),
                                updatedAt=datetime.datetime.now(datetime.timezone.utc).isoformat()),indent=2)+'\n')
    tmp.replace(p)
finally:
    os.close(lock)
PY
}
job_blocked() {
  case "$job" in
    daily-article) [ -f "$HOME/.claude/logs/.daily-article-blocked-${TODAY}" ] ;;
    daily-ai-news) [ -f "$HOME/.claude/logs/.daily-ai-news-audit-attempts-blocked-${TODAY}" ] ;;
    *) return 1 ;;
  esac
}
if [ "$job" = daily-article ] && [ "$TODAY" \< "2026-09-23" ]; then
  write_state disabled_before_activation
  exit 0
fi
write_state running || exit 3
COMMON="$HOME/.claude/scripts/daily-publish-common.sh"
if [ ! -r "$COMMON" ] || ! source "$COMMON"; then
  write_state blocked 3
  echo "FATAL: publication common library unavailable" >&2
  exit 3
fi
launch_hhmm="$(daily_shanghai_hhmm 2>/dev/null || printf '0000')"
# Do not make new work wait on old alert transport during the noon window.
if [ "${DAILY_PUBLISH_SCHEDULED:-0}" != 1 ]; then
  daily_retry_alert_outbox || true
fi
start_gate=""
[ "$job" = daily-article ] || start_gate="$DAILY_PUBLISH_START_HHMM"
if [ "$TODAY" = "$current_day" ] && ! daily_require_shanghai_noon $start_gate; then
  write_state before_noon
  exit 0
fi
case "$job" in
  daily-digest) final_hhmm=2355 ;;
  *) final_hhmm=2350 ;;
esac
scheduled="${DAILY_PUBLISH_SCHEDULED:-0}"
if [ "$scheduled" = 1 ]; then
  final_hhmm="$DAILY_FINAL_HHMM"
  # Completed jobs need no recurring Git rechecks. Verified completion is durable.
  if [ -f "$HOME/.claude/logs/.${job}-done-${TODAY}" ]; then
    write_state completed
    if [ "$job" = daily-digest ]; then
      if [ ! -f "$HOME/.claude/logs/.daily-digest-cleaned-${TODAY}" ] &&
         cleanup_budget="$(daily_scheduled_budget "$TODAY" 15)" && [ "$cleanup_budget" -gt 150 ]; then
        # Run only the existing DONE branch to retry deferred local cleanup.
        export DAILY_PUBLISH_EXEC_END="$(($(date +%s) + 30))"
        daily_run_with_timeout 30 bash "$HOME/.claude/scripts/daily-digest.sh" || true
        unset DAILY_PUBLISH_EXEC_END
      fi
      daily_retry_alert_outbox || true
    fi
    exit 0
  fi
fi
attempt=1
while :; do
  time_limit=4800
  if [ "$scheduled" = 1 ]; then
    time_limit="$(daily_scheduled_budget "$TODAY" 15)" || { rc=1; break; }
    if [ "$job" != daily-digest ]; then
      # The original article can finish review near 13:54. Reserve 210s
      # after its supervisor's 13:56:15 cutoff for independent delivery,
      # rather than cutting off its Git push at about 13:53:15.
      delivery_reserve=300
      [ "$job" != daily-article ] || delivery_reserve=210
      if [ "$time_limit" -le "$delivery_reserve" ]; then rc=1; break; fi
      time_limit=$((time_limit - delivery_reserve))
      [ "$time_limit" -le 3600 ] || time_limit=3600
    elif [ "$time_limit" -le 150 ]; then
      rc=1
      break
    fi
  fi
  audit_attempts_file="$HOME/.claude/logs/.daily-ai-news-audit-attempts-${TODAY}"
  audit_attempts_before="$(cat "$audit_attempts_file" 2>/dev/null || printf 0)"
  if [ "$scheduled" = 1 ]; then
    export DAILY_PUBLISH_EXEC_END="$(($(date +%s) + time_limit))"
  fi
  if [ "$job" = "daily-article" ] || [ "$scheduled" = 1 ]; then
    # Keep the established python.org macOS file-access identity as the
    # supervisor. Homebrew gtimeout becomes the TCC responsible process when
    # used here; its upgraded binary cannot read protected 2T skill targets.
    # Preserve the macOS file-access identity and terminate the owned group.
    bounded_helper="$HOME/.local/lib/feishu-bounded-command.py"
    if [ ! -x /usr/local/bin/python3 ] || [ ! -r "$bounded_helper" ]; then
      echo "FATAL: daily-article bounded Python supervisor unavailable" >&2
      write_state failed 127
      exit 127
    fi
    /usr/local/bin/python3 "$bounded_helper" "$time_limit" bash "$HOME/.claude/scripts/$job.sh"
  else
    daily_run_with_timeout "$time_limit" bash "$HOME/.claude/scripts/$job.sh"
  fi
  rc=$?
  unset DAILY_PUBLISH_EXEC_END
  audit_attempts_after="$(cat "$audit_attempts_file" 2>/dev/null || printf 0)"
  if [ "$job" != daily-ai-news ] || [ "$rc" -eq 0 ] || [ "$rc" -eq 75 ] ||
     [ "$rc" -eq 124 ] || [ "$audit_attempts_before" != "$audit_attempts_after" ] ||
     [ "$attempt" -ge 2 ] ||
     [ -f "$HOME/.claude/logs/.${job}-done-${TODAY}" ] || job_blocked; then
    break
  fi
  retry_day="$(TZ=Asia/Shanghai date +%Y-%m-%d)"
  retry_hhmm="$(daily_shanghai_hhmm)"
  if daily_deadline_reached "$TODAY" "$launch_hhmm" "$final_hhmm" "$retry_day" "$retry_hhmm"; then
    break
  fi
  echo "[daily-publish] ${job} failed (rc=${rc}); retrying once after 2s" >&2
  attempt=$((attempt + 1))
  sleep 2
done
finished_day="$(TZ=Asia/Shanghai date +%Y-%m-%d)"
finished_hhmm="$(daily_shanghai_hhmm)"
deadline=0
daily_deadline_reached "$TODAY" "$launch_hhmm" "$final_hhmm" "$finished_day" "$finished_hhmm" && deadline=1
job_still_running() {
  local lock_dir owner pid recorded_start
  case "$job" in
    daily-article) lock_dir="${DAILY_SESSION_LOCK:-/tmp/daily-article-generation.lock}" ;;
    daily-ai-news) lock_dir="${DAILY_SESSION_LOCK:-/tmp/daily-ai-news-generation.lock}" ;;
    daily-digest) lock_dir="$HOME/.claude/logs/.daily-digest-${TODAY}.lock.d" ;;
    *) return 1 ;;
  esac
  owner="$(cat "$lock_dir/owner" 2>/dev/null || true)"
  [ -n "$owner" ] || return 1
  pid="${owner%%|*}"
  recorded_start="${owner#*|}"
  recorded_start="${recorded_start%%|*}"
  [ -n "$recorded_start" ] && kill -0 "$pid" 2>/dev/null || return 1
  daily_process_start_matches "$pid" "$recorded_start"
}
if [ ! -f "$HOME/.claude/logs/.${job}-done-${TODAY}" ] && job_still_running; then
  # A racing scheduler must not report failure for any active job, including
  # explicit manual recovery. The live job still owns its receipts.
  if [ "$deadline" -eq 1 ]; then
    write_state deadline_running_unconfirmed
  else
    write_state running
  fi
  exit "$rc"
fi
if [ "$rc" -ne 0 ] && [ ! -f "$HOME/.claude/logs/.${job}-done-${TODAY}" ]; then
  if [ "$job" = "daily-digest" ] && { [ "$rc" -eq 75 ] ||
       [ -f "$HOME/.claude/logs/.daily-digest-send-attempt-${TODAY}" ]; }; then
    unknown_phase=manual_delivery_unknown
    unknown_prefix=""
    if [ "$deadline" -eq 1 ]; then
      unknown_phase=deadline_delivery_unknown
      unknown_prefix="今日自动窗口已耗尽；"
    fi
    write_state "$unknown_phase" "$rc"
    DAILY_ALERT_PHASE="$unknown_phase" daily_notify_failure_once "$job" "${TODAY} ${job} ${unknown_prefix}存在未确认的飞书发送尝试。为避免重复消息，自动重发已停止；需要人工回查飞书并处理发送 marker。" "$HOME/.local/share/tony-articles" || true
  elif job_blocked; then
    write_state blocked "$rc"
    DAILY_ALERT_PHASE=blocked daily_notify_failure_once "$job" "${TODAY} ${job} 已停止自动重试，需要人工处理。" "$HOME/.local/share/tony-articles" || true
  elif [ "$deadline" -eq 1 ] && [ -f "$HOME/.claude/logs/.${job}-remote-attempt-${TODAY}" ]; then
    write_state deadline_publication_unconfirmed "$rc"
    DAILY_ALERT_PHASE=deadline_publication_unconfirmed daily_notify_failure_once "$job" "${TODAY} ${job} 已尝试提交 GitHub，但未确认远端正文和索引；补跑前须先回查，不能当作未发布。" "$HOME/.local/share/tony-articles" || true
  elif [ "$deadline" -eq 1 ]; then
    write_state deadline_incomplete "$rc"
    [ "$scheduled" != 1 ] || daily_retry_alert_outbox || true
    DAILY_ALERT_PHASE=deadline_incomplete daily_notify_failure_once "$job" "${TODAY} ${job} 在当日最后自动窗口仍失败（退出码 ${rc}）。今日自动窗口已耗尽，需要人工处理；安全门禁不会被跳过。" "$HOME/.local/share/tony-articles" || true
  else
    write_state failed "$rc"
    [ "$scheduled" != 1 ] || daily_early_warning "$job" || true
  fi
  exit "$rc"
fi

if [ -f "$HOME/.claude/logs/.${job}-done-${TODAY}" ]; then
  write_state completed
  recovery_mark="${DAILY_ALERT_RECOVERY_DIR:-$HOME/.local/state/daily-publish/alert-recovery}/${job}-${TODAY}"
  if [ -f "$recovery_mark" ] && daily_alert_was_sent "$job" "$TODAY"; then
    DAILY_ALERT_PHASE=recovered daily_notify_failure_once "$job" "${TODAY} ${job} 已恢复并确认完成。" "$HOME/.local/share/tony-articles" || true
  fi
  daily_retry_alert_outbox || true
else
  if job_blocked; then
    write_state blocked
  elif [ "$deadline" -eq 1 ]; then
    write_state deadline_incomplete
    DAILY_ALERT_PHASE=deadline_incomplete daily_notify_failure_once "$job" "${TODAY} ${job} 到当日最后自动窗口仍未确认完成。今日自动窗口已耗尽，需要人工处理；需以 GitHub 正文校验及飞书回查为准。" "$HOME/.local/share/tony-articles" || true
  elif [ "$job" = "daily-digest" ]; then
    # Missing upstream articles are an expected dependency wait. The article
    # job reports its own failures; digest alerts only if delivery itself fails
    # or the final window expires.
    write_state waiting_dependency
  else
    write_state pending
  fi
fi
