#!/usr/bin/env python3
"""Scoped re-review (2026-12-10, replaces impact tiering).

First review: whole draft, all nine checks PASS, only coded polish notes on soft checks.
Re-review after a paragraph patch: scoped to changed paragraphs; passes only with all nine
checks PASS, no issue at all, and every prior issue fixed in an edited paragraph whose current
text the resolution quotes. Receipts re-derive the scope from the stored prior review/snapshot.
"""
import copy
import hashlib
import json
import pathlib
import subprocess
import sys
import tempfile
from runpy import run_path

ROOT = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else pathlib.Path(__file__).resolve().parent
R = run_path(str(ROOT / "daily-editorial-review.py"))
ALL = R["ALL_CHECKS"]
EV = "checked carefully in both drafts"
H = lambda t: hashlib.sha256(t.encode()).hexdigest()


def raises(fn, *a):
    try:
        fn(*a)
    except ValueError:
        return True
    return False


def report(fail=(), issues=None, resolution=None, verdict=None):
    checks = {k: {"status": "FAIL" if k in fail else "PASS", "evidence": EV} for k in ALL}
    r = {"verdict": verdict or ("FAIL" if fail else "PASS"), "checks": checks, "issues": [] if issues is None else issues}
    if resolution is not None:
        r["prior_resolution"] = resolution
    return r


pz = "".join(f"中文第{i}段的内容在这里\n\n" for i in range(10)).rstrip() + "\n"
pe = "".join(f"English paragraph {i} text here\n\n" for i in range(10)).rstrip() + "\n"
nz, ne = pz.replace("中文第5段", "中文第5段已改"), pe.replace("paragraph 5", "paragraph 5 fixed")
FAILCHK = {k: {"status": "FAIL" if k in ("facts", "bilingual") else "PASS", "evidence": EV} for k in ALL}
COVOK = {"claims": [{"id": f"c{i}", "status": "PASS", "evidence": EV} for i in range(4)],
         "parity": [{"id": f"p{i}", "status": "PASS", "evidence": EV} for i in range(4)]}
COVOK["independent_sources"] = [f"s{i}" for i in range(4)]
prior = {"verdict": "FAIL", "reviewed_hashes": {"zh": H(pz), "en": H(pe)}, "checks": FAILCHK, **COVOK,
         "issues": [{"check": "facts", "severity": "blocking", "code": "conflict", "problem": "a", "paragraphs": ["Z5"]},
                    {"check": "bilingual", "severity": "blocking", "code": "bi_diff", "problem": "b", "paragraphs": ["E5"]}]}
prior_text = json.dumps(prior, ensure_ascii=False)
RES = [{"id": "P1", "resolved": True, "evidence": "Z5 now reads 中文第5段已改的内容在这里"},
       {"id": "P2", "resolved": True, "evidence": "E5: English paragraph 5 fixed text"}]

# --- first review ---
fp = R["first_pass_ok"]
assert not raises(fp, report()), "clean first PASS"
assert not raises(fp, report(issues=[{"check": "facts", "severity": "polish", "code": "typo"}])), "coded soft polish allowed"
for name, r in {
    "FAIL verdict": report(fail=("facts",)),
    "PASS + blocking": report(issues=[{"check": "facts", "severity": "blocking", "code": "conflict"}]),
    "PASS + uncoded": report(issues=[{"check": "facts", "severity": "polish"}]),
    "hard check labelled polish": report(issues=[{"check": "privacy", "severity": "polish", "code": "typo"}]),
    "issues missing": {k: v for k, v in report().items() if k != "issues"},
    "stray prior resolution": report(resolution=RES),
}.items():
    assert raises(fp, r), "first review must reject: " + name

# --- binding of a re-review to its prior ---
rec = R["rereview_record"]
rr = rec(prior_text, pz, pe, nz, ne)
assert rr["mode"] == "scoped" and rr["edited_paragraphs"] == ["E5", "Z5"], rr
assert rr["scope_paragraphs"] == ["E4", "E5", "E6", "Z4", "Z5", "Z6"], "neighbour counterparts in scope"
assert [i["id"] for i in rr["prior_issues"]] == ["P1", "P2"]
assert raises(rec, prior_text, pz.replace("第3段", "第3段?"), pe, nz, ne), "prior snapshot hash mismatch"
assert raises(rec, prior_text, pz, pe, nz + "\n\n多一段\n", ne), "paragraph structure change"
assert raises(rec, prior_text, pz, pe, pz, pe), "no paragraph edited"
assert raises(rec, json.dumps({**prior, "issues": [], "checks": {k: {"status": "PASS", "evidence": EV} for k in ALL}}), pz, pe, nz, ne), \
    "nothing to fix"
# A prior failure without a usable location forces a full re-review instead of being forgotten.
for name, issues in {
    "no issues but checks failed": [],
    "unlocated issue": [{"check": "facts", "problem": "a"}],
    "unknown paragraph": [{"check": "facts", "problem": "a", "paragraphs": ["Z99"]}],
    "blank problem": [{"check": "facts", "problem": " ", "paragraphs": ["Z5"]}],
    "malformed alongside valid": [prior["issues"][0], {"check": "facts", "severity": "blocking", "code": "conflict"}],
    "failed check with no issue": prior["issues"][:1],
}.items():
    got = rec(json.dumps({**prior, "issues": issues}), pz, pe, nz, ne)
    assert got["mode"] == "full" and len(got["scope_paragraphs"]) == 20, "must widen to full: " + name
misaligned_e = pe + "\nExtra paragraph ten here\n"
assert rec(json.dumps({**prior, "reviewed_hashes": {"zh": H(pz), "en": H(misaligned_e)}}), pz, misaligned_e, nz,
           misaligned_e.replace("paragraph 5", "paragraph 5 fixed"))["mode"] == "full", "ZH/EN misaligned -> full"
