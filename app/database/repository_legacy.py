from __future__ import annotations

import json
import gc
import hashlib
import re
import shutil
import sqlite3
import threading
import time
from datetime import datetime
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from app.database.db import connect, init_db, row_to_dict
from app.core.errors import ConflictError
from app.exporters.naming import safe_filename
from app.core.contracts import localize_visible_protocol_terms, normalize_review, normalize_work_plan
from app.utils.config import INDEX_DB_PATH, LEGACY_DB_PATH, ROOT_DIR, WORKS_DIR
from app.utils.history import (
    HISTORICAL_PROFILE_FIELDS,
    compact_historical_profile,
    default_historical_profile,
    is_historical_inputs,
)
from app.utils.json_parser import as_list, json_dumps
from app.utils.name_normalizer import (
    aliases_to_official_map,
    character_identity_key,
    is_valid_character_name,
    is_valid_discovered_character_name,
    normalize_character_name,
    normalize_names,
)
from app.utils.outline_utils import chapter_outline_json


def now_text() -> str:
    return datetime.now().isoformat(timespec="microseconds")


_CANDIDATE_VERSION_NAMES = {
    "web_user_instruction_rejected_style",
    "web_user_instruction_candidate_style",
    "web_user_instruction_first_pass",
}


def _is_candidate_version_name(version_name: str) -> bool:
    return version_name in _CANDIDATE_VERSION_NAMES or version_name.startswith(
        ("reviser_rejected_style_", "reviser_rejected_repeat_")
    )


def _candidate_source(version_name: str) -> str:
    if version_name == "web_user_instruction_first_pass":
        return "修订第一轮"
    if version_name == "web_user_instruction_candidate_style":
        return "修订质量闸门未通过"
    if version_name == "web_user_instruction_rejected_style":
        return "修订风格校验未采用"
    if version_name.startswith("reviser_rejected_repeat_"):
        return "重复风险未采用"
    if version_name.startswith("reviser_rejected_style_"):
        return "风格校验未采用"
    return "候选稿"


def _estimate_tokens_from_chars(chars: int) -> int:
    if chars <= 0:
        return 0
    return max(1, round(chars / 1.8))


