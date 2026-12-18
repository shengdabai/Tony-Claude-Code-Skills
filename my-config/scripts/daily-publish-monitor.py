#!/usr/bin/env python3
"""Daily publish monitor (2026-12-10; v2 after Codex + agy review).

Goal: monitor daily publication with a script so articles go out on time.

Read-only for the pipeline: never generates, commits, pushes or sends Feishu. launchd runs it
at fixed checkpoints. For today (and yesterday's end state) it checks:
  * each step finished on the right day and before its deadline (done marker datetime);
  * all four articles exist in published origin/main, and the published reflection article
    passes the structural quality gate (read from the published blob, not the work tree);
  * the Feishu combined delivery receipt validates and was delivered on the day;
  * runs keep failing on the same engineering code, or editorial review is not converging;
  * the monitor itself could read what it needs (any failure is itself an alert code).
On new anomaly codes it sends ntfy FIRST (fixed codes and HHMM times only, HTTPS, curl -f),
marks each code sent only after a confirmed send, and then asks Codex (read-only sandbox)
for a local diagnosis saved under ~/.local/state/daily-publish/monitor/ (0600).

Usage: daily-publish-monitor.py [--day YYYY-MM-DD] [--now HHMM] [--dry-run] [--no-codex]
Exit 0 = on track, 1 = anomaly present. --dry-run writes nothing and sends nothing.
"""
import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from zoneinfo import ZoneInfo

TZ = ZoneInfo('Asia/Shanghai')
HOME = Path.home()
LOGS = HOME / '.claude/logs'
STATE = HOME / '.local/state/daily-publish'
OUT = STATE / 'monitor'
SCRIPTS = HOME / '.claude/scripts'
WORK = Path(os.environ.get('TONY_ARTICLES_WORK', HOME / '.local/share/tony-articles'))
PY = sys.executable or '/usr/bin/python3'
JOBS = ('daily-ai-news', 'daily-article', 'daily-digest')
SHORT = {'daily-ai-news': 'news', 'daily-article': 'article', 'daily-digest': 'digest'}
# Deadlines (Shanghai HHMM). Generation starts 10:00; pipeline retries until 23:30.
DEADLINE = {'daily-ai-news': 1300, 'daily-article': 1500, 'daily-digest': 1530}
FINAL = 2330
EW_CODES = ('getnote_evidence', 'getnote_collect', 'source_packet', 'author_material', 'repo_sync',
            'push_failed', 'codex_unavailable', 'other_fatal')
# Fixed outbound vocabulary: anything else is replaced before it can reach ntfy.
KNOWN = {f'{k}_{x}' for k in ('news', 'article', 'digest') for x in ('late', 'late_done', 'not_published', 'empty')}
KNOWN |= {f'{k}_repeat_{c}' for k in ('news', 'article') for c in EW_CODES}
KNOWN |= {'article_quality_fail', 'delivery_unverified', 'delivery_receipt_invalid', 'delivery_evidence_failed',
          'delivery_time_invalid', 'editorial_not_converging', 'missed_day', 'remote_head_mismatch',
          'monitor_remote_unreachable', 'monitor_git_error', 'monitor_publish_check_error', 'monitor_log_unreadable',
          'monitor_early_warning_error', 'monitor_bad_code', 'monitor_crash', 'monitor_history_unwritable'}


class Status:
    def __init__(self, day, now):
        self.day, self.now, self.codes, self.info = day, now, [], {}

    def add(self, code):
        code = code.replace('-', '_')
        if code not in KNOWN:
            code = 'monitor_bad_code'
        if code not in self.codes:
            self.codes.append(code)


def run(cmd, timeout=60, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False, **kw)


def done_at(job, day):
    try:
        return dt.datetime.fromtimestamp((LOGS / f'.{job}-done-{day}').stat().st_mtime, TZ)
    except OSError:
        return None


def on_time(when, day, job):
    d = DEADLINE[job]
    limit = dt.datetime.fromisoformat(f'{day}T{d // 100:02d}:{d % 100:02d}:00').replace(tzinfo=TZ)
    return when.astimezone(TZ) <= limit


def delivery(day, s):
    """Return the delivered datetime when the receipt fully validates, else None."""
    receipt = STATE / f'delivery-{day}.json'
    if not receipt.is_file():
        return None
    try:
        r = json.loads(receipt.read_text())
        if not isinstance(r, dict) or r.get('date') != day or r.get('delivery_kind') != 'combined':
            s.add('delivery_receipt_invalid')
            return None
        p = run([PY, str(SCRIPTS / 'daily-delivery-evidence.py'), str(receipt), str(WORK), day], timeout=60)
        if p.returncode:
            s.add('delivery_evidence_failed')
            return None
        when = dt.datetime.fromisoformat(str(r['delivered_at']))
        tried = dt.datetime.fromisoformat(str(r['attempted_at']))
        if when.tzinfo is None or tried.tzinfo is None or not tried <= when <= dt.datetime.now(TZ) + dt.timedelta(minutes=5):
            s.add('delivery_time_invalid')
            return None
        return when.astimezone(TZ)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        s.add('delivery_receipt_invalid')
        return None