oi_prior = json.dumps({**prior, "open_issues": prior["issues"][:1] + [{"check": "facts", "severity": "blocking", "code": "conflict", "problem": "old", "paragraphs": ["Z7"], "carried": True}]})
assert [i["problem"] for i in rec(oi_prior, pz, pe, nz, ne)["prior_issues"]] == ["a", "old"], "open_issues wins and keeps carried"

# --- scoped pass ---
sp = R["scoped_pass_ok"]
pi = rr["prior_issues"]
assert not raises(sp, report(resolution=RES), rr, nz, ne), "valid scoped pass"
for name, r in {
    "any issue listed": report(resolution=RES, issues=[{"check": "facts", "severity": "polish", "code": "typo", "paragraphs": ["Z5"]}]),
    "check FAIL": report(fail=("plain_language",), resolution=RES),
    "missing resolution": report(resolution=RES[:1]),
    "unresolved": report(resolution=[RES[0], {**RES[1], "resolved": False}]),
    "conflicting entries": report(resolution=RES + [{**RES[0], "resolved": False}]),
    "too-short reason": report(resolution=[{**RES[0], "evidence": "fixed"}, RES[1]]),
    "non-string evidence": report(resolution=[{**RES[0], "evidence": ["中文第5段已改的内容"]}, RES[1]]),
    "no resolution": report(),
    "non-string check evidence": {**report(resolution=RES), "checks": {**report()["checks"], "facts": {"status": "PASS", "evidence": [None, None, None]}}},
}.items():
    assert raises(sp, r, rr, nz, ne), "scoped pass must reject: " + name
# An issue whose paragraph was not edited cannot be resolved, even with a perfect quote.
rr2 = {**rr, "prior_issues": pi + [{"id": "P3", "check": "facts", "severity": "blocking", "code": "conflict", "problem": "c", "paragraphs": ["Z3"]}]}
assert raises(sp, report(resolution=RES + [{"id": "P3", "resolved": True, "evidence": "中文第3段的内容在这里"}]), rr2, nz, ne), \
    "issue in an unedited paragraph stays open"
# Only the English counterpart edited: the Chinese issue stays open (its paragraph was not edited).
ze = pe.replace("paragraph 5", "paragraph 5 fixed")
rr3 = rec(json.dumps({**prior, "issues": prior["issues"][:1]}), pz, pe, pz, ze)
assert raises(sp, report(resolution=[{"id": "P1", "resolved": True, "evidence": "中文第5段的内容在这里 verbatim"}]), rr3, pz, ze), \
    "issue in unchanged ZH paragraph cannot be closed by an EN-only edit"

# --- open issues carry forward ---
oi = R["open_issues"]
got = oi(report(fail=("facts",), resolution=[RES[0]], issues=[{"check": "facts", "problem": "new", "paragraphs": ["Z5"]}]), rr, nz, ne)
assert [g["problem"] for g in got] == ["new", "b"] and got[1]["carried"] is True, got
malformed = oi(report(fail=("facts",), issues=[{"check": "facts", "severity": "blocking"}]), None, nz, ne)
assert malformed == [{"check": "facts", "severity": "blocking"}], "malformed current issue is kept, so the next round fails closed"

# --- receipts ---
extra = {"claims": [{"id": f"c{i}", "status": "PASS", "evidence": EV} for i in range(4)],
         "parity": [{"id": f"p{i}", "status": "PASS", "evidence": EV} for i in range(4)],
         "independent_sources": [f"s{i}" for i in range(4)]}
cov = {"claims": [{"id": f"c{i}", "source_id": f"s{i}"} for i in range(4)],
       "parity": [{"id": f"p{i}"} for i in range(4)], "allowed_urls": []}
