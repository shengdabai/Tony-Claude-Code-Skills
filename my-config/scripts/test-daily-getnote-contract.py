#!/usr/bin/env python3
"""Contract test: GetNote exporter receipt <-> daily-article evidence gate.

2026-12-10: the exporter gained getNote/listTopics/listTopicNotes, but the gate in
daily-article.sh still required read_only_methods == ["listNotes","recall"]. Every
scheduled run failed with "GetNote 只读证据不足" for a whole day. This test keeps
three things in sync:
  1. the client.* methods the exporter really calls,
  2. the read_only_methods it declares in its receipt,
  3. the gate in daily-article.sh, which must accept that receipt and reject writes.
"""
import json
import pathlib
import re
import subprocess
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent
EXPORTER = (ROOT / "getnote-readonly-export.mjs").read_text()
ARTICLE = (ROOT / "daily-article.sh").read_text()

called = set(re.findall(r"client\.([A-Za-z]+)\(", EXPORTER))
m = re.search(r"read_only_methods:\s*\[([^\]]*)\]", EXPORTER)
assert m, "exporter receipt has no read_only_methods"
declared = re.findall(r'"([A-Za-z]+)"', m.group(1))
assert called == set(declared), f"exporter calls {sorted(called)} but declares {declared}"
WRITE_WORDS = ("save", "update", "delete", "create", "add", "remove", "upload", "batch")
assert not [x for x in declared if x.lower().startswith(WRITE_WORDS)], f"write method declared: {declared}"

fn = re.search(r"^getnote_evidence_ok\(\) \{\n.*?^\}\n", ARTICLE, re.DOTALL | re.MULTILINE)
assert fn, "getnote_evidence_ok not found"


def gate(receipt):
    with tempfile.TemporaryDirectory() as d:
        p = pathlib.Path(d) / "n.json"
        p.write_text(json.dumps({"receipt": receipt, "notes": [], "recalls": []}))
        script = fn.group(0) + 'GETNOTE_ORIG="$1"; getnote_evidence_ok\n'
        return subprocess.run(["bash", "-c", script, "gate", str(p)], check=False).returncode == 0


base = {"collector": "getnote-readonly-export/v2", "note_count": 40, "recall_query_count": 6}
assert gate({**base, "read_only_methods": declared}), "gate rejects the exporter's own receipt"
assert gate({**base, "read_only_methods": ["listNotes", "recall"]}), "gate rejects the minimal receipt"
assert not gate({**base, "read_only_methods": declared + ["saveNote"]}), "gate accepts a write method"
assert not gate({**base, "read_only_methods": ["getNote"]}), "gate accepts receipt without listNotes/recall"
assert not gate({**base, "read_only_methods": declared, "recall_query_count": 2}), "gate ignores recall count"
assert not gate({**base, "read_only_methods": declared, "collector": "other"}), "gate ignores collector"
assert not gate({**base, "read_only_methods": {"listNotes": None, "recall": None}}), "gate accepts a dict as method list"
assert not gate({**base, "read_only_methods": ["listNotes", "recall", 1]}), "gate accepts non-string method"
print("getnote receipt contract: OK", sorted(declared))