def remote_head(s):
    """Compare the real remote main with the local origin/main cache (read-only ls-remote)."""
    try:
        rem = run(['git', '-C', str(WORK), 'ls-remote', 'origin', 'refs/heads/main'], timeout=90)
        loc = run(['git', '-C', str(WORK), 'rev-parse', 'origin/main'], timeout=30)
        if rem.returncode or not rem.stdout.strip():
            s.add('monitor_remote_unreachable')
        elif rem.stdout.split()[0] != loc.stdout.strip():
            s.add('remote_head_mismatch')
    except (OSError, subprocess.SubprocessError):
        s.add('monitor_remote_unreachable')


def published(day, s, kinds):
    """Check origin/main holds the expected files; quality-check the published reflection blob."""
    try:
        ls = run(['git', '-C', str(WORK), 'ls-tree', '-r', '-z', '--name-only', 'origin/main', '--',
                  'articles/zh', 'articles/en', 'ai-news/zh', 'ai-news/en'], timeout=30)
        if ls.returncode:
            s.add('monitor_git_error')
            return
        names = [n for n in ls.stdout.split('\0') if re.search(r'/' + re.escape(day) + r'-[^/]+\.md$', n)]
        found = {}
        for d in ('articles/zh', 'articles/en', 'ai-news/zh', 'ai-news/en'):
            kind = 'article' if d.startswith('articles') else 'news'
            if kind not in kinds:
                continue
            hits = [n for n in names if n.startswith(d + '/')]
            if len(hits) != 1:
                s.add(kind + '_not_published')
                continue
            found[d] = hits[0]
            size = run(['git', '-C', str(WORK), 'cat-file', '-s', 'origin/main:' + hits[0]], timeout=30)
            if size.returncode or int(size.stdout.strip() or 0) < 1500:
                s.add(kind + '_empty')
        if 'articles/zh' in found and 'articles/en' in found:
            with tempfile.TemporaryDirectory() as td:
                paths = []
                for d in ('articles/zh', 'articles/en'):
                    blob = run(['git', '-C', str(WORK), 'show', 'origin/main:' + found[d]], timeout=30)
                    if blob.returncode:
                        s.add('monitor_git_error')
                        return
                    p = Path(td) / (d.replace('/', '-') + '.md')
                    p.write_text(blob.stdout, encoding='utf-8')
                    paths.append(str(p))
                q = run([PY, str(SCRIPTS / 'daily-writing-quality.py'), *paths], timeout=60)
                qj = json.loads(q.stdout) if q.stdout.strip() else None
                ok = q.returncode == 0 and isinstance(qj, dict) and qj.get('status') == 'PASS'
                s.info['quality'] = 'pass' if ok else 'fail'
                if not ok:
                    s.add('article_quality_fail')
    except (OSError, ValueError, subprocess.SubprocessError):
        s.add('monitor_publish_check_error')


def article_runs(day, s):
    banner = '===== 开始每日原创文章任务'
    path = LOGS / 'daily-article.codex.log'
    segs, cur = [], None
    try:
        with open(path, encoding='utf-8', errors='replace') as fh:
            for line in fh:
                if line.startswith(f'[{day} ') and banner in line:
                    cur = []
                    segs.append(cur)
                elif line.startswith('[') and not line.startswith(f'[{day} '):
                    cur = None
                elif cur is not None:
                    cur.append(line)
    except OSError:
        s.add('monitor_log_unreadable')
        return []
    return segs


def editorial_trend(segs):
    trend = []
    for seg in segs:
        for ln in seg:
            m = re.search(r'Editorial decision: (\w+); nonpassing=(\S+)', ln)
            if m:
                trend.append(9 if m.group(1) != 'FAIL' and m.group(1) != 'PASS' else
                             (0 if m.group(2) == 'none' else len(m.group(2).split(','))))
    return trend


def early_warning(job, day, s):
    if not os.access(LOGS / f'{job}.codex.log', os.R_OK):
        s.add('monitor_log_unreadable')
        return
    try:
        p = run([PY, str(SCRIPTS / 'daily-early-warning.py'), job, day, str(LOGS / f'{job}.codex.log')], timeout=60)
        parts = p.stdout.split()
        if (p.returncode or len(parts) != 3 or parts[0] not in (*EW_CODES, '-')
                or parts[1] not in (*EW_CODES, 'editorial_fail', '-') or not parts[2].isdigit()):
            s.add('monitor_early_warning_error')
            return
        if parts[0] != '-':
            s.add(f'{SHORT[job]}_repeat_{parts[0]}')
        s.info[f'{SHORT[job]}_top_failure'] = parts[1]
        s.info[f'{SHORT[job]}_failed_runs'] = int(parts[2])
    except (OSError, subprocess.SubprocessError):
        s.add('monitor_early_warning_error')