with tempfile.TemporaryDirectory() as td:
    td = pathlib.Path(td)
    (td / "zh.md").write_text(nz); (td / "en.md").write_text(ne)
    rv = {**report(resolution=RES), **extra, "reviewed_hashes": {"zh": H(nz), "en": H(ne)}, "review_scope": "scoped"}
    base = {"version": 4, "status": "PASS", "decision": "scoped_pass", "model": "m", "effort": "high",
            "article_hashes": {"zh": H(nz), "en": H(ne)}, "coverage": cov, "review": rv, "rereview": rr}
    vr = R["verify_receipt"]

    def check(mut, name, good=False):
        r = copy.deepcopy(base); mut(r)
        (td / "r.json").write_text(json.dumps(r, ensure_ascii=False))
        try:
            vr(td / "r.json", td / "zh.md", td / "en.md", "m", "high"); passed = True
        except ValueError:
            passed = False
        assert passed == good, ("accepted" if passed else "rejected") + ": " + name

    check(lambda r: None, "valid scoped receipt", good=True)
    check(lambda r: r.pop("rereview"), "scoped decision without its record")
    check(lambda r: r.update(decision="strict_pass"), "re-review record relabelled as first review")
    check(lambda r: r["rereview"].update(prior_review_sha256="a" * 64), "arbitrary prior sha")
    check(lambda r: r["rereview"].update(prior_zh=pz.replace("第3段", "第3段?")), "prior text tampered")
    check(lambda r: r["rereview"].update(edited_paragraphs=["E3", "E5", "Z3", "Z5"]), "edited list widened")
    check(lambda r: r["rereview"].update(mode="full"), "mode relabelled")
    check(lambda r: r["review"].update(review_scope="first"), "review scope relabelled")
    check(lambda r: (r.pop("rereview"), r.update(decision="strict_pass"), r["review"].pop("prior_resolution")),
          "re-review stripped and relabelled as first review")
    check(lambda r: r["review"]["claims"][0].update(evidence=[None, None, None]), "non-string coverage evidence")
    check(lambda r: r["review"]["claims"][0].update(id=[]), "non-string coverage id")
    check(lambda r: r["rereview"].update(prior_issues=pi[:1]), "prior issue dropped")
    def swap(r):
        t = json.dumps({**prior, "issues": prior["issues"][:1]})
        r["rereview"].update(prior_review=t, prior_review_sha256=H(t), prior_issues=pi[:1])
    check(swap, "prior review swapped for a shorter one")
    check(lambda r: r["review"].update(reviewed_hashes={"zh": "0" * 64, "en": H(ne)}), "review not bound to bytes")
    check(lambda r: r["review"]["prior_resolution"][0].update(evidence="fixed"), "too-short reason")
    check(lambda r: r["review"]["issues"].append({"check": "facts", "severity": "polish", "code": "typo", "paragraphs": ["Z5"]}), "issue in re-review")
    check(lambda r: r["review"]["checks"]["facts"].update(status="FAIL"), "check FAIL in re-review")

    def first(r, **kw):
        r["decision"] = "strict_pass"; r.pop("rereview")
        r["review"] = {**report(**kw), **extra, "reviewed_hashes": {"zh": H(nz), "en": H(ne)}, "review_scope": "first"}
    check(lambda r: first(r), "valid first-review receipt", good=True)
    check(lambda r: first(r, resolution=[{"id": "P1", "resolved": False, "evidence": EV}]), "first review with prior resolution")
    check(lambda r: first(r, issues=[{"check": "privacy", "severity": "polish", "code": "typo"}]), "hard-check polish in first review")
    check(lambda r: (first(r), r["review"].pop("issues")), "first review without issues list")
    check(lambda r: (first(r), r["review"].pop("reviewed_hashes")), "first review without reviewed hashes")
    import os
    os.environ["DAILY_EDITORIAL_EXPECT"] = "prior:" + H(prior_text)
    check(lambda r: None, "scoped receipt bound to the expected prior", good=True)
    check(lambda r: first(r), "first-review receipt when a prior was expected")
    def resign(r):
        t = json.dumps({**prior, "issues": prior["issues"][:1]})
        r["rereview"] = R["rereview_record"](t, pz, pe, nz, ne); r["review"]["prior_resolution"] = RES[:1]
    check(resign, "receipt re-derived from a different prior review")
    os.environ["DAILY_EDITORIAL_EXPECT"] = "first"
    check(lambda r: None, "scoped receipt when a first review was expected")
    for bad_expect in ("first ", "prior", "scoped", "prior:xyz"):
        os.environ["DAILY_EDITORIAL_EXPECT"] = bad_expect
        check(lambda r: first(r), "invalid expectation " + repr(bad_expect))
    os.environ["DAILY_EDITORIAL_EXPECT"] = "first"
    check(lambda r: first(r), "first review when expected", good=True)
    os.environ.pop("DAILY_EDITORIAL_EXPECT")


# --- round-2 review regressions ---
# A carried issue cannot stand in for this round's unlocated failure.
carried_prior = {"verdict": "FAIL", "reviewed_hashes": {"zh": H(pz), "en": H(pe)}, "checks": FAILCHK, **COVOK, "issues": [],
                 "open_issues": [{**prior["issues"][0], "carried": True}, {**prior["issues"][1], "carried": True}]}
assert rec(json.dumps(carried_prior), pz, pe, nz, ne)["mode"] == "full", "unlocated current failure -> full"
# PASS-but-no-evidence counts as a failure that needs a location.
weak = {**prior, "checks": {**FAILCHK, "privacy": {"status": "PASS", "evidence": ""}}}
assert rec(json.dumps(weak), pz, pe, nz, ne)["mode"] == "full", "PASS without evidence -> full"
# Missing severity/code or non-string paragraph entries are malformed, not scoped, and never crash.
for bad in ([{"check": "facts", "problem": "a", "paragraphs": ["Z5"]}],
            [{**prior["issues"][0], "paragraphs": [{}]}]):
    assert rec(json.dumps({**prior, "issues": bad}), pz, pe, nz, ne)["mode"] == "full"
# Coverage rows that are not objects are rejected, not crashed on.
try:
    R["validate_coverage"]({"claims": [None] * 4, "parity": []}, {"claims": [{"id": f"c{i}", "source_id": "s"} for i in range(4)], "parity": [{"id": f"p{i}"} for i in range(4)]})
    raise AssertionError("malformed coverage accepted")
except ValueError:
    pass
print("round-2 regressions passed")


# --- round-3 review regressions ---
# A multi-paragraph issue needs every named paragraph edited and quoted.
both = {**prior, "issues": [{**prior["issues"][0], "paragraphs": ["Z5", "E5"]}]}
zonly = pz.replace("中文第5段", "中文第5段已改")
rrb = rec(json.dumps(both), pz, pe, zonly, pe)
assert not raises(sp, report(resolution=[{"id": "P1", "resolved": True, "evidence": RES[0]["evidence"]}]), rrb, zonly, pe), \
    "Z5/E5 issue fixed on one side closes when the reviewer says so"
rrb2 = rec(json.dumps(both), pz, pe, nz, ne)
assert not raises(sp, report(resolution=[{"id": "P1", "resolved": True, "evidence": RES[0]["evidence"] + " / " + RES[1]["evidence"]}]), rrb2, nz, ne), \
    "Z5/E5 issue with both fixed and quoted closes"
# Program-gate rejection with no located issue: next round is a full re-review, not a crash.
gated = {"verdict": "FAIL", "model_verdict": "PASS", "program_gate": "unverified coverage: claims", "reviewed_hashes": prior["reviewed_hashes"],
         "checks": {k: {"status": "PASS", "evidence": EV} for k in ALL}, "issues": [], "open_issues": [],
         "claims": [{"id": "c0", "status": "FAIL", "evidence": EV}]}