def _memory_text(value: Any) -> str:
    """Convert AI memory-card values into SQLite-safe, readable text."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (int, float, bool)):
        return str(value)
    if isinstance(value, list):
        return "、".join(item_text for item in value if (item_text := _memory_text(item)))
    if isinstance(value, dict):
        return json_dumps(value)
    return str(value).strip()


def _parse_time(value: Any) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def _duration_seconds(start: Any, end: Any = "", *, now: datetime | None = None) -> int | None:
    start_time = _parse_time(start)
    if start_time is None:
        return None
    end_time = _parse_time(end) or now or datetime.now()
    return max(0, int((end_time - start_time).total_seconds()))


INDEX_SCHEMA = """
CREATE TABLE IF NOT EXISTS work_index (
  id INTEGER PRIMARY KEY,
  title TEXT,
  folder_name TEXT NOT NULL UNIQUE,
  db_path TEXT NOT NULL UNIQUE,
  status TEXT DEFAULT 'active',
  created_at TEXT,
  updated_at TEXT
);
"""


_INIT_LOCK = threading.RLock()
_INITIALIZED_INDEXES: set[str] = set()


class Repository:
    def __init__(
        self,
        db_path: Path | None = None,
        *,
        index_path: Path | None = None,
        works_dir: Path | None = None,
        legacy_db_path: Path | None = None,
    ):
        self.index_path = index_path or db_path or INDEX_DB_PATH
        self.works_dir = works_dir or self.index_path.parent / "works"
        self.legacy_db_path = legacy_db_path or LEGACY_DB_PATH
        self._initialized = False
        self.last_folder_sync_message = ""

    def init(self) -> None:
        if self._initialized:
            return
        key = str(self.index_path.resolve())
        with _INIT_LOCK:
            if self._initialized:
                return
            if key not in _INITIALIZED_INDEXES:
                self.index_path.parent.mkdir(parents=True, exist_ok=True)
                self.works_dir.mkdir(parents=True, exist_ok=True)
                self._init_index_db()
                self._migrate_legacy_db_if_needed()
                self._cleanup_pending_deleted_dirs()
                self._upgrade_existing_work_dbs()
                _INITIALIZED_INDEXES.add(key)
            self._initialized = True

    def create_work(self, inputs: dict[str, Any], plan: dict[str, Any]) -> int:
        self.init()
        plan = normalize_work_plan(plan)
        created_at = now_text()
        title_candidates = as_list(plan.get("title_candidates"))
        title = inputs.get("title") or (title_candidates[0] if title_candidates else inputs.get("idea", "未命名文章"))
        work_id, db_path = self._create_index_record(title, created_at)
        init_db(db_path)

        locked_facts = self._dedupe_text_items(
            [*self._locked_facts_from_inputs(inputs), *self._collect_locked_facts(plan)]
        )
        style = self._merge_style_and_controls(inputs)
        book_bible = self._book_bible_from_plan(inputs, plan, locked_facts)
        book_contract = self._normalize_book_contract(plan.get("book_contract") or {})

        with connect(db_path) as conn:
            conn.execute(
                """
                INSERT INTO works (
                  id, title, idea, genre, platform, target_words, style, summary,
                  reader_profile, forbidden_tropes, protagonist_preference,
                  core_selling_points, book_bible_json, book_contract_json, locked_facts, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    work_id,
                    title,
                    inputs.get("idea", ""),
                    inputs.get("genre", ""),
                    inputs.get("platform", ""),
                    int(inputs.get("target_words") or 0),
                    style,
                    plan.get("summary", ""),
                    inputs.get("reader_profile", ""),
                    inputs.get("forbidden_tropes", ""),
                    inputs.get("protagonist_preference", ""),
                    json_dumps(plan.get("core_selling_points", [])),
                    json_dumps(book_bible),
                    json_dumps(book_contract),
                    json_dumps(locked_facts),
                    created_at,
                    created_at,
                ),
            )

            protagonist = plan.get("protagonist")
            if isinstance(protagonist, dict):
                self._insert_character(conn, work_id, protagonist, created_at)
            for character in as_list(plan.get("supporting_characters")):
                if isinstance(character, dict):
                    self._insert_character(conn, work_id, character, created_at)
            for villain in as_list(plan.get("villains")):
                if isinstance(villain, dict):
                    self._insert_character(conn, work_id, villain, created_at)
            for rule in as_list(plan.get("world_rules")):
                if isinstance(rule, dict):
                    self._insert_world_rule(conn, work_id, rule, created_at)
            self._upsert_historical_profile_from_plan(conn, work_id, inputs, plan, created_at)

            conn.commit()
        return work_id

    def list_works(self) -> list[dict[str, Any]]:
        self.init()
        works: list[dict[str, Any]] = []
        for record in self._index_records():
            try:
                works.append(self.get_work(int(record["id"])))
            except ValueError:
                works.append(
                    {
                        "id": int(record["id"]),
                        "title": record.get("title") or "未命名文章",
                        "genre": "",
                        "platform": "",
                        "target_words": 0,
                        "created_at": record.get("created_at") or "",
                        "_folder_name": record.get("folder_name") or "",
                        "_missing_db": True,
                    }
                )
        return works

    def get_work(self, work_id: int) -> dict[str, Any]:
        self.init()
        record = self._work_record(work_id)
        db_path = self._db_path_from_record(record)
        with connect(db_path) as conn:
            row = conn.execute("SELECT * FROM works WHERE id = ?", (work_id,)).fetchone()
        result = row_to_dict(row)
        if result is None:
            raise ValueError(f"作品不存在: {work_id}")
        return self._with_work_metadata(result, record)

    def get_work_bundle(self, work_id: int, *, before_chapter: int | None = None) -> dict[str, Any]:
        work = self.get_work(work_id)
        bundle = {
            "work": work,
            "book_contract": self.get_book_contract(work_id),
            "workflow_state": self.workflow_state(work_id),
            "book_bible": self._book_bible_for_work(work),
            "characters": self.list_characters(work_id),
            "world_rules": self.list_world_rules(work_id),
            "historical_profile": self.get_historical_profile(work_id),
            "historical_facts": self.list_historical_facts(work_id),
            "open_plot_threads": self.list_plot_threads(work_id, status="open"),
            "latest_timeline": self.list_timeline(work_id, limit=20),
            "chapter_notes": self.list_chapter_notes(work_id),
        }
        if before_chapter is not None:
            self._project_bundle_before_chapter(work_id, bundle, before_chapter)
        return bundle

    def _project_bundle_before_chapter(self, work_id: int, bundle: dict[str, Any], before: int) -> None:
        """Reverse recorded memory events without changing the persisted latest state."""
        characters = {int(item["id"]): item for item in bundle["characters"]}
        with connect(self._db_path_for_work(work_id)) as conn:
            rows = conn.execute(
                """SELECT target_id, details FROM sync_events
                WHERE work_id=? AND chapter_number>=? AND source='memory_card'
                  AND target_type='character' AND action='update_character_state'
                ORDER BY chapter_number DESC, id DESC""", (work_id, before)
            ).fetchall()
            for event in rows:
                item = characters.get(int(event["target_id"] or 0))
                if item is not None:
                    try:
                        old = json.loads(event["details"] or "{}").get("old_values", {})
                    except (ValueError, AttributeError):
                        continue
                    if isinstance(old, dict):
                        item.update(old)
            # Query before applying limits: later chapters must not crowd out earlier facts.
            bundle["latest_timeline"] = [dict(row) for row in conn.execute(
                "SELECT * FROM timeline WHERE work_id=? AND chapter_number<? ORDER BY id DESC LIMIT 20",
                (work_id, before))]
            bundle["historical_facts"] = [dict(row) for row in conn.execute(
                "SELECT * FROM historical_facts WHERE work_id=? AND (chapter_number IS NULL OR chapter_number<?) ORDER BY id DESC LIMIT 80",
                (work_id, before))]
            threads = [dict(row) for row in conn.execute(
                "SELECT * FROM plot_threads WHERE work_id=? AND (first_chapter IS NULL OR first_chapter<?)",
                (work_id, before))]
        for thread in threads:
            if int(thread.get("actual_resolve_chapter") or 0) >= before:
                thread.update(status="open", actual_resolve_chapter=None)
        bundle["open_plot_threads"] = [item for item in threads if item.get("status") == "open"]
        bundle["chapter_notes"] = [item for item in bundle["chapter_notes"] if int(item.get("chapter_number") or 0) <= before]

    def _invalidate_later_memories(self, conn: sqlite3.Connection, work_id: int, after: int, timestamp: str) -> None:
        """Undo dependent projections in reverse order; retain prose, reviews and versions."""
        rows = conn.execute(
            "SELECT chapter_number FROM chapters WHERE work_id=? AND chapter_number>? AND TRIM(COALESCE(memory_json,''))<>'' ORDER BY chapter_number DESC",
            (work_id, after)).fetchall()
        for row in rows:
            self._clear_chapter_memory_side_effects(conn, work_id, int(row["chapter_number"]), timestamp)
        conn.execute(
            """UPDATE chapters SET summary='', ending_hook='', handoff='', memory_json='', memory_revision=NULL,
            status=CASE WHEN status='problem_draft' THEN 'problem_draft'
                        WHEN TRIM(COALESCE(final_text,''))<>'' THEN 'final'
                        WHEN TRIM(COALESCE(draft,''))<>'' THEN 'draft' ELSE 'outline' END, updated_at=?
            WHERE work_id=? AND chapter_number>? AND TRIM(COALESCE(memory_json,''))<>''""",
            (timestamp, work_id, after))

    def get_book_contract(self, work_id: int) -> dict[str, Any]:
        return self._book_contract_from_work(self.get_work(work_id))

    def save_book_contract(self, work_id: int, contract: dict[str, Any]) -> None:
        timestamp = now_text()
        with connect(self._db_path_for_work(work_id)) as conn:
            row = conn.execute("SELECT settings_locked FROM works WHERE id = ?", (work_id,)).fetchone()
            if row is not None and int(row["settings_locked"] or 0):
                raise ValueError("项目设置已锁定，请先解锁后再保存。")
            conn.execute(
                """
                UPDATE works
                SET book_contract_json = ?, updated_at = ?
                WHERE id = ?
                """,
                (json_dumps(self._normalize_book_contract(contract)), timestamp, work_id),
            )
            conn.commit()

    def workflow_state(self, work_id: int) -> dict[str, Any]:
        work = self.get_work(work_id)
        chapters = self.list_chapters(work_id)
        contract = self._book_contract_from_work(work)
        has_contract = any(str(value or "").strip() for value in contract.values())
        has_settings = bool(
            str(work.get("idea") or "").strip()
            or str(work.get("title") or "").strip()
            or str(work.get("genre") or "").strip()
        )
        has_outline = bool(str(work.get("full_outline") or "").strip() or str(work.get("volume_outline") or "").strip())
        planned_count = len(chapters)
        draft_count = sum(1 for chapter in chapters if chapter.get("status") in {"draft", "problem_draft", "final", "memory"})
        final_count = sum(1 for chapter in chapters if chapter.get("status") in {"final", "memory"})
        memory_count = sum(1 for chapter in chapters if chapter.get("status") == "memory")
        next_draft = next((chapter for chapter in chapters if chapter.get("status") not in {"draft", "problem_draft", "final", "memory"}), None)
        next_final = next((chapter for chapter in chapters if chapter.get("status") not in {"final", "memory"}), None)
        next_memory = next((chapter for chapter in chapters if chapter.get("status") != "memory"), None)
        if not str(work.get("idea") or "").strip():
            stage = "project_setup"
            next_action = "填写并保存一句话创意。"
        elif not has_contract:
            stage = "book_contract"
            next_action = "补全题材契约卡，明确题材核心、冲突发动机、章节回报和避雷。"
        elif not has_outline:
            stage = "outline"
            next_action = "生成或编辑全书大纲。"
        elif planned_count == 0:
            stage = "chapter_planning"
            next_action = "生成章节细纲。"
        elif next_draft is not None:
            stage = "chapter_execution"
            next_action = f"继续生成第 {int(next_draft['chapter_number'])} 章正文。"
        elif next_final is not None:
            stage = "finalize"
            next_action = f"确认并保存第 {int(next_final['chapter_number'])} 章最终稿。"
        elif next_memory is not None:
            stage = "memory"
            next_action = f"为第 {int(next_memory['chapter_number'])} 章生成记忆并入库。"
        else:
            stage = "completed"
            next_action = "当前规划章节已完成，可以继续规划后续章节或导出。"
        return {
            "stage": stage,
            "next_action": next_action,
            "has_settings": has_settings,
            "has_contract": has_contract,
            "has_outline": has_outline,
            "planned_count": planned_count,
            "draft_count": draft_count,
            "final_count": final_count,
            "memory_count": memory_count,
        }

    def create_empty_work(self, inputs: dict[str, Any]) -> int:
        self.init()
        timestamp = now_text()
        title = inputs.get("title") or inputs.get("idea") or "未命名文章"
        work_id, db_path = self._create_index_record(title, timestamp)
        init_db(db_path)
        with connect(db_path) as conn:
            conn.execute(
                """
                INSERT INTO works (
                  id, title, idea, genre, platform, target_words, style, summary,
                  reader_profile, forbidden_tropes, protagonist_preference,
                  book_bible_json, locked_facts, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    work_id,
                    title,
                    inputs.get("idea", ""),
                    inputs.get("genre", ""),
                    inputs.get("platform", ""),
                    int(inputs.get("target_words") or 0),
                    self._merge_style_and_controls(inputs),
                    inputs.get("summary", ""),
                    inputs.get("reader_profile", ""),
                    inputs.get("forbidden_tropes", ""),
                    inputs.get("protagonist_preference", ""),
                    json_dumps(self._book_bible_from_plan(inputs, {}, [])),
                    json_dumps(self._locked_facts_from_inputs(inputs)),
                    timestamp,
                    timestamp,
                ),
            )
            if is_historical_inputs(inputs):
                self._upsert_historical_profile(conn, work_id, default_historical_profile(inputs), timestamp)
            conn.commit()
        return work_id

    def update_work_basic(self, work_id: int, inputs: dict[str, Any]) -> None:
        updated_at = now_text()
        db_path = self._db_path_for_work(work_id)
        title = inputs.get("title", "") or "未命名文章"
        conn = connect(db_path)
        try:
            row = conn.execute("SELECT settings_locked FROM works WHERE id = ?", (work_id,)).fetchone()
            if row is not None and int(row["settings_locked"] or 0):
                raise ValueError("项目设置已锁定，请先解锁后再保存。")
            conn.execute(
                """
                UPDATE works
                SET title = ?, idea = ?, genre = ?, platform = ?, target_words = ?,
                    style = ?, reader_profile = ?, forbidden_tropes = ?,
                    protagonist_preference = ?, locked_facts = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    title,
                    inputs.get("idea", ""),
                    inputs.get("genre", ""),
                    inputs.get("platform", ""),
                    int(inputs.get("target_words") or 0),
                    self._merge_style_and_controls(inputs),
                    inputs.get("reader_profile", ""),
                    inputs.get("forbidden_tropes", ""),
                    inputs.get("protagonist_preference", ""),
                    json_dumps(self._locked_facts_from_inputs(inputs)),
                    updated_at,
                    work_id,
                ),
            )
            conn.commit()
        finally:
            conn.close()
        self._sync_index_title(work_id, title, updated_at, rename_folder=True)

    def update_work_settings(
        self,
        work_id: int,
        inputs: dict[str, Any],
        contract: dict[str, Any],
        *,
        expected_updated_at: str = "",
    ) -> None:
        """Atomically update only fields exposed by the web settings page."""
        updated_at = now_text()
        db_path = self._db_path_for_work(work_id)
        title = str(inputs.get("title") or "").strip() or "未命名文章"
        with connect(db_path) as conn:
            row = conn.execute(
                "SELECT * FROM works WHERE id = ?",
                (work_id,),
            ).fetchone()
            if row is None:
                raise ValueError("作品不存在，无法保存设定。")
            if int(row["settings_locked"] or 0):
                raise ValueError("项目设置已锁定，请先解锁后再保存。")
            current_updated_at = str(row["updated_at"] or "")
            if expected_updated_at and current_updated_at and expected_updated_at != current_updated_at:
                raise ConflictError("作品设定已被其他操作更新，请重新载入后再保存。")
            bible = self._book_bible_for_work(dict(row))
            bible["primary_genre"] = str(inputs.get("genre") or "").strip()
            bible["emotional_tone"] = str(inputs.get("style") or "").strip()
            if str(inputs.get("idea") or "").strip() != str(row["idea"] or "").strip():
                bible["core_reading_promise"] = str(inputs.get("idea") or "").strip()
                bible["narrative_driver"] = str(inputs.get("idea") or "").strip()
            cur = conn.execute(
                """
                UPDATE works
                SET title = ?, idea = ?, genre = ?, platform = ?, target_words = ?,
                    style = ?, book_contract_json = ?, book_bible_json = ?, updated_at = ?
                WHERE id = ? AND updated_at = ?
                """,
                (
                    title,
                    str(inputs.get("idea") or "").strip(),
                    str(inputs.get("genre") or "").strip(),
                    str(inputs.get("platform") or "").strip(),
                    int(inputs.get("target_words") or 0),
                    str(inputs.get("style") or "").strip(),
                    json_dumps(self._normalize_book_contract(contract)),
                    json_dumps(bible),
                    updated_at,
                    work_id,
                    current_updated_at,
                ),
            )
            if cur.rowcount != 1:
                raise ConflictError("作品设定已被其他操作更新，请重新载入后再保存。")
            semantic_changed = any(str(inputs.get(key) or "").strip() != str(row[key] or "").strip()
                                   for key in ("idea", "genre", "platform", "style"))
            old_contract = self._book_contract_from_work(dict(row))
            if semantic_changed or self._normalize_book_contract(old_contract) != self._normalize_book_contract(contract):
                self._invalidate_later_memories(conn, work_id, 0, updated_at)
            conn.commit()
        self._sync_index_title(work_id, title, updated_at, rename_folder=True)

    def set_work_settings_locked(self, work_id: int, locked: bool) -> None:
        updated_at = now_text()
        with connect(self._db_path_for_work(work_id)) as conn:
            conn.execute(
                "UPDATE works SET settings_locked = ?, updated_at = ? WHERE id = ?",
                (1 if locked else 0, updated_at, work_id),
            )
            conn.commit()

    def delete_work(self, work_id: int) -> dict[str, Any]:
        self.init()
        record = self._work_record(work_id)
        work_dir = self._work_dir_from_record(record)
        with self._connect_index() as conn:
            conn.execute("DELETE FROM work_index WHERE id = ?", (work_id,))
            conn.commit()
        cleanup = self._delete_or_mark_work_dir(work_dir)
        return {
            "deleted": True,
            "work_id": work_id,
            "work_dir": str(work_dir),
            **cleanup,
        }

    def apply_plan_to_work(self, work_id: int, inputs: dict[str, Any], plan: dict[str, Any]) -> None:
        self.init()
        plan = normalize_work_plan(plan)
        timestamp = now_text()
        existing = self.get_work(work_id)
        if int(existing.get("settings_locked") or 0):
            raise ValueError("项目设置已锁定，请先解锁后再采用或编辑设定。")
        title_candidates = as_list(plan.get("title_candidates"))
        current_title = existing.get("title") or ""
        title = inputs.get("title") or current_title
        if (not title or title == "未命名文章") and title_candidates:
            title = str(title_candidates[0])

        input_locked_facts = self._locked_facts_from_inputs(inputs)
        if not input_locked_facts:
            input_locked_facts = self._stored_locked_facts(existing.get("locked_facts"))
        locked_facts = self._dedupe_text_items([*input_locked_facts, *self._collect_locked_facts(plan)])
        book_bible = self._book_bible_from_plan(inputs, plan, locked_facts)
        book_contract = self._normalize_book_contract(plan.get("book_contract") or {})
        if not any(book_contract.values()):
            book_contract = self._book_contract_from_work(existing)

        db_path = self._db_path_for_work(work_id)
        conn = connect(db_path)
        try:
            rename_events: list[tuple[int, str, str]] = []
            for character in self._plan_characters(plan):
                row = self._find_plan_character_row(conn, work_id, character)
                new_name = str(character.get("name", "") or "").strip() if isinstance(character, dict) else ""
                old_name = str(row["name"] or "").strip() if row is not None else ""
                if row is not None and old_name and new_name and old_name != new_name:
                    rename_events.append((int(row["id"]), old_name, new_name))

            conn.execute(
                """
                UPDATE works
                SET title = ?, idea = ?, genre = ?, platform = ?, target_words = ?,
                    style = ?, summary = ?, reader_profile = ?, forbidden_tropes = ?,
                    protagonist_preference = ?, core_selling_points = ?,
                    book_bible_json = ?, book_contract_json = ?, locked_facts = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    title or "未命名文章",
                    inputs.get("idea", ""),
                    inputs.get("genre", ""),
                    inputs.get("platform", ""),
                    int(inputs.get("target_words") or 0),
                    self._merge_style_and_controls(inputs),
                    plan.get("summary") or existing.get("summary") or "",
                    inputs.get("reader_profile", ""),
                    inputs.get("forbidden_tropes", ""),
                    inputs.get("protagonist_preference", ""),
                    json_dumps(plan.get("core_selling_points", [])),
                    json_dumps(book_bible),
                    json_dumps(book_contract),
                    json_dumps(locked_facts),
                    timestamp,
                    work_id,
                ),
            )

            protagonist = plan.get("protagonist")
            if isinstance(protagonist, dict):
                self._upsert_plan_character(conn, work_id, protagonist, timestamp)
            for character in as_list(plan.get("supporting_characters")):
                if isinstance(character, dict):
                    self._upsert_plan_character(conn, work_id, character, timestamp)
            for villain in as_list(plan.get("villains")):
                if isinstance(villain, dict):
                    self._upsert_plan_character(conn, work_id, villain, timestamp)
            for rule in as_list(plan.get("world_rules")):
                if isinstance(rule, dict):
                    self._upsert_plan_world_rule(conn, work_id, rule, timestamp)
            self._upsert_historical_profile_from_plan(conn, work_id, inputs, plan, timestamp)

            for character_id, old_name, new_name in rename_events:
                self._sync_character_rename_references(
                    conn,
                    work_id=work_id,
                    character_id=character_id,
                    old_name=old_name,
                    new_name=new_name,
                    timestamp=timestamp,
                )

            conn.commit()
        finally:
            conn.close()
        self._sync_index_title(work_id, title or "未命名文章", timestamp, rename_folder=True)

    def save_outline(self, work_id: int, outline: dict[str, Any], *, expected_updated_at: str = "") -> None:
        outline = self.normalize_official_names(work_id, outline)
        updated_at = now_text()
        with connect(self._db_path_for_work(work_id)) as conn:
            cur = conn.execute(
                """
                UPDATE works
                SET full_outline = ?, volume_outline = ?, updated_at = ?
                WHERE id = ? AND (? = '' OR updated_at = ?)
                """,
                (
                    outline.get("full_outline", ""),
                    json_dumps(outline.get("volume_outline", [])),
                    updated_at,
                    work_id,
                    expected_updated_at,
                    expected_updated_at,
                ),
            )
            if cur.rowcount != 1:
                raise ConflictError("大纲已被其他操作更新，请重新载入后再保存。")
            conn.commit()

    def upsert_chapter_outline(
        self,
        work_id: int,
        chapter_number: int,
        title: str,
        outline: str,
        ending_hook: str = "",
        outline_json: str | dict[str, Any] | None = None,
        protect_written: bool = False,
        title_source: str = "planner",
        title_locked: bool = False,
        title_reason: str = "",
        expected_revision: int | None = None,
        return_outcome: bool = False,
    ) -> Any:
        self.init()
        title = self.normalize_official_names(work_id, title)
        outline = self.normalize_official_names(work_id, outline)
        ending_hook = self.normalize_official_names(work_id, ending_hook)
        outline_json = self.normalize_official_names(work_id, outline_json)
        title_reason = self.normalize_official_names(work_id, title_reason)
        title_source = str(title_source or "planner").strip().lower()
        timestamp = now_text()
        if isinstance(outline_json, dict):
            outline_json_text: str | None = chapter_outline_json(outline_json)
            scene_cards_json_text = self._scene_cards_json_from_outline(outline_json)
        else:
            outline_json_text = outline_json
            scene_cards_json_text = self._scene_cards_json_from_outline(outline_json)
        with connect(self._db_path_for_work(work_id)) as conn:
            conn.execute("BEGIN IMMEDIATE")
            current = conn.execute("SELECT * FROM chapters WHERE work_id=? AND chapter_number=?", (work_id, chapter_number)).fetchone()
            if expected_revision is not None and (current is None or int(current["revision"] or 0) != expected_revision):
                raise ConflictError("该章节已被其他操作更新，请重新载入后再保存细纲。")
            if protect_written:
                existing = conn.execute(
                    """
                    SELECT id, draft, final_text, memory_json
                    FROM chapters
                    WHERE work_id = ? AND chapter_number = ?
                    """,
                    (work_id, chapter_number),
                ).fetchone()
                if existing is not None and (
                    str(existing["draft"] or "").strip()
                    or str(existing["final_text"] or "").strip()
                    or str(existing["memory_json"] or "").strip()
                ):
                    return {"id": int(existing["id"]), "saved": False, "skipped_reason": "已有正文或记忆，已保护原细纲"} if return_outcome else int(existing["id"])
            conn.execute(
                """
                INSERT INTO chapters (
                  work_id, chapter_number, title, title_source, title_locked, title_reason,
                  outline, outline_json, scene_cards_json, ending_hook, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'outline', ?, ?)
                ON CONFLICT(work_id, chapter_number) DO UPDATE SET
                  title = CASE
                    WHEN excluded.title_source = 'planner'
                         AND COALESCE(chapters.title_source, 'legacy') <> 'planner'
                      THEN chapters.title
                    WHEN chapters.title_locked = 1 AND excluded.title_locked = 0
                      THEN chapters.title
                    ELSE excluded.title
                  END,
                  title_source = CASE
                    WHEN excluded.title_source = 'planner'
                         AND COALESCE(chapters.title_source, 'legacy') <> 'planner'
                      THEN chapters.title_source
                    WHEN chapters.title_locked = 1 AND excluded.title_locked = 0
                      THEN chapters.title_source
                    ELSE excluded.title_source
                  END,
                  title_locked = CASE
                    WHEN excluded.title_source = 'planner'
                         AND COALESCE(chapters.title_source, 'legacy') <> 'planner'
                      THEN chapters.title_locked
                    WHEN chapters.title_locked = 1 AND excluded.title_locked = 0
                      THEN chapters.title_locked
                    ELSE excluded.title_locked
                  END,
                  title_reason = CASE
                    WHEN excluded.title_source = 'planner'
                         AND COALESCE(chapters.title_source, 'legacy') <> 'planner'
                      THEN chapters.title_reason
                    WHEN chapters.title_locked = 1 AND excluded.title_locked = 0
                      THEN chapters.title_reason
                    ELSE excluded.title_reason
                  END,
                  outline = excluded.outline,
                  outline_json = COALESCE(excluded.outline_json, chapters.outline_json),
                  scene_cards_json = COALESCE(excluded.scene_cards_json, chapters.scene_cards_json),
                  ending_hook = excluded.ending_hook,
                  updated_at = excluded.updated_at,
                  memory_revision = CASE WHEN chapters.memory_revision=chapters.revision THEN chapters.revision+1 ELSE chapters.memory_revision END,
                  revision = chapters.revision + 1
                """,
                (
                    work_id,
                    chapter_number,
                    title,
                    title_source,
                    int(bool(title_locked)),
                    title_reason,
                    outline,
                    outline_json_text,
                    scene_cards_json_text,
                    ending_hook,
                    timestamp,
                    timestamp,
                ),
            )
            row = conn.execute(
                "SELECT id FROM chapters WHERE work_id = ? AND chapter_number = ?",
                (work_id, chapter_number),
            ).fetchone()
            conn.commit()
        self._sync_outline_characters(work_id, outline_json if isinstance(outline_json, dict) else None)
        return {"id": int(row["id"]), "saved": True} if return_outcome else int(row["id"])

    def get_chapter(self, work_id: int, chapter_number: int) -> dict[str, Any]:
        self.init()
        with connect(self._db_path_for_work(work_id)) as conn:
            row = conn.execute(
                "SELECT * FROM chapters WHERE work_id = ? AND chapter_number = ?",
                (work_id, chapter_number),
            ).fetchone()
        result = row_to_dict(row)
        if result is None:
            raise ValueError(f"章节不存在: work_id={work_id}, chapter={chapter_number}")
        if str(result.get("status") or "") == "problem_draft":
            result["status"] = "problem_draft"
        elif (
            str(result.get("memory_json") or "").strip()
            and self._optional_int(result.get("memory_revision")) == self._optional_int(result.get("revision"))
        ):
            result["status"] = "memory"
        return self._localize_chapter_protocol_text(result)

    def list_chapters(self, work_id: int) -> list[dict[str, Any]]:
        self.init()
        with connect(self._db_path_for_work(work_id)) as conn:
            rows = conn.execute(
                """
                SELECT id, chapter_number, title,
                       COALESCE(CAST(json_extract(outline_json, '$.volume_number') AS INTEGER), 1) AS volume_number,
                       CASE
                         WHEN status = 'problem_draft' THEN 'problem_draft'
                         WHEN memory_json IS NOT NULL AND TRIM(memory_json) != ''
                              AND COALESCE(memory_revision, -1) = COALESCE(revision, 0) THEN 'memory'
                         WHEN final_text IS NOT NULL AND TRIM(final_text) != '' THEN 'final'
                         WHEN draft IS NOT NULL AND TRIM(draft) != '' THEN 'draft'
                         ELSE status
                       END AS status,
                       summary, ending_hook, updated_at
                FROM chapters
                WHERE work_id = ?
                ORDER BY chapter_number
                """,
                (work_id,),
            ).fetchall()
        return [self._localize_chapter_protocol_text(dict(row)) for row in rows]

    def list_chapter_outlines(self, work_id: int) -> list[dict[str, Any]]:
        self.init()
        with connect(self._db_path_for_work(work_id)) as conn:
            rows = conn.execute(
                """
                SELECT id, chapter_number, title, outline, outline_json, scene_cards_json, ending_hook, updated_at,
                       CASE
                         WHEN status = 'problem_draft' THEN 'problem_draft'
                         WHEN memory_json IS NOT NULL AND TRIM(memory_json) != ''
                              AND COALESCE(memory_revision, -1) = COALESCE(revision, 0) THEN 'memory'
                         WHEN final_text IS NOT NULL AND TRIM(final_text) != '' THEN 'final'
                         WHEN draft IS NOT NULL AND TRIM(draft) != '' THEN 'draft'
                         ELSE status
                       END AS status
                FROM chapters
                WHERE work_id = ?
                ORDER BY chapter_number
                """,
                (work_id,),
            ).fetchall()
        return [self._localize_chapter_protocol_text(dict(row)) for row in rows]

    def list_chapter_outline_summaries(self, work_id: int) -> list[dict[str, Any]]:
        with connect(self._db_path_for_work(work_id)) as conn:
            rows = conn.execute(
                """
                SELECT id, chapter_number, title, outline, ending_hook, updated_at,
                       COALESCE(CAST(json_extract(outline_json, '$.volume_number') AS INTEGER), 1) AS volume_number,
                       CASE
                         WHEN status = 'problem_draft' THEN 'problem_draft'
                         WHEN memory_json IS NOT NULL AND TRIM(memory_json) != ''
                              AND COALESCE(memory_revision, -1) = COALESCE(revision, 0) THEN 'memory'
                         WHEN final_text IS NOT NULL AND TRIM(final_text) != '' THEN 'final'
                         WHEN draft IS NOT NULL AND TRIM(draft) != '' THEN 'draft'
                         ELSE status
                       END AS status
                FROM chapters
                WHERE work_id = ?
                ORDER BY chapter_number
                """,
                (work_id,),
            ).fetchall()
        return [self._localize_chapter_protocol_text(dict(row)) for row in rows]

    def get_recent_chapter_outlines(self, work_id: int, before_chapter: int, limit: int = 5) -> list[dict[str, Any]]:
        with connect(self._db_path_for_work(work_id)) as conn:
            rows = conn.execute(
                """
                SELECT chapter_number, title, outline, outline_json, scene_cards_json, ending_hook,
                       CASE
                         WHEN status = 'problem_draft' THEN 'problem_draft'
                         WHEN memory_json IS NOT NULL AND TRIM(memory_json) != ''
                              AND COALESCE(memory_revision, -1) = COALESCE(revision, 0) THEN 'memory'
                         WHEN final_text IS NOT NULL AND TRIM(final_text) != '' THEN 'final'
                         WHEN draft IS NOT NULL AND TRIM(draft) != '' THEN 'draft'
                         ELSE status
                       END AS status
                FROM chapters
                WHERE work_id = ? AND chapter_number < ?
                ORDER BY chapter_number DESC
                LIMIT ?
                """,
                (work_id, before_chapter, limit),
            ).fetchall()
        return [self._localize_chapter_protocol_text(dict(row)) for row in reversed(rows)]

    @staticmethod
    def _localize_chapter_protocol_text(chapter: dict[str, Any]) -> dict[str, Any]:
        localized = dict(chapter)
        for key in ["outline", "ending_hook"]:
            if key in localized:
                localized[key] = localize_visible_protocol_terms(localized.get(key))
        # Never run raw string regex on JSON columns (especially handoff), which
        # would corrupt JSON keys. Parse JSON first and localize only values.
        for key in ["handoff", "outline_json", "scene_cards_json"]:
            raw = localized.get(key)
            if not isinstance(raw, str) or not raw.strip():
                continue
            try:
                parsed = json.loads(raw)
            except (TypeError, json.JSONDecodeError):
                localized[key] = localize_visible_protocol_terms(raw)
            else:
                # Auto-recover legacy handoff corrupted into {"内部规则": ...} from memory_json when available.
                if (
                    key == "handoff"
                    and isinstance(parsed, dict)
                    and "内部规则" in parsed
                    and isinstance(localized.get("memory_json"), str)
                    and localized["memory_json"].strip()
                ):
                    try:
                        mem = json.loads(localized["memory_json"])
                        if isinstance(mem, dict) and isinstance(mem.get("handoff"), dict):
                            parsed = mem["handoff"]
                    except (TypeError, json.JSONDecodeError):
                        pass
                localized[key] = json_dumps(localize_visible_protocol_terms(parsed))
        return localized

    def delete_chapter(self, work_id: int, chapter_number: int, *, delete_related: bool = True) -> bool:
        self.init()
        with connect(self._db_path_for_work(work_id)) as conn:
            row = conn.execute(
                "SELECT id FROM chapters WHERE work_id = ? AND chapter_number = ?",
                (work_id, chapter_number),
            ).fetchone()
            if row is None:
                return False
            chapter_id = int(row["id"])
            if delete_related:
                self._invalidate_later_memories(conn, work_id, chapter_number, now_text())
                self._clear_chapter_memory_side_effects(conn, work_id, chapter_number, now_text())
                conn.execute(
                    "DELETE FROM chapter_notes WHERE work_id = ? AND chapter_number = ?",
                    (work_id, chapter_number),
                )
            conn.execute("DELETE FROM reviews WHERE chapter_id = ?", (chapter_id,))
            conn.execute("DELETE FROM versions WHERE chapter_id = ?", (chapter_id,))
            conn.execute("DELETE FROM agent_runs WHERE chapter_id = ?", (chapter_id,))
            conn.execute("DELETE FROM chapters WHERE id = ?", (chapter_id,))
            conn.commit()
        return True

    def delete_chapters_from(self, work_id: int, start_chapter: int, *, delete_related: bool = True) -> int:
        self.init()
        chapters = [
            int(chapter["chapter_number"])
            for chapter in self.list_chapters(work_id)
            if int(chapter.get("chapter_number") or 0) >= start_chapter
        ]
        deleted = 0
        for chapter_number in sorted(chapters, reverse=True):
            if self.delete_chapter(work_id, chapter_number, delete_related=delete_related):
                deleted += 1
        return deleted

    def clear_chapter_text(self, work_id: int, chapter_number: int) -> bool:
        self.init()
        timestamp = now_text()
        with connect(self._db_path_for_work(work_id)) as conn:
            row = conn.execute(
                "SELECT id FROM chapters WHERE work_id = ? AND chapter_number = ?",
                (work_id, chapter_number),
            ).fetchone()
            if row is None:
                return False
            chapter_id = int(row["id"])
            self._invalidate_later_memories(conn, work_id, chapter_number, timestamp)
            self._clear_chapter_memory_side_effects(conn, work_id, chapter_number, timestamp)
            conn.execute("DELETE FROM reviews WHERE chapter_id = ?", (chapter_id,))
            conn.execute("DELETE FROM versions WHERE chapter_id = ?", (chapter_id,))
            conn.execute("DELETE FROM agent_runs WHERE chapter_id = ?", (chapter_id,))
            conn.execute(
                """
                UPDATE chapters
                SET draft = '', final_text = '', summary = '', ending_hook = '', handoff = '',
                    memory_json = '', memory_revision = NULL, status = 'outline',
                    revision = revision + 1, updated_at = ?
                WHERE id = ? AND work_id = ?
                """,
                (timestamp, chapter_id, work_id),
            )
            conn.commit()
        return True

    def list_characters(self, work_id: int) -> list[dict[str, Any]]:
        with connect(self._db_path_for_work(work_id)) as conn:
            rows = conn.execute(
                "SELECT * FROM characters WHERE work_id = ? ORDER BY id",
                (work_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def list_library_page(
        self,
        work_id: int,
        kind: str,
        *,
        page: int = 1,
        page_size: int = 50,
        search: str = "",
        scope: str = "valid",
    ) -> dict[str, Any]:
        """Return one library page without loading the whole work into memory."""
        sources = {
            "characters": ("characters", "name COLLATE NOCASE, id", "name || ' ' || COALESCE(role, '') || ' ' || COALESCE(aliases, '')"),
            "world_rules": ("world_rules", "rule_name COLLATE NOCASE, id", "rule_name || ' ' || COALESCE(rule_content, '')"),
            "plot_threads": ("plot_threads", "content COLLATE NOCASE, id", "content || ' ' || COALESCE(status, '')"),
            "timeline": ("timeline", "id DESC", "event || ' ' || COALESCE(story_time, '') || ' ' || COALESCE(characters_involved, '')"),
            "chapter_notes": ("chapter_notes", "COALESCE(chapter_number, 0) DESC, id DESC", "content || ' ' || COALESCE(note_type, '')"),
            "historical_facts": ("historical_facts", "COALESCE(chapter_number, 0) DESC, id DESC", "COALESCE(name, '') || ' ' || COALESCE(content, '') || ' ' || COALESCE(category, '')"),
        }
        if kind not in sources:
            raise ValueError("该资料类型不支持分页读取。")
        table, order_expr, search_expr = sources[kind]
        page = max(1, int(page))
        page_size = min(100, max(1, int(page_size)))
        where = "work_id = ?"
        params: list[Any] = [work_id]
        if kind == "characters":
            if scope == "invalid":
                where += " AND TRIM(COALESCE(name, '')) = ''"
            elif scope == "auto":
                where += " AND TRIM(COALESCE(name, '')) <> '' AND role = '待补充'"
            else:
                where += " AND TRIM(COALESCE(name, '')) <> ''"
        if search.strip():
            where += f" AND (({search_expr}) LIKE ? OR CAST(id AS TEXT) LIKE ?)"
            term = f"%{search.strip()}%"
            params.extend([term, term])
        with connect(self._db_path_for_work(work_id)) as conn:
            total = int(conn.execute(f"SELECT COUNT(*) FROM {table} WHERE {where}", params).fetchone()[0])
            rows = conn.execute(
                f"SELECT * FROM {table} WHERE {where} ORDER BY {order_expr} LIMIT ? OFFSET ?",
                [*params, page_size, (page - 1) * page_size],
            ).fetchall()
        items = [dict(row) for row in rows]
        return {"items": items, "page": page, "page_size": page_size, "total": total}

    def get_library_item(self, work_id: int, kind: str, item_id: int) -> dict[str, Any] | None:
        tables = {
            "characters": "characters", "world_rules": "world_rules", "plot_threads": "plot_threads",
            "timeline": "timeline", "chapter_notes": "chapter_notes", "historical_facts": "historical_facts",
        }
        table = tables.get(kind)
        if not table:
            raise ValueError("该资料类型不支持详情读取。")
        with connect(self._db_path_for_work(work_id)) as conn:
            row = conn.execute(f"SELECT * FROM {table} WHERE work_id = ? AND id = ?", (work_id, item_id)).fetchone()
        return dict(row) if row else None

    def library_counts(self, work_id: int) -> dict[str, int]:
        tables = {
            "characters": "characters", "world_rules": "world_rules", "plot_threads": "plot_threads",
            "timeline": "timeline", "chapter_notes": "chapter_notes", "historical_facts": "historical_facts",
        }
        with connect(self._db_path_for_work(work_id)) as conn:
            counts = {
                kind: int(conn.execute(f"SELECT COUNT(*) FROM {table} WHERE work_id = ?", (work_id,)).fetchone()[0])
                for kind, table in tables.items()
            }
            counts["historical_profile"] = int(
                conn.execute("SELECT COUNT(*) FROM historical_profiles WHERE work_id = ?", (work_id,)).fetchone()[0]
            )
            counts["characters_invalid"] = int(
                conn.execute("SELECT COUNT(*) FROM characters WHERE work_id = ? AND TRIM(COALESCE(name, '')) = ''", (work_id,)).fetchone()[0]
            )
            counts["characters_auto"] = int(
                conn.execute("SELECT COUNT(*) FROM characters WHERE work_id = ? AND TRIM(COALESCE(name, '')) <> '' AND role = '待补充'", (work_id,)).fetchone()[0]
            )
            counts["characters"] -= counts["characters_invalid"]
        return counts

    def upsert_character(self, work_id: int, data: dict[str, Any]) -> int:
        timestamp = now_text()
        data = self._normalize_character_data(data)
        if not str(data.get("name") or "").strip():
            raise ValueError("人物姓名为空或不是有效姓名，无法保存。")
        character_id = int(data.get("id") or 0)
        with connect(self._db_path_for_work(work_id)) as conn:
            if character_id:
                row = conn.execute(
                    "SELECT * FROM characters WHERE id = ? AND work_id = ?",
                    (character_id, work_id),
                ).fetchone()
                if row is not None:
                    duplicate = self._find_character_row_by_identity(conn, work_id, data, exclude_id=character_id)
                    if duplicate is not None:
                        target = self._merge_character_rows(dict(duplicate), dict(row), timestamp)
                        target = self._merge_character_rows(target, data, timestamp)
                        self._save_character_update(conn, work_id, int(duplicate["id"]), target, timestamp)
                        old_name = str(row["name"] or "").strip()
                        new_name = str(target.get("name") or duplicate["name"] or "").strip()
                        self._sync_character_rename_references(
                            conn,
                            work_id=work_id,
                            character_id=int(duplicate["id"]),
                            old_name=old_name,
                            new_name=new_name,
                            timestamp=timestamp,
                        )
                        conn.execute("DELETE FROM characters WHERE id = ? AND work_id = ?", (character_id, work_id))
                        conn.commit()
                        return int(duplicate["id"])
                    old_name = str(row["name"] or "").strip()
                    new_name = str(data.get("name", "") or "").strip()
                    aliases = self._aliases_with_old_name(data.get("aliases"), old_name, new_name)
                    data["aliases"] = aliases
                    self._save_character_update(conn, work_id, character_id, data, timestamp)
                    if old_name and new_name and old_name != new_name:
                        self._sync_character_rename_references(
                            conn,
                            work_id=work_id,
                            character_id=character_id,
                            old_name=old_name,
                            new_name=new_name,
                            timestamp=timestamp,
                        )
                    conn.commit()
                    return character_id

            existing = self._find_character_row_by_identity(conn, work_id, data)
            if existing is not None:
                merged = self._merge_character_rows(dict(existing), data, timestamp)
                self._save_character_update(conn, work_id, int(existing["id"]), merged, timestamp)
                conn.commit()
                return int(existing["id"])
            cur = self._insert_character(conn, work_id, data, timestamp)
            conn.commit()
            return int(cur.lastrowid)

    def delete_character(self, work_id: int, character_id: int) -> None:
        with connect(self._db_path_for_work(work_id)) as conn:
            conn.execute("DELETE FROM characters WHERE id = ? AND work_id = ?", (character_id, work_id))
            conn.commit()

    def list_chapter_notes(
        self,
        work_id: int,
        chapter_number: int | None = None,
        *,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        query = "SELECT * FROM chapter_notes WHERE work_id = ?"
        params: list[Any] = [work_id]
        if chapter_number is not None:
            query += " AND (chapter_number = ? OR chapter_number IS NULL OR chapter_number = 0)"
            params.append(chapter_number)
        query += " ORDER BY COALESCE(chapter_number, 0), id"
        if limit is not None:
            query += " LIMIT ?"
            params.append(max(1, int(limit)))
        with connect(self._db_path_for_work(work_id)) as conn:
            rows = conn.execute(query, params).fetchall()
        return [dict(row) for row in rows]

    def upsert_chapter_note(self, work_id: int, data: dict[str, Any]) -> int:
        timestamp = now_text()
        note_id = int(data.get("id") or 0)
        chapter_number = self._optional_int(data.get("chapter_number"))
        with connect(self._db_path_for_work(work_id)) as conn:
            if note_id:
                conn.execute(
                    """
                    UPDATE chapter_notes
                    SET chapter_number = ?, note_type = ?, content = ?, updated_at = ?
                    WHERE id = ? AND work_id = ?
                    """,
                    (
                        chapter_number,
                        data.get("note_type", ""),
                        data.get("content", ""),
                        timestamp,
                        note_id,
                        work_id,
                    ),
                )
                conn.commit()
                return note_id

            cur = conn.execute(
                """
                INSERT INTO chapter_notes (
                  work_id, chapter_number, note_type, content, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    work_id,
                    chapter_number,
                    data.get("note_type", ""),
                    data.get("content", ""),
                    timestamp,
                    timestamp,
                ),
            )
            conn.commit()
            return int(cur.lastrowid)

    def delete_chapter_note(self, work_id: int, note_id: int) -> None:
        with connect(self._db_path_for_work(work_id)) as conn:
            conn.execute("DELETE FROM chapter_notes WHERE id = ? AND work_id = ?", (note_id, work_id))
            conn.commit()

    def list_world_rules(self, work_id: int) -> list[dict[str, Any]]:
        with connect(self._db_path_for_work(work_id)) as conn:
            rows = conn.execute(
                "SELECT * FROM world_rules WHERE work_id = ? ORDER BY id",
                (work_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def upsert_world_rule(self, work_id: int, data: dict[str, Any]) -> int:
        timestamp = now_text()
        rule_id = int(data.get("id") or 0)
        with connect(self._db_path_for_work(work_id)) as conn:
            if rule_id:
                conn.execute(
                    """
                    UPDATE world_rules
                    SET rule_name = ?, rule_content = ?, limitations = ?,
                        forbidden_changes = ?, updated_at = ?
                    WHERE id = ? AND work_id = ?
                    """,
                    (
                        data.get("rule_name", ""),
                        data.get("rule_content", ""),
                        data.get("limitations", ""),
                        data.get("forbidden_changes", ""),
                        timestamp,
                        rule_id,
                        work_id,
                    ),
                )
                conn.commit()
                return rule_id

            cur = conn.execute(
                """
                INSERT INTO world_rules (
                  work_id, rule_name, rule_content, limitations,
                  forbidden_changes, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    work_id,
                    data.get("rule_name", ""),
                    data.get("rule_content", ""),
                    data.get("limitations", ""),
                    data.get("forbidden_changes", ""),
                    timestamp,
                    timestamp,
                ),
            )
            conn.commit()
            return int(cur.lastrowid)

    def get_historical_profile(self, work_id: int) -> dict[str, Any]:
        with connect(self._db_path_for_work(work_id)) as conn:
            row = conn.execute(
                "SELECT * FROM historical_profiles WHERE work_id = ?",
                (work_id,),
            ).fetchone()
        result = row_to_dict(row)
        return result or {}

    def upsert_historical_profile(self, work_id: int, profile: dict[str, Any]) -> None:
        timestamp = now_text()
        profile = compact_historical_profile(profile)
        with connect(self._db_path_for_work(work_id)) as conn:
            self._upsert_historical_profile(conn, work_id, profile, timestamp)
            conn.commit()

    def list_historical_facts(self, work_id: int, limit: int = 80) -> list[dict[str, Any]]:
        with connect(self._db_path_for_work(work_id)) as conn:
            rows = conn.execute(
                """
                SELECT *
                FROM historical_facts
                WHERE work_id = ?
                ORDER BY chapter_number DESC, id DESC
                LIMIT ?
                """,
                (work_id, limit),
            ).fetchall()
        return [dict(row) for row in reversed(rows)]

    def upsert_historical_fact(self, work_id: int, data: dict[str, Any]) -> int:
        timestamp = now_text()
        fact_id = int(data.get("id") or 0)
        values = (
            self._optional_int(data.get("chapter_number")),
            data.get("category", ""),
            data.get("name", ""),
            data.get("content", ""),
            data.get("source_type", ""),
            data.get("certainty", ""),
            1 if data.get("fictionalized") in (True, 1, "1", "true", "True", "是") else 0,
            data.get("chapter_impact", ""),
            data.get("future_constraint", ""),
            timestamp,
        )
        with connect(self._db_path_for_work(work_id)) as conn:
            if fact_id:
                conn.execute(
                    """
                    UPDATE historical_facts
                    SET chapter_number = ?, category = ?, name = ?, content = ?,
                        source_type = ?, certainty = ?, fictionalized = ?,
                        chapter_impact = ?, future_constraint = ?, updated_at = ?
                    WHERE id = ? AND work_id = ?
                    """,
                    (*values, fact_id, work_id),
                )
                conn.commit()
                return fact_id

            cur = conn.execute(
                """
                INSERT INTO historical_facts (
                  work_id, chapter_number, category, name, content,
                  source_type, certainty, fictionalized, chapter_impact,
                  future_constraint, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (work_id, *values[:9], timestamp, timestamp),
            )
            conn.commit()
            return int(cur.lastrowid)

    def delete_historical_fact(self, work_id: int, fact_id: int) -> None:
        with connect(self._db_path_for_work(work_id)) as conn:
            conn.execute("DELETE FROM historical_facts WHERE id = ? AND work_id = ?", (fact_id, work_id))
            conn.commit()

    def delete_world_rule(self, work_id: int, rule_id: int) -> None:
        with connect(self._db_path_for_work(work_id)) as conn:
            conn.execute("DELETE FROM world_rules WHERE id = ? AND work_id = ?", (rule_id, work_id))
            conn.commit()

    def list_plot_threads(self, work_id: int, status: str | None = None) -> list[dict[str, Any]]:
        query = "SELECT * FROM plot_threads WHERE work_id = ?"
        params: list[Any] = [work_id]
        if status:
            query += " AND status = ?"
            params.append(status)
        query += " ORDER BY COALESCE(planned_resolve_chapter, 999999), id"
        with connect(self._db_path_for_work(work_id)) as conn:
            rows = conn.execute(query, params).fetchall()
        return [dict(row) for row in rows]

    def upsert_plot_thread(self, work_id: int, data: dict[str, Any]) -> int:
        timestamp = now_text()
        thread_id = int(data.get("id") or 0)
        values = (
            self._optional_int(data.get("first_chapter")),
            data.get("content", ""),
            data.get("status", "open") or "open",
            self._optional_int(data.get("planned_resolve_chapter")),
            self._optional_int(data.get("actual_resolve_chapter")),
            timestamp,
        )
        with connect(self._db_path_for_work(work_id)) as conn:
            if thread_id:
                conn.execute(
                    """
                    UPDATE plot_threads
                    SET first_chapter = ?, content = ?, status = ?,
                        planned_resolve_chapter = ?, actual_resolve_chapter = ?,
                        updated_at = ?
                    WHERE id = ? AND work_id = ?
                    """,
                    (*values, thread_id, work_id),
                )
                conn.commit()
                return thread_id

            cur = conn.execute(
                """
                INSERT INTO plot_threads (
                  work_id, first_chapter, content, status,
                  planned_resolve_chapter, actual_resolve_chapter,
                  created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (work_id, *values[:5], timestamp, timestamp),
            )
            conn.commit()
            return int(cur.lastrowid)

    def delete_plot_thread(self, work_id: int, thread_id: int) -> None:
        with connect(self._db_path_for_work(work_id)) as conn:
            conn.execute("DELETE FROM plot_threads WHERE id = ? AND work_id = ?", (thread_id, work_id))
            conn.commit()

    def list_timeline(self, work_id: int, limit: int | None = None) -> list[dict[str, Any]]:
        query = "SELECT * FROM timeline WHERE work_id = ? ORDER BY id DESC"
        params: list[Any] = [work_id]
        if limit:
            query += " LIMIT ?"
            params.append(limit)
        with connect(self._db_path_for_work(work_id)) as conn:
            rows = conn.execute(query, params).fetchall()
        return [dict(row) for row in rows]

    def upsert_timeline_event(self, work_id: int, data: dict[str, Any]) -> int:
        event_id = int(data.get("id") or 0)
        with connect(self._db_path_for_work(work_id)) as conn:
            if event_id:
                conn.execute(
                    """
                    UPDATE timeline
                    SET chapter_number = ?, story_time = ?, event = ?, characters_involved = ?
                    WHERE id = ? AND work_id = ?
                    """,
                    (
                        self._optional_int(data.get("chapter_number")),
                        data.get("story_time", ""),
                        data.get("event", ""),
                        data.get("characters_involved", ""),
                        event_id,
                        work_id,
                    ),
                )
                conn.commit()
                return event_id

            cur = conn.execute(
                """
                INSERT INTO timeline (
                  work_id, chapter_number, story_time, event,
                  characters_involved, created_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    work_id,
                    self._optional_int(data.get("chapter_number")),
                    data.get("story_time", ""),
                    data.get("event", ""),
                    data.get("characters_involved", ""),
                    now_text(),
                ),
            )
            conn.commit()
            return int(cur.lastrowid)

    def delete_timeline_event(self, work_id: int, event_id: int) -> None:
        with connect(self._db_path_for_work(work_id)) as conn:
            conn.execute("DELETE FROM timeline WHERE id = ? AND work_id = ?", (event_id, work_id))
            conn.commit()

    def list_sync_events(self, work_id: int, limit: int = 50) -> list[dict[str, Any]]:
        with connect(self._db_path_for_work(work_id)) as conn:
            rows = conn.execute(
                """
                SELECT *
                FROM sync_events
                WHERE work_id = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (work_id, limit),
            ).fetchall()
        return [dict(row) for row in rows]

    def get_recent_summaries(self, work_id: int, before_chapter: int, limit: int = 3) -> list[dict[str, Any]]:
        with connect(self._db_path_for_work(work_id)) as conn:
            rows = conn.execute(
                """
                SELECT chapter_number, title, summary, ending_hook, handoff
                FROM chapters
                WHERE work_id = ? AND chapter_number < ? AND summary IS NOT NULL AND summary != ''
                  AND TRIM(COALESCE(memory_json, '')) <> '' AND memory_revision = revision
                ORDER BY chapter_number DESC
                LIMIT ?
                """,
                (work_id, before_chapter, limit),
            ).fetchall()
        return [dict(row) for row in reversed(rows)]

    def get_previous_chapter_context(self, work_id: int, chapter_number: int, tail_chars: int = 1800) -> dict[str, Any] | None:
        with connect(self._db_path_for_work(work_id)) as conn:
            row = conn.execute(
                """
                SELECT chapter_number, title, final_text, draft, ending_hook, handoff, memory_json, status, updated_at
                FROM chapters
                WHERE work_id = ? AND chapter_number < ?
                  AND (
                    (COALESCE(status, '') = 'problem_draft' AND final_text IS NOT NULL AND TRIM(final_text) != '')
                    OR (
                      COALESCE(status, '') != 'problem_draft'
                      AND ((final_text IS NOT NULL AND final_text != '') OR (draft IS NOT NULL AND draft != ''))
                    )
                  )
                ORDER BY chapter_number DESC
                LIMIT 1
                """,
                (work_id, chapter_number),
            ).fetchone()
        if row is None:
            return None
        data = dict(row)
        if data.get("status") == "problem_draft":
            text = data.get("final_text") or ""
        else:
            text = data.get("final_text") or data.get("draft") or ""
        # Recover corrupted handoff transparently from memory_json if present.
        raw_handoff = str(data.get("handoff") or "")
        if "内部规则" in raw_handoff and str(data.get("memory_json") or "").strip():
            try:
                mem = json.loads(str(data["memory_json"]))
                if isinstance(mem, dict) and isinstance(mem.get("handoff"), dict):
                    data["handoff"] = json_dumps(mem["handoff"])
            except (TypeError, json.JSONDecodeError):
                pass
        data["tail"] = text[-tail_chars:]
        data.pop("final_text", None)
        data.pop("draft", None)
        data.pop("memory_json", None)
        data.pop("status", None)
        return data

    def get_recent_chapter_texts(self, work_id: int, before_chapter: int, limit: int = 5) -> list[dict[str, Any]]:
        with connect(self._db_path_for_work(work_id)) as conn:
            rows = conn.execute(
                """
                SELECT chapter_number, title,
                       final_text,
                       CASE WHEN status = 'problem_draft' THEN '' ELSE draft END AS draft
                FROM chapters
                WHERE work_id = ?
                  AND chapter_number < ?
                  AND (
                    (COALESCE(status, '') = 'problem_draft' AND final_text IS NOT NULL AND TRIM(final_text) != '')
                    OR (
                      COALESCE(status, '') != 'problem_draft'
                      AND ((final_text IS NOT NULL AND final_text != '') OR (draft IS NOT NULL AND draft != ''))
                    )
                  )
                ORDER BY chapter_number DESC
                LIMIT ?
                """,
                (work_id, before_chapter, limit),
            ).fetchall()
        return [dict(row) for row in rows]

    def save_draft(self, work_id: int, chapter_id: int, draft: str) -> None:
        draft = self.normalize_official_names(work_id, draft)
        self._update_chapter_text(work_id, chapter_id, draft=draft, status="draft")
        self.add_version(work_id, chapter_id, f"draft_ai_{now_text()}", draft)

    def save_problem_draft(self, work_id: int, chapter_id: int, draft: str) -> None:
        draft = self.normalize_official_names(work_id, draft)
        self._update_chapter_text(work_id, chapter_id, draft=draft, status="problem_draft")
        reviewed_text_hash = hashlib.sha256(str(draft or "").strip().encode("utf-8")).hexdigest()
        with connect(self._db_path_for_work(work_id)) as conn:
            conn.execute(
                """
                UPDATE reviews
                SET reviewed_text_hash = ?
                WHERE id = (
                  SELECT id FROM reviews WHERE chapter_id = ? ORDER BY id DESC LIMIT 1
                )
                """,
                (reviewed_text_hash, chapter_id),
            )
            conn.commit()
        self.add_version(work_id, chapter_id, f"problem_draft_ai_{now_text()}", draft)

    def save_final(
        self,
        work_id: int,
        chapter_id: int,
        final_text: str,
        *,
        title: str | None = None,
        ending_hook: str | None = None,
        handoff: str | None = None,
        memory_json: str | None = None,
        title_source: str | None = None,
        title_reason: str | None = None,
        title_locked: bool | None = None,
        title_status: str | None = None,
        title_quality_json: str | dict[str, Any] | None = None,
    ) -> None:
        final_text = self.normalize_official_names(work_id, final_text)
        title = self.normalize_official_names(work_id, title)
        ending_hook = self.normalize_official_names(work_id, ending_hook)
        handoff = self.normalize_official_names(work_id, handoff)
        memory_json = self.normalize_official_names(work_id, memory_json)
        title_reason = self.normalize_official_names(work_id, title_reason)
        title_quality_json = self.normalize_official_names(work_id, title_quality_json)
        fields: dict[str, Any] = {
            "final_text": final_text,
            "summary": "",
            "ending_hook": ending_hook,
            "handoff": handoff,
            "memory_json": memory_json,
            "memory_revision": None,
            "status": "final",
        }
        if title is not None:
            fields["title"] = title
        if title_source is not None:
            fields["title_source"] = str(title_source or "").strip().lower()
        if title_reason is not None:
            fields["title_reason"] = title_reason
        if title_locked is not None:
            fields["title_locked"] = int(bool(title_locked))
        if title_status is not None:
            fields["title_status"] = str(title_status or "pending").strip().lower()
        if title_quality_json is not None:
            fields["title_quality_json"] = (
                json_dumps(title_quality_json) if isinstance(title_quality_json, dict) else title_quality_json
            )
        timestamp = now_text()
        with connect(self._db_path_for_work(work_id)) as conn:
            row = conn.execute(
                "SELECT chapter_number, final_text FROM chapters WHERE id = ? AND work_id = ?",
                (chapter_id, work_id),
            ).fetchone()
            if row is not None and str(row["final_text"] or "") != str(final_text or ""):
                self._invalidate_later_memories(conn, work_id, int(row["chapter_number"]), timestamp)
                self._clear_chapter_memory_side_effects(conn, work_id, int(row["chapter_number"]), timestamp)
            updates = {key: value for key, value in fields.items() if value is not None or key == "memory_revision"}
            updates["updated_at"] = timestamp
            assignments = ", ".join(f"{key} = ?" for key in updates)
            assignments += ", revision = revision + 1"
            conn.execute(f"UPDATE chapters SET {assignments} WHERE id = ? AND work_id = ?", [*updates.values(), chapter_id, work_id])
            conn.execute(
                "INSERT INTO versions (chapter_id, version_name, content, created_at) VALUES (?, ?, ?, ?)",
                (chapter_id, f"final_{timestamp}", final_text, timestamp),
            )
            conn.commit()

    def save_final_after_manual_edit(
        self,
        work_id: int,
        chapter_id: int,
        final_text: str,
        *,
        title: str | None = None,
        ending_hook: str | None = None,
        handoff: str | None = None,
        memory_json: str | None = None,
        invalidate_memory: bool = False,
        expected_revision: int | None = None,
        title_source: str | None = None,
        title_reason: str | None = None,
        title_locked: bool | None = None,
        title_status: str | None = None,
        title_quality_json: str | dict[str, Any] | None = None,
    ) -> bool:
        final_text = self.normalize_official_names(work_id, final_text)
        title = self.normalize_official_names(work_id, title)
        ending_hook = self.normalize_official_names(work_id, ending_hook)
        handoff = self.normalize_official_names(work_id, handoff)
        memory_json = self.normalize_official_names(work_id, memory_json)
        title_reason = self.normalize_official_names(work_id, title_reason)
        title_quality_json = self.normalize_official_names(work_id, title_quality_json)
        if isinstance(title_quality_json, dict):
            title_quality_json = json_dumps(title_quality_json)
        timestamp = now_text()
        with connect(self._db_path_for_work(work_id)) as conn:
            row = conn.execute(
                """
                SELECT chapter_number, title, title_source, title_locked, title_reason, title_status, title_quality_json,
                       final_text, revision, memory_json, memory_revision
                FROM chapters
                WHERE id = ? AND work_id = ?
                """,
                (chapter_id, work_id),
            ).fetchone()
            if row is None:
                raise ValueError("章节不存在，无法保存正文。")
            current_revision = int(row["revision"] or 0)
            if expected_revision is not None and current_revision != int(expected_revision):
                raise ConflictError("该章节已被其他操作更新，请重新载入章节后再保存。")
            content_changed = str(row["final_text"] or "") != str(final_text or "")
            next_title = title if title is not None else row["title"]
            title_changed = str(next_title or "") != str(row["title"] or "")
            current_source = str(row["title_source"] or "legacy")
            current_locked = int(row["title_locked"] or 0)
            current_reason = str(row["title_reason"] or "")
            current_status = str(row["title_status"] or "provisional")
            current_quality = str(row["title_quality_json"] or "")
            if title_source is None:
                next_source = "manual" if title_changed else current_source
                next_locked = 1 if title_changed else current_locked
                next_reason = "用户手动修改章节标题。" if title_changed else current_reason
                if title_changed or current_locked or current_source.lower() == "manual":
                    next_status = "manual"
                    next_quality = "" if title_changed else current_quality
                else:
                    next_status = "pending" if content_changed else current_status
                    next_quality = "" if content_changed else current_quality
            elif current_locked and str(title_source).lower() != "manual":
                next_title = row["title"]
                next_source = current_source
                next_locked = current_locked
                next_reason = current_reason
                next_status = "manual"
                next_quality = current_quality
            else:
                next_source = str(title_source or current_source).strip().lower()
                next_locked = current_locked if title_locked is None else int(bool(title_locked))
                next_reason = current_reason if title_reason is None else str(title_reason or "")
                next_status = str(title_status or current_status).strip().lower()
                next_quality = current_quality if title_quality_json is None else str(title_quality_json or "")
            had_memory = bool(str(row["memory_json"] or "").strip())
            clear_derived_data = bool(content_changed or invalidate_memory)
            clear_memory = bool(clear_derived_data and had_memory)
            if clear_derived_data:
                self._invalidate_later_memories(conn, work_id, int(row["chapter_number"]), timestamp)
                self._clear_chapter_memory_side_effects(conn, work_id, int(row["chapter_number"]), timestamp)
                ending_hook = ""
                handoff = ""
                memory_json = ""
            next_revision = current_revision + 1
            memory_was_valid = (
                row["memory_revision"] is not None
                and int(row["memory_revision"]) == current_revision
            )
            next_memory_revision = None
            if not clear_memory and memory_was_valid and str(memory_json or row["memory_json"] or "").strip():
                next_memory_revision = next_revision
            conn.execute(
                """
                UPDATE chapters
                SET title = ?, title_source = ?, title_locked = ?, title_reason = ?, title_status = ?, title_quality_json = ?,
                    final_text = ?, ending_hook = ?, handoff = ?, memory_json = ?,
                    summary = CASE WHEN ? THEN '' ELSE summary END,
                    memory_revision = ?, status = 'final', revision = ?, updated_at = ?
                WHERE id = ? AND work_id = ? AND revision = ?
                """,
                (
                    next_title,
                    next_source,
                    next_locked,
                    next_reason,
                    next_status,
                    next_quality,
                    final_text,
                    ending_hook,
                    handoff,
                    memory_json,
                    clear_derived_data,
                    next_memory_revision,
                    next_revision,
                    timestamp,
                    chapter_id,
                    work_id,
                    current_revision,
                ),
            )
            if conn.execute("SELECT changes()").fetchone()[0] != 1:
                raise ConflictError("该章节已被其他操作更新，请重新载入章节后再保存。")
            conn.execute(
                """
                INSERT INTO versions (chapter_id, version_name, content, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (chapter_id, f"final_{timestamp}", final_text, timestamp),
            )
            conn.commit()
        return bool(clear_memory and had_memory)

    def save_title_assessment(
        self,
        work_id: int,
        chapter_id: int,
        assessment: dict[str, Any],
        *,
        title: str | None = None,
        title_reason: str = "",
        title_status: str | None = None,
        expected_revision: int | None = None,
    ) -> bool:
        """Persist title verification metadata without overriding a planned title.

        ``title`` remains optional for compatibility with older callers. The
        current workflow leaves it empty: the planner owns the title and this
        method only records whether the final text fulfilled it.
        """
        title = self.normalize_official_names(work_id, title)
        title_reason = self.normalize_official_names(work_id, title_reason)
        assessment = self.normalize_official_names(work_id, assessment)
        timestamp = now_text()
        with connect(self._db_path_for_work(work_id)) as conn:
            row = conn.execute(
                """
                SELECT title, title_source, title_locked, title_status, revision
                FROM chapters
                WHERE id = ? AND work_id = ?
                """,
                (chapter_id, work_id),
            ).fetchone()
            if row is None:
                raise ValueError("章节不存在，无法保存标题研判结果。")
            revision = int(row["revision"] or 0)
            if expected_revision is not None and revision != int(expected_revision):
                raise ValueError("正文或标题已被其他操作更新，请重新载入章节后再试。")
            if int(row["title_locked"] or 0) or str(row["title_source"] or "").lower() == "manual":
                return False
            accepted = bool(str(title or "").strip())
            assessment_status = str(assessment.get("status") or "").strip().lower()
            next_status = str(title_status or "").strip().lower()
            if next_status not in {"provisional", "pending", "final", "manual"}:
                next_status = {
                    "verified": "final",
                    "planned": "provisional",
                    "mismatch": "pending",
                    "pending": "pending",
                    "provisional": "provisional",
                    "final": "final",
                }.get(assessment_status, str(row["title_status"] or "provisional").strip().lower())
            next_reason = str(title_reason or "").strip()
            if not next_reason:
                next_reason = (
                    "正文已兑现细纲标题锚点。"
                    if next_status == "final"
                    else "标题沿用细纲阶段确定的标题，等待正文核对。"
                    if next_status == "provisional"
                    else "正文尚未兑现细纲标题锚点，保留原标题并标记待处理。"
                )
            conn.execute(
                """
                UPDATE chapters
                SET title = ?, title_source = ?, title_locked = 0, title_reason = ?,
                    title_status = ?, title_quality_json = ?,
                    memory_revision = CASE
                      WHEN memory_revision = revision THEN revision + 1
                      ELSE memory_revision
                    END,
                    revision = revision + 1, updated_at = ?
                WHERE id = ? AND work_id = ? AND revision = ?
                """,
                (
                    title if accepted else row["title"],
                    "title" if accepted else row["title_source"],
                    next_reason,
                    "final" if accepted else next_status,
                    json_dumps(assessment),
                    timestamp,
                    chapter_id,
                    work_id,
                    revision,
                ),
            )
            if conn.execute("SELECT changes()").fetchone()[0] != 1:
                raise ValueError("章节已被其他操作更新，请重新载入章节后再试。")
            conn.commit()
        return accepted

    def clear_chapter_memory(self, work_id: int, chapter_id: int) -> None:
        with connect(self._db_path_for_work(work_id)) as conn:
            row = conn.execute(
                "SELECT chapter_number FROM chapters WHERE id = ? AND work_id = ?",
                (chapter_id, work_id),
            ).fetchone()
            if row is None:
                return
            chapter_number = int(row["chapter_number"])
            self._invalidate_later_memories(conn, work_id, chapter_number, now_text())
            self._clear_chapter_memory_side_effects(conn, work_id, chapter_number, now_text())
            conn.execute(
                """
                UPDATE chapters
                SET summary = '', ending_hook = '', handoff = '', memory_json = '', memory_revision = NULL,
                    status = 'final', updated_at = ?
                WHERE id = ? AND work_id = ?
                """,
                (now_text(), chapter_id, work_id),
            )
            conn.commit()

    def save_review(
        self,
        work_id: int,
        chapter_id: int,
        review: dict[str, Any],
        *,
        reviewed_text: str | None = None,
        expected_revision: int | None = None,
        expected_text_hash: str = "",
    ) -> int:
        review = normalize_review(self.normalize_official_names(work_id, review))
        timestamp = now_text()
        with connect(self._db_path_for_work(work_id)) as conn:
            chapter = conn.execute(
                "SELECT draft, final_text, status, revision FROM chapters WHERE id = ? AND work_id = ?",
                (chapter_id, work_id),
            ).fetchone()
            current_text = ""
            if chapter is not None:
                if str(chapter["status"] or "") in {"draft", "problem_draft"}:
                    current_text = str(chapter["draft"] or "").strip()
                else:
                    current_text = str(chapter["final_text"] or "").strip() or str(chapter["draft"] or "").strip()
            current_text_hash = hashlib.sha256(current_text.encode("utf-8")).hexdigest() if current_text else ""
            if expected_revision is not None and (
                chapter is None or int(chapter["revision"] or 0) != int(expected_revision)
            ):
                return 0
            if expected_text_hash and current_text_hash != expected_text_hash:
                return 0
            source_text = current_text if reviewed_text is None else str(reviewed_text or "").strip()
            reviewed_text_hash = hashlib.sha256(source_text.encode("utf-8")).hexdigest() if source_text else ""
            cur = conn.execute(
                """
                INSERT INTO reviews (
                  chapter_id, continuity_score, character_score, emotion_score,
                  rhythm_score, foreshadow_score, payoff_score, hook_score,
                  historical_score, repeat_risk, scene_coverage, problems, suggestions, template_hits,
                  risk_flags, revision_plan, revision_check, reviewed_text_hash, review_source,
                  program_quality_json, title_decision_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    chapter_id,
                    int(review.get("continuity_score") or 0),
                    int(review.get("character_score") or 0),
                    int(review.get("emotion_score") or 0),
                    int(review.get("rhythm_score") or 0),
                    int(review.get("foreshadow_score") or 0),
                    int(review.get("payoff_score") or 0),
                    int(review.get("hook_score") or 0),
                    int(review.get("historical_score") or 0),
                    json_dumps(review.get("repeat_risk", [])),
                    json_dumps(review.get("scene_coverage", [])),
                    json_dumps(review.get("problems", [])),
                    json_dumps(review.get("suggestions", [])),
                    json_dumps(review.get("template_hits", [])),
                    json_dumps(review.get("risk_flags", [])),
                    json_dumps(review.get("revision_plan", [])),
                    json_dumps(review.get("revision_check", {})),
                    reviewed_text_hash,
                    str(review.get("review_source") or "unknown"),
                    json_dumps(review.get("program_quality", {})),
                    json_dumps(review.get("title_decision", {})),
                    timestamp,
                ),
            )
            conn.commit()
            return int(cur.lastrowid)

    def get_latest_review(self, work_id: int, chapter_id: int) -> dict[str, Any] | None:
        with connect(self._db_path_for_work(work_id)) as conn:
            row = conn.execute(
                """
                SELECT * FROM reviews
                WHERE chapter_id = ?
                ORDER BY id DESC
                LIMIT 1
                """,
                (chapter_id,),
            ).fetchone()
        if row is None:
            return None
        return self._decode_review_row(row)

    @staticmethod
    def _decode_review_row(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
        review = dict(row)
        for key, fallback in [
            ("repeat_risk", []),
            ("scene_coverage", []),
            ("problems", []),
            ("suggestions", []),
            ("template_hits", []),
            ("risk_flags", []),
            ("revision_plan", []),
            ("revision_check", {}),
            ("program_quality_json", {}),
            ("title_decision_json", {}),
        ]:
            try:
                parsed = json.loads(str(review.get(key) or ""))
            except (TypeError, json.JSONDecodeError):
                parsed = fallback
            review[key] = parsed if isinstance(parsed, type(fallback)) else fallback
        if not isinstance(review.get("title_decision"), dict):
            review["title_decision"] = review.get("title_decision_json") or {}
        review["program_quality"] = review.get("program_quality_json") or {}
        return normalize_review(review)

    def update_review_check(self, work_id: int, review_id: int, revision_check: dict[str, Any]) -> bool:
        with connect(self._db_path_for_work(work_id)) as conn:
            cur = conn.execute(
                """
                UPDATE reviews
                SET revision_check = ?
                WHERE id = ?
                  AND chapter_id IN (SELECT id FROM chapters WHERE work_id = ?)
                """,
                (json_dumps(revision_check), review_id, work_id),
            )
            conn.commit()
            return cur.rowcount == 1

    def get_review_for_current_text(self, work_id: int, chapter_id: int) -> dict[str, Any] | None:
        with connect(self._db_path_for_work(work_id)) as conn:
            chapter = conn.execute(
                "SELECT draft, final_text, status, updated_at FROM chapters WHERE id = ? AND work_id = ?",
                (chapter_id, work_id),
            ).fetchone()
        if chapter is None:
            return None
        if str(chapter["status"] or "") in {"draft", "problem_draft"}:
            current_text = str(chapter["draft"] or "").strip()
        else:
            current_text = str(chapter["final_text"] or "").strip() or str(chapter["draft"] or "").strip()
        if not current_text:
            return None
        current_hash = hashlib.sha256(current_text.encode("utf-8")).hexdigest()
        matched_row = None
        with connect(self._db_path_for_work(work_id)) as conn:
            matched_row = conn.execute(
                """
                SELECT * FROM reviews
                WHERE chapter_id = ? AND reviewed_text_hash = ?
                ORDER BY id DESC
                LIMIT 1
                """,
                (chapter_id, current_hash),
            ).fetchone()
        if matched_row is not None:
            review = self._decode_review_row(matched_row)
            review["reviewed_text_hash"] = current_hash
            return review
        review = self.get_latest_review(work_id, chapter_id)
        if not review:
            return None
        reviewed_hash = str(review.get("reviewed_text_hash") or "").strip()
        if not reviewed_hash:
            # Older reviews predate version hashes; only trust one newer than the current chapter save.
            if str(review.get("created_at") or "") < str(chapter["updated_at"] or ""):
                return None
            review["reviewed_text_hash"] = current_hash
        elif current_hash != reviewed_hash:
            # Older generation runs saved the review immediately before promoting the revised
            # text to a problem draft. Repair only that narrow, same-run timestamp window.
            try:
                review_time = datetime.fromisoformat(str(review.get("created_at") or ""))
                chapter_time = datetime.fromisoformat(str(chapter["updated_at"] or ""))
                same_problem_run = (
                    str(chapter["status"] or "") == "problem_draft"
                    and 0 <= (chapter_time - review_time).total_seconds() <= 10
                )
            except ValueError:
                same_problem_run = False
            if not same_problem_run:
                return None
            review["reviewed_text_hash"] = current_hash
        return review

    def add_version(self, work_id: int, chapter_id: int, version_name: str, content: str) -> int:
        with connect(self._db_path_for_work(work_id)) as conn:
            candidate_number: int | None = None
            if _is_candidate_version_name(version_name):
                # Serialize the counter allocation so concurrent revision tasks
                # cannot receive the same chapter-local number.
                conn.execute("BEGIN IMMEDIATE")
                current = conn.execute(
                    "SELECT COALESCE(MAX(candidate_number), 0) FROM versions WHERE chapter_id = ?",
                    (chapter_id,),
                ).fetchone()
                candidate_number = int(current[0] or 0) + 1
            cur = conn.execute(
                """
                INSERT INTO versions (chapter_id, version_name, content, candidate_number, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (chapter_id, version_name, content, candidate_number, now_text()),
            )
            conn.commit()
            return int(cur.lastrowid)

    def list_chapter_candidates(self, work_id: int, chapter_id: int, limit: int = 10) -> list[dict[str, Any]]:
        with connect(self._db_path_for_work(work_id)) as conn:
            rows = conn.execute(
                """
                SELECT id, chapter_id, version_name, content, candidate_number, created_at
                FROM versions
                WHERE chapter_id = ?
                  AND (
                    version_name IN (
                      'web_user_instruction_rejected_style',
                      'web_user_instruction_candidate_style',
                      'web_user_instruction_first_pass'
                    )
                    OR version_name LIKE 'reviser_rejected_style_%'
                    OR version_name LIKE 'reviser_rejected_repeat_%'
                  )
                ORDER BY candidate_number DESC, id DESC
                LIMIT ?
                """,
                (chapter_id, max(1, int(limit))),
            ).fetchall()
        latest_number = max((int(row["candidate_number"] or 0) for row in rows), default=0)
        result: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            item["candidate_source"] = _candidate_source(str(item.get("version_name") or ""))
            item["is_latest"] = bool(latest_number and int(item.get("candidate_number") or 0) == latest_number)
            result.append(item)
        return result

    def delete_chapter_candidate(self, work_id: int, chapter_id: int, version_id: int) -> bool:
        with connect(self._db_path_for_work(work_id)) as conn:
            cur = conn.execute(
                """
                DELETE FROM versions
                WHERE id = ? AND chapter_id = ?
                  AND (
                    version_name IN (
                      'web_user_instruction_rejected_style',
                      'web_user_instruction_candidate_style',
                      'web_user_instruction_first_pass'
                    )
                    OR version_name LIKE 'reviser_rejected_style_%'
                    OR version_name LIKE 'reviser_rejected_repeat_%'
                  )
                """,
                (version_id, chapter_id),
            )
            conn.commit()
            return bool(cur.rowcount)

    def apply_memory_card(
        self,
        *,
        work_id: int,
        chapter_id: int,
        chapter_number: int,
        memory: dict[str, Any],
        title: str | None = None,
        expected_revision: int | None = None,
        expected_text_hash: str = "",
        expected_context_hash: str = "",
        prune_intermediate: bool = False,
        title_source: str | None = None,
        title_reason: str | None = None,
    ) -> None:
        memory = self.normalize_official_names(work_id, memory)
        title = self.normalize_official_names(work_id, title)
        title_reason = self.normalize_official_names(work_id, title_reason)
        if not isinstance(memory, dict):
            raise ValueError("记忆卡格式错误：必须是 JSON 对象")
        timestamp = now_text()
        handoff = memory.get("handoff", {})
        handoff_text = json_dumps(handoff)
        with connect(self._db_path_for_work(work_id)) as conn:
            conn.execute("BEGIN IMMEDIATE")
            if expected_context_hash and self._memory_context_hash(conn, work_id, chapter_number) != expected_context_hash:
                raise ConflictError("记忆生成期间前文或设定已更新，请重新生成记忆。")
            chapter = conn.execute(
                """
                SELECT chapter_number, title, title_source, title_locked, title_reason,
                       final_text, revision
                FROM chapters
                WHERE id = ? AND work_id = ?
                """,
                (chapter_id, work_id),
            ).fetchone()
            if chapter is None:
                raise ValueError("章节不存在，无法保存记忆。")
            current_revision = int(chapter["revision"] or 0)
            current_text = str(chapter["final_text"] or "")
            if int(chapter["chapter_number"] or 0) != int(chapter_number):
                raise ValueError("章节编号已经变化，请重新载入后再生成记忆。")
            if expected_revision is not None and current_revision != int(expected_revision):
                raise ValueError("正文在记忆生成期间已经更新，本次记忆未入库，请重新生成。")
            if expected_text_hash:
                current_hash = hashlib.sha256(current_text.strip().encode("utf-8")).hexdigest()
                if current_hash != expected_text_hash:
                    raise ValueError("正文在记忆生成期间已经变化，本次记忆未入库，请重新生成。")

            self._invalidate_later_memories(conn, work_id, chapter_number, timestamp)
            self._clear_chapter_memory_side_effects(conn, work_id, chapter_number, timestamp)
            can_update_title = bool(
                str(title or "").strip()
                and str(title_source or "").strip().lower() == "memory"
                and not int(chapter["title_locked"] or 0)
                and str(chapter["title_source"] or "legacy").strip().lower() == "planner"
            )
            saved_title = title if can_update_title else chapter["title"]
            saved_title_source = "memory" if can_update_title else chapter["title_source"]
            saved_title_reason = (
                str(title_reason or "") if can_update_title else str(chapter["title_reason"] or "")
            )
            cur = conn.execute(
                """
                UPDATE chapters
                SET title = ?, title_source = ?, title_reason = ?,
                    summary = ?, ending_hook = ?, handoff = ?, memory_json = ?,
                    memory_revision = revision, status = 'memory', updated_at = ?
                WHERE id = ? AND work_id = ? AND revision = ?
                """,
                (
                    _memory_text(saved_title),
                    _memory_text(saved_title_source),
                    _memory_text(saved_title_reason),
                    _memory_text(memory.get("summary")),
                    _memory_text(memory.get("ending_hook")),
                    handoff_text,
                    json_dumps(memory),
                    timestamp,
                    chapter_id,
                    work_id,
                    current_revision,
                ),
            )
            if cur.rowcount != 1:
                raise ValueError("正文在记忆写入前已经更新，本次记忆未入库，请重新生成。")

            for item in as_list(memory.get("character_state_updates")):
                if not isinstance(item, dict):
                    continue
                name = normalize_character_name(item.get("name"))
                if not name:
                    continue
                row = self._find_character_row_by_identity(conn, work_id, {"name": name})
                if row is None:
                    continue
                current = dict(row)
                old_values = {
                    key: current.get(key, "")
                    for key in [
                        "current_goal",
                        "current_fear",
                        "current_state",
                        "relationship_stage",
                        "secret_exposure",
                        "arc_stage",
                        "arc_notes",
                        "last_changed_chapter",
                    ]
                }
                new_values = {
                    "current_goal": _memory_text(item.get("current_goal")) or current.get("current_goal", ""),
                    "current_fear": _memory_text(item.get("current_fear")) or current.get("current_fear", ""),
                    "current_state": _memory_text(item.get("current_state")) or current.get("current_state", ""),
                    "relationship_stage": _memory_text(item.get("relationship_stage")) or current.get("relationship_stage", ""),
                    "secret_exposure": _memory_text(item.get("secret_exposure")) or current.get("secret_exposure", ""),
                    "arc_stage": _memory_text(item.get("arc_stage")) or current.get("arc_stage", ""),
                    "arc_notes": _memory_text(item.get("arc_notes")) or current.get("arc_notes", ""),
                    "last_changed_chapter": chapter_number,
                }
                conn.execute(
                    """
                    UPDATE characters
                    SET current_goal = ?, current_fear = ?, current_state = ?,
                        relationship_stage = ?, secret_exposure = ?, arc_stage = ?,
                        arc_notes = ?, last_changed_chapter = ?, updated_at = ?
                    WHERE id = ? AND work_id = ?
                    """,
                    (
                        new_values["current_goal"],
                        new_values["current_fear"],
                        new_values["current_state"],
                        new_values["relationship_stage"],
                        new_values["secret_exposure"],
                        new_values["arc_stage"],
                        new_values["arc_notes"],
                        new_values["last_changed_chapter"],
                        timestamp,
                        current["id"],
                        work_id,
                    ),
                )
                self._insert_sync_event(
                    conn,
                    work_id=work_id,
                    chapter_id=chapter_id,
                    chapter_number=chapter_number,
                    source="memory_card",
                    target_type="character",
                    target_id=int(current["id"]),
                    target_name=str(current.get("name") or item.get("name") or "")[:80],
                    action="update_character_state",
                    details={"old_values": old_values, "new_values": new_values},
                    timestamp=timestamp,
                )

            for item in as_list(memory.get("new_foreshadows")):
                if not isinstance(item, dict):
                    continue
                content = _memory_text(item.get("content"))
                if not content:
                    continue
                normalized_content = self._compact_text(content)
                existing = conn.execute(
                    "SELECT content FROM plot_threads WHERE work_id = ?",
                    (work_id,),
                ).fetchall()
                if any(self._compact_text(row["content"]) == normalized_content for row in existing):
                    continue
                cur = conn.execute(
                    """
                    INSERT INTO plot_threads (
                      work_id, first_chapter, content, status,
                      planned_resolve_chapter, created_at, updated_at
                    ) VALUES (?, ?, ?, 'open', ?, ?, ?)
                    """,
                    (
                        work_id,
                        chapter_number,
                        content,
                        self._optional_int(item.get("planned_resolve_chapter")),
                        timestamp,
                        timestamp,
                    ),
                )
                self._insert_sync_event(
                    conn,
                    work_id=work_id,
                    chapter_id=chapter_id,
                    chapter_number=chapter_number,
                    source="memory_card",
                    target_type="plot_thread",
                    target_id=int(cur.lastrowid),
                    target_name=content[:80],
                    action="create_foreshadow",
                    details=item,
                    timestamp=timestamp,
                )

            for item in as_list(memory.get("resolved_foreshadows")):
                if not isinstance(item, dict):
                    continue
                content = _memory_text(item.get("content"))
                if not content:
                    continue
                self._resolve_plot_thread(
                    conn,
                    work_id=work_id,
                    chapter_id=chapter_id,
                    chapter_number=chapter_number,
                    content=content,
                    actual_chapter=self._optional_int(item.get("actual_resolve_chapter")) or chapter_number,
                    timestamp=timestamp,
                )

            for event in as_list(memory.get("timeline_events")):
                if not isinstance(event, dict):
                    continue
                event_text = _memory_text(event.get("event"))
                if not event_text:
                    continue
                normalized_event = self._compact_text(event_text)
                existing = conn.execute(
                    "SELECT event FROM timeline WHERE work_id = ? AND chapter_number = ?",
                    (work_id, chapter_number),
                ).fetchall()
                if any(self._compact_text(row["event"]) == normalized_event for row in existing):
                    continue
                cur = conn.execute(
                    """
                    INSERT INTO timeline (
                      work_id, chapter_number, story_time, event,
                      characters_involved, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        work_id,
                        chapter_number,
                        _memory_text(event.get("story_time")),
                        event_text,
                        _memory_text(event.get("characters_involved")),
                        timestamp,
                    ),
                )
                self._insert_sync_event(
                    conn,
                    work_id=work_id,
                    chapter_id=chapter_id,
                    chapter_number=chapter_number,
                    source="memory_card",
                    target_type="timeline",
                    target_id=int(cur.lastrowid),
                    target_name=event_text[:80],
                    action="create_timeline_event",
                    details=event,
                    timestamp=timestamp,
                )

            for item in as_list(memory.get("historical_updates")):
                if not isinstance(item, dict):
                    continue
                content = _memory_text(item.get("content"))
                if not content:
                    continue
                normalized_content = self._compact_text(content)
                existing = conn.execute(
                    "SELECT content FROM historical_facts WHERE work_id = ?",
                    (work_id,),
                ).fetchall()
                if any(self._compact_text(row["content"]) == normalized_content for row in existing):
                    continue
                cur = conn.execute(
                    """
                    INSERT INTO historical_facts (
                      work_id, chapter_number, category, name, content,
                      source_type, certainty, fictionalized, chapter_impact,
                      future_constraint, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        work_id,
                        chapter_number,
                        _memory_text(item.get("category")),
                        _memory_text(item.get("name")),
                        content,
                        _memory_text(item.get("source_type")) or "memory_card",
                        _memory_text(item.get("certainty")),
                        1 if item.get("fictionalized") in (True, 1, "1", "true", "True", "是") else 0,
                        _memory_text(item.get("chapter_impact")),
                        _memory_text(item.get("future_constraint")),
                        timestamp,
                        timestamp,
                    ),
                )
                self._insert_sync_event(
                    conn,
                    work_id=work_id,
                    chapter_id=chapter_id,
                    chapter_number=chapter_number,
                    source="memory_card",
                    target_type="historical_fact",
                    target_id=int(cur.lastrowid),
                    target_name=content[:80],
                    action="create_historical_fact",
                    details=item,
                    timestamp=timestamp,
                )

            if prune_intermediate:
                conn.execute(
                    "UPDATE chapters SET draft = '' WHERE id = ? AND work_id = ?",
                    (chapter_id, work_id),
                )
                conn.execute("DELETE FROM reviews WHERE chapter_id = ?", (chapter_id,))
                conn.execute("DELETE FROM versions WHERE chapter_id = ?", (chapter_id,))
                conn.execute(
                    """
                    UPDATE agent_runs
                    SET input_preview = '', output = ''
                    WHERE chapter_id = ?
                    """,
                    (chapter_id,),
                )
                conn.execute(
                    """
                    UPDATE task_runs
                    SET input_json = '', output_preview = ''
                    WHERE chapter_id = ? AND kind IN ('chapter', 'revise')
                    """,
                    (chapter_id,),
                )

            conn.commit()

    def memory_context_hash(self, work_id: int, chapter_number: int) -> str:
        with connect(self._db_path_for_work(work_id)) as conn:
            return self._memory_context_hash(conn, work_id, chapter_number)

    @staticmethod
    def _memory_context_hash(conn: sqlite3.Connection, work_id: int, before: int) -> str:
        work = conn.execute("SELECT updated_at FROM works WHERE id=?", (work_id,)).fetchone()
        chapters = conn.execute(
            "SELECT id, revision, memory_revision, updated_at FROM chapters WHERE work_id=? AND chapter_number<? ORDER BY chapter_number",
            (work_id, before)).fetchall()
        source = {"work": tuple(work) if work else [], "chapters": [tuple(row) for row in chapters]}
        return hashlib.sha256(json_dumps(source).encode("utf-8")).hexdigest()

    def official_name_map(self, work_id: int) -> dict[str, str]:
        return aliases_to_official_map(self.list_characters(work_id))

    def normalize_official_names(self, work_id: int, value: Any) -> Any:
        return normalize_names(value, self.official_name_map(work_id), strip_aliases=False)

    def chapters_for_export(self, work_id: int) -> list[dict[str, Any]]:
        with connect(self._db_path_for_work(work_id)) as conn:
            rows = conn.execute(
                """
                SELECT chapter_number, title,
                       final_text,
                       CASE WHEN status = 'problem_draft' THEN '' ELSE draft END AS draft
                FROM chapters
                WHERE work_id = ?
                ORDER BY chapter_number
                """,
                (work_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def log_agent_run(
        self,
        *,
        work_id: int | None,
        chapter_id: int | None,
        agent_name: str,
        model: str,
        prompt_name: str,
        input_preview: str,
        output: str,
        status: str = "ok",
        error: str = "",
        input_chars: int = 0,
        output_chars: int = 0,
        estimated_input_tokens: int = 0,
        estimated_output_tokens: int = 0,
        estimated_total_tokens: int = 0,
        elapsed_seconds: float = 0,
        finish_reason: str = "",
    ) -> int:
        if work_id is None:
            return 0
        input_chars = int(input_chars or len(input_preview or ""))
        output_chars = int(output_chars or len(output or ""))
        estimated_input_tokens = int(estimated_input_tokens or _estimate_tokens_from_chars(input_chars))
        estimated_output_tokens = int(estimated_output_tokens or _estimate_tokens_from_chars(output_chars))
        estimated_total_tokens = int(estimated_total_tokens or estimated_input_tokens + estimated_output_tokens)
        with connect(self._db_path_for_work(work_id)) as conn:
            cur = conn.execute(
                """
                INSERT INTO agent_runs (
                  work_id, chapter_id, agent_name, model, prompt_name,
                  input_preview, output, input_chars, output_chars,
                  estimated_input_tokens, estimated_output_tokens, estimated_total_tokens,
                  elapsed_seconds, finish_reason, status, error, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    work_id,
                    chapter_id,
                    agent_name,
                    model,
                    prompt_name,
                    input_preview[:2000],
                    output,
                    input_chars,
                    output_chars,
                    estimated_input_tokens,
                    estimated_output_tokens,
                    estimated_total_tokens,
                    float(elapsed_seconds or 0),
                    str(finish_reason or "")[:80],
                    status,
                    error,
                    now_text(),
                ),
            )
            conn.commit()
            return int(cur.lastrowid)

    def list_agent_runs(self, work_id: int, limit: int = 100) -> list[dict[str, Any]]:
        self.init()
        with connect(self._db_path_for_work(work_id)) as conn:
            rows = conn.execute(
                """
                SELECT
                  agent_runs.id, agent_runs.work_id, agent_runs.chapter_id,
                  agent_runs.agent_name, agent_runs.model, agent_runs.prompt_name,
                  agent_runs.status, agent_runs.error, agent_runs.created_at,
                  agent_runs.input_chars, agent_runs.output_chars,
                  agent_runs.estimated_input_tokens, agent_runs.estimated_output_tokens,
                  agent_runs.estimated_total_tokens, agent_runs.elapsed_seconds,
                  chapters.chapter_number AS chapter_number
                FROM agent_runs
                LEFT JOIN chapters ON chapters.id = agent_runs.chapter_id
                WHERE agent_runs.work_id = ?
                ORDER BY agent_runs.id DESC
                LIMIT ?
                """,
                (work_id, max(1, int(limit))),
            ).fetchall()
        return [dict(row) for row in rows]

    def log_task_run(
        self,
        *,
        task_id: str,
        work_id: int | None,
        chapter_id: int | None = None,
        kind: str = "",
        title: str = "",
        status: str = "running",
        stage: str = "",
        input_json: str = "",
        output_preview: str = "",
        error: str = "",
        finished_at: str = "",
    ) -> None:
        if not task_id or work_id is None:
            return
        timestamp = now_text()
        with connect(self._db_path_for_work(work_id)) as conn:
            conn.execute(
                """
                INSERT INTO task_runs (
                  id, work_id, chapter_id, kind, title, status, stage,
                  input_json, output_preview, error, created_at, updated_at, finished_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                  chapter_id = COALESCE(excluded.chapter_id, task_runs.chapter_id),
                  kind = COALESCE(NULLIF(excluded.kind, ''), task_runs.kind),
                  title = COALESCE(NULLIF(excluded.title, ''), task_runs.title),
                  status = excluded.status,
                  stage = COALESCE(NULLIF(excluded.stage, ''), task_runs.stage),
                  input_json = COALESCE(NULLIF(excluded.input_json, ''), task_runs.input_json),
                  output_preview = COALESCE(NULLIF(excluded.output_preview, ''), task_runs.output_preview),
                  error = excluded.error,
                  updated_at = excluded.updated_at,
                  finished_at = COALESCE(NULLIF(excluded.finished_at, ''), task_runs.finished_at)
                """,
                (
                    task_id,
                    work_id,
                    chapter_id,
                    kind,
                    title,
                    status,
                    stage,
                    input_json[:4000],
                    output_preview[:2000],
                    error[:1000],
                    timestamp,
                    timestamp,
                    finished_at,
                ),
            )
            conn.commit()

    def list_task_runs(self, work_id: int, *, limit: int = 120) -> list[dict[str, Any]]:
        with connect(self._db_path_for_work(work_id)) as conn:
            rows = conn.execute(
                """
                SELECT *
                FROM task_runs
                WHERE work_id = ?
                ORDER BY updated_at DESC, created_at DESC
                LIMIT ?
                """,
                (work_id, max(1, int(limit))),
            ).fetchall()
        now = datetime.now()
        result = []
        for row in rows:
            item = dict(row)
            if item.get("status") in {"running", "cancelling"}:
                end_time = ""
            else:
                end_time = item.get("finished_at") or item.get("updated_at") or ""
            item["duration_seconds"] = _duration_seconds(item.get("created_at"), end_time, now=now)
            result.append(item)
        return result

    def list_run_records(
        self,
        work_id: int,
        *,
        page: int = 1,
        page_size: int = 40,
        kind: str = "all",
        chapter_number: int | None = None,
    ) -> dict[str, Any]:
        page = max(1, int(page))
        page_size = min(100, max(1, int(page_size)))
        union_sql = """
            SELECT 'task' AS record_type, CAST(task_runs.id AS TEXT) AS id,
                   task_runs.chapter_id, chapters.chapter_number, task_runs.kind,
                   task_runs.title, task_runs.status, task_runs.stage,
                   '' AS agent_name, '' AS model, '' AS prompt_name,
                   task_runs.output_preview, task_runs.error, task_runs.created_at,
                   task_runs.updated_at, task_runs.finished_at,
                   0 AS estimated_input_tokens, 0 AS estimated_output_tokens,
                   0 AS estimated_total_tokens, 0 AS elapsed_seconds,
                   '' AS finish_reason, 0 AS input_chars, 0 AS output_chars
            FROM task_runs
            LEFT JOIN chapters ON chapters.id = task_runs.chapter_id
            WHERE task_runs.work_id = ?
            UNION ALL
            SELECT 'agent' AS record_type, CAST(agent_runs.id AS TEXT) AS id,
                   agent_runs.chapter_id, chapters.chapter_number, agent_runs.agent_name AS kind,
                   agent_runs.agent_name AS title, agent_runs.status, '' AS stage,
                   agent_runs.agent_name, agent_runs.model, agent_runs.prompt_name,
                   '' AS output_preview, agent_runs.error, agent_runs.created_at,
                   agent_runs.created_at AS updated_at, '' AS finished_at,
                   agent_runs.estimated_input_tokens, agent_runs.estimated_output_tokens,
                   agent_runs.estimated_total_tokens, agent_runs.elapsed_seconds,
                   agent_runs.finish_reason, agent_runs.input_chars, agent_runs.output_chars
            FROM agent_runs
            LEFT JOIN chapters ON chapters.id = agent_runs.chapter_id
            WHERE agent_runs.work_id = ?
        """
        where = []
        params: list[Any] = [work_id, work_id]
        if kind == "failed":
            where.append("status IN ('failed', 'error', 'interrupted')")
        elif kind not in {"", "all"}:
            where.append("kind = ?")
            params.append(kind)
        if chapter_number is not None:
            where.append("chapter_number = ?")
            params.append(int(chapter_number))
        filtered = f"SELECT * FROM ({union_sql})"
        if where:
            filtered += " WHERE " + " AND ".join(where)
        with connect(self._db_path_for_work(work_id)) as conn:
            total = int(conn.execute(f"SELECT COUNT(*) FROM ({filtered})", params).fetchone()[0])
            rows = conn.execute(
                filtered + " ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
                [*params, page_size, (page - 1) * page_size],
            ).fetchall()
        now = datetime.now()
        items = []
        for row in rows:
            item = dict(row)
            if item.get("record_type") == "task":
                end_time = "" if item.get("status") in {"running", "cancelling"} else (
                    item.get("finished_at") or item.get("updated_at") or ""
                )
                item["elapsed_seconds"] = _duration_seconds(item.get("created_at"), end_time, now=now)
            items.append(item)
        return {
            "items": items,
            "page": page,
            "page_size": page_size,
            "total": total,
        }

    def get_run_record(self, work_id: int, kind: str, record_id: str) -> dict[str, Any]:
        table = {"agent": "agent_runs", "task": "task_runs"}.get(kind)
        if table is None:
            raise ValueError("不支持的记录类型。")
        with connect(self._db_path_for_work(work_id)) as conn:
            row = conn.execute(f"SELECT * FROM {table} WHERE work_id=? AND id=?", (work_id, record_id)).fetchone()
        if row is None:
            raise ValueError("运行记录不存在。")
        return {**dict(row), "record_type": kind}

    def interrupt_unfinished_task_runs(self, work_id: int) -> int:
        timestamp = now_text()
        with connect(self._db_path_for_work(work_id)) as conn:
            cur = conn.execute(
                """
                UPDATE task_runs
                SET status = 'interrupted',
                    error = CASE
                      WHEN COALESCE(TRIM(error), '') = '' THEN '程序上次退出时任务尚未正常结束。'
                      ELSE error
                    END,
                    updated_at = ?, finished_at = ?
                WHERE status IN ('running', 'cancelling')
                  AND COALESCE(TRIM(finished_at), '') = ''
                """,
                (timestamp, timestamp),
            )
            conn.commit()
            return int(cur.rowcount or 0)

    def work_dir(self, work_id: int) -> Path:
        return self._work_dir_from_record(self._work_record(work_id))

    def export_dir(self, work_id: int) -> Path:
        return self.work_dir(work_id) / "exports"

    def _init_index_db(self) -> None:
        with self._connect_index() as conn:
            conn.executescript(INDEX_SCHEMA)
            conn.commit()

    def _connect_index(self) -> sqlite3.Connection:
        return connect(self.index_path)

    def _migrate_legacy_db_if_needed(self) -> None:
        if not self.legacy_db_path.exists():
            return
        with self._connect_index() as conn:
            count = conn.execute("SELECT COUNT(*) FROM work_index").fetchone()[0]
        if count:
            return

        try:
            with connect(self.legacy_db_path) as old_conn:
                old_works = old_conn.execute("SELECT * FROM works ORDER BY id").fetchall()
                if not old_works:
                    return
                for old_work in old_works:
                    self._migrate_one_legacy_work(old_conn, dict(old_work))
        except sqlite3.DatabaseError:
            return

    def _migrate_one_legacy_work(self, old_conn: sqlite3.Connection, old_work: dict[str, Any]) -> None:
        work_id = int(old_work["id"])
        title = old_work.get("title") or "未命名文章"
        folder_name = self._unique_folder_name(work_id, title)
        work_dir = self.works_dir / folder_name
        db_path = work_dir / "work.db"
        work_dir.mkdir(parents=True, exist_ok=True)
        init_db(db_path)

        chapter_rows = old_conn.execute("SELECT id FROM chapters WHERE work_id = ?", (work_id,)).fetchall()
        chapter_ids = [int(row["id"]) for row in chapter_rows]

        with connect(db_path) as new_conn:
            self._copy_rows(old_conn, new_conn, "works", "SELECT * FROM works WHERE id = ?", (work_id,))
            for table in [
                "characters",
                "world_rules",
                "historical_profiles",
                "historical_facts",
                "chapters",
                "plot_threads",
                "timeline",
                "chapter_notes",
                "agent_runs",
            ]:
                self._copy_rows(old_conn, new_conn, table, f"SELECT * FROM {table} WHERE work_id = ?", (work_id,))
            if chapter_ids:
                placeholders = ",".join("?" for _ in chapter_ids)
                self._copy_rows(
                    old_conn,
                    new_conn,
                    "reviews",
                    f"SELECT * FROM reviews WHERE chapter_id IN ({placeholders})",
                    tuple(chapter_ids),
                )
                self._copy_rows(
                    old_conn,
                    new_conn,
                    "versions",
                    f"SELECT * FROM versions WHERE chapter_id IN ({placeholders})",
                    tuple(chapter_ids),
                )
            new_conn.commit()

        created_at = old_work.get("created_at") or now_text()
        updated_at = old_work.get("updated_at") or created_at
        with self._connect_index() as conn:
            conn.execute(
                """
                INSERT INTO work_index (id, title, folder_name, db_path, status, created_at, updated_at)
                VALUES (?, ?, ?, ?, 'active', ?, ?)
                """,
                (work_id, title, folder_name, self._relative_path(db_path), created_at, updated_at),
            )
            conn.commit()

    @staticmethod
    def _copy_rows(
        old_conn: sqlite3.Connection,
        new_conn: sqlite3.Connection,
        table: str,
        query: str,
        params: tuple[Any, ...],
    ) -> None:
        try:
            rows = old_conn.execute(query, params).fetchall()
        except sqlite3.OperationalError:
            return
        if not rows:
            return
        columns = [row["name"] for row in old_conn.execute(f"PRAGMA table_info({table})").fetchall()]
        placeholders = ", ".join("?" for _ in columns)
        column_list = ", ".join(columns)
        new_conn.executemany(
            f"INSERT OR REPLACE INTO {table} ({column_list}) VALUES ({placeholders})",
            [[row[column] for column in columns] for row in rows],
        )

    def _create_index_record(self, title: str, timestamp: str) -> tuple[int, Path]:
        with self._connect_index() as conn:
            row = conn.execute("SELECT COALESCE(MAX(id), 0) + 1 FROM work_index").fetchone()
            work_id = int(row[0])
            folder_name = self._unique_folder_name(work_id, title)
            db_path = self.works_dir / folder_name / "work.db"
            conn.execute(
                """
                INSERT INTO work_index (id, title, folder_name, db_path, status, created_at, updated_at)
                VALUES (?, ?, ?, ?, 'active', ?, ?)
                """,
                (work_id, title, folder_name, self._relative_path(db_path), timestamp, timestamp),
            )
            conn.commit()
        db_path.parent.mkdir(parents=True, exist_ok=True)
        return work_id, db_path

    def _index_records(self) -> list[dict[str, Any]]:
        with self._connect_index() as conn:
            rows = conn.execute(
                "SELECT * FROM work_index WHERE status = 'active' ORDER BY id ASC"
            ).fetchall()
        return [dict(row) for row in rows]

    def _cleanup_pending_deleted_dirs(self) -> None:
        if not self.works_dir.exists():
            return
        for path in self.works_dir.iterdir():
            if not path.is_dir():
                continue
            if ".deleted-" not in path.name and not (path / ".pending-delete").exists():
                continue
            try:
                self._assert_inside_works_dir(path)
                self._rmtree_with_retry(path)
            except OSError:
                continue

    def _upgrade_existing_work_dbs(self) -> None:
        for record in self._index_records():
            db_path = self._db_path_from_record(record)
            if db_path.exists():
                init_db(db_path)
                try:
                    self._repair_chapter_memory_statuses(db_path)
                    self._repair_work_style_controls(db_path)
                    self._repair_duplicate_characters(db_path, int(record["id"]))
                    self._repair_official_names(db_path, int(record["id"]))
                except (OSError, sqlite3.Error):
                    pass
                self._repair_folder_name_if_needed(record)

    @staticmethod
    def _repair_chapter_memory_statuses(db_path: Path) -> None:
        with connect(db_path) as conn:
            conn.execute(
                """
                UPDATE chapters
                SET status = 'memory'
                WHERE memory_json IS NOT NULL
                  AND TRIM(memory_json) != ''
                  AND COALESCE(status, '') NOT IN ('memory', 'problem_draft')
                  AND memory_revision = revision
                """
            )
            conn.commit()

    @staticmethod
    def _repair_work_style_controls(db_path: Path) -> None:
        with connect(db_path) as conn:
            rows = conn.execute("SELECT id, style, locked_facts FROM works").fetchall()
            for row in rows:
                style = str(row["style"] or "")
                normalized = Repository._normalize_style_controls_text(style)
                normalized, extracted_locked = Repository._extract_locked_facts_from_style(normalized)
                stored_locked = Repository._stored_locked_facts(row["locked_facts"])
                locked_facts = Repository._dedupe_text_items([*stored_locked, *extracted_locked])
                if normalized != style or locked_facts != stored_locked:
                    conn.execute(
                        "UPDATE works SET style = ?, locked_facts = ?, updated_at = ? WHERE id = ?",
                        (normalized, json_dumps(locked_facts), now_text(), int(row["id"])),
                    )
            conn.commit()

    @staticmethod
    def _repair_duplicate_characters(db_path: Path, work_id: int) -> None:
        with connect(db_path) as conn:
            rows = [dict(row) for row in conn.execute("SELECT * FROM characters WHERE work_id = ? ORDER BY id", (work_id,)).fetchall()]
            if not rows:
                return
            timestamp = now_text()
            groups: dict[str, list[dict[str, Any]]] = {}
            for row in rows:
                key = character_identity_key(row.get("name"))
                if key:
                    groups.setdefault(key, []).append(row)

            for group in groups.values():
                keep = group[0]
                keep_id = int(keep["id"])
                keep_name = normalize_character_name(keep.get("name")) or str(keep.get("name") or "").strip()
                merged = Repository._normalize_character_data({**keep, "name": keep_name})
                old_keep_name = str(keep.get("name") or "").strip()
                if old_keep_name and old_keep_name != keep_name:
                    Repository._sync_character_rename_references(
                        conn,
                        work_id=work_id,
                        character_id=keep_id,
                        old_name=old_keep_name,
                        new_name=keep_name,
                        timestamp=timestamp,
                    )
                for duplicate in group[1:]:
                    duplicate_id = int(duplicate["id"])
                    duplicate_name = str(duplicate.get("name") or "").strip()
                    merged = Repository._merge_character_rows(merged, duplicate, timestamp)
                    if duplicate_name and duplicate_name != keep_name:
                        Repository._sync_character_rename_references(
                            conn,
                            work_id=work_id,
                            character_id=keep_id,
                            old_name=duplicate_name,
                            new_name=keep_name,
                            timestamp=timestamp,
                        )
                    conn.execute(
                        """
                        UPDATE sync_events
                        SET target_id = ?, target_name = ?
                        WHERE work_id = ? AND target_type = 'character' AND target_id = ?
                        """,
                        (keep_id, keep_name, work_id, duplicate_id),
                    )
                    conn.execute("DELETE FROM characters WHERE id = ? AND work_id = ?", (duplicate_id, work_id))
                merged["name"] = keep_name
                Repository._save_character_update(conn, work_id, keep_id, merged, timestamp)
            conn.commit()

    @staticmethod
    def _repair_official_names(db_path: Path, work_id: int) -> None:
        with connect(db_path) as conn:
            characters = [dict(row) for row in conn.execute("SELECT * FROM characters WHERE work_id = ?", (work_id,)).fetchall()]
            mapping = aliases_to_official_map(characters)
            if not mapping:
                return
            timestamp = now_text()

            def update_table(table: str, columns: list[str], where: str, params: list[Any]) -> None:
                rows = conn.execute(f"SELECT * FROM {table} WHERE {where}", params).fetchall()
                for row in rows:
                    updates: dict[str, Any] = {}
                    for column in columns:
                        replaced = normalize_names(row[column] or "", mapping)
                        if replaced != (row[column] or ""):
                            updates[column] = replaced
                    if updates and "updated_at" in row.keys():
                        updates["updated_at"] = timestamp
                    if updates:
                        Repository._update_row(conn, table, updates, "id = ?", [int(row["id"])])

            update_table(
                "works",
                [
                    "summary",
                    "reader_profile",
                    "protagonist_preference",
                    "core_selling_points",
                    "book_bible_json",
                    "full_outline",
                    "volume_outline",
                    "locked_facts",
                ],
                "id = ?",
                [work_id],
            )
            update_table(
                "characters",
                [
                    "personality",
                    "goal",
                    "secret",
                    "speaking_style",
                    "relationship",
                    "locked_rules",
                    "current_goal",
                    "current_fear",
                    "current_state",
                    "relationship_stage",
                    "secret_exposure",
                    "arc_stage",
                    "arc_notes",
                ],
                "work_id = ?",
                [work_id],
            )
            update_table(
                "world_rules",
                ["rule_name", "rule_content", "limitations", "forbidden_changes"],
                "work_id = ?",
                [work_id],
            )
            update_table(
                "historical_profiles",
                [
                    "dynasty",
                    "period",
                    "year_range",
                    "political_context",
                    "official_system",
                    "military_system",
                    "social_order",
                    "daily_life",
                    "language_style",
                    "taboo_words",
                    "allowed_fiction",
                    "locked_facts",
                    "source_notes",
                ],
                "work_id = ?",
                [work_id],
            )
            update_table(
                "historical_facts",
                [
                    "category",
                    "content",
                    "chapter_impact",
                    "future_constraint",
                ],
                "work_id = ?",
                [work_id],
            )
            update_table(
                "chapters",
                [
                    "title",
                    "outline",
                    "outline_json",
                    "scene_cards_json",
                    "draft",
                    "final_text",
                    "summary",
                    "ending_hook",
                    "handoff",
                    "memory_json",
                ],
                "work_id = ?",
                [work_id],
            )
            update_table(
                "plot_threads",
                ["content"],
                "work_id = ?",
                [work_id],
            )
            update_table(
                "timeline",
                ["story_time", "event", "characters_involved"],
                "work_id = ?",
                [work_id],
            )
            update_table(
                "chapter_notes",
                ["content"],
                "work_id = ?",
                [work_id],
            )
            conn.commit()

    def _work_record(self, work_id: int) -> dict[str, Any]:
        self.init()
        with self._connect_index() as conn:
            row = conn.execute(
                "SELECT * FROM work_index WHERE id = ? AND status = 'active'",
                (work_id,),
            ).fetchone()
        result = row_to_dict(row)
        if result is None:
            raise ValueError(f"作品不存在: {work_id}")
        return result

    def _db_path_for_work(self, work_id: int) -> Path:
        return self._db_path_from_record(self._work_record(work_id))

    def _db_path_from_record(self, record: dict[str, Any]) -> Path:
        raw = str(record["db_path"] or "").replace("\\", "/")
        db_path = Path(raw)
        if db_path.is_absolute():
            return db_path
        return ROOT_DIR / db_path

    def _work_dir_from_record(self, record: dict[str, Any]) -> Path:
        return self._db_path_from_record(record).parent

    def _with_work_metadata(self, work: dict[str, Any], record: dict[str, Any]) -> dict[str, Any]:
        work_dir = self._work_dir_from_record(record)
        work.update(
            {
                "_folder_name": record.get("folder_name") or "",
                "_db_path": str(self._db_path_from_record(record)),
                "_work_dir": str(work_dir),
                "_export_dir": str(work_dir / "exports"),
            }
        )
        return work

    def _sync_index_title(self, work_id: int, title: str, updated_at: str, *, rename_folder: bool) -> None:
        record = self._work_record(work_id)
        folder_name = record["folder_name"]
        db_path = self._db_path_from_record(record)
        self.last_folder_sync_message = ""
        if rename_folder:
            desired_folder = self._folder_name(work_id, title)
            if desired_folder != folder_name:
                old_dir = db_path.parent
                if not old_dir.exists():
                    found_dir = self._find_work_dir_by_id(work_id)
                    if found_dir is not None:
                        folder_name = found_dir.name
                        db_path = found_dir / "work.db"
                        self.last_folder_sync_message = f"作品名称已保存，并重新关联作品文件夹：{folder_name}"
                    else:
                        self.last_folder_sync_message = f"作品名称已保存，但原作品文件夹不存在：{old_dir}"
                else:
                    target_folder, new_dir = self._unique_folder_name_for_rename(work_id, title, current_dir=old_dir)
                    ok, error = self._rename_work_dir_with_retry(old_dir, new_dir)
                    if not ok:
                        self.last_folder_sync_message = (
                            "作品名称已保存，但文件夹暂时被占用，重命名失败。"
                            f"程序会在下次启动或刷新时自动重试。\n原始错误：{error}"
                        )
                    else:
                        folder_name = target_folder
                        db_path = new_dir / "work.db"
                        if target_folder == desired_folder:
                            self.last_folder_sync_message = f"作品文件夹已重命名为：{folder_name}"
                        else:
                            self.last_folder_sync_message = f"目标文件夹已存在，作品文件夹已重命名为：{folder_name}"

        with self._connect_index() as conn:
            conn.execute(
                """
                UPDATE work_index
                SET title = ?, folder_name = ?, db_path = ?, updated_at = ?
                WHERE id = ?
                """,
                (title, folder_name, self._relative_path(db_path), updated_at, work_id),
            )
            conn.commit()

    def _repair_folder_name_if_needed(self, record: dict[str, Any]) -> None:
        db_path = self._db_path_from_record(record)
        title = self._work_title_from_db(db_path, int(record["id"])) or str(record.get("title") or "未命名文章")
        folder_name = str(record.get("folder_name") or "")
        desired_folder = self._folder_name(int(record["id"]), title)
        if not folder_name:
            return
        if folder_name == desired_folder and str(record.get("title") or "") == title:
            return
        old_dir = db_path.parent
        if folder_name != desired_folder:
            if not old_dir.exists():
                return
            self._assert_inside_works_dir(old_dir)
            desired_folder, new_dir = self._unique_folder_name_for_rename(int(record["id"]), title, current_dir=old_dir)
            ok, _ = self._rename_work_dir_with_retry(old_dir, new_dir)
            if not ok:
                return
            db_path = new_dir / "work.db"
        with self._connect_index() as conn:
            conn.execute(
                """
                UPDATE work_index
                SET title = ?, folder_name = ?, db_path = ?
                WHERE id = ?
                """,
                (title, desired_folder, self._relative_path(db_path), record["id"]),
            )
            conn.commit()

    def _unique_folder_name_for_rename(self, work_id: int, title: str, *, current_dir: Path) -> tuple[str, Path]:
        base = self._folder_name(work_id, title)
        current_resolved = current_dir.resolve()
        candidate = base
        counter = 2
        while True:
            path = (self.works_dir / candidate).resolve()
            if path == current_resolved or not path.exists():
                return candidate, path
            counter += 1
            candidate = f"{base}-{counter}"

    def _rename_work_dir_with_retry(self, old_dir: Path, new_dir: Path) -> tuple[bool, str]:
        self._assert_inside_works_dir(old_dir)
        self._assert_inside_works_dir(new_dir)
        last_error: OSError | None = None
        for attempt in range(10):
            try:
                gc.collect()
                old_dir.rename(new_dir)
                return True, ""
            except OSError as exc:
                last_error = exc
                time.sleep(min(0.2 + attempt * 0.15, 1.0))
        return False, str(last_error or "未知错误")

    def _find_work_dir_by_id(self, work_id: int) -> Path | None:
        prefix = f"{work_id:06d}-"
        if not self.works_dir.exists():
            return None
        for path in self.works_dir.iterdir():
            if not path.is_dir() or not path.name.startswith(prefix):
                continue
            db_path = path / "work.db"
            if self._work_db_has_id(db_path, work_id):
                return path.resolve()
        return None

    @staticmethod
    def _work_db_has_id(db_path: Path, work_id: int) -> bool:
        if not db_path.exists():
            return False
        try:
            with connect(db_path) as conn:
                row = conn.execute("SELECT 1 FROM works WHERE id = ? LIMIT 1", (work_id,)).fetchone()
        except sqlite3.Error:
            return False
        return row is not None

    @staticmethod
    def _work_title_from_db(db_path: Path, work_id: int) -> str:
        if not db_path.exists():
            return ""
        try:
            with connect(db_path) as conn:
                row = conn.execute("SELECT title FROM works WHERE id = ?", (work_id,)).fetchone()
        except sqlite3.Error:
            return ""
        return str(row["title"] or "").strip() if row is not None else ""

    def _unique_folder_name(self, work_id: int, title: str) -> str:
        base = self._folder_name(work_id, title)
        candidate = base
        counter = 2
        while (self.works_dir / candidate).exists():
            candidate = f"{base}-{counter}"
            counter += 1
        return candidate

    @staticmethod
    def _folder_name(work_id: int, title: str) -> str:
        return f"{work_id:06d}-{safe_filename(title, '未命名文章')}"

    def _delete_or_mark_work_dir(self, work_dir: Path) -> dict[str, Any]:
        if not work_dir.exists():
            return {"directory_deleted": True}
        self._assert_inside_works_dir(work_dir)
        try:
            self._rmtree_with_retry(work_dir)
            return {"directory_deleted": True}
        except OSError as exc:
            pending_dir = self._pending_deleted_dir(work_dir)
            try:
                work_dir.rename(pending_dir)
                try:
                    self._rmtree_with_retry(pending_dir)
                    return {"directory_deleted": True}
                except OSError as cleanup_exc:
                    return {
                        "directory_deleted": False,
                        "pending_delete_dir": str(pending_dir),
                        "cleanup_warning": f"作品已从列表移除，但目录暂时被占用，稍后会自动清理：{pending_dir}。原因：{cleanup_exc}",
                    }
            except OSError as rename_exc:
                self._mark_pending_delete(work_dir, rename_exc)
                return {
                    "directory_deleted": False,
                    "pending_delete_dir": str(work_dir),
                    "cleanup_warning": f"作品已从列表移除，但目录仍被占用，请关闭相关程序后手动删除：{work_dir}。原因：{rename_exc}",
                    "cleanup_error": str(exc),
                }

    @staticmethod
    def _mark_pending_delete(work_dir: Path, error: OSError) -> None:
        try:
            (work_dir / ".pending-delete").write_text(
                f"pending delete since {now_text()}\n{error}\n",
                encoding="utf-8",
            )
        except OSError:
            return

    def _pending_deleted_dir(self, work_dir: Path) -> Path:
        timestamp = datetime.now().strftime("%Y%m%d%H%M%S")
        base = work_dir.with_name(f"{work_dir.name}.deleted-{timestamp}")
        candidate = base
        counter = 2
        while candidate.exists():
            candidate = work_dir.with_name(f"{base.name}-{counter}")
            counter += 1
        self._assert_inside_works_dir(candidate)
        return candidate

    @staticmethod
    def _relative_path(path: Path) -> str:
        try:
            return path.resolve().relative_to(ROOT_DIR.resolve()).as_posix()
        except ValueError:
            return path.as_posix()

    def _assert_inside_works_dir(self, path: Path) -> None:
        works_root = self.works_dir.resolve()
        target = path.resolve()
        if target == works_root or works_root not in target.parents:
            raise ValueError(f"拒绝删除非文章目录: {target}")

    @staticmethod
    def _rmtree_with_retry(path: Path) -> None:
        last_error: OSError | None = None
        for _ in range(5):
            try:
                gc.collect()
                shutil.rmtree(path)
                return
            except OSError as exc:
                last_error = exc
                time.sleep(0.15)
        if last_error is not None:
            raise last_error

    @staticmethod
    def _load_json_list(value: Any) -> list[str]:
        if not value:
            return []
        if isinstance(value, list):
            return [str(item) for item in value if str(item).strip()]
        try:
            parsed = json.loads(str(value))
        except (TypeError, json.JSONDecodeError):
            return [str(value)]
        return [str(item) for item in as_list(parsed) if str(item).strip()]

    @staticmethod
    def _normalize_book_contract(contract: dict[str, Any]) -> dict[str, str]:
        fields = [
            "genre_core",
            "reader_promise",
            "conflict_engine",
            "chapter_payoff",
            "opening_preference",
            "avoid",
            "language_texture",
            "platform_rhythm",
            "scene_variety",
            "title_direction",
        ]
        normalized = {field: str(contract.get(field) or "").strip() for field in fields}
        legacy_fallbacks = {
            "reader_promise": "protagonist_fantasy",
            "conflict_engine": "escalation_ladder",
            "chapter_payoff": "relationship_mainline",
            "avoid": "absolute_red_lines",
        }
        for target, source in legacy_fallbacks.items():
            if not normalized[target]:
                normalized[target] = str(contract.get(source) or "").strip()
        return normalized

    def _book_contract_from_work(self, work: dict[str, Any]) -> dict[str, str]:
        raw = work.get("book_contract_json")
        data: dict[str, Any] = {}
        if isinstance(raw, str) and raw.strip():
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, dict):
                    data = parsed
            except json.JSONDecodeError:
                data = {}
        return self._normalize_book_contract(data)

    @staticmethod
    def _locked_facts_from_inputs(inputs: dict[str, Any]) -> list[str]:
        value = inputs.get("locked_facts")
        if isinstance(value, list):
            return Repository._dedupe_text_items(value)
        return Repository._dedupe_text_items(str(value or "").splitlines())

    @staticmethod
    def _stored_locked_facts(value: Any) -> list[str]:
        lines: list[str] = []
        for item in Repository._load_json_list(value):
            lines.extend(str(item or "").splitlines())
        return Repository._dedupe_text_items(lines)

    @staticmethod
    def _dedupe_text_items(values: Any) -> list[str]:
        seen: set[str] = set()
        result: list[str] = []
        for value in as_list(values):
            text = str(value or "").strip()
            if not text:
                continue
            key = re.sub(r"\s+", "", text)
            if key in seen:
                continue
            seen.add(key)
            result.append(text)
        return result

    @staticmethod
    def _aliases_with_old_name(value: Any, old_name: str, new_name: str) -> list[str]:
        aliases = Repository._load_json_list(value)
        for alias in [old_name]:
            alias = str(alias or "").strip()
            if alias and alias != new_name and alias not in aliases:
                aliases.append(alias)
        return aliases

    @staticmethod
    def _replace_name_refs(value: Any, old_name: str, new_name: str) -> Any:
        if not old_name or not new_name or old_name == new_name or len(old_name) < 2:
            return value
        return normalize_names(value, {old_name: new_name}, strip_aliases=False)

    @staticmethod
    def _sync_character_rename_references(
        conn: sqlite3.Connection,
        *,
        work_id: int,
        character_id: int,
        old_name: str,
        new_name: str,
        timestamp: str,
    ) -> int:
        if not old_name or not new_name or old_name == new_name:
            return 0
        changed = 0

        work = conn.execute("SELECT * FROM works WHERE id = ?", (work_id,)).fetchone()
        if work is not None:
            work_updates: dict[str, Any] = {}
            for column in ["summary", "reader_profile", "protagonist_preference", "locked_facts", "full_outline", "volume_outline"]:
                replaced = Repository._replace_name_refs(work[column] or "", old_name, new_name)
                if replaced != (work[column] or ""):
                    work_updates[column] = replaced
            bible = Repository._replace_json_text(work["book_bible_json"], old_name, new_name)
            if bible is not None and bible != (work["book_bible_json"] or ""):
                work_updates["book_bible_json"] = bible
            points = Repository._replace_json_text(work["core_selling_points"], old_name, new_name)
            if points is not None and points != (work["core_selling_points"] or ""):
                work_updates["core_selling_points"] = points
            if work_updates:
                work_updates["updated_at"] = timestamp
                Repository._update_row(conn, "works", work_updates, "id = ?", [work_id])
                changed += 1

        for row in conn.execute("SELECT * FROM characters WHERE work_id = ?", (work_id,)).fetchall():
            row_id = int(row["id"])
            updates: dict[str, Any] = {}
            for column in [
                "personality",
                "goal",
                "secret",
                "speaking_style",
                "relationship",
                "locked_rules",
                "current_goal",
                "current_fear",
                "current_state",
                "relationship_stage",
                "secret_exposure",
                "arc_stage",
                "arc_notes",
            ]:
                replaced = Repository._replace_name_refs(row[column] or "", old_name, new_name)
                if replaced != (row[column] or ""):
                    updates[column] = replaced
            aliases = Repository._aliases_with_old_name(row["aliases"] if "aliases" in row.keys() else "", old_name, new_name)
            if row_id == character_id:
                updates["aliases"] = json_dumps(aliases)
            if updates:
                updates["updated_at"] = timestamp
                Repository._update_row(conn, "characters", updates, "id = ? AND work_id = ?", [row_id, work_id])
                changed += 1

        for row in conn.execute("SELECT * FROM world_rules WHERE work_id = ?", (work_id,)).fetchall():
            updates = {}
            for column in ["rule_name", "rule_content", "limitations", "forbidden_changes"]:
                replaced = Repository._replace_name_refs(row[column] or "", old_name, new_name)
                if replaced != (row[column] or ""):
                    updates[column] = replaced
            if updates:
                updates["updated_at"] = timestamp
                Repository._update_row(conn, "world_rules", updates, "id = ? AND work_id = ?", [int(row["id"]), work_id])
                changed += 1

        for row in conn.execute("SELECT * FROM plot_threads WHERE work_id = ?", (work_id,)).fetchall():
            replaced = Repository._replace_name_refs(row["content"] or "", old_name, new_name)
            if replaced != (row["content"] or ""):
                Repository._update_row(
                    conn,
                    "plot_threads",
                    {"content": replaced, "updated_at": timestamp},
                    "id = ? AND work_id = ?",
                    [int(row["id"]), work_id],
                )
                changed += 1

        for row in conn.execute("SELECT * FROM timeline WHERE work_id = ?", (work_id,)).fetchall():
            updates = {}
            for column in ["story_time", "event", "characters_involved"]:
                replaced = Repository._replace_name_refs(row[column] or "", old_name, new_name)
                if replaced != (row[column] or ""):
                    updates[column] = replaced
            if updates:
                Repository._update_row(conn, "timeline", updates, "id = ? AND work_id = ?", [int(row["id"]), work_id])
                changed += 1

        for row in conn.execute("SELECT * FROM chapter_notes WHERE work_id = ?", (work_id,)).fetchall():
            replaced = Repository._replace_name_refs(row["content"] or "", old_name, new_name)
            if replaced != (row["content"] or ""):
                Repository._update_row(
                    conn,
                    "chapter_notes",
                    {"content": replaced, "updated_at": timestamp},
                    "id = ? AND work_id = ?",
                    [int(row["id"]), work_id],
                )
                changed += 1

        for row in conn.execute("SELECT * FROM chapters WHERE work_id = ?", (work_id,)).fetchall():
            has_written_text = bool(
                str(row["draft"] or "").strip()
                or str(row["final_text"] or "").strip()
                or str(row["memory_json"] or "").strip()
            )
            updates = {}
            for column in ["title", "outline", "ending_hook"]:
                replaced = Repository._replace_name_refs(row[column] or "", old_name, new_name)
                if replaced != (row[column] or ""):
                    updates[column] = replaced
            for column in ["outline_json", "scene_cards_json"]:
                replaced = Repository._replace_json_text(row[column], old_name, new_name)
                if replaced is not None and replaced != (row[column] or ""):
                    updates[column] = replaced
            if not has_written_text:
                handoff = Repository._replace_name_refs(row["handoff"] or "", old_name, new_name)
                if handoff != (row["handoff"] or ""):
                    updates["handoff"] = handoff
            if updates:
                updates["updated_at"] = timestamp
                Repository._update_row(conn, "chapters", updates, "id = ? AND work_id = ?", [int(row["id"]), work_id])
                changed += 1

        Repository._insert_sync_event(
            conn,
            work_id=work_id,
            chapter_id=None,
            chapter_number=None,
            source="character_rename",
            target_type="character",
            target_id=character_id,
            target_name=new_name,
            action="rename_character",
            details={"old_name": old_name, "new_name": new_name, "changed_rows": changed},
            timestamp=timestamp,
        )
        return changed

    @staticmethod
    def _replace_json_text(value: Any, old_name: str, new_name: str) -> str | None:
        if value in (None, ""):
            return None
        if not isinstance(value, str):
            replaced = Repository._replace_name_refs(value, old_name, new_name)
            return json_dumps(replaced)
        stripped = value.strip()
        if not stripped:
            return None
        try:
            parsed = json.loads(stripped)
        except json.JSONDecodeError:
            replaced = Repository._replace_name_refs(value, old_name, new_name)
            return replaced if replaced != value else None
        replaced = Repository._replace_name_refs(parsed, old_name, new_name)
        return json_dumps(replaced)

    @staticmethod
    def _update_row(
        conn: sqlite3.Connection,
        table: str,
        updates: dict[str, Any],
        where_clause: str,
        where_params: list[Any],
    ) -> None:
        if not updates:
            return
        assignments = ", ".join(f"{column} = ?" for column in updates)
        conn.execute(
            f"UPDATE {table} SET {assignments} WHERE {where_clause}",
            [*updates.values(), *where_params],
        )

    @staticmethod
    def _collect_locked_facts(plan: dict[str, Any]) -> list[str]:
        facts: list[str] = []
        protagonist = plan.get("protagonist")
        if isinstance(protagonist, dict) and protagonist.get("locked_rules"):
            facts.append(str(protagonist["locked_rules"]))
        for rule in as_list(plan.get("world_rules")):
            if isinstance(rule, dict) and rule.get("forbidden_changes"):
                facts.append(str(rule["forbidden_changes"]))
        return facts

    @staticmethod
    def _book_bible_from_plan(inputs: dict[str, Any], plan: dict[str, Any], locked_facts: list[str]) -> dict[str, Any]:
        bible = plan.get("book_bible")
        if isinstance(bible, dict) and bible:
            return bible
        return {
            "core_reading_promise": str(plan.get("summary") or inputs.get("idea") or ""),
            "primary_genre": str(inputs.get("genre", "") or ""),
            "secondary_genres": [],
            "emotional_tone": str(inputs.get("style") or inputs.get("reader_profile") or ""),
            "narrative_driver": str(plan.get("main_goal") or inputs.get("idea") or ""),
            "protagonist_end_goal": str(plan.get("main_goal") or ""),
            "long_form_engine": "人物目标、阻力、伏笔、关系变化和章末钩子共同驱动长篇。",
            "must_keep_rules": locked_facts,
            "forbidden_drift": [],
            "ending_direction": str(plan.get("first_volume_direction") or ""),
        }

    @staticmethod
    def _book_bible_for_work(work: dict[str, Any]) -> dict[str, Any]:
        value = work.get("book_bible_json")
        if isinstance(value, dict):
            return value
        if isinstance(value, str) and value.strip():
            try:
                parsed = json.loads(value)
            except json.JSONDecodeError:
                return {}
            return parsed if isinstance(parsed, dict) else {}
        return {}

    @staticmethod
    def _scene_cards_json_from_outline(value: Any) -> str | None:
        source: Any = None
        if isinstance(value, dict):
            source = value.get("scene_cards")
        elif isinstance(value, str) and value.strip():
            try:
                parsed = json.loads(value)
            except json.JSONDecodeError:
                return None
            if isinstance(parsed, dict):
                source = parsed.get("scene_cards")
        if source is None:
            return None
        return json_dumps(source)

    @staticmethod
    def _merge_style_and_controls(inputs: dict[str, Any]) -> str:
        style = Repository._dedupe_text_lines(
            str(inputs.get("style", "") or "").split("\n\n写作控制：", 1)[0]
        )
        controls = Repository._dedupe_text_lines(inputs.get("writing_controls", ""))
        style = Repository._remove_overlapping_lines(style, controls)
        if style and controls and Repository._compact_text(style) == Repository._compact_text(controls):
            return f"\n\n写作控制：\n{controls}"
        if style and controls:
            return f"{style}\n\n写作控制：\n{controls}"
        if controls:
            return f"\n\n写作控制：\n{controls}"
        return style

    @staticmethod
    def _normalize_style_controls_text(value: Any) -> str:
        text = str(value or "")
        if "\n\n写作控制：" not in text:
            return Repository._dedupe_text_lines(text)
        style, controls = text.split("\n\n写作控制：", 1)
        style = Repository._dedupe_text_lines(style)
        controls = Repository._dedupe_text_lines(controls)
        style = Repository._remove_overlapping_lines(style, controls)
        if style and controls and Repository._compact_text(style) == Repository._compact_text(controls):
            style = ""
        if style and controls:
            return f"{style}\n\n写作控制：\n{controls}"
        if controls:
            return f"\n\n写作控制：\n{controls}"
        return style

    @staticmethod
    def _extract_locked_facts_from_style(value: str) -> tuple[str, list[str]]:
        lines = str(value or "").splitlines()
        kept: list[str] = []
        locked: list[str] = []
        capturing_locked = False
        control_prefixes = ("单章字数：", "叙事视角：", "节奏控制：", "悬疑强度：", "情绪强度：")
        for line in lines:
            stripped = line.strip()
            if stripped.startswith("锁定设定："):
                text = stripped.split("：", 1)[1].strip()
                if text:
                    locked.append(text)
                capturing_locked = True
                continue
            if capturing_locked:
                if stripped.startswith(control_prefixes) or stripped == "写作控制：":
                    capturing_locked = False
                    kept.append(line)
                elif stripped:
                    locked.append(stripped)
                continue
            kept.append(line)
        return Repository._normalize_style_controls_text("\n".join(kept)), Repository._dedupe_text_items(locked)

    @staticmethod
    def _compact_text(value: Any) -> str:
        return re.sub(r"\s+", "", str(value or ""))

    @staticmethod
    def _remove_overlapping_lines(style: str, controls: str) -> str:
        control_keys = {
            Repository._compact_text(line)
            for line in str(controls or "").splitlines()
            if str(line).strip()
        }
        kept = [
            line
            for line in str(style or "").splitlines()
            if not str(line).strip() or Repository._compact_text(line) not in control_keys
        ]
        return Repository._dedupe_text_lines("\n".join(kept))

    @staticmethod
    def _dedupe_text_lines(value: Any) -> str:
        seen: set[str] = set()
        lines: list[str] = []
        for raw_line in str(value or "").splitlines():
            line = raw_line.strip()
            if not line:
                if lines and lines[-1]:
                    lines.append("")
                continue
            key = re.sub(r"\s+", "", line)
            if key in seen:
                continue
            seen.add(key)
            lines.append(line)
        while lines and not lines[-1]:
            lines.pop()
        return "\n".join(lines)

    @staticmethod
    def _normalize_character_data(data: dict[str, Any]) -> dict[str, Any]:
        result = dict(data)
        raw_name = str(result.get("name", "") or "").strip()
        normalized_name = normalize_character_name(raw_name)
        if not is_valid_character_name(normalized_name):
            return {**result, "name": "", "aliases": []}
        result["name"] = normalized_name
        aliases = Repository._aliases_with_old_name(result.get("aliases"), raw_name, normalized_name)
        normalized_aliases: list[str] = []
        for alias in aliases:
            alias = str(alias or "").strip()
            if alias and alias != normalized_name and alias not in normalized_aliases:
                normalized_aliases.append(alias)
            cleaned = normalize_character_name(alias)
            if cleaned and cleaned != normalized_name and cleaned not in normalized_aliases:
                normalized_aliases.append(cleaned)
        result["aliases"] = normalized_aliases
        return result

    @staticmethod
    def _character_identity_values(data: dict[str, Any]) -> set[str]:
        values = {character_identity_key(data.get("name"))}
        for alias in Repository._load_json_list(data.get("aliases")):
            values.add(character_identity_key(alias))
        return {value for value in values if value}

    @staticmethod
    def _find_character_row_by_identity(
        conn: sqlite3.Connection,
        work_id: int,
        data: dict[str, Any],
        *,
        exclude_id: int = 0,
    ) -> sqlite3.Row | None:
        target_keys = Repository._character_identity_values(data)
        if not target_keys:
            return None
        rows = conn.execute(
            "SELECT * FROM characters WHERE work_id = ? ORDER BY id",
            (work_id,),
        ).fetchall()
        for row in rows:
            if exclude_id and int(row["id"]) == int(exclude_id):
                continue
            row_data = dict(row)
            if target_keys.intersection(Repository._character_identity_values(row_data)):
                return row
        return None

    @staticmethod
    def _merge_character_rows(base: dict[str, Any], incoming: dict[str, Any], timestamp: str) -> dict[str, Any]:
        result = Repository._normalize_character_data(base)
        incoming = Repository._normalize_character_data(incoming)
        for key in [
            "role",
            "personality",
            "goal",
            "secret",
            "speaking_style",
            "relationship",
            "locked_rules",
            "current_goal",
            "current_fear",
            "current_state",
            "relationship_stage",
            "secret_exposure",
            "arc_stage",
            "arc_notes",
        ]:
            current = str(result.get(key) or "").strip()
            new_value = str(incoming.get(key) or "").strip()
            if (not current or current == "待补充") and new_value:
                result[key] = new_value
        current_chapter = Repository._optional_int(result.get("last_changed_chapter"))
        incoming_chapter = Repository._optional_int(incoming.get("last_changed_chapter"))
        result["last_changed_chapter"] = max(current_chapter or 0, incoming_chapter or 0) or ""
        aliases: list[str] = []
        for value in [
            base.get("name"),
            incoming.get("name"),
            *Repository._load_json_list(base.get("aliases")),
            *Repository._load_json_list(incoming.get("aliases")),
        ]:
            value = str(value or "").strip()
            if value and value != result.get("name") and value not in aliases:
                aliases.append(value)
        result["aliases"] = aliases
        result["updated_at"] = timestamp
        return result

    @staticmethod
    def _save_character_update(
        conn: sqlite3.Connection,
        work_id: int,
        character_id: int,
        data: dict[str, Any],
        timestamp: str,
    ) -> None:
        data = Repository._normalize_character_data(data)
        conn.execute(
            """
            UPDATE characters
            SET name = ?, role = ?, aliases = ?, personality = ?, goal = ?, secret = ?,
                speaking_style = ?, relationship = ?, locked_rules = ?,
                current_goal = ?, current_fear = ?, current_state = ?,
                relationship_stage = ?, secret_exposure = ?, arc_stage = ?,
                arc_notes = ?, last_changed_chapter = ?, updated_at = ?
            WHERE id = ? AND work_id = ?
            """,
            (
                data.get("name", ""),
                data.get("role", ""),
                json_dumps(data.get("aliases", [])),
                data.get("personality", ""),
                data.get("goal", ""),
                data.get("secret", ""),
                data.get("speaking_style", ""),
                data.get("relationship", ""),
                data.get("locked_rules", ""),
                data.get("current_goal", ""),
                data.get("current_fear", ""),
                data.get("current_state", ""),
                data.get("relationship_stage", ""),
                data.get("secret_exposure", ""),
                data.get("arc_stage", ""),
                data.get("arc_notes", ""),
                Repository._optional_int(data.get("last_changed_chapter")),
                timestamp,
                character_id,
                work_id,
            ),
        )

    @staticmethod
    def _insert_character(conn: sqlite3.Connection, work_id: int, data: dict[str, Any], timestamp: str) -> sqlite3.Cursor:
        data = Repository._normalize_character_data(data)
        aliases = Repository._aliases_with_old_name(
            data.get("aliases"),
            "",
            str(data.get("name", "") or "").strip(),
        )
        return conn.execute(
            """
            INSERT INTO characters (
              work_id, name, role, aliases, personality, goal, secret,
              speaking_style, relationship, locked_rules,
              current_goal, current_fear, current_state,
              relationship_stage, secret_exposure, arc_stage,
              arc_notes, last_changed_chapter, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                work_id,
                data.get("name", ""),
                data.get("role", ""),
                json_dumps(aliases),
                data.get("personality", ""),
                data.get("goal", ""),
                data.get("secret", ""),
                data.get("speaking_style", ""),
                data.get("relationship", ""),
                data.get("locked_rules", ""),
                data.get("current_goal", ""),
                data.get("current_fear", ""),
                data.get("current_state", ""),
                data.get("relationship_stage", ""),
                data.get("secret_exposure", ""),
                data.get("arc_stage", ""),
                data.get("arc_notes", ""),
                Repository._optional_int(data.get("last_changed_chapter")),
                timestamp,
                timestamp,
            ),
        )

    @staticmethod
    def _upsert_plan_character(conn: sqlite3.Connection, work_id: int, data: dict[str, Any], timestamp: str) -> None:
        data = Repository._normalize_character_data(data)
        name = str(data.get("name", "") or "").strip()
        if not name or not is_valid_character_name(name):
            return
        row = Repository._find_plan_character_row(conn, work_id, data)
        if row is None:
            Repository._insert_character(conn, work_id, data, timestamp)
            return
        old_row = conn.execute(
            "SELECT * FROM characters WHERE id = ? AND work_id = ?",
            (row["id"], work_id),
        ).fetchone()
        old_name = str(old_row["name"] or "").strip() if old_row is not None else ""
        aliases = Repository._aliases_with_old_name(data.get("aliases"), old_name, name)
        data["aliases"] = aliases
        merged = Repository._merge_character_rows(dict(old_row), data, timestamp) if old_row is not None else data
        Repository._save_character_update(conn, work_id, int(row["id"]), merged, timestamp)
        if old_name and old_name != name:
            Repository._sync_character_rename_references(
                conn,
                work_id=work_id,
                character_id=int(row["id"]),
                old_name=old_name,
                new_name=name,
                timestamp=timestamp,
            )

    @staticmethod
    def _plan_characters(plan: dict[str, Any]) -> list[dict[str, Any]]:
        characters: list[dict[str, Any]] = []
        protagonist = plan.get("protagonist")
        if isinstance(protagonist, dict):
            characters.append(protagonist)
        for key in ["supporting_characters", "villains"]:
            for character in as_list(plan.get(key)):
                if isinstance(character, dict):
                    characters.append(character)
        return characters

    @staticmethod
    def _find_plan_character_row(
        conn: sqlite3.Connection,
        work_id: int,
        data: dict[str, Any],
    ) -> sqlite3.Row | None:
        row = None
        character_id = Repository._optional_int(data.get("id"))
        if character_id:
            row = conn.execute(
                "SELECT * FROM characters WHERE work_id = ? AND id = ?",
                (work_id, character_id),
            ).fetchone()
        if row is None:
            row = Repository._find_character_row_by_identity(conn, work_id, data)
        if row is None and Repository._role_contains(data, "主角"):
            row = conn.execute(
                """
                SELECT id, name, role
                FROM characters
                WHERE work_id = ?
                  AND (
                    role LIKE '%主角%' OR name LIKE '%主角%'
                    OR lower(role) LIKE '%protagonist%'
                  )
                ORDER BY id
                LIMIT 1
                """,
                (work_id,),
            ).fetchone()
        return row

    def _sync_outline_characters(self, work_id: int, outline: dict[str, Any] | None) -> None:
        if not outline:
            return
        names = self._character_names_from_outline(outline)
        if not names:
            return
        timestamp = now_text()
        with connect(self._db_path_for_work(work_id)) as conn:
            for name in names:
                name = normalize_character_name(name)
                if not name or not is_valid_discovered_character_name(name):
                    continue
                row = self._find_character_row_by_identity(conn, work_id, {"name": name})
                if row is not None:
                    continue
                cur = self._insert_character(
                    conn,
                    work_id,
                    {
                        "name": name,
                        "role": "待补充",
                        "personality": "",
                        "goal": "",
                        "relationship": "由章节细纲自动发现，请补充设定。",
                    },
                    timestamp,
                )
                self._insert_sync_event(
                    conn,
                    work_id=work_id,
                    chapter_id=None,
                    chapter_number=self._optional_int(outline.get("chapter_number")),
                    source="chapter_outline",
                    target_type="character",
                    target_id=int(cur.lastrowid),
                    target_name=name,
                    action="create_outline_character",
                    details={"name": name},
                    timestamp=timestamp,
                )
            conn.commit()

    @staticmethod
    def _character_names_from_outline(outline: dict[str, Any]) -> list[str]:
        raw = outline.get("characters_present") or ""
        if isinstance(raw, list):
            parts = [str(item) for item in raw]
        else:
            parts = re.split(r"[、,，/；;和与\s]+", str(raw))
        names: list[str] = []
        stop_words = {
            "主角",
            "配角",
            "反派",
            "男主",
            "女主",
            "角色",
            "人物",
            "相关人物",
            "本章目标相关的人物",
            "案件相关证人",
            "相关证人",
            "众人",
            "警方",
            "群众",
            "未知人物",
            "待补充",
        }
        for part in parts:
            name = part.strip()
            if not name or name in stop_words:
                continue
            if any(token in name for token in ["相关", "未知", "人物", "角色", "众人", "证人"]):
                continue
            if len(name) > 12 or not is_valid_discovered_character_name(name):
                continue
            if name not in names:
                names.append(name)
        return names[:12]

    @staticmethod
    def _role_contains(character: dict[str, Any], keyword: str) -> bool:
        role = str(character.get("role") or "")
        name = str(character.get("name") or "")
        if keyword == "主角":
            return keyword in role or keyword in name or "protagonist" in role.lower()
        return keyword in role or keyword in name

    @staticmethod
    def _resolve_plot_thread(
        conn: sqlite3.Connection,
        *,
        work_id: int,
        chapter_id: int | None,
        chapter_number: int,
        content: str,
        actual_chapter: int,
        timestamp: str,
    ) -> None:
        rows = conn.execute(
            "SELECT id, content FROM plot_threads WHERE work_id = ? AND status = 'open'",
            (work_id,),
        ).fetchall()
        target_id: int | None = None
        best_ratio = 0.0
        for row in rows:
            existing = str(row["content"] or "")
            if not existing:
                continue
            if content in existing or existing in content:
                target_id = int(row["id"])
                break
            ratio = SequenceMatcher(None, existing, content).ratio()
            if ratio > best_ratio:
                best_ratio = ratio
                target_id = int(row["id"])
        if target_id is None or best_ratio < 0.45 and not any(content in str(row["content"] or "") or str(row["content"] or "") in content for row in rows):
            return
        conn.execute(
            """
            UPDATE plot_threads
            SET status = 'resolved', actual_resolve_chapter = ?, updated_at = ?
            WHERE id = ? AND work_id = ?
            """,
            (actual_chapter, timestamp, target_id, work_id),
        )
        Repository._insert_sync_event(
            conn,
            work_id=work_id,
            chapter_id=chapter_id,
            chapter_number=chapter_number,
            source="memory_card",
            target_type="plot_thread",
            target_id=target_id,
            target_name=content[:80],
            action="resolve_foreshadow",
            details={"content": content, "actual_resolve_chapter": actual_chapter},
            timestamp=timestamp,
        )

    @staticmethod
    def _insert_sync_event(
        conn: sqlite3.Connection,
        *,
        work_id: int,
        chapter_id: int | None,
        chapter_number: int | None,
        source: str,
        target_type: str,
        target_id: int | None,
        target_name: str,
        action: str,
        details: Any,
        timestamp: str,
    ) -> None:
        conn.execute(
            """
            INSERT INTO sync_events (
              work_id, chapter_id, chapter_number, source, target_type,
              target_id, target_name, action, details, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                work_id,
                chapter_id,
                chapter_number,
                source,
                target_type,
                target_id,
                target_name,
                action,
                json_dumps(details),
                timestamp,
            ),
        )

    @staticmethod
    def _clear_chapter_memory_side_effects(
        conn: sqlite3.Connection,
        work_id: int,
        chapter_number: int,
        timestamp: str,
    ) -> None:
        rows = conn.execute(
            """
            SELECT target_type, target_id, action, details
            FROM sync_events
            WHERE work_id = ?
              AND chapter_number = ?
              AND source = 'memory_card'
              AND target_id IS NOT NULL
            ORDER BY id DESC
            """,
            (work_id, chapter_number),
        ).fetchall()
        created_thread_ids = [
            int(row["target_id"])
            for row in rows
            if row["target_type"] == "plot_thread"
            and row["action"] == "create_foreshadow"
            and row["target_id"] is not None
        ]
        resolved_thread_ids = [
            int(row["target_id"])
            for row in rows
            if row["target_type"] == "plot_thread"
            and row["action"] == "resolve_foreshadow"
            and row["target_id"] is not None
        ]
        timeline_ids = [
            int(row["target_id"])
            for row in rows
            if row["target_type"] == "timeline"
            and row["action"] == "create_timeline_event"
            and row["target_id"] is not None
        ]
        historical_fact_ids = [
            int(row["target_id"])
            for row in rows
            if row["target_type"] == "historical_fact"
            and row["action"] == "create_historical_fact"
            and row["target_id"] is not None
        ]
        for thread_id in resolved_thread_ids:
            conn.execute(
                """
                UPDATE plot_threads
                SET status = 'open', actual_resolve_chapter = NULL, updated_at = ?
                WHERE id = ?
                  AND work_id = ?
                  AND status = 'resolved'
                  AND actual_resolve_chapter = ?
                """,
                (timestamp, thread_id, work_id, chapter_number),
            )
        for thread_id in created_thread_ids:
            conn.execute(
                "DELETE FROM plot_threads WHERE id = ? AND work_id = ?",
                (thread_id, work_id),
            )
        for timeline_id in timeline_ids:
            conn.execute(
                "DELETE FROM timeline WHERE id = ? AND work_id = ?",
                (timeline_id, work_id),
            )
        for fact_id in historical_fact_ids:
            conn.execute(
                "DELETE FROM historical_facts WHERE id = ? AND work_id = ?",
                (fact_id, work_id),
            )
        for row in rows:
            if row["target_type"] != "character" or row["action"] != "update_character_state":
                continue
            character_id = int(row["target_id"])
            try:
                details = json.loads(row["details"] or "{}")
            except json.JSONDecodeError:
                continue
            old_values = details.get("old_values") if isinstance(details, dict) else None
            if not isinstance(old_values, dict):
                continue
            current = conn.execute(
                """
                SELECT last_changed_chapter
                FROM characters
                WHERE id = ? AND work_id = ?
                """,
                (character_id, work_id),
            ).fetchone()
            if current is None or Repository._optional_int(current["last_changed_chapter"]) != chapter_number:
                continue
            conn.execute(
                """
                UPDATE characters
                SET current_goal = ?, current_fear = ?, current_state = ?,
                    relationship_stage = ?, secret_exposure = ?, arc_stage = ?,
                    arc_notes = ?, last_changed_chapter = ?, updated_at = ?
                WHERE id = ? AND work_id = ?
                """,
                (
                    old_values.get("current_goal", ""),
                    old_values.get("current_fear", ""),
                    old_values.get("current_state", ""),
                    old_values.get("relationship_stage", ""),
                    old_values.get("secret_exposure", ""),
                    old_values.get("arc_stage", ""),
                    old_values.get("arc_notes", ""),
                    Repository._optional_int(old_values.get("last_changed_chapter")),
                    timestamp,
                    character_id,
                    work_id,
                ),
            )
        conn.execute(
            """
            DELETE FROM sync_events
            WHERE work_id = ? AND chapter_number = ? AND source = 'memory_card'
            """,
            (work_id, chapter_number),
        )

    @staticmethod
    def _insert_world_rule(conn: sqlite3.Connection, work_id: int, data: dict[str, Any], timestamp: str) -> None:
        conn.execute(
            """
            INSERT INTO world_rules (
              work_id, rule_name, rule_content, limitations,
              forbidden_changes, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                work_id,
                data.get("rule_name", ""),
                data.get("rule_content", ""),
                data.get("limitations", ""),
                data.get("forbidden_changes", ""),
                timestamp,
                timestamp,
            ),
        )

    @staticmethod
    def _upsert_historical_profile_from_plan(
        conn: sqlite3.Connection,
        work_id: int,
        inputs: dict[str, Any],
        plan: dict[str, Any],
        timestamp: str,
    ) -> None:
        profile = plan.get("historical_profile")
        if isinstance(profile, dict) and any(str(profile.get(key) or "").strip() for key in HISTORICAL_PROFILE_FIELDS):
            Repository._upsert_historical_profile(conn, work_id, profile, timestamp)
        elif is_historical_inputs(inputs):
            Repository._upsert_historical_profile(conn, work_id, default_historical_profile(inputs, plan), timestamp)

    @staticmethod
    def _upsert_historical_profile(
        conn: sqlite3.Connection,
        work_id: int,
        profile: dict[str, Any],
        timestamp: str,
    ) -> None:
        profile = compact_historical_profile(profile)
        columns = ["work_id", *HISTORICAL_PROFILE_FIELDS, "created_at", "updated_at"]
        placeholders = ", ".join("?" for _ in columns)
        updates = ",\n              ".join(
            f"{column} = excluded.{column}"
            for column in [*HISTORICAL_PROFILE_FIELDS, "updated_at"]
        )
        conn.execute(
            f"""
            INSERT INTO historical_profiles ({", ".join(columns)})
            VALUES ({placeholders})
            ON CONFLICT(work_id) DO UPDATE SET
              {updates}
            """,
            (
                work_id,
                *(profile.get(key, "") for key in HISTORICAL_PROFILE_FIELDS),
                timestamp,
                timestamp,
            ),
        )

    @staticmethod
    def _upsert_plan_world_rule(conn: sqlite3.Connection, work_id: int, data: dict[str, Any], timestamp: str) -> None:
        rule_name = str(data.get("rule_name", "") or "").strip()
        if not rule_name:
            return
        row = None
        rule_id = Repository._optional_int(data.get("id"))
        if rule_id:
            row = conn.execute(
                "SELECT id FROM world_rules WHERE work_id = ? AND id = ?",
                (work_id, rule_id),
            ).fetchone()
        if row is None:
            row = conn.execute(
                "SELECT id FROM world_rules WHERE work_id = ? AND rule_name = ?",
                (work_id, rule_name),
            ).fetchone()
        if row is None:
            Repository._insert_world_rule(conn, work_id, data, timestamp)
            return
        conn.execute(
            """
            UPDATE world_rules
            SET rule_name = ?, rule_content = ?, limitations = ?, forbidden_changes = ?,
                updated_at = ?
            WHERE id = ? AND work_id = ?
            """,
            (
                rule_name,
                data.get("rule_content", ""),
                data.get("limitations", ""),
                data.get("forbidden_changes", ""),
                timestamp,
                row["id"],
                work_id,
            ),
        )

    def _update_chapter_text(self, work_id: int, chapter_id: int, **fields: Any) -> None:
        allowed = {
            "title",
            "title_source",
            "title_locked",
            "title_reason",
            "title_status",
            "title_quality_json",
            "draft",
            "final_text",
            "ending_hook",
            "handoff",
            "memory_json",
            "status",
        }
        updates = {key: value for key, value in fields.items() if key in allowed and value is not None}
        updates["updated_at"] = now_text()
        assignments = ", ".join(f"{key} = ?" for key in updates)
        assignments += ", revision = revision + 1"
        params = list(updates.values()) + [chapter_id]
        with connect(self._db_path_for_work(work_id)) as conn:
            conn.execute(f"UPDATE chapters SET {assignments} WHERE id = ?", params)
            conn.commit()

    @staticmethod
    def _optional_int(value: Any) -> int | None:
        if value in (None, ""):
            return None
        try:
            return int(value)
        except (TypeError, ValueError):
            return None
