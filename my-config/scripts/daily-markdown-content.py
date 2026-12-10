#!/usr/bin/env python3
"""Local content checks shared by the two Markdown publishers."""
import hashlib
import html
import ipaddress
import json
import os
import re
import sys
import tempfile
from pathlib import Path
from urllib.parse import unquote, urlsplit

SENSITIVE = re.compile(
    r'/Users/|/Volumes/|(?<![\w-])sk-[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9]{20,}'
    r'|(?i:\b(?:[A-Z0-9_]*(?:TOKEN|SECRET|API_KEY))\s*[=:])'
    r'|[\w.+-]+@[\w.-]+\.[a-zA-Z]{2,}|(?<!\d)(?:\+?86[ -]?)?1[3-9]\d(?:[ -]?\d){8}(?!\d)'
)
ACTIVE = re.compile(
    r'</?[A-Za-z][^>]*>|<!|<\?|!\[|^\s*\[[^\]]+\]:|(?:javascript|data|file):\s*[^\s]',
    re.I | re.M,
)


GENERATED_SOURCE = re.compile(
    r"^\s*(?:#{1,6}\s*)?(?:\[\d{2}:\d{2}(?::\d{2})?\]|"
    r"(?:AI\s*(?:摘要|总结|生成)|智能(?:总结|摘要)|(?:自动|录音|课程)转写|转录原文)(?:\s|[:：]|$))",
    re.I | re.M,
)


def _is_sensitive(value):
    private_domains = ("feishu.cn", "larksuite.com", "notion.so", "docs.google.com",
                       "drive.google.com", "yuque.com", "getnote.cn", "docs.qq.com", "doc.weixin.qq.com")
    decoded = html.unescape(unquote(value))
    if SENSITIVE.search(decoded) or re.search(
        r'私密|保密|仅自己可见|勿外传|仅内部|内部传阅|confidential|do not distribute|internal only',
        decoded, re.I,
    ):
        return True
    for url in re.findall(r'https?://[^\s<>\])]+', decoded):
        try:
            host = urlsplit(url).hostname or ""
        except ValueError:
            return True
        if not host or any(host == domain or host.endswith("." + domain) for domain in private_domains):
            return True
        try:
            if not ipaddress.ip_address(host).is_global:
                return True
        except ValueError:
            if "." not in host or host.endswith((".local", ".internal", ".lan")):
                return True
    return False


def _is_diary_reflection(row):
    if row.get("kind") == "diary" or row.get("personal_reflection") is True:
        return True
    tags = row.get("author_tags")
    if isinstance(tags, list) and "本人日记" in tags:
        return True
    title = str(row.get("title", ""))
    content = str(row.get("content", ""))[:600]
    note_type = row.get("note_type")
    if note_type == "plain_text" and re.search(r"日记清单|个人时间日志|每日复盘|今日反思|语音日记", f"{title}\n{content}"):
        return True
    if note_type in ("recorder_audio", "NOTE") and re.search(r"参与人数[：:]\s*约?\s*1\s*人", content):
        if re.search(r"个人反思|读书感悟|日记|复盘", content):
            return True
    return False


def _screen_cue_title(title, content, ref_content=""):
    if any(_is_sensitive(v) for v in (title, content, ref_content)):
        return None
    norm = " ".join(str(title).split())
    if not 6 <= len(norm) <= 100 or "://" in norm or ACTIVE.search(norm):
        return None
    return norm


AUTO_LINE = re.compile(r"^\s*(?:收藏了|听《|看了《|阅读了《)")
TIME_LINE = re.compile(r"^\s*\d{1,2}:\d{2}(?:\s*[-–~]\s*\d{1,2}:\d{2})?\s*$")
RECAP_HEAD = re.compile(r"^\s*(?:#{1,6}\s|\*\*[^*]{1,12}\*\*\s*[:：]|```)")


def author_lines_only(content):
    """Keep the author's own lines from a GetNote day-log; drop timestamps, saved-item
    entries and everything from the first auto-generated recap heading onward."""
    kept = []
    for line in str(content).splitlines():
        if RECAP_HEAD.match(line):
            break
        if not line.strip() or TIME_LINE.match(line) or AUTO_LINE.match(line) or "你" in line:
            continue
        kept.append(line.rstrip())
    return "\n".join(kept)