g = rec(json.dumps(gated), pz, pe, nz, ne)
assert g["mode"] == "full" and g["prior_issues"] == [], g
assert not raises(sp, report(resolution=[]), g, nz, ne), "full re-review with nothing carried can pass"
g2 = rec(json.dumps({**gated, "issues": prior["issues"][:1], "open_issues": prior["issues"][:1]}), pz, pe, nz, ne)
assert g2["mode"] == "full", "coverage failure widens even with a located issue"
assert rec(json.dumps({**prior, "open_issues": "bad"}), pz, pe, nz, ne)["mode"] == "full", "non-list open_issues -> full"
assert rec(json.dumps({**prior, "issues": [{**prior["issues"][0], "code": ""}]}), pz, pe, nz, ne)["mode"] == "full", "empty code -> full"
assert raises(sp, report(resolution=[{"id": [], "resolved": True, "evidence": EV}, RES[1]]), rr, nz, ne), "list id rejected, no crash"
assert R["open_issues"]({"issues": 1}, None, nz, ne) == [{"malformed_issues": 1}], "malformed issues kept"
import os
os.environ["DAILY_EDITORIAL_EXPECT"] = "first "
try:
    R["verify_receipt"](pathlib.Path("/nonexistent"), pathlib.Path("/x"), pathlib.Path("/y"), "m", "high")
except ValueError as e:
    pass
except OSError:
    pass
os.environ.pop("DAILY_EDITORIAL_EXPECT")
print("round-3 regressions passed")


# --- round-4 review regressions ---
# Any program-gate rejection widens to full even with a located issue.
for gate_case in ({"claims": [{"id": "c0", "status": "PASS", "evidence": EV}]}, {"claims": {}}, {}):
    gp = {**prior, "checks": {k: {"status": "PASS", "evidence": EV} for k in ALL}, "program_gate": "incomplete editorial coverage: claims",
          "issues": [{**prior["issues"][0], "severity": "polish", "code": "clarity"}], **gate_case}
    assert rec(json.dumps(gp), pz, pe, nz, ne)["mode"] == "full", gate_case
# A ledger-only fix of a gate failure is possible: no paragraph edited, nothing located.
gl = {"verdict": "FAIL", "program_gate": "unverified coverage: claims", "reviewed_hashes": prior["reviewed_hashes"],
      "checks": {k: {"status": "PASS", "evidence": EV} for k in ALL}, "issues": [], "claims": [], "parity": []}
gr = rec(json.dumps(gl), pz, pe, pz, pe)
assert gr["mode"] == "full" and gr["edited_paragraphs"] == [], gr
# One-sided bi_diff: issue names Z5+E5, only E5 edited, evidence quotes both -> closes.
eonly = pe.replace("paragraph 5", "paragraph 5 fixed")
rro = rec(json.dumps({**prior, "issues": [{**prior["issues"][1], "paragraphs": ["Z5", "E5"]}]}), pz, pe, pz, eonly)
assert not raises(sp, report(resolution=[{"id": "P1", "resolved": True, "evidence": "Z5 中文第5段的内容在这里 / E5 English paragraph 5 fixed text"}]), rro, pz, eonly)
# Locked paragraph named alongside an editable one does not deadlock.
lz = pz.replace("中文第4段的内容在这里", "## 章节标题")
lpr = {**prior, "reviewed_hashes": {"zh": H(lz), "en": H(pe)}, "issues": [{**prior["issues"][0], "paragraphs": ["Z4", "Z5"]}]}
lnz = lz.replace("中文第5段", "中文第5段已改")
rrl = rec(json.dumps(lpr), lz, pe, lnz, pe)
assert not raises(sp, report(resolution=[{"id": "P1", "resolved": True, "evidence": RES[0]["evidence"]}]), rrl, lnz, pe), "locked paragraph skipped"
# Expectation validation is actually exercised on a real receipt file.
print("round-4 regressions passed")


# --- round-5 review regressions ---
# Lock status comes from the pre-patch snapshot: turning Z5 into a quote does not skip it.
qz = nz.replace("中文第5段已改的内容在这里", "> 中文第5段已改的内容在这里")
assert raises(rec, json.dumps({**prior, "issues": [{**prior["issues"][0], "paragraphs": ["Z5", "E5"]}]}), pz, pe, qz, ne), \
    "turning a paragraph into a quote block changes rendered structure"
C = run_path(str(ROOT / "daily-editorial-cycle.py"), run_name="cycle_test")
zb, eb = pz.rstrip("\n").split("\n\n"), pe.rstrip("\n").split("\n\n")
try:
    C["apply_patch"]({"zh": [{"id": "Z5", "text": "> 引用块"}]}, zb, eb, {"claims": [], "parity": []}); raise AssertionError("lock conversion accepted")
except ValueError:
    pass
assert C["apply_patch"]({"zh": [], "en": []}, zb, eb, {"claims": [], "parity": []}, allow_ledger_only=True)["zh"] == pz, "empty patch allowed for gate-only"
# A plain model FAIL with valid coverage must stay scoped (no program_gate): simulate main's gate logic.
plain = {**prior}
assert rec(json.dumps(plain), pz, pe, nz, ne)["mode"] == "scoped"
# Weak coverage shapes in the prior widen to full.
for bad in ({"claims": COVOK["claims"][:1]}, {"claims": [{**COVOK["claims"][0], "id": []}] + COVOK["claims"][1:]},
            {"claims": COVOK["claims"][:3] + [COVOK["claims"][0]]}, {"independent_sources": ["s0"]}):
    assert rec(json.dumps({**prior, **bad}), pz, pe, nz, ne)["mode"] == "full", bad
# LOCKED-only prior issue is not a must-close item; it widens to full.
lk = rec(json.dumps({**prior, "issues": [{**prior["issues"][0], "paragraphs": ["Z2"]}] + prior["issues"][1:]}), pz, pe, nz, ne)
assert lk["mode"] == "full" and [i["paragraphs"] for i in lk["prior_issues"]] == [["E5"]], lk["prior_issues"]
print("round-5 regressions passed")