def assess(day, now):
    s = Status(day, now)
    delivered = delivery(day, s)
    s.info['delivered'] = delivered.strftime('%m-%d %H%M') if delivered else '-'
    for job in JOBS:
        when = done_at(job, day)
        s.info[SHORT[job]] = when.strftime('%m-%d %H%M') if when else '-'
        if job == 'daily-digest' and when is not None and delivered is None:
            s.add('delivery_unverified')
        if when is None:
            if delivered is not None:
                # Verified combined delivery implies publication, but not punctuality: the delivery
                # time is the latest proof we have for the upstream step.
                if not on_time(delivered, day, job):
                    s.add(f'{SHORT[job]}_late_done')
                continue
            if now >= DEADLINE[job]:
                s.add(f'{SHORT[job]}_late')
            if job != 'daily-digest' and now >= 1030:
                early_warning(job, day, s)
        elif not on_time(when, day, job):
            s.add(f'{SHORT[job]}_late_done')
    if delivered is not None and not on_time(delivered, day, 'daily-digest'):
        s.add('digest_late_done')
    if done_at('daily-article', day) is None and delivered is None:
        segs = article_runs(day, s) if now >= 1030 else []
        s.info['article_runs'] = len(segs)
        trend = editorial_trend(segs)
        s.info['editorial'] = trend[-8:]
        if len(trend) >= 4 and min(trend[-3:]) >= min(trend[:3]):
            s.add('editorial_not_converging')
    kinds = {'news', 'article'} if delivered is not None else (
        ({'news'} if done_at('daily-ai-news', day) else set()) | ({'article'} if done_at('daily-article', day) else set()))
    if kinds:
        published(day, s, kinds)
        remote_head(s)
    if now >= FINAL and delivered is None:
        s.add('missed_day')
    return s


def codex_diagnose(s, dest):
    prompt = (
        '你是每日文章发布流水线的只读值班诊断员。不要修改任何文件，不要运行会写入、提交、推送或发消息的命令。\n'
        f'日期 {s.day}，上海时间 {s.now:04d}。监控异常码：{",".join(s.codes)}。状态：{json.dumps(s.info, ensure_ascii=False)}\n'
        '日志：~/.claude/logs/daily-article.codex.log、daily-ai-news.codex.log、daily-digest.log（只看该日部分，用 grep/tail）。\n'
        '脚本：~/.claude/scripts/daily-article.sh、daily-publish-common.sh、daily-editorial-review.py、daily-editorial-cycle.py、daily-publish-monitor.py。\n'
        '中文输出不超过 15 行：1) 根因（引用日志行号）；2) 自动重试能否在 23:30 前自愈；3) 若不能，最小的人工一步。'
        '不要复述文章正文或私人笔记内容。')
    try:
        p = run(['codex', 'exec', '--ephemeral', '--sandbox', 'read-only', '--skip-git-repo-check',
                 '-C', str(LOGS), '--output-last-message', str(dest), '-'], timeout=600, input=prompt)
        if p.returncode == 0 and dest.is_file() and dest.stat().st_size:
            os.chmod(dest, 0o600)
            return True
        print(f'codex diagnosis failed rc={p.returncode}', file=sys.stderr)
    except (OSError, subprocess.SubprocessError) as exc:
        print(f'codex diagnosis failed: {type(exc).__name__}', file=sys.stderr)
    return False


def ntfy(msg):
    env = HOME / '.config/ntfy/.env'
    if not env.is_file():
        print('ntfy env missing', file=sys.stderr)
        return False
    cmd = ('source "$1" >/dev/null 2>&1 && [ -n "${NTFY_CLAUDE_TOPIC:-}" ] && '
           'curl -fsS -m 10 --retry 2 -o /dev/null -w "%{http_code}" --data-binary "$2" "https://ntfy.sh/${NTFY_CLAUDE_TOPIC}"')
    try:
        p = run(['bash', '-c', cmd, '_', str(env), msg], timeout=40)
        ok = p.returncode == 0 and re.fullmatch(r'2\d\d', p.stdout.strip() or '') is not None
    except (OSError, subprocess.SubprocessError):
        ok = False
    if not ok:
        print('ntfy send failed; codes stay unsent and retry at the next checkpoint', file=sys.stderr)
    return ok