def filtered_notes(snapshot, *, authored_only=False, allow_empty=False):
    notes_by_id = {}
    blocked_ids = set()
    for row in snapshot.get("notes", []):
        if not isinstance(row, dict):
            continue
        note_id = str(row.get("note_id") or row.get("id") or "")
        local_id = authored_only and re.fullmatch(r"local:[0-9a-f]{64}", note_id)
        if not note_id.isdecimal() and not local_id:
            continue
        fields = {key: str(row.get(key, "")) for key in ("title", "content", "ref_content")}
        if row.get("export_complete") is not True or any(_is_sensitive(value) for value in fields.values()):
            blocked_ids.add(note_id)
            continue
        if authored_only:
            diary = (note_id.isdecimal() and row.get("note_type") in ("recorder_audio", "local_audio", "internal_record")
                     and row.get("recording_role") != "learning" and _is_diary_reflection(row))
            plain_diary = (row.get("note_type") == "plain_text" and row.get("personal_thinking") is True) or (row.get("note_type") == "plain_text" and re.search(
                r"日记清单|个人时间日志|每日复盘|今日反思|语音日记|^\s*日记\s*\d{4}|^\s*\d{4}年\d{1,2}月\d{1,2}日.{0,20}(?:日记|周记|月记)", f"{fields['title']}\n{fields['content'][:600]}"))
            if (not fields["content"].strip() or fields["ref_content"].strip()
                    or (not diary and not plain_diary and (row.get("derived_material") is True
                        or any(GENERATED_SOURCE.search(fields[key]) for key in ("title", "content"))))):
                blocked_ids.add(note_id)
                continue
            if local_id and row.get("kind") in ("diary", "original_writing"):
                fields.update(origin="local", kind=row["kind"])
            elif note_id.isdecimal() and row.get("note_type") == "plain_text" and isinstance(row.get("author_tags"), list) \
                    and any(tag in ("本人原创", "本人日记") for tag in row["author_tags"]):
                fields.update(origin="getnote", kind="diary" if "本人日记" in row["author_tags"] else "user_note")
            elif note_id.isdecimal() and plain_diary:
                # Saved in his "个人思考" knowledge base or titled as a diary: his own words.
                fields.update(origin="getnote", kind="diary")
            elif (note_id.isdecimal() and row.get("note_type") == "plain_text"
                  and re.search(r"日记清单|个人时间日志|每日复盘|今日反思|语音日记|^\s*日记\s*\d{4}|^\s*\d{4}年\d{1,2}月\d{1,2}日.{0,20}(?:日记|周记|月记)", f"{fields['title']}\n{fields['content'][:600]}")):
                # A diary saved as a plain note ("日记 2026-12-09", 日记清单) is his own.
                fields.update(origin="getnote", kind="diary")
            elif diary:
                # 2026-12-09 Tony: daily diaries and voice diaries are his own material.
                fields.update(origin="getnote", kind="diary")
            else:
                blocked_ids.add(note_id)
                continue
        if authored_only and fields.get("origin") == "getnote" and fields.get("kind") == "diary":
            # 2026-12-10: a GetNote day-log mixes the author's own lines with auto-generated
            # layers (收藏了… entries, ### / **…** recap sections written to "你"). The reviewer
            # could not tell which line was the author's and flipped PASS -> FAIL on the same
            # anchor. Hand the writer and reviewer only the author's own lines.
            own = author_lines_only(fields["content"])
            if not own.strip():
                continue
            fields["content"] = own
            fields["author_lines_only"] = True
        fields["note_id"] = note_id
        fields["note_type"] = row.get("note_type")
        notes_by_id[note_id] = fields
    for note_id in blocked_ids:
        notes_by_id.pop(note_id, None)

    # Recall responses omit reference text and can be partial. Use their IDs
    # only to rank existing complete, screened primary records.
    recalls = []
    for group in snapshot.get("recalls", []):
        ids = dict.fromkeys(str(row.get("note_id") or row.get("id") or "") for row in group.get("results", []))
        recalls.append({"results": [notes_by_id[note_id].copy() for note_id in ids if note_id in notes_by_id]})
    if not notes_by_id and not allow_empty:
        raise ValueError("no complete notes suitable for model input")
    return {"notes": list(notes_by_id.values()), "recalls": recalls}