# --- gate wiring: plain model FAIL keeps scope; coverage failure or overridden PASS marks program_gate ---
ag = R["apply_gate"]
LED = {"claims": [{"id": f"c{i}", "source_id": f"s{i}"} for i in range(4)], "parity": [{"id": f"p{i}"} for i in range(4)]}
plain_fail = {**report(fail=("facts",), issues=[prior["issues"][0]]), **COVOK}
d, e = ag(plain_fail, None, LED, pz, pe)
assert d is None and e and "program_gate" not in plain_fail and plain_fail["verdict"] == "FAIL", plain_fail.get("program_gate")
assert rec(json.dumps({**plain_fail, "reviewed_hashes": prior["reviewed_hashes"]}), pz, pe, nz, ne)["mode"] == "scoped", "plain FAIL stays scoped"
cov_fail_rep = {**report(fail=("facts",), issues=[prior["issues"][0]]), **COVOK, "claims": COVOK["claims"][:2]}
ag(cov_fail_rep, None, LED, pz, pe)
assert cov_fail_rep.get("program_gate"), "coverage failure marks program_gate"
over = {**report(issues=[{"check": "privacy", "severity": "polish", "code": "typo"}]), **COVOK}
ag(over, None, LED, pz, pe)
assert over["verdict"] == "FAIL" and over["model_verdict"] == "PASS" and over.get("program_gate"), "overridden PASS marks program_gate"
ok_rep = {**report(), **COVOK}
assert ag(ok_rep, None, LED, pz, pe) == ("strict_pass", None)
print("gate wiring tests passed")


# --- round-6 review regressions ---
# Contradictory FAIL (all checks PASS, no issues) marks program_gate, so the next round is full, not a crash.
contra = {**report(verdict="FAIL"), **COVOK}
ag(contra, None, LED, pz, pe)
assert contra.get("program_gate"), "contradictory FAIL marks program_gate"
assert rec(json.dumps({**contra, "reviewed_hashes": prior["reviewed_hashes"]}), pz, pe, nz, ne)["mode"] == "full"
# Model FAIL whose only issue is unlocatable (Z99) or LOCKED-only (Z2): program_gate set, ledger-only patch allowed.
for paras in (["Z99"], ["Z2"]):
    rep_ = {**report(fail=("facts",), issues=[{**prior["issues"][0], "paragraphs": paras}]), **COVOK}
    ag(rep_, None, LED, pz, pe)
    assert rep_.get("program_gate"), paras
    assert rec(json.dumps({**rep_, "reviewed_hashes": prior["reviewed_hashes"]}), pz, pe, pz, pe)["mode"] == "full", paras
# Plain located FAIL still does not set program_gate.
pl2 = {**report(fail=("facts",), issues=[prior["issues"][0]]), **COVOK}
ag(pl2, None, LED, pz, pe)
assert "program_gate" not in pl2
print("round-6 regressions passed")


# --- round-7 review regressions ---
# Whether an edit fixes an issue is the reviewer's call; the program enforces edited+in-scope+resolved.
anc_old = pz.replace("中文第5段的内容在这里", "中文第5段[原文](<#a>old-unsupported-anchor)仍有错误")
anc_new = pz.replace("中文第5段的内容在这里", "中文第5段[原文](<#a>old-unsupported-anchor)仍有错误。")
ap = {**prior, "reviewed_hashes": {"zh": H(anc_old), "en": H(pe)}, "issues": prior["issues"][:1]}
ar = rec(json.dumps(ap), anc_old, pe, anc_new, pe)
assert raises(sp, report(resolution=[{"id": "P1", "resolved": False, "evidence": "anchor edit does not fix the claim"}]), ar, anc_new, pe), \
    "reviewer verdict resolved:false keeps the issue open"
# Malformed checks in a diagnostic no longer crash the loop's evidence preservation.
C["preserve_approved_evidence"]({"claims": []}, {"claims": []}, {"checks": ["malformed"]})
print("round-7 regressions passed")


# --- round-9 review regressions ---
# Patches may not change rendered block structure.
for bad_new in (nz.replace("中文第5段已改的内容在这里", "中文第5段已改的内容在这里\n \n新的一段"),
                nz.replace("中文第5段已改的内容在这里", "中文第5段已改的内容在这里\n```")):
    assert raises(rec, prior_text, pz, pe, bad_new, ne), "block structure change rejected"
for bad_text in ("修好了\n \n再加一段", "修好了\n```"):
    try:
        C["apply_patch"]({"zh": [{"id": "Z5", "text": bad_text}]}, zb, eb, {"claims": [], "parity": []}); raise AssertionError(bad_text)
    except ValueError:
        pass
# An issue with one bad paragraph ID keeps its obligation on the valid ID (and widens to full).
part = rec(json.dumps({**prior, "issues": [{**prior["issues"][0], "paragraphs": ["Z5", "E50"]}] + prior["issues"][1:]}), pz, pe, nz, ne)
assert part["mode"] == "full" and [i["paragraphs"] for i in part["prior_issues"]] == [["Z5"], ["E5"]], part["prior_issues"]
assert raises(sp, report(resolution=[]), part, nz, ne), "trimmed issue still must be resolved"
# Cross-paragraph issue fixed in one place: the other named paragraph joins the scope.
z57 = {**prior, "checks": {**FAILCHK, "bilingual": {"status": "PASS", "evidence": EV}}, "issues": [{**prior["issues"][0], "paragraphs": ["Z5", "Z7"]}]}
zfix = pz.replace("中文第5段", "中文第5段已改")
r57 = rec(json.dumps(z57), pz, pe, zfix, pe)
assert "Z7" in r57["scope_paragraphs"] and r57["mode"] == "scoped", r57["scope_paragraphs"]
assert not raises(sp, report(resolution=[{"id": "P1", "resolved": True, "evidence": "Z5 now uses the Z7 term"}]), r57, zfix, pe)
# Full re-review with nothing carried accepts an omitted prior_resolution.
assert not raises(sp, report(), g, nz, ne)
# Writing a patch keeps untouched trailing bytes (no rstrip).
tb = eb[:-1] + [eb[-1] + "  "]
out = C["apply_patch"]({"en": [{"id": "E5", "text": "English paragraph 5 fixed text here"}]}, zb, tb, {"claims": [], "parity": []})
assert out["en"].split("\n\n")[-1].rstrip("\n") == tb[-1], "trailing spaces of untouched last paragraph preserved"
print("round-9 regressions passed")