def report(statuses, dry, no_codex):
    """Send each new (day, code) once, only after a confirmed ntfy; then diagnose locally."""
    def sent(day, c):
        return (OUT / f'.sent-{day}-{c}').exists() or (
            c.endswith('_late_done') and (OUT / f'.sent-{day}-{c[:-5]}').exists())
    # Codes whose ntfy failed earlier are re-sent even if the condition has since cleared.
    for f in OUT.glob('.pending-*'):
        m = re.fullmatch(r'\.pending-(\d{4}-\d{2}-\d{2})-([a-z0-9_]+)', f.name)
        if m and m.group(2) in KNOWN:
            st = next((t for t in statuses if t.day == m.group(1)), None)
            if st is None:
                st = Status(m.group(1), 2400)
                st.info = {'news': '-', 'article': '-', 'delivered': '-'}
                statuses.append(st)
            st.add(m.group(2))
    new = [(s, c) for s in statuses for c in s.codes if not sent(s.day, c)]
    if dry:
        return
    parts = []
    for s in statuses:
        cs = [c for t, c in new if t is s]
        if cs:
            parts.append(f'{s.day}: {",".join(cs)} (热点 {s.info["news"]} 思考 {s.info["article"]} '
                         f'飞书 {s.info["delivered"]})')
    stamp = statuses[0].now
    if new:
        msg = f'daily-publish-monitor {stamp:04d} ' + '; '.join(parts) + '; Codex 诊断写入本机 monitor 目录'
        ok = ntfy(msg)
        for s, c in new:
            try:
                if ok:
                    fd = os.open(OUT / f'.sent-{s.day}-{c}', os.O_CREAT | os.O_WRONLY, 0o600)
                    os.close(fd)
                    (OUT / f'.pending-{s.day}-{c}').unlink(missing_ok=True)
                else:
                    fd = os.open(OUT / f'.pending-{s.day}-{c}', os.O_CREAT | os.O_WRONLY, 0o600)
                    os.close(fd)
            except OSError:
                print('cannot record alert state', file=sys.stderr)
    if no_codex:
        return
    # One diagnosis per day with anomalies; retried at later checkpoints until one succeeds.
    for s in statuses:
        if s.codes and not any(f.stat().st_size > 0 for f in OUT.glob(f'{s.day}-*.md')):
            codex_diagnose(s, OUT / f'{s.day}-{stamp:04d}.md')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--day')
    ap.add_argument('--now', type=int)
    ap.add_argument('--dry-run', action='store_true')
    ap.add_argument('--no-codex', action='store_true')
    a = ap.parse_args()
    sh = dt.datetime.now(TZ)
    day = a.day or sh.strftime('%Y-%m-%d')
    now = a.now if a.now is not None else int(sh.strftime('%H%M'))
    statuses = []
    try:
        statuses.append(assess(day, now))
        # Catch a day whose last checkpoint was missed (machine off/asleep): only end-state codes.
        # Up to 3 previous days, end state only (repeat/convergence codes are same-day signals).
        for back in (1, 2, 3):
            prev = (dt.date.fromisoformat(day) - dt.timedelta(days=back)).isoformat()
            try:
                ps = assess(prev, 2400)
            except Exception as exc:  # noqa: BLE001 - a past-day failure must not hide today's codes
                print(f'monitor past-day error: {type(exc).__name__}', file=sys.stderr)
                ps = Status(prev, 2400)
                ps.info = {'news': '-', 'article': '-', 'delivered': '-'}
                ps.add('monitor_crash')
            ps.codes = [c for c in ps.codes if '_repeat_' not in c and c not in (
                'editorial_not_converging', 'remote_head_mismatch', 'monitor_remote_unreachable')]
            if ps.codes:
                statuses.append(ps)
    except Exception as exc:  # noqa: BLE001 - the monitor must never fail silently
        s = Status(day, now)
        s.info = {'news': '-', 'article': '-', 'delivered': '-'}
        s.add('monitor_crash')
        print(f'monitor crash: {type(exc).__name__}: {exc}', file=sys.stderr)
        statuses = [s]
    for s in statuses:
        print(json.dumps({'day': s.day, 'now': s.now, 'codes': s.codes, **s.info}, ensure_ascii=False))
    if not a.dry_run:
        try:
            OUT.mkdir(parents=True, exist_ok=True)
            os.chmod(OUT, 0o700)
            with open(OUT / 'history.jsonl', 'a', encoding='utf-8') as fh:
                for s in statuses:
                    fh.write(json.dumps({'day': s.day, 'now': s.now, 'codes': s.codes, **s.info}, ensure_ascii=False) + '\n')
        except OSError:
            statuses[0].add('monitor_history_unwritable')
    report(statuses, a.dry_run, a.no_codex)
    return 1 if any(s.codes for s in statuses) else 0


if __name__ == '__main__':
    sys.exit(main())
