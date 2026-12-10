#!/usr/bin/env python3
"""Classify today's scheduled runs for the early-warning ntfy (2026-12-10).

Usage: daily-early-warning.py <job> <day> <log>
Prints one line: "<repeat_code|-> <top_code> <failed_runs>".

Only fixed codes leave this script. Log text (which can contain generator output and
private-note fragments) is never echoed. Runs are split on the job's start banner, so
three identical lines inside one run count as one run.
"""
import re
import sys
from collections import Counter

START = {
    "daily-article": "===== 开始每日原创文章任务",
    "daily-ai-news": "===== 开始每日 AI 热点任务",
}
# (code, pattern) checked in order against each failure line.
CODES = [
    ("getnote_evidence", r"GetNote 只读证据不足"),
    ("getnote_collect", r"GetNote 只读采集失败"),
    ("source_packet", r"选题素材不足|公开资料包不足|资料包.*核验失败"),
    ("author_material", r"作者身份和隐私检查"),
    ("repo_sync", r"无法安全快进|未提交改动"),
    ("push_failed", r"push 失败"),
    ("codex_unavailable", r"Codex CLI 不可执行"),
    ("editorial_fail", r"Editorial decision: FAIL|独立内容核查未通过"),
]
FAIL_LINE = re.compile(r"FATAL: |ERROR: |Editorial decision: FAIL|独立内容核查未通过")
CONTENT_CODES = {"editorial_fail"}


def classify(line):
    for code, pat in CODES:
        if re.search(pat, line):
            return code
    return "other_fatal"


def runs(job, day, path):
    prefix = f"[{day} "
    banner = START[job]
    out, cur = [], None
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if line.startswith(prefix) and banner in line:
                cur = []
                out.append(cur)
            elif cur is not None and (not line.startswith("[") or line.startswith(prefix)):
                cur.append(line)
    return out


def main():
    job, day, path = sys.argv[1:4]
    if job not in START:
        print("- - 0")
        return
    try:
        segments = runs(job, day, path)
    except OSError:
        print("- - 0")
        return
    finals = []
    for seg in segments:
        fails = [ln for ln in seg if FAIL_LINE.search(ln)]
        finals.append(classify(fails[-1]) if fails else "none")
    failed = [c for c in finals if c != "none"]
    top = Counter(failed).most_common(1)[0][0] if failed else "-"
    last3 = finals[-3:]
    repeat = last3[0] if len(last3) == 3 and len(set(last3)) == 1 and last3[0] not in CONTENT_CODES | {"none"} else "-"
    print(f"{repeat} {top} {len(failed)}")


if __name__ == "__main__":
    main()