# --- round-10 review regressions ---
for tail in ("\n# 附注", "\n- 补充", "\r \r另起一段", "\n---\n后文", "\n> 引用"):
    bad_new = nz.replace("中文第5段已改的内容在这里", "中文第5段已改的内容在这里" + tail)
    assert raises(rec, prior_text, pz, pe, bad_new, ne), repr(tail)
    try:
        C["apply_patch"]({"zh": [{"id": "Z5", "text": "修好了" + tail}]}, zb, eb, {"claims": [], "parity": []}); raise AssertionError(tail)
    except ValueError:
        pass
inline = C["apply_patch"]({"zh": [{"id": "Z5", "text": "用 ~~~ 表示这个文本标记。"}]}, zb, eb, {"claims": [], "parity": []})
assert "~~~" in inline["zh"], "inline tildes are ordinary prose"
# A CR inside an untouched paragraph stays byte-identical and is not counted as edited.
crz = pz.replace("中文第9段的内容在这里", "中文第9段的\r内容在这里")
assert R["edited_between"](crz, pe, crz.replace("中文第5段", "中文第5段已改"), pe) == {"Z5"}
print("round-10 regressions passed")


# --- round-11 review regressions ---
fz = pz.replace("中文第5段的内容在这里", "```\n代码里的旧术语\n```")
fprior = {**prior, "reviewed_hashes": {"zh": H(fz), "en": H(pe)}, "issues": prior["issues"][:1]}
unclosed = fz.replace("```\n代码里的旧术语\n```", "```\n代码里的新术语")
assert raises(rec, json.dumps(fprior), fz, pe, unclosed, pe), "unclosed fence swallowing later paragraphs"
ctrl = nz.replace("中文第5段已改的内容在这里", "中文第5段已改的内容在这里\n\x01# 附注")
assert raises(rec, prior_text, pz, pe, ctrl, ne), "control char hiding a heading"
# CRLF articles patch normally.
cz, ce = pz.replace("\n", "\r\n"), pe.replace("\n", "\r\n")
assert len(R["split_paras"](cz)) == 10 and len(C["split_blocks"](cz)) == 10
cprior = {**prior, "reviewed_hashes": {"zh": H(cz), "en": H(ce)}}
crr = rec(json.dumps(cprior), cz, ce, cz.replace("中文第5段", "中文第5段已改"), ce.replace("paragraph 5", "paragraph 5 fixed"))
assert crr["edited_paragraphs"] == ["E5", "Z5"], crr["edited_paragraphs"]
# A quote with an inner list changed to inner paragraphs is still one top-level quote block.
assert not R["block_shape_ok"]("正文\n> 引文一\n>\n> - 引文二", "正文已修\n> 引文一\n>\n> 引文二"), "structure change (list marker) rejected"
assert R["block_shape_ok"]("正文\n> 引文一\n>\n> - 引文二", "正文已修\n> 引文一改\n>\n> - 引文二改"), "word changes inside a quote allowed"
print("round-11 regressions passed")


# --- round-12 review regressions ---
import signal
signal.alarm(60)  # renderer hangs must fail the test, not stall it
code1, code5 = "```\n单行代码\n```", "```\n一\n二\n三\n四\n五\n```"
base_z = ["中文第0段的内容在这里", "中文第1段的内容在这里", "中文第2段的内容在这里", "同一句正文在这里出现", code5,
          code1, "同一句正文在这里出现", code5, "同一句正文在这里出现", "中文第9段的内容在这里"]
bz = "\n\n".join(base_z) + "\n"
bprior = {**prior, "reviewed_hashes": {"zh": H(bz), "en": H(pe)}, "issues": [{**prior["issues"][0], "paragraphs": ["Z5"]}]}
swallow = bz.replace(code1, "```\n单行代码改", 1)
assert raises(rec, json.dumps(bprior), bz, pe, swallow, pe), "removing a closing fence is rejected"
try:
    C["apply_patch"]({"zh": [{"id": "Z5", "text": "```\n单行代码改"}]}, base_z, eb, {"claims": [], "parity": []}); raise AssertionError("unclosed fence patch accepted")
except ValueError:
    pass
# Words-only rule: adding a line inside a code block is rejected; rewording one is fine.
grow = bz.replace(code1, "```\n单行代码\n第二行\n```", 1)
assert raises(rec, json.dumps(bprior), bz, pe, grow, pe)
assert rec(json.dumps(bprior), bz, pe, bz.replace(code1, "```\n单行代码改\n```", 1), pe)["edited_paragraphs"] == ["Z5"]
# A renderer-hanging paragraph cannot hang the reviewer: it fails closed within the time limit.
hz = pz.replace("中文第8段的内容在这里", "正文\n# \n后文")
hprior = {**prior, "reviewed_hashes": {"zh": H(hz), "en": H(pe)}}
# Untouched text is not the patch's doing; the review check no longer renders it, so it cannot hang.
assert rec(json.dumps(hprior), hz, pe, hz.replace("中文第5段", "中文第5段已改"), pe.replace("paragraph 5", "paragraph 5 fixed"))["mode"] == "scoped"
# A patch cannot introduce a hanging heading-marker line: the line structure changes.
for hang_line in ("修好了\n# \n后文", "修好了\n#\u00a0\n后文", "> 引用\n> # \n> 后文"):
    assert not R["block_shape_ok"]("修好了\n第二行\n后文" if not hang_line.startswith(">") else "> 引用\n> 第二行\n> 后文", hang_line), repr(hang_line)