def editorial_note_inputs(snapshot, *, allow_empty=False):
    """Separate author evidence from title-only GetNote topic cues and diary cues."""
    inputs = filtered_notes(snapshot, authored_only=True, allow_empty=allow_empty)
    cues = []
    if not any(note["origin"] == "getnote" for note in inputs["notes"]):
        seen = set()
        for note in filtered_notes(snapshot, allow_empty=True)["notes"]:
            title = " ".join(note["title"].split())
            if (note["note_type"] != "link" or not 6 <= len(title) <= 100
                    or "://" in title or ACTIVE.search(title) or title.casefold() in seen):
                continue
            seen.add(title.casefold())
            cues.append({"note_id": note["note_id"], "title": title})
            if len(cues) >= 12:
                break
    inputs["topic_cues"] = cues

    blocked_ids = set()
    for row in snapshot.get("notes", []):
        if not isinstance(row, dict):
            continue
        nid = str(row.get("note_id") or row.get("id") or "")
        if not nid:
            continue
        if any(_is_sensitive(str(row.get(k, ""))) for k in ("title", "content", "ref_content")):
            blocked_ids.add(nid)

    diary_cues = []
    seen_diary_ids = set()
    seen_diary_titles = set()
    candidates = [
        (row, True) for row in snapshot.get("notes", []) if isinstance(row, dict)
    ] + [
        (row, False)
        for group in snapshot.get("recalls", [])
        if isinstance(group, dict)
        for row in group.get("results", [])
        if isinstance(row, dict)
    ]
    for row, from_notes in candidates:
        nid = str(row.get("note_id") or row.get("id") or "")
        if not nid or nid in blocked_ids or nid in seen_diary_ids:
            continue
        if from_notes and row.get("export_complete") is not True:
            continue
        if not _is_diary_reflection(row):
            continue
        title = _screen_cue_title(row.get("title", ""), row.get("content", ""), row.get("ref_content", ""))
        if not title or title.casefold() in seen_diary_titles:
            continue
        seen_diary_ids.add(nid)
        seen_diary_titles.add(title.casefold())
        diary_cues.append({
            "note_id": nid,
            "title": title,
            "created_at": str(row.get("created_at") or "")[:32],
        })
        if len(diary_cues) >= 10:
            break
    inputs["diary_cues"] = diary_cues
    # 2026-12-09 Tony: everything he saves in GetNote (news, video links, recordings of
    # lessons) shows what he follows and studies. Pass short summaries so the writer can
    # start from his attention; they are third-party content, never his opinion or a fact source.
    author_ids = {n["note_id"] for n in inputs["notes"]}
    collected = []
    for note in filtered_notes(snapshot, allow_empty=True)["notes"]:
        if note["note_id"] in author_ids or note["note_id"] in blocked_ids or note.get("note_type") != "link":
            continue  # only saved links carry a summary; recordings may involve other people
        title = _screen_cue_title(note["title"], note["content"], note.get("ref_content", ""))
        if not title:
            continue
        if title.casefold() in {c["title"].casefold() for c in collected}:
            continue
        summary = re.sub(r"https?://\S+", "", note["content"])
        summary = re.sub(r"[#*>`|-]+", " ", summary)
        summary = re.sub(r"\s+", " ", summary).strip()[:300]
        collected.append({"note_id": note["note_id"], "type": note.get("note_type"), "title": title, "summary": summary})
        if len(collected) >= 15:
            break
    # 2026-12-09 Tony: recorder cards of lectures he attends are learning records and
    # must reach the writer. Exported in full by the collector; pass title + summary first.
    learning = []
    for row in snapshot.get("notes", []):
        if not isinstance(row, dict) or row.get("recording_role") != "learning":
            continue
        nid = str(row.get("note_id") or row.get("id") or "")
        if not nid or nid in blocked_ids or nid in author_ids:
            continue
        title = _screen_cue_title(row.get("title", ""), row.get("content", ""))
        summary = str(row.get("summary") or "")
        if not title or _is_sensitive(summary):
            continue
        learning.append({"note_id": nid, "type": "learning_recording", "title": title,
                         "summary": summary[:300], "created_at": str(row.get("created_at") or "")[:32]})
    collected = learning[:6] + collected
    # Learning recordings come from recall. Lessons with several people may involve
    # students, so only a screened title is passed, never the transcript summary.
    seen_titles = {c["title"].casefold() for c in collected}
    for group in snapshot.get("recalls", []):
        for row in group.get("results", []) if isinstance(group, dict) else []:
            nid = str(row.get("note_id") or "")
            if row.get("note_type") not in ("recorder_audio", "local_audio", "NOTE") or nid in blocked_ids or nid in author_ids:
                continue
            content = str(row.get("content", ""))
            if not re.search(r"录音|音频|课程|学习|讲座", f"{row.get('title','')}\n{content[:300]}"):
                continue
            title = _screen_cue_title(row.get("title", ""), content)
            if not title or title.casefold() in seen_titles:
                continue
            seen_titles.add(title.casefold())
            collected.append({"note_id": nid, "type": "learning_recording", "title": title, "summary": ""})
            if len(collected) >= 20:
                break
    inputs["collected"] = collected
    return inputs


