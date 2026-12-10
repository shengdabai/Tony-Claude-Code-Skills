#!/usr/bin/env python3
import hashlib
import json
import runpy
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
CONTENT = runpy.run_path(str(HERE / "daily-markdown-content.py"))
WRITER = runpy.run_path(str(HERE / "daily-article-neon.py"))
REVIEW = runpy.run_path(str(HERE / "daily-editorial-review.py"))
MATERIAL = runpy.run_path(str(HERE / "daily-author-material.py"))
DAY = "2026-11-21"


class ContentTests(unittest.TestCase):
    def test_copy_and_private_input(self):
        text = "Each experimental group followed a separate exercise protocol before the assessment compared response time across all of the groups."
        self.assertTrue(CONTENT["overlaps"](text, [text]))
        self.assertFalse(CONTENT["overlaps"]("The researchers used different exercises.", [text]))
        snapshot = {"notes": [
            {"export_complete": True, "id": "11", "title": "公开方法", "content": "可改写的想法"},
            {"export_complete": True, "id": "12", "title": "私密名单", "content": "不要发"},
            {"export_complete": True, "id": "13", "title": "联系人", "content": "test@example.com"},
            {"export_complete": True, "id": "14", "title": "团队资料", "content": "https://example.feishu.cn/docx/test"},
            {"export_complete": True, "id": "15", "title": "普通标题", "content": "公开背景之后注明勿外传"},
            {"export_complete": True, "id": "16", "title": "长笔记", "content": "x" * 8000 + "勿外传"},
            {"export_complete": False, "id": "17", "title": "不完整记录", "content": "apparently safe"},
        ], "recalls": [{"results": [{"note_id": "11"}, {"note_id": "16"}, {"note_id": "17"}, {"note_id": "18"}]}]}
        result = CONTENT["filtered_notes"](snapshot)
        self.assertEqual(["11"], [note["note_id"] for note in result["notes"]])
        self.assertEqual(["11"], [note["note_id"] for note in result["recalls"][0]["results"]])

    def test_author_filter_and_anchor_provenance(self):
        body = "今天我把学习任务缩短到一个能独立完成的练习，先做再回头看答案。"
        source = {"id": "1923456789012345678", "content": body, "note_type": "plain_text",
                  "author_tags": ["本人日记"], "export_complete": True}
        snapshot = {"notes": [
            source,
            dict(source, id="21", note_type="link"),
            dict(source, id="22", author_tags=[]),
            dict(source, id="23", content="[00:01] " + body),
            dict(source, id="24", content="### 智能总结\n" + body),
            dict(source, id="25", title="勿外传"),
            dict(source, id="26", ref_content="转载来源"),
            dict(source, id="27", export_complete=False),
            dict(source, id="29", derived_material=True),
            dict(source, note_id="local:" + "f" * 64, kind="diary"),
        ], "recalls": [{"results": [{"note_id": "28", "content": body}]}]}
        eligible = CONTENT["filtered_notes"](snapshot, authored_only=True)
        self.assertEqual(["1923456789012345678", "local:" + "f" * 64],
                         [r["note_id"] for r in eligible["notes"]])
        self.assertEqual([], eligible["recalls"][0]["results"])
        entry = {"note_id": source["id"], "origin": "getnote", "kind": "diary",
                 "anchor": body, "connection": "先做一次小练习，再解释怎样验证自己真的学会。"}
        claims = [{"id": str(n), "source_id": str(n), "claim": "claim", "title": "Study",
                   "url": "https://example.org/study", "locator": "Results",
                   "checked_at": DAY, "scope": "test", "access_level": "full_text"} for n in range(4)]
        parity = [{"id": str(n), "zh": "段落", "en": "paragraph", "check": "same"} for n in range(4)]
        ledger = {"note_sources": [entry], "claims": claims, "parity": parity,
                  "reader_question": "什么才算学会？"}
        self.assertEqual("diary", REVIEW["validate_sources"](eligible, ledger)[0]["kind"])
        for bad in (dict(entry, kind="user_note"), dict(entry, note_id="28"),
                    dict(entry, anchor=body[::-1]), dict(entry, origin="local")):
            with self.assertRaisesRegex(ValueError, "exact body anchor"):
                REVIEW["validate_sources"](eligible, dict(ledger, note_sources=[bad]))
        only_local = dict(entry, note_id="local:" + "f" * 64, origin="local")
        with self.assertRaisesRegex(ValueError, "requires a GetNote anchor"):
            REVIEW["validate_sources"](eligible, dict(ledger, note_sources=[only_local]))

    def test_getnote_topic_cue_is_screened_and_separate_from_author_evidence(self):
        title = "先试做一道题还是从头重看"
        clip = {"id": "1923456789012345678", "note_type": "link", "title": title,
                "export_complete": True, "content": "第三方内容不能充当作者证据"}
        author = {"note_id": "local:" + "f" * 64, "kind": "original_writing",
                  "export_complete": True, "content": "检验一下再决定是否重做。"}
        snapshot = {"notes": [clip, author, dict(clip, id="2", content="仅自己可见"),
                              dict(clip, id="3", export_complete=False),
                              dict(clip, id="4", title=""), dict(clip, id="5", title=title)]}
        inputs = CONTENT["editorial_note_inputs"](snapshot)
        self.assertEqual([{"note_id": clip["id"], "title": title}], inputs["topic_cues"])
        self.assertEqual(["local"], [row["origin"] for row in inputs["notes"]])
        # 2026-12-09 Tony: saved links show what he follows; a short summary may reach the
        # writer under `collected`, never as author evidence or a topic cue.
        self.assertNotIn(clip["content"], json.dumps({k: v for k, v in inputs.items() if k != "collected"}, ensure_ascii=False))
        self.assertEqual(1, sum(c["title"] == title for c in inputs["collected"]))
        verify = REVIEW["validate_getnote_topic"]
        choice = {"note_id": clip["id"], "connection": "把是否重看全文缩小为先做题还是先复习的决定。"}
        ledger = {"getnote_cue": choice}
        self.assertEqual(title, verify(inputs, inputs["notes"], ledger, "先测试哪里卡住", "Try one step", required=True)["title"])
        with self.assertRaisesRegex(ValueError, "missing eligible"):
            verify(inputs, inputs["notes"], {}, "zh", "en", required=True)
        self.assertIsNone(verify(inputs, inputs["notes"], {}, "zh", "en"))
        with self.assertRaisesRegex(ValueError, "does not match"):
            verify(inputs, inputs["notes"], {"getnote_cue": dict(choice, note_id="2")}, "zh", "en")
        with self.assertRaisesRegex(ValueError, "cue title appears"):
            verify(inputs, inputs["notes"], ledger, title, "en")
        with self.assertRaisesRegex(ValueError, "private author source identifier"):
            REVIEW["validate_private_source_ids"](inputs, "引用编号 " + clip["id"], "en")
        snapshot["notes"].append(dict(clip, id="6", note_type="plain_text", author_tags=["本人原创"]))
        originals = CONTENT["editorial_note_inputs"](snapshot)
        self.assertFalse(originals["topic_cues"])
        self.assertIsNone(verify(originals, originals["notes"], {}, "zh", "en", required=True))

    def test_matching_cue_does_not_override_independent_attribution_failure(self):
        must_pass = (*REVIEW["CHECKS"], "privacy", "originality")
        report = {"verdict": "PASS", "checks": {
            key: {"status": "PASS", "evidence": "Verified at the corresponding passage in both drafts."}
            for key in must_pass
        }}
        REVIEW["validate_content_review"](report)
        report["checks"]["getnote_grounding"] = {
            "status": "FAIL", "evidence": "The cue ID is valid but the clipping is described as the author's personal experience."
        }
        with self.assertRaisesRegex(ValueError, "getnote_grounding"):
            REVIEW["validate_content_review"](report)

    def test_new_topic_requires_both_material_types_when_available(self):
        article = "我经常先把课堂任务拆成一个房间里就能独立完成的小练习。"
        note = "外表很省力的写法有时把最难的一步原封不动留给了读者。"
        aid, nid = "local:" + "f" * 64, "913"
        eligible = {"notes": [
            {"note_id": aid, "origin": "local", "kind": "original_writing", "title": "旧文", "content": article},
            {"note_id": nid, "origin": "getnote", "kind": "user_note", "title": "近记", "content": note},
        ]}
        connect = "从一个具体练习说明作者和读者分别应当做哪一步。"
        entries = [dict(note_id=row["note_id"], origin=row["origin"], kind=row["kind"],
                        anchor=row["content"], connection=connect) for row in eligible["notes"]]
        claims = [{"id": str(n), "source_id": str(n), "claim": "claim", "title": "Study",
                   "url": "https://example.org/study", "locator": "Results",
                   "checked_at": DAY, "scope": "test", "access_level": "full_text"} for n in range(4)]
        parity = [{"id": str(n), "zh": "段落", "en": "paragraph", "check": "same"} for n in range(4)]
        ledger = dict(note_sources=entries, claims=claims, parity=parity, reader_question="哪一步留给学员？")
        verify = REVIEW["validate_sources"]
        with self.assertRaisesRegex(ValueError, "incomplete author topic extension"):
            verify(eligible, ledger, require_extension=True)
        ledger["topic_extension"] = {
            "reader_decision": "删去解题说明的一步还是把它留在练习里",
            "new_judgment": "删句前先判断需要自己补算的是哪一个人",
            "counterexample": "读者早已会做这步时无需解释同一段推算",
            "reader_move": "让第一次做题的人标出答案开始分叉之处",
        }
        self.assertEqual(2, len(verify(eligible, ledger, require_extension=True)))
        with self.assertRaisesRegex(ValueError, "both a verified"):
            verify(eligible, dict(ledger, note_sources=entries[1:]), require_extension=True)
        self.assertEqual(1, len(verify({"notes": eligible["notes"][1:]},
                                       dict(ledger, note_sources=entries[1:]), require_extension=True)))

    def test_mixed_note_anchor_must_be_in_the_author_paragraph(self):
        verify = REVIEW["has_author_anchor"]
        anchor = "我把学习任务缩短到一个能独立完成的练习，先做再回头看答案。"
        self.assertTrue(verify("## 我的做法\n" + anchor, anchor))
        for body in ("## 摘录\n来源是旧文章。\n\n" + anchor,
                     "## 我的记录\n> " + anchor,
                     "这句引用：“" + anchor + "”",
                     "AI 改写：" + anchor):
            self.assertFalse(verify(body, anchor), body)

    def test_registered_local_diary_requires_pinned_bytes(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            diary = root / "diary.md"
            diary.write_text("# 一次学习复盘\n我把练习拆成几个可以自己核对的步骤。")
            registry = root / "registry.json"
            registry.write_text(json.dumps([{"path": str(diary), "kind": "diary",
                                            "sha256": hashlib.sha256(diary.read_bytes()).hexdigest()}]))
            snapshot = {"notes": [{"id": "1", "note_type": "link", "export_complete": True}]}
            notes = MATERIAL["prepare"](snapshot, root, root / "archive.json", registry)
            self.assertEqual([("local", "diary")], [(n["origin"], n["kind"]) for n in notes])
            self.assertTrue(any(n["note_id"].startswith("local:") for n in snapshot["notes"] if "note_id" in n))
            diary.write_text("# 文件变动")
            self.assertEqual([], MATERIAL["prepare"](snapshot, root, root / "archive.json", registry))

    def test_antigravity_accepts_both_result_envelopes(self):
        verify = runpy.run_path(str(HERE / "daily-carbon-style.py"))["conversation_from_events"]
        start = {"conversation_id": "same"}
        for result in ({"conversation_id": "same", "result": {}},
                       {"result": {"conversation_id": "same"}},
                       {"conversation_id": "same", "result": {"conversation_id": "same"}}):
            self.assertEqual("same", verify([start, result]))
        for result in ({"result": {}}, {"result": {"conversation_id": "other"}},
                       {"conversation_id": "same", "result": {"conversation_id": "other"}}):
            with self.assertRaisesRegex(ValueError, "conversation could not be verified"):
                verify([start, result])

    def test_editor_provenance_rechecks_registered_original(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            original = root / "author.md"
            body = "# 本人观察\n\n我把学习任务减到一个人能独立完成的练习。\n"
            original.write_text(body, encoding="utf-8")
            registry = root / "registry.json"
            registry.write_text(json.dumps([{"path": original.name, "sha256":
                                             hashlib.sha256(body.encode()).hexdigest()}]))
            local_registry = root / "not-installed.json"
            snapshot = {"notes": []}
            chosen = MATERIAL["prepare"](snapshot, root, registry, local_registry)
            verify = REVIEW["verify_local_provenance"]
            args = (chosen, root, registry, local_registry)
            self.assertIn("SHA-256", verify(snapshot, *args))
            spoof = {"notes": [dict(snapshot["notes"][0], content=body + "额外段落")]}
            with self.assertRaisesRegex(ValueError, "registered bytes"):
                verify(spoof, *args)
            tagged = dict(id="12345", note_type="plain_text", author_tags=["本人原创"],
                          content="合格的GetNote本人材料", export_complete=True)
            mixed = {"notes": snapshot["notes"] + [tagged]}
            self.assertIn("SHA-256", verify(mixed, *args))
            self.assertEqual(2, len(MATERIAL["prepare"](mixed, root, registry, local_registry)))
            original.write_text(body + "已改动", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "registered bytes"):
                verify(snapshot, *args)

    def test_private_content_and_news_recovery(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            article = root / "test.md"
            for value in ("test%40example.com", "<script>plain text</script>", "192.168.1.3", "&#60;script&#62;"):
                article.write_text(f"# Test\n\n> {DAY}\n\n{value}")
                with self.assertRaises(ValueError):
                    CONTENT["safe_text"](article, DAY)
            article.write_text(f"# Test\n\n> {DAY}\n\nOriginal analysis.")
            self.assertIn("Original analysis", CONTENT["safe_text"](article, DAY))
            feed, second, receipt = (root / name for name in ("feed", "en.md", "receipt"))
            feed.write_text("{}")
            second.write_text("approved")
            paths = [feed, article, second]
            CONTENT["news_receipt"]("record-news", receipt, paths)
            CONTENT["news_receipt"]("verify-news", receipt, paths)
            second.write_text("changed")
            with self.assertRaises(ValueError):
                CONTENT["news_receipt"]("verify-news", receipt, paths)

    def test_neon_receipt_rejects_model_mismatch_and_tools(self):
        events = [
            {"event": "init", "init": {"model": "selected", "permission_mode": "strict"}},
            {"event": "step_update", "step_update": {"step_type": "agent_response"}},
            {"event": "result", "result": {"status": "SUCCESS", "num_turns": 1, "response": "draft"}},
        ]
        raw = lambda: "\n".join(json.dumps(event) for event in events)
        self.assertEqual("draft", WRITER["response_from_events"](raw(), "selected"))
        events[1]["step_update"]["tool_info"] = None
        self.assertEqual("draft", WRITER["response_from_events"](raw(), "selected"))
        events[1]["step_update"]["tool_info"] = {}
        with self.assertRaisesRegex(ValueError, "attempted a tool"):
            WRITER["response_from_events"](raw(), "selected")
        del events[1]["step_update"]["tool_info"]
        with self.assertRaises(ValueError):
            WRITER["response_from_events"](raw(), "other")
        events[1]["step_update"]["step_type"] = "tool"
        with self.assertRaises(ValueError):
            WRITER["response_from_events"](raw(), "selected")

    def test_neon_abstention_is_actionable_and_cannot_write_a_draft(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for response in ('{}', '{"status":"no_suitable_topic"}',
                             '{"status":"no_suitable_topic","reason":"ignored"}'):
                with self.assertRaisesRegex(WRITER['NoSuitableTopic'], 'no evidence-supported topic'):
                    WRITER["write_draft"](response, root, DAY)
            self.assertEqual([], list(root.iterdir()))

    def test_neon_uses_only_required_draft_fields(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for lang in ("zh", "en"):
                (root / "articles" / lang).mkdir(parents=True)
            markdown = "# test\n\n{{PUBLICATION_HEADER}}\n\n" + "body " * 220
            draft = {"slug": "test", "zh": markdown, "en": markdown, "editorial": {},
                     "unknown": "not exported"}
            with self.assertRaisesRegex(ValueError, r"missing draft fields: en"):
                WRITER["write_draft"](json.dumps({k: v for k, v in draft.items() if k != "en"}), root, DAY)
            WRITER["write_draft"](json.dumps(draft), root, DAY)
            self.assertEqual({}, json.loads((root / "editorial.json").read_text()))
            zh = (root / "articles" / "zh" / f"{DAY}-test.md").read_text()
            en = (root / "articles" / "en" / f"{DAY}-test.md").read_text()
            self.assertNotIn("not exported", zh)
            self.assertIn(f"> 发布日期:{DAY} · ", zh)
            self.assertIn(f"> Issue date: {DAY} · ", en)
            self.assertEqual(zh.split(" · ", 1)[1], en.split(" · ", 1)[1])

    def test_old_editorial_receipt_cannot_authorize_new_publication(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            receipt = root / "receipt"
            receipt.write_text('{"version":3,"coverage":{}}')
            with self.assertRaisesRegex(ValueError, "old or weak editorial receipt"):
                REVIEW["verify_receipt"](receipt, root / "zh", root / "en", "gpt-6.2-astra", "high")
            receipt.write_text('{"version":4,"coverage":{},"model":"gpt-6.2-astra","effort":"low"}')
            with self.assertRaisesRegex(ValueError, "required executed model or effort"):
                REVIEW["verify_receipt"](receipt, root / "zh", root / "en", "gpt-6.2-astra", "high")

    def test_diary_cues_screened_from_notes_and_recalls_and_protected(self):
        author = {"note_id": "local:" + "a" * 64, "kind": "original_writing",
                  "export_complete": True, "content": "把问题拆成可验证的步骤。"}
        solo_audio = {
            "id": "1900000000000000001", "note_type": "recorder_audio",
            "title": "示例语音日记一", "created_at": "2000-01-01 10:00:00",
            "content": "参与人数：约 1 人\n内容类型：个人反思 / 读书感悟\n个人未公开想法不应进入输出",
            "export_complete": True,
        }
        plain_diary = {
            "id": "1900000000000000002", "note_type": "plain_text",
            "title": "示例文字日记二", "created_at": "2000-01-02 10:00:00",
            "content": "📝 日记清单\n今天做了一件事，不应泄露正文。",
            "export_complete": True,
        }
        multi_course = {
            "id": "1929999999999999999", "note_type": "recorder_audio",
            "title": "二人圆桌对话课程", "created_at": "2026-12-05 10:00:00",
            "content": "参与人数：约 2 人\n内容类型：个人反思\n不应该入选",
            "export_complete": True,
        }
        sensitive_diary = {
            "id": "1927777777777777777", "note_type": "recorder_audio",
            "title": "勿外传的私人日记", "created_at": "2026-12-06 10:00:00",
            "content": "参与人数：约 1 人\n内容类型：个人反思\nsecret@example.com",
            "export_complete": True,
        }
        recall_diary = {
            "note_id": "1900000000000000003", "note_type": "NOTE",
            "title": "示例召回日记三", "created_at": "2000-01-03 10:00:00",
            "content": "参与人数：约 1 人\n内容类型：个人反思\n召回日记正文不应进入输出",
        }
        snapshot = {
            "notes": [author, solo_audio, plain_diary, multi_course, sensitive_diary],
            "recalls": [{"results": [recall_diary, dict(sensitive_diary, note_id=sensitive_diary["id"])]}],
        }
        inputs = CONTENT["editorial_note_inputs"](snapshot)
        diary_ids = [item["note_id"] for item in inputs["diary_cues"]]
        self.assertEqual([solo_audio["id"], plain_diary["id"], recall_diary["note_id"]], diary_ids)
        serialized = json.dumps(inputs, ensure_ascii=False)
        # 2026-12-09 Tony: a solo voice diary is his own material and may anchor the article.
        self.assertIn(solo_audio["id"], [n["note_id"] for n in inputs["notes"] if n["kind"] == "diary"])
        self.assertNotIn("召回日记正文不应进入输出", serialized)
        self.assertNotIn("不应该入选", serialized)
        self.assertNotIn("勿外传", serialized)
        with self.assertRaisesRegex(ValueError, "private author source identifier"):
            REVIEW["validate_private_source_ids"](inputs, "编号 " + recall_diary["note_id"], "en")
        with self.assertRaisesRegex(ValueError, "private diary cue title"):
            REVIEW["validate_getnote_topic"](inputs, inputs["notes"], {}, "今天谈谈" + solo_audio["title"], "en")

    def test_recorder_cards_and_plain_diaries_reach_the_writer(self):
        base = {"export_complete": True, "ref_content": "", "created_at": "2026-12-08 21:00:00"}
        own = {**base, "id": "1929000000000000001", "note_type": "recorder_audio", "recording_role": "own",
               "personal_reflection": True, "title": "读书时想到的时间跨度问题",
               "content": "今天读到一章很有感触，我觉得时间跨度决定了判断。"}
        lecture = {**base, "id": "1929000000000000002", "note_type": "recorder_audio", "recording_role": "learning",
                   "personal_reflection": False, "title": "纪录片里的干中学与教育本质",
                   "content": "主讲人讲纪录片的转写。", "summary": "讲座总结：干中学比刷题更有效。"}
        plain = {**base, "id": "1929000000000000003", "note_type": "plain_text", "title": "日记 2026-12-08",
                 "content": "今天把发布流程修好了，但我更在意的是为什么一开始没写清楚标准。"}
        brother = {**base, "id": "1929000000000000004", "note_type": "recorder_audio", "recording_role": "learning",
                   "personal_reflection": False, "title": "弟弟读财富的真相的感触",
                   "content": "家人的读书录音。", "summary": "时间跨度决定判断。"}
        thinking = {**base, "id": "1929000000000000005", "note_type": "plain_text", "personal_thinking": True,
                    "title": "今天想明白的一件事", "content": "标准先写清楚，返工就少一半。"}
        inputs = CONTENT["editorial_note_inputs"]({"notes": [own, lecture, plain, brother, thinking], "recalls": []})
        kinds = {n["note_id"]: n["kind"] for n in inputs["notes"]}
        self.assertEqual(kinds, {own["id"]: "diary", plain["id"]: "diary", thinking["id"]: "diary"})
        self.assertIn(brother["id"], {c["note_id"] for c in inputs["collected"]})
        # 2026-12-10: a mixed day-log reaches the writer as the author's own lines only.
        mixed = {**base, "id": "1929000000000000009", "note_type": "plain_text", "personal_thinking": True,
                 "title": "日记 2026-12-10",
                 "content": "09:00\n收藏了「某篇文章：标题」\n22:30\n我想清楚了，收费能让项目持续下去。\n你今天收藏了 14 条。\n### 时间条\n**原来**：你记了 14 条\n我其实不是作者原话"}
        mixed_in = CONTENT["editorial_note_inputs"]({"notes": [mixed], "recalls": []})["notes"]
        self.assertEqual([n["content"] for n in mixed_in], ["我想清楚了，收费能让项目持续下去。"])
        self.assertTrue(mixed_in[0]["author_lines_only"])
        only_auto = {**mixed, "id": "1929000000000000010", "content": "09:00\n收藏了「x：y」\n### 汇总\n你记了 3 条"}
        with self.assertRaises(ValueError):
            CONTENT["editorial_note_inputs"]({"notes": [only_auto], "recalls": []})
        weekly = {**base, "id": "1929000000000000006", "note_type": "plain_text",
                  "title": "2026年11月30日-2026年12月6日 周记", "content": "这一周我最大的收获是先定标准再动手。"}
        more = CONTENT["editorial_note_inputs"]({"notes": [weekly], "recalls": []})
        self.assertEqual([n["kind"] for n in more["notes"]], ["diary"])
        learning = [c for c in inputs["collected"] if c["type"] == "learning_recording"]
        self.assertEqual([c["note_id"] for c in learning], [lecture["id"], brother["id"]])
        self.assertIn("干中学", learning[0]["summary"])
        self.assertNotIn("转写", json.dumps(learning, ensure_ascii=False))


if __name__ == "__main__":
    unittest.main()
