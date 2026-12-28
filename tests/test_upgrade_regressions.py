from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.core.contracts import localize_visible_protocol_terms, normalize_memory_card, normalize_review
from app.database.repository import Repository
from app.services.ai_client import AIClient
from app.utils.context_filter import context_for_writer, filter_chapter_bundle
from app.utils.name_normalizer import is_valid_discovered_character_name, normalize_names
from app.utils.outline_utils import chapter_outline_payload, compile_planning_core, normalize_chapter_outline
from app.utils.validators import validate_chapter_outlines, validate_memory_card, validate_review
from app.web.config_api import public_config, sanitize_config_update
from app.web.state import WebState
from app.workflow import NovelWorkflow


class UpgradeRegressionTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        base = Path(self._tmp.name)
        self.repo = Repository(
            index_path=base / "index.db",
            works_dir=base / "works",
            legacy_db_path=base / "legacy.db",
        )
        self.client = AIClient({"mock_mode": True, "default_model": "mock-model"})
        self.workflow = NovelWorkflow(repo=self.repo, client=self.client)

    def tearDown(self) -> None:
        self.client.close()
        self._tmp.cleanup()

    def test_outline_preserves_continuity_meta_fields_and_backfills_legacy(self) -> None:
        compiled = compile_planning_core(
            {
                "chapter": {
                    "chapter_number": 2,
                    "volume_number": 1,
                    "title": "密信落定",
                    "sequence_id": "seq-01",
                    "sequence_goal": "查清军粮账册",
                    "sequence_position": "第2/3章",
                    "continuity_mode": "shift",
                    "allowed_shift": True,
                    "shift_reason": "切到对手密室视角",
                },
                "handoff": {"ending_event": "门闩落下", "cut_reason": "动作骤停"},
            }
        )
        payload = chapter_outline_payload(compiled)
        self.assertEqual(payload["sequence_id"], "seq-01")
        self.assertEqual(payload["sequence_goal"], "查清军粮账册")
        self.assertEqual(payload["sequence_position"], "第2/3章")
        self.assertEqual(payload["continuity_mode"], "shift")
        self.assertTrue(payload["allowed_shift"])
        self.assertEqual(payload["shift_reason"], "切到对手密室视角")
        self.assertEqual(payload["cut_reason"], "动作骤停")

        # Legacy DB row missing top-level fields should backfill from planning_core.
        legacy_row = {
            "chapter_number": 5,
            "outline_json": json.dumps(
                {
                    "title": "旧章",
                    "planning_core": {
                        "chapter": {
                            "sequence_id": "seq-09",
                            "continuity_mode": "new_stage",
                            "shift_reason": "三日后抵京",
                        },
                        "handoff": {"cut_reason": "自然收束"},
                    },
                },
                ensure_ascii=False,
            ),
        }
        restored = normalize_chapter_outline(legacy_row)
        self.assertEqual(restored["sequence_id"], "seq-09")
        self.assertEqual(restored["continuity_mode"], "new_stage")
        self.assertTrue(restored["allowed_shift"])
        self.assertEqual(restored["cut_reason"], "自然收束")

    def test_protocol_localization_never_corrupts_handoff_keys_or_identifiers(self) -> None:
        text = "漏洞类型 sql_injection 与 heap_overflow，按 chapter_bridge_pack 执行"
        localized = localize_visible_protocol_terms(text)
        self.assertIn("sql_injection", localized)
        self.assertIn("heap_overflow", localized)
        self.assertIn("上一章承接包", localized)
        self.assertNotIn("内部规则", localized)

        # Ensure DB round-trip via get_chapter preserves handoff JSON keys intact.
        work_id = self.repo.create_empty_work({"title": "测试书", "idea": "现代CTF故事", "genre": "都市科技"})
        cid = self.repo.upsert_chapter_outline(work_id, 1, "第一章", "利用 sql_injection 拿到权限。", "门开了")
        self.repo.save_final(work_id, cid, "正文内容" * 80)
        ch = self.repo.get_chapter(work_id, 1)
        memory = normalize_memory_card(
            {
                "summary": "主角在实验室里完成了关键的漏洞利用测试，确认了幕后黑手的服务器日志来源，并与同伴正式制定了下一步反制计划。",
                "ending_hook": "终端弹出新警报",
                "handoff": {
                    "current_scene": "实验室",
                    "current_time": "深夜",
                    "current_characters": ["林舟"],
                    "last_external_action": "按下回车",
                    "open_conflict": "警报响起",
                    "next_opening_action": "拔掉网线",
                    "forbidden_opening": "禁止跳到次日",
                },
            }
        )
        self.assertEqual(validate_memory_card(memory), [])
        self.repo.apply_memory_card(
            work_id=work_id,
            chapter_id=cid,
            chapter_number=1,
            memory=memory,
            expected_revision=int(ch["revision"]),
        )
        loaded = self.repo.get_chapter(work_id, 1)
        handoff_parsed = json.loads(loaded["handoff"])
        self.assertIn("current_scene", handoff_parsed)
        self.assertNotIn("内部规则", handoff_parsed)
        self.assertEqual(handoff_parsed["current_scene"], "实验室")

    def test_memory_revision_consistency_and_title_assessment(self) -> None:
        work_id, _ = self.workflow.create_work({"title": "连贯测试", "idea": "悬疑主线", "genre": "悬疑"})
        self.workflow.generate_outline(work_id)
        self.workflow.generate_chapter_outlines(work_id, start_chapter=1, count=2)

        res1 = self.workflow.generate_chapter(work_id, 1, do_review=True, do_revise=True, do_memory=True)
        ch1 = self.repo.get_chapter(work_id, 1)
        self.assertEqual(ch1["status"], "memory")
        self.assertEqual(ch1["memory_revision"], ch1["revision"])

        # save_title_assessment must NOT invalidate valid chapter memory.
        self.repo.save_title_assessment(
            work_id,
            int(ch1["id"]),
            {"status": "verified", "reason": "已兑现"},
            expected_revision=int(ch1["revision"]),
        )
        ch1_after = self.repo.get_chapter(work_id, 1)
        self.assertEqual(ch1_after["status"], "memory")
        self.assertEqual(ch1_after["memory_revision"], ch1_after["revision"])

        # Write chapter 2 with distinct prose and store memory; rewriting chapter 1 via save_final must invalidate chapter 2 memory.
        ch2 = self.repo.get_chapter(work_id, 2)
        self.repo.save_final(work_id, int(ch2["id"]), "第二章完全不同的剧情展开与人物对峙，现场线索逐步浮现。" * 40)
        ch2_saved = self.repo.get_chapter(work_id, 2)
        mem2 = normalize_memory_card(
            {
                "summary": "第二章里主角与同伴沿着新发现的线索赶到旧码头，正面遭遇对手拦截并夺回关键物证，双方冲突全面升级。",
                "ending_hook": "码头火光冲天",
                "handoff": {
                    "current_scene": "旧码头",
                    "current_time": "深夜",
                    "current_characters": ["主角", "重要同伴"],
                    "last_external_action": "夺回物证并跃上渡船",
                    "open_conflict": "追兵正在逼近码头",
                    "next_opening_action": "立刻解开缆绳离岸",
                    "forbidden_opening": "禁止跳过码头脱险",
                },
            }
        )
        self.repo.apply_memory_card(
            work_id=work_id,
            chapter_id=int(ch2_saved["id"]),
            chapter_number=2,
            memory=mem2,
            expected_revision=int(ch2_saved["revision"]),
        )
        self.assertEqual(self.repo.get_chapter(work_id, 2)["status"], "memory")

        self.repo.save_final(work_id, int(ch1["id"]), "全新改写后的第一章正文。" * 60)
        ch1_rewritten = self.repo.get_chapter(work_id, 1)
        ch2_after = self.repo.get_chapter(work_id, 2)
        self.assertEqual(ch1_rewritten["status"], "final")
        self.assertEqual(ch1_rewritten["summary"], "")
        self.assertIsNone(ch1_rewritten["memory_revision"])
        self.assertEqual(ch2_after["status"], "final")
        self.assertEqual(ch2_after["memory_json"], "")
        self.assertIsNotNone(res1["chapter"])

    def test_chinese_plot_thread_recall_and_writer_continuity_context(self) -> None:
        threads = [
            {"id": i, "first_chapter": 1, "content": f"早期无关伏笔编号{i}关于旧城门税银", "status": "open", "planned_resolve_chapter": None}
            for i in range(1, 30)
        ]
        threads.append(
            {
                "id": 99,
                "first_chapter": 15,
                "content": "密室暗格里藏着半枚青铜鱼符与军粮调拨单",
                "status": "open",
                "planned_resolve_chapter": 20,
            }
        )
        threads.append(
            {
                "id": 100,
                "first_chapter": 18,
                "content": "林博士悄悄复制了核心密钥",
                "status": "open",
                "planned_resolve_chapter": None,
            }
        )
        bundle = {
            "work": {"title": "测试", "genre": "悬疑", "style": ""},
            "book_contract": {},
            "characters": [{"name": "林博士", "role": "主角"}],
            "world_rules": [],
            "open_plot_threads": threads,
            "latest_timeline": [{"id": 1, "chapter_number": 19, "story_time": "子时", "event": "林博士潜入档案库"}],
            "historical_facts": [],
            "chapter_notes": [],
        }
        outline_detail = {
            "chapter_number": 20,
            "continuity_mode": "direct",
            "sequence_id": "seq-04",
            "chapter_goal": "核对青铜鱼符和军粮调拨单的真伪",
            "characters_present": "林博士",
        }
        filtered = filter_chapter_bundle(bundle, outline_detail)
        selected_ids = {t["id"] for t in filtered["open_plot_threads"]}
        self.assertIn(99, selected_ids)
        self.assertIn(100, selected_ids)

        # Writer context must include recent_story_flow, recent_timeline, 1500-char previous_text, and NOT recent_title_ledger.
        long_tail = "上一章末尾真实对白与动作细节。" * 80
        ctx = {
            **filtered,
            "chapter": {"id": 20, "chapter_number": 20, "title": "鱼符对账", "outline_detail": outline_detail},
            "recent_three_chapter_summaries": [
                {"chapter_number": 18, "title": "潜伏", "summary": "第十八章摘要内容"},
                {"chapter_number": 19, "title": "档案库", "summary": "第十九章摘要内容"},
            ],
            "recent_title_ledger": [{"chapter_number": 19, "title": "档案库"}],
            "chapter_bridge_pack": {"source_chapter": 19, "previous_tail_excerpt": long_tail[:1400]},
            "opening_variation_policy": {
                "repeated_surface_anchors": ["文书消息"],
                "repeated_syntax_shapes": ["时间起句"],
                "instruction": "禁止文书消息",
            },
        }
        wctx = context_for_writer(ctx)
        self.assertIn("recent_story_flow", wctx)
        self.assertEqual(len(wctx["recent_story_flow"]), 2)
        self.assertIn("recent_timeline", wctx)
        self.assertNotIn("recent_title_ledger", wctx)
        self.assertGreater(len(wctx["scene_handoff"]["previous_text"]), 1000)
        # In direct mode, surface anchor ban must not override continuity.
        self.assertNotIn("repeated_surface_anchors", wctx.get("style_guard", {}).get("opening", {}))

    def test_config_temperature_zero_and_long_text_budget(self) -> None:
        cfg = sanitize_config_update(
            {"max_output_tokens": 8000, "long_text_max_output_tokens": 24000, "temperature": 0.0},
            {"temperature": 0.0, "max_output_tokens": 8000, "long_text_max_output_tokens": 24000},
        )
        pub = public_config(cfg)
        self.assertEqual(pub["temperature"], 0.0)
        client = AIClient(cfg)
        self.assertEqual(client._effective_max_output_tokens("planner"), 8000)
        self.assertEqual(client._effective_max_output_tokens("writer"), 24000)
        self.assertEqual(client._effective_max_output_tokens("reviser"), 24000)
        client.close()

    def test_sse_stream_parsing_all_protocols(self) -> None:
        client = AIClient({"mock_mode": False})
        chat_lines = [
            'data: {"choices":[{"delta":{"content":"你好"}}]}',
            'data: {"choices":[{"delta":{"content":"世界"},"finish_reason":"stop"}],"usage":{"prompt_tokens":10,"completion_tokens":4}}',
            "data: [DONE]",
        ]
        text, meta = client._parse_sse_lines(chat_lines, protocol="chat_completions")
        self.assertEqual(text, "你好世界")
        self.assertEqual(meta["finish_reason"], "stop")
        self.assertEqual(meta["output_tokens"], 4)

        anth_lines = [
            'data: {"type":"message_start","message":{"usage":{"input_tokens":15}}}',
            'data: {"type":"content_block_delta","delta":{"type":"text_delta","text":"南宋"}}',
            'data: {"type":"content_block_delta","delta":{"type":"text_delta","text":"临安"}}',
            'data: {"type":"message_delta","delta":{"stop_reason":"end_turn"},"usage":{"output_tokens":6}}',
        ]
        text, meta = client._parse_sse_lines(anth_lines, protocol="anthropic")
        self.assertEqual(text, "南宋临安")
        self.assertEqual(meta["input_tokens"], 15)
        self.assertEqual(meta["output_tokens"], 6)

        resp_lines = [
            'data: {"type":"response.output_text.delta","delta":"第一章"}',
            'data: {"type":"response.completed","response":{"status":"completed","usage":{"input_tokens":20,"output_tokens":8}}}',
        ]
        text, meta = client._parse_sse_lines(resp_lines, protocol="responses")
        self.assertEqual(text, "第一章")
        self.assertEqual(meta["output_tokens"], 8)
        client.close()

    def test_validators_and_name_normalizer(self) -> None:
        # 1-scene chapter outline is now valid (no longer forces 3-scene episodic rush).
        one_scene_outline = {
            "chapters": [
                {
                    "chapter_number": 1,
                    "volume_number": 1,
                    "title": "夜审",
                    "chapter_core_change": "主角逼出证人口供",
                    "title_anchor": "夜审得到新证词",
                    "title_focus": "行动",
                    "outline": "主角在值房连夜盘问书吏，最终逼出关键账册藏匿地点与幕后主使线索。",
                    "story_time": "深夜",
                    "opening_hook": "直接审问",
                    "continuity_debt": "承接前文",
                    "debt_type": "证据",
                    "opening_mode": "对白",
                    "opening_trigger": "书吏反问",
                    "reader_question_in": "书吏会不会招供",
                    "reader_answer_out": "招出藏账地点",
                    "new_question_out": "账册是否已被转移",
                    "next_continuity_debt": "立刻赶往档房",
                    "reader_expectation": "看到智斗",
                    "conflict": "书吏死不松口",
                    "new_information": "账册在档房夹层",
                    "chapter_payoff": "获得确凿线索",
                    "handoff": "下一章直奔档房",
                    "ending_hook": "书吏吐出档房夹层位置",
                    "scene_cards": [{"scene_goal": "审讯", "obstacle": "拒不配合", "information_gain": "夹层位置", "emotional_shift": "紧绷到破防", "scene_exit": "连夜出门"}],
                }
            ]
        }
        self.assertEqual(validate_chapter_outlines(one_scene_outline), [])

        # Title decision validator now actually validates populated fulfilled/evidence!
        bad_review = normalize_review({"title_decision": {"fulfilled": True, "evidence": "短"}})
        issues = validate_review(bad_review)
        self.assertTrue(any("evidence" in issue for issue in issues))

        # Modern/English names are now discovered, and substring rename never doubles.
        self.assertTrue(is_valid_discovered_character_name("Alice"))
        self.assertTrue(is_valid_discovered_character_name("林博士"))
        self.assertEqual(normalize_names("王五见了老王", {"老王": "王五老王"}), "王五见了王五老王")
        self.assertEqual(normalize_names("王五老王见了老王", {"老王": "王五老王"}), "王五老王见了王五老王")

    def test_chapter_level_locking_allows_editing_other_chapter(self) -> None:
        state = WebState()
        state.start_task("t-ch1", kind="chapter", title="生成第1章", work_id=1, chapter_id=101)
        # Same chapter should be blocked
        with self.assertRaises(ValueError):
            state.claim_chapter("save-ch1", work_id=1, chapter_id=101)
        # Different chapter in same work MUST succeed
        state.claim_chapter("save-ch2", work_id=1, chapter_id=102)
        state.release_chapter("save-ch2", work_id=1, chapter_id=102)
        state.finish_task("t-ch1")

        # Work-wide task must still block single-chapter claim
        state.start_task("t-outline", kind="outline", title="生成全书大纲", work_id=1, chapter_id=None)
        with self.assertRaises(ValueError):
            state.claim_chapter("save-ch2", work_id=1, chapter_id=102)
        state.finish_task("t-outline")


if __name__ == "__main__":
    unittest.main()