def news_receipt(action, receipt, paths):
    fingerprint = {name: hashlib.sha256(path.read_bytes()).hexdigest()
                   for name, path in zip(("feed", "zh", "en"), paths)}
    if action == "verify-news":
        if receipt.is_symlink() or json.loads(receipt.read_text(encoding="utf-8")) != fingerprint:
            raise ValueError("news privacy receipt does not match publication bytes")
        return
    with tempfile.NamedTemporaryFile(dir=receipt.parent, mode="w", encoding="utf-8", delete=False) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(fingerprint, stream)
            stream.flush()
            os.replace(temporary, receipt)
        finally:
            temporary.unlink(missing_ok=True)


def overlaps(draft, sources):
    # Ignore attribution labels/URLs. Match prose within each line, without spanning sections.
    def windows(raw, pattern, size):
        for line in raw.casefold().splitlines():
            tokens = pattern.findall(line)
            yield from (tuple(tokens[i:i + size]) for i in range(len(tokens) - size + 1))

    draft = re.sub(r'\[[^\]\n]*\]\([^\n)]*\)', '', draft)
    for pattern, size in ((re.compile(r'[\u3400-\u9fff]'), 36), (re.compile(r'[a-z]+'), 18)):
        phrases = set(windows(draft, pattern, size))
        if any(part in phrases for text in sources for part in windows(text, pattern, size)):
            return True
    return False


def safe_text(path, day):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 100_000:
        raise ValueError("expected bounded regular Markdown")
    text = path.read_text(encoding="utf-8")
    if not text.startswith("# ") or day not in "\n".join(text.splitlines()[:5]):
        raise ValueError("missing title or publication date")
    decoded = html.unescape(unquote(text))
    if SENSITIVE.search(decoded) or ACTIVE.search(decoded):
        raise ValueError("private identifier or unsupported markup")
    for candidate in re.findall(r'(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])', decoded):
        try:
            address = ipaddress.ip_address(candidate)
        except ValueError:
            continue
        if not address.is_global:
            raise ValueError("nonpublic address")
    return text


def check(day, inputs, drafts):
    data = json.loads(inputs.read_text(encoding="utf-8"))
    if "sources" in data:
        sources = [item["text"] for item in data["sources"]]
    else:
        sources = [item[key] for item in data["items"] for key in ("summary", "chineseSummary") if item.get(key)]
    for draft in drafts:
        if overlaps(safe_text(draft, day), sources):
            raise ValueError("substantial verbatim reuse of a supplied public source")


if __name__ == "__main__":
    try:
        if len(sys.argv) == 6 and sys.argv[1] in {"record-news", "verify-news"}:
            news_receipt(sys.argv[1], Path(sys.argv[2]), [Path(value) for value in sys.argv[3:]])
            sys.exit(0)
        day, inputs, *drafts = sys.argv[1:]
        if len(drafts) != 2:
            raise ValueError("expected a bilingual pair")
        check(day, Path(inputs), [Path(draft) for draft in drafts])
        print("Local Markdown content checks passed")
    except (OSError, TypeError, ValueError, KeyError) as exc:
        print("Markdown content checks blocked: " + str(exc), file=sys.stderr)
        sys.exit(1)