# A code block spanning a blank line, untouched: patching elsewhere is allowed but the review widens to full.
sz = pz.replace("中文第8段的内容在这里", "```\n上半").replace("中文第9段的内容在这里", "下半\n```")
sprior = {**prior, "reviewed_hashes": {"zh": H(sz), "en": H(pe)}}
sr = rec(json.dumps(sprior), sz, pe, sz.replace("中文第5段", "中文第5段已改"), pe.replace("paragraph 5", "paragraph 5 fixed"))
assert sr["mode"] == "scoped", "structure-preserving patches stay scoped even next to a spanning code block"
signal.alarm(0)
print("round-12 regressions passed")


# --- round-13 review regressions ---
signal.alarm(120)
import time as _t
# A literal # inside a closed code block or as prose does not block unrelated edits.
for ok_para in ("```bash\n#\necho ok\n```", "正文\n#\n后文"):
    oz = pz.replace("中文第8段的内容在这里", ok_para)
    orr = rec(json.dumps({**prior, "reviewed_hashes": {"zh": H(oz), "en": H(pe)}}), oz, pe,
              oz.replace("中文第5段", "中文第5段已改"), pe.replace("paragraph 5", "paragraph 5 fixed"))
    assert orr["edited_paragraphs"] == ["E5", "Z5"], ok_para
# Existing cross-paragraph block + removing another block's closing fence: rejected.
xz = ["中文第0段的内容在这里", "中文第1段的内容在这里", "中文第2段的内容在这里", "```\n上半", "下半\n```",
      "```\n单行代码\n```", "中文第6段的内容在这里", "中文第7段的内容在这里", "中文第8段的内容在这里", "中文第9段的内容在这里"]
xzt = "\n\n".join(xz) + "\n"
xprior = {**prior, "reviewed_hashes": {"zh": H(xzt), "en": H(pe)}, "issues": [{**prior["issues"][0], "paragraphs": ["Z5"]}]}
assert raises(rec, json.dumps(xprior), xzt, pe, xzt.replace("```\n单行代码\n```", "```\n单行代码改"), pe)
try:
    C["apply_patch"]({"zh": [{"id": "Z5", "text": "```\n单行代码改"}]}, xz, eb, {"claims": [], "parity": []}); raise AssertionError("accepted")
except ValueError:
    pass
# Accepted trade-off: patches change words only, so adding a line (even inside a code block) is rejected.
grow2 = xzt.replace("下半\n```", "下半\n# Comment\n```")
assert raises(rec, json.dumps(xprior), xzt, pe, grow2, pe)
reword = xzt.replace("下半\n```", "下半改\n```")
assert rec(json.dumps(xprior), xzt, pe, reword, pe)["edited_paragraphs"] == ["Z4"], "rewording inside a spanning code block is fine"
signal.alarm(0)
print("round-13 regressions passed")


# --- round-15 review regressions ---
F = "```"
sh = R["block_shape_ok"]
for o, n, want in (("下半\r" + F, "下半改", False), ("前言\n> 引文\n>  旧词\n> 后文", "前言\n> 引文\n>  - 新词\n> 后文", False),
                   ("前言\n> 引文\n>  旧词\n> 后文", "前言\n> 引文\n>  > # \n> 后文", False),
                   (F + "\nold\n" + F, F + "\nnew\nsecond\n" + F, False), ("\x01" + F, "改成普通正文", False),
                   ("引出下文：\n> 原引文第一行\n> 原引文第二行", "引出下文：\n> 原引文第一行\n>  ## 注入", False),
                   ("    旧词", "    新词", True), (F + "\r\nold\r\n" + F, F + "\nnew\n" + F, False), (F + "\r\nold\r\n" + F, F + "\r\nnew\r\n" + F, True), ("> 原文", "> 改", True),
                   ("-  项", "-  改项", True), ("2024. That", "2025. That", False)):  # "2024." is a list number: fail closed
    assert sh(o, n) is want, (o, n)
ind = C["apply_patch"]({"zh": [{"id": "Z5", "text": "    新词"}]}, zb[:5] + ["    旧词"] + zb[6:], eb, {"claims": [], "parity": []})
assert "新词" in ind["zh"]
print("round-15 regressions passed")


# --- round-16 review regressions ---
F = "```"
for o, n in (("前言\n1) 旧项\n  " + F + "\n代码", "前言\n1. 新项\n  " + F + "\n代码"),
             ("引言\n> 引文\n>  ## 旧节\n> 尾句", "引言\n> 引文\n> ## 新节\n> 尾句")):
    assert not sh(o, n), (o, n)
zi = zb[:5] + ["    旧词"] + zb[6:]
zit = "\n\n".join(zi) + "\n"
pi_prior = {**prior, "reviewed_hashes": {"zh": H(zit), "en": H(pe)}, "issues": prior["issues"][:1]}
patched = C["apply_patch"]({"zh": [{"id": "Z5", "text": "    新词"}]}, zi, eb, {"claims": [], "parity": []})
assert "\n\n    新词\n\n" in patched["zh"], "indentation kept"
assert rec(json.dumps(pi_prior), zit, pe, patched["zh"], pe)["edited_paragraphs"] == ["Z5"]
# Editing a LOCKED paragraph directly is rejected by the reviewer too.
lockedit = nz.replace("中文第0段的内容在这里", "中文第0段的内容改了")
assert raises(rec, prior_text, pz, pe, lockedit, ne)
print("round-16 regressions passed")


# --- round-17 review regressions ---
assert not sh("前言\n旧项\n  " + F + "\n代码", "前言\n١. 新项\n  " + F + "\n代码"), "Unicode digit list marker"
assert not sh("旧项", "٣. 新项") and not sh("旧项", "\u3000- 新项")
wz = zb[:5] + ["旧词\n  "] + zb[6:]
wp = C["apply_patch"]({"zh": [{"id": "Z5", "text": "新词\n  "}]}, wz, eb, {"claims": [], "parity": []})
wzt = "\n\n".join(wz) + "\n"
assert rec(json.dumps({**prior, "reviewed_hashes": {"zh": H(wzt), "en": H(pe)}, "issues": prior["issues"][:1]}), wzt, pe, wp["zh"], pe)["edited_paragraphs"] == ["Z5"]
print("round-17 regressions passed")


# --- round-18 review regressions ---
Bk = C["Blocks"]
art = "中文第0段\n\n中文第1段\n\n中文第2段\n\n\n中文第3段旧词\n\n```\n未改A\r\r\n\r\n未改B\n```\n"
bl = Bk(art)
pp = C["apply_patch"]({"zh": [{"id": "Z3", "text": "中文第3段新词"}]}, bl, Bk("E0\n\nE1\n\nE2\n\nE3\n\nE4\n"), {"claims": [], "parity": []})
assert pp["zh"] == art.replace("旧词", "新词"), repr(pp["zh"])
cr = "中文第0段\r\n\r\n中文第1段\r\n\r\n中文第2段\r\n\r\n\r\n中文第3段旧词\r\n"
pc = C["apply_patch"]({"zh": [{"id": "Z3", "text": "中文第3段新词"}]}, Bk(cr), Bk("E0\n\nE1\n\nE2\n\nE3\n"), {"claims": [], "parity": []})
assert pc["zh"] == cr.replace("旧词", "新词"), repr(pc["zh"])
assert not sh("旧词", "新\r词"), "patch may not add a CR"
print("round-18 regressions passed")


# --- round-21 review regressions ---
assert sh("２０２５年发布", "２０２６年发布"), "line-start digits that are not a list number are words"
crs = "中0\n\n中1\n\n中2\n\nA\r\nB\nC\n"
crp = {**prior, "reviewed_hashes": {"zh": H(crs), "en": H("E0\n")}, "issues": [{**prior["issues"][0], "paragraphs": ["Z3"]}]}
assert raises(rec, json.dumps(crp), crs, "E0\n", crs.replace("A\r\nB\nC", "A\nB\r\nC"), "E0\n"), "line-ending shuffle is not an edit"
nt = Bk("E0\n\nE1")
same = C["apply_patch"]({"zh": [{"id": "Z3", "text": "中3"}]}, Bk("中0\n\n中1\n\n中2\n\n旧3\n"), nt, {"claims": [], "parity": []})
assert same["en"] == "E0\n\nE1", "untouched file without trailing newline stays byte-identical"
print("round-21 regressions passed")


# --- round-22 review regressions ---
for o, n in (("A\r\nB\nC", "A\nB\r\nC"), ("A\r\nB", "A\nB")):
    assert not sh(o, n), (o, n)
    try:
        C["apply_patch"]({"zh": [{"id": "Z3", "text": n}]}, Bk("中0\n\n中1\n\n中2\n\n" + o + "\n"), Bk("E\n"), {"claims": [], "parity": []})
        raise AssertionError("whitespace-only patch accepted: " + repr(n))
    except ValueError:
        pass
for o, n in (("3.14 是近似值", "2.72 是近似值"), ("3.5% 的用户", "4.2% 的用户"), ("- 1.5倍效率", "- 2.5倍效率"), ("2025.06 发布", "2026.06 发布")):
    assert sh(o, n), (o, n)
print("round-22 regressions passed")


# --- round-23 review regressions ---
# Accepted trade-off: any byte change other than line endings counts as an edit; the reviewer
# judges whether it fixes the issue. Normal word-level corrections all pass:
for o, n in (("alot of", "a lot of"), ("20%.Next", "20%. Next"), ("max_tokens 参数", "maxtokens 参数"),
             ("这项研究", "[这项研究](https://example.com/s)"), ("[报告](https://old.example)", "[报告](https://new.example)"),
             ("**3. 版**已发布", "**4. 版**已发布"), ("成本下降", "成本下降 ")):
    assert sh(o, n), (o, n)
assert sh("近似值为\n3.", "近似值为\n4."), "bare trailing number is a word"
assert sh("1) 正文", "2) 正文"), "the renderer does not treat '1)' as a list"
sepz = nz.replace("中文第5段已改的内容在这里", "中文第5段已改的内容在这里")
assert raises(rec, prior_text, pz, pe, nz, ne.replace("\n\n", "\r\n\r\n", 1)), "separator bytes changed"
assert raises(rec, prior_text, pz, pe, nz, ne.rstrip("\n")), "file tail changed"
# A verbatim echo of an untouched paragraph is ignored, not rejected.
echo = C["apply_patch"]({"zh": [{"id": "Z5", "text": "中文第5段已改的内容在这里"}, {"id": "Z0", "text": zb[0]}], "en": [{"id": "E5", "text": eb[5]}]}, zb, eb, {"claims": [], "parity": []})
assert echo["en"] == pe, "verbatim echoes (also of LOCKED paragraphs) are ignored"
print("round-23 regressions passed")

# --- the real CLI entry point reaches input validation and fails closed on bad prior args ---
with tempfile.TemporaryDirectory() as td:
    td = pathlib.Path(td)
    for n in ("zh", "en", "notes", "ledger", "policy", "sources"):
        (td / n).write_text("{}" if n in ("notes", "ledger", "sources") else "x")
    args = [sys.executable, "-B", str(ROOT / "daily-editorial-review.py"),
            *sum(([f"--{n}", str(td / n)] for n in ("zh", "en", "notes", "ledger", "policy", "sources")), []), "--codex", "/bin/false"]
    for extra_args in ([], ["--prior-review", str(td / "notes")]):
        p = subprocess.run(args + ["--output", str(td / f"out{len(extra_args)}.json")] + extra_args, capture_output=True, text=True)
        assert p.returncode == 1 and "Traceback" not in p.stderr and "Editorial blocked" in p.stderr, p.stderr[-400:]
print("scoped re-review tests passed")
