"""배포 전 필수 스키마·XP 정책 검사 (읽기 전용).

새 버전이 트래픽을 받기 전에 한 번만 실행한다. API 요청마다 실행하지 않는다.
- 배포 담당자: python -m backend.scripts.check_deploy_schema   (누락 시 종료 코드 1)
- 앱 기동: PLAYMATE_SCHEMA_CHECK=strict이면 누락 시 기동 실패(운영 기본값)
- 기동 결과: GET /health/schema (상세 내용은 서버 로그와 위 스크립트로 확인)

검사 순서: 기본 스키마(000·001) → 023 → 024 → 025 → 027 → 037 → 040 → 044 → 045 → web-notifications → 071 → 072(경고) → 073 → 074(경고)
→ 079(경고, PLAYMATE_ANONYMOUS_MESSAGE_DM_ENABLED가 켜져 있을 때만).
정책 값은 읽기만 한다. 누락을 고정 기본값으로 채우지 않는다.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)

# 000·001이 만드는 기본 테이블 (게시판·회원·XP 이력)
# 게시판 이미지(post_images)는 037에서 post_attachments로 옮겨졌고 044에서 호환 뷰를 제거했다.
# 좋아요·스크랩·신고(post_likes·post_scraps·post_reports)는 045에서 post_reactions로 합쳤다.
BASE_TABLES = (
    "members", "posts", "comments", "boards",
    "member_levels", "member_xp_history", "recruits", "recruit_members",
)
# 기본 테이블 중 코드가 직접 쓰는 컬럼 (예전 로컬 DB에 빠져 있던 것)
BASE_COLUMNS = (
    ("career", "details"),
    ("career", "poll_options"),
    ("career", "category_code"),
    ("career", "subcategory_code"),
    ("posts", "is_anonymous"),
    ("post_attachments", "attachment_scope"),
    ("member_xp_history", "history_id"),
    ("member_xp_history", "created_at"),
    ("comments", "parent_comment_id"),
    ("comments", "reply_to_comment_id"),
    ("recruits", "details"),
    ("recruit_programs", "meetup_curriculum_version"),
    ("recruit_programs", "meetup_curriculum_items"),
    ("member_board_visit_events", "board_id"),
    ("boards", "deleted_at"),
    ("comment_likes", "member_id"),
)
# 위 컬럼 중 000·026이 아닌 별도 마이그레이션이 만드는 것: 누락 시 표시할 (출처, 안내할 SQL 파일)
COLUMN_FIXES = {
    **{("career", column): ("040", "database/sql/040_career_table_cutover.sql 적용")
       for column in ("details", "poll_options", "category_code", "subcategory_code")},
    ("posts", "is_anonymous"): ("037", "database/sql/037_career_board_consolidation.sql 적용"),
    ("post_attachments", "attachment_scope"): ("037", "database/sql/037_career_board_consolidation.sql 적용"),
    ("comments", "reply_to_comment_id"): ("041", "database/sql/041_comment_reply_target.sql 적용"),
    ("recruits", "details"): ("042", "database/sql/042_recruit_category_details_consolidation.sql 적용"),
    ("recruit_programs", "meetup_curriculum_version"): ("043", "database/sql/043_recruit_curricula_consolidation.sql 적용"),
    ("recruit_programs", "meetup_curriculum_items"): ("043", "database/sql/043_recruit_curricula_consolidation.sql 적용"),
    ("member_board_visit_events", "board_id"): ("044", "database/sql/044_board_table_cleanup.sql 적용(회원별 방문 횟수 이관)"),
    ("boards", "deleted_at"): ("069", "database/sql/069_board_soft_delete.sql 적용(관리자 게시판 삭제)"),
    ("comment_likes", "member_id"): ("070", "database/sql/070_comment_likes.sql 적용(댓글 좋아요)"),
}
# Web notification contract (035, 059, 070). No new migration is needed.
WEB_NOTIFICATION_COLUMNS = {
    "user_notifications": (
        "notification_id", "receiver_member_id", "actor_member_id", "notification_type",
        "title", "body", "post_id", "comment_id", "dm_message_id", "achievement_id",
        "event_key", "created_at", "read_at", "dismissed_at",
    ),
    "notification_preferences": ("member_id", "notification_type", "enabled"),
    "comment_likes": ("comment_id", "member_id"),
    "members": ("member_id", "member_status", "role_code", "nickname"),
    "posts": ("post_id", "board_id", "author_member_id", "post_type", "post_status", "deleted_at", "title"),
    "comments": ("comment_id", "post_id", "author_member_id", "body", "deleted_at", "is_anonymous", "parent_comment_id", "reply_to_comment_id"),
    "boards": ("board_id", "deleted_at", "scope_type", "read_policy", "institution_id", "program_id", "cohort_id"),
    "member_enrollments": ("member_id", "cohort_id", "enrollment_status"),
    "cohorts": ("cohort_id", "institution_id", "program_id"),
    "post_reactions": ("post_id", "member_id", "reaction_type"),
    "recruits": ("post_id",),
}
WEB_NOTIFICATION_FIX = "기존 035·059·070 및 게시판/교육기관 스키마 계약 확인 (자동 DDL 금지)"

BASE_COLUMN_FIX = ("000·001", "database/sql/000_baseline_schema.sql·026_baseline_followups.sql 재실행")
# 071 맛집 API가 읽는 테이블
RESTAURANT_TABLES = (
    "restaurant_categories", "restaurants", "restaurant_reviews", "restaurant_scraps", "restaurant_import_runs",
)
RESTAURANT_IMPORT_COLUMNS = {
    ("restaurants", "source_content_sha256"),
    *(("restaurant_import_runs", name) for name in (
        "source_kind", "source_sha256", "import_mode", "source_snapshot_at", "source_collected_at",
        "applied_at", "input_rows", "result_counts",
    )),
}
# 027 지급 한도
REQUIRED_LIMITS = ("POST_DAILY_COUNT", "COMMENT_DAILY_COUNT", "POST_LIKE_XP_PER_POST")


def required_award_types() -> tuple[str, ...]:
    """코드가 지급 시 읽는 xp_award_policies 행. 연속 출석 STREAK_<일수>는 선택(없으면 보너스 없음)."""
    from backend.app.services.meetup_xp_service import MEETUP_REWARD_TYPES
    from backend.app.services.skill_xp_service import SKILL_ACTIVITY_TYPES

    types = {
        "ATTEND", "POST", "COMMENT", "REPLY", "POST_LIKE",
        "CAREER_DOCUMENT", "CAREER_INTERVIEW", "CAREER_SUCCESS", "CAREER_GUIDE", "CAREER_SPEC_PUBLIC",
    }
    types.update(f"MEETUP_{reward}" for reward in MEETUP_REWARD_TYPES)
    types.update(f"SKILL_{kind}" for kind in SKILL_ACTIVITY_TYPES)
    return tuple(sorted(types))


@dataclass
class Issue:
    level: str          # "error" 배포 차단 / "warning" 호환 동작
    step: str           # 000·001, 023, 024, 025, 027
    message: str
    fix: str


@dataclass
class Report:
    issues: list[Issue] = field(default_factory=list)
    checked: list[str] = field(default_factory=list)

    @property
    def errors(self) -> list[Issue]:
        return [issue for issue in self.issues if issue.level == "error"]

    @property
    def ok(self) -> bool:
        return not self.errors

    def lines(self) -> list[str]:
        out = [f"검사: {' → '.join(self.checked)}"]
        if not self.issues:
            out.append("결과: 필수 스키마·정책 모두 확인")
        for issue in self.issues:
            mark = "오류" if issue.level == "error" else "경고"
            out.append(f"[{mark}][{issue.step}] {issue.message}\n    조치: {issue.fix}")
        return out


def _rows(cursor, sql, params=None):
    cursor.execute(sql, params)
    return cursor.fetchall()


def _has_restaurant_source_key(cursor) -> bool:
    rows = _rows(cursor, """
        SELECT 1
        FROM pg_catalog.pg_constraint AS c
        JOIN pg_catalog.pg_index AS i ON i.indexrelid = c.conindid
        JOIN pg_catalog.pg_attribute AS kind
          ON kind.attrelid = c.conrelid AND kind.attname = 'source_kind'
        JOIN pg_catalog.pg_attribute AS record
          ON record.attrelid = c.conrelid AND record.attname = 'source_record_id'
        WHERE c.conrelid = pg_catalog.to_regclass('public.restaurants')
          AND c.contype = 'u' AND c.convalidated AND NOT c.condeferrable
          AND i.indisvalid AND i.indisready
          AND c.conkey = ARRAY[kind.attnum, record.attnum]
          AND kind.attnotnull AND record.attnotnull
          AND pg_catalog.format_type(kind.atttypid, kind.atttypmod) = 'character varying(16)'
          AND pg_catalog.format_type(record.atttypid, record.atttypmod) = 'character varying(64)'
          AND NOT EXISTS (
              SELECT 1 FROM pg_catalog.pg_attribute AS legacy
              WHERE legacy.attrelid = c.conrelid
                AND legacy.attname = 'kakao_place_id' AND NOT legacy.attisdropped
          )
    """)
    return bool(rows)


IMPORT_MODE_CHECK = ("CHECK (((import_mode)::text = ANY ((ARRAY['INITIAL'::character varying, "
                     "'SNAPSHOT'::character varying])::text[])))")
IMPORT_MODE_SNAPSHOT_CHECK = (
    "CHECK ((((((import_mode)::text = 'SNAPSHOT'::text) AND (source_snapshot_at IS NOT NULL)) OR "
    "(((import_mode)::text = 'INITIAL'::text) AND (source_snapshot_at IS NULL))) IS TRUE))"
)
IMPORT_INITIAL_INDEX = ("CREATE UNIQUE INDEX uq_restaurant_import_runs_initial ON public.restaurant_import_runs "
                        "USING btree (source_kind) WHERE ((import_mode)::text = 'INITIAL'::text)")
RESTAURANT_IMPORT_KEYS = {
    ("p", "PRIMARY KEY (source_kind, source_sha256)"),
    ("u", "UNIQUE (source_kind, source_snapshot_at)"),
    ("c", IMPORT_MODE_CHECK),
    ("c", IMPORT_MODE_SNAPSHOT_CHECK),
    ("i", IMPORT_INITIAL_INDEX),
    ("n", "import_mode NOT NULL"),
}


def _has_restaurant_import_keys(cursor) -> bool:
    """파일 해시 PK, 출처별 스냅샷 UNIQUE, 적재 모드(INITIAL만 스냅샷 시각 NULL), 출처별 INITIAL 1건.

    이전 071(import_mode 없음, 스냅샷 시각 NOT NULL 또는 NULL 무제한)은 여기서 걸린다.
    """
    rows = _rows(cursor, """
        SELECT c.contype::text, pg_catalog.pg_get_constraintdef(c.oid)
        FROM pg_catalog.pg_constraint AS c
        LEFT JOIN pg_catalog.pg_index AS i ON i.indexrelid = c.conindid
        WHERE c.conrelid = pg_catalog.to_regclass('public.restaurant_import_runs')
          AND c.contype IN ('p', 'u', 'c') AND c.convalidated AND NOT c.condeferrable
          AND (c.contype = 'c' OR (i.indisvalid AND i.indisready))
        UNION ALL
        SELECT 'i', pg_catalog.pg_get_indexdef(i.indexrelid)
        FROM pg_catalog.pg_index AS i
        WHERE i.indrelid = pg_catalog.to_regclass('public.restaurant_import_runs')
          AND i.indisunique AND i.indisvalid AND i.indisready
        UNION ALL
        SELECT 'n', 'import_mode NOT NULL'
        FROM pg_catalog.pg_attribute AS a
        WHERE a.attrelid = pg_catalog.to_regclass('public.restaurant_import_runs')
          AND a.attname = 'import_mode' AND a.attnotnull AND NOT a.attisdropped
    """)
    return RESTAURANT_IMPORT_KEYS <= {tuple(row) for row in rows}


VISIBLE_DISTANCE_CHECK = "CHECK ((((visibility)::text <> 'VISIBLE'::text) OR (distance_m <= 1000)))"


def _has_restaurant_visible_distance_check(cursor) -> bool:
    """공개 행의 표시 거리 1000m 이하 제약(ck_restaurants_visible_distance)이 검증된 상태로 있는지."""
    rows = _rows(cursor, """
        SELECT 1 FROM pg_catalog.pg_constraint AS c
        WHERE c.conrelid = pg_catalog.to_regclass('public.restaurants')
          AND c.conname = 'ck_restaurants_visible_distance' AND c.contype = 'c' AND c.convalidated
          AND pg_catalog.pg_get_constraintdef(c.oid) = %s
    """, (VISIBLE_DISTANCE_CHECK,))
    return bool(rows)


def check_schema(cursor) -> Report:
    """읽기 전용 커서로 필수 스키마·정책을 검사한다(쓰기 없음)."""
    report = Report()
    tables = {row[0] for row in _rows(
        cursor, "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'")}
    columns = {(row[0], row[1]) for row in _rows(
        cursor, "SELECT table_name, column_name FROM information_schema.columns WHERE table_schema = 'public'")}

    # 1. 기본 스키마
    report.checked.append("000·001")
    for table in BASE_TABLES:
        if table not in tables:
            report.issues.append(Issue("error", "000·001", f"기본 테이블 {table} 없음",
                                       "database/sql/000_baseline_schema.sql, 001_board_mvp.sql 적용"))
    if "recruit_programs" not in tables:
        report.issues.append(Issue("error", "012", "recruit_programs 테이블 없음",
                                   "database/sql/012_recruit_programs.sql 적용 후 043 확인"))
    for table, column in BASE_COLUMNS:
        if table in tables and (table, column) not in columns:
            step, fix = COLUMN_FIXES.get((table, column), BASE_COLUMN_FIX)
            report.issues.append(Issue("error", step, f"{table}.{column} 컬럼 없음", fix))
    if "boards" in tables:
        for column in ("course_code", "cohort"):
            if ("boards", column) not in columns:
                report.issues.append(Issue("error", "018", f"boards.{column} 컬럼 없음",
                                           "database/sql/018_course_cohort_boards.sql 적용"))

    # 2. 023 지급량
    report.checked.append("023")
    if "xp_award_policies" not in tables:
        report.issues.append(Issue("error", "023", "xp_award_policies 테이블 없음",
                                   "database/sql/023_xp_award_policies.sql 적용 후 027 적용"))
    else:
        present = {row[0] for row in _rows(cursor, "SELECT activity_type FROM xp_award_policies")}
        for name in required_award_types():
            if name not in present:
                source = "027_xp_rule_policies.sql" if name.startswith("SKILL_") else "023_xp_award_policies.sql"
                report.issues.append(Issue("error", "023", f"지급 정책 행 {name} 없음",
                                           f"database/sql/{source} 재실행(설정값 유지, 누락 행만 추가)"))

    # 3. 024 회원별 방문 (없으면 기존 기본 정렬·전체 통계로 동작)
    #    회원별 횟수는 044부터 방문 기록(member_board_visit_events.board_id)에서 집계한다.
    report.checked.append("024")
    if "member_board_visit_events" not in tables:
        report.issues.append(Issue("warning", "024", "member_board_visit_events 없음 — 기본 게시판 정렬·전체 방문 통계로 동작",
                                   "회원별 정렬이 필요하면 database/sql/024_member_board_visits.sql, 044_board_table_cleanup.sql 적용"))

    # 4. 025 레벨 기준
    report.checked.append("025")
    if "level_policies" not in tables:
        report.issues.append(Issue("error", "025", "level_policies 테이블 없음(레벨 계산 API 503)",
                                   "database/sql/025_level_policies.sql 적용"))
    else:
        from fastapi import HTTPException
        from backend.app.services.xp_service import validate_level_thresholds

        for level_type in ("OVERALL", "SKILL"):
            rows = _rows(cursor, "SELECT level, min_xp FROM level_policies WHERE level_type = %s", (level_type,))
            try:
                thresholds = validate_level_thresholds(rows)
            except HTTPException:
                report.issues.append(Issue("error", "025", f"{level_type} 레벨 기준이 비었거나 1레벨 0XP부터 이어지지 않음",
                                           "level_policies 행을 확인하거나 025 재실행(누락 행만 추가)"))
                continue
            if level_type == "OVERALL" and len(thresholds) > 4:
                capped = _rows(cursor, """
                    SELECT 1 FROM pg_constraint
                    WHERE conrelid = 'public.member_levels'::regclass AND contype = 'c'
                      AND pg_get_constraintdef(oid) LIKE '%%level <= 4%%'""")
                if capped:
                    report.issues.append(Issue("error", "025", "종합 레벨 5 이상 정책이 있으나 member_levels 레벨 상한(4) 제약이 남아 있음",
                                               "database/sql/025_level_policies.sql 재실행(제약 완화)"))

    # 5. 027 지급 한도
    report.checked.append("027")
    if "xp_limit_policies" not in tables:
        report.issues.append(Issue("error", "027", "xp_limit_policies 테이블 없음(글·댓글 XP 누락, 좋아요 503)",
                                   "database/sql/027_xp_rule_policies.sql 적용"))
    else:
        present = {row[0] for row in _rows(cursor, "SELECT limit_key FROM xp_limit_policies")}
        for key in REQUIRED_LIMITS:
            if key not in present:
                report.issues.append(Issue("error", "027", f"지급 한도 행 {key} 없음",
                                           "database/sql/027_xp_rule_policies.sql 재실행(설정값 유지, 누락 행만 추가)"))

    # 6. 037 게시판 이미지 저장 위치
    report.checked.append("037")
    if "post_attachments" not in tables:
        report.issues.append(Issue("error", "037", "post_attachments 테이블 없음(게시판 이미지 저장·조회 실패)",
                                   "database/sql/037_career_board_consolidation.sql 적용 후 044 적용"))

    report.checked.append("040")
    for table in ("career", "career_lab_poll_votes"):
        if table not in tables:
            report.issues.append(Issue("error", "040", f"{table} 테이블 없음",
                                       "database/sql/040_career_table_cutover.sql 적용"))

    # 7. 044 게시판 정리: 방문 기록 board_id는 BASE_COLUMNS에서 확인한다(024 테이블이 있을 때).
    report.checked.append("044")

    # 8. 045 게시글 반응(좋아요·스크랩·신고)
    report.checked.append("045")
    if "post_reactions" not in tables:
        report.issues.append(Issue("error", "045", "post_reactions 테이블 없음(좋아요·스크랩·신고 실패)",
                                   "database/sql/045_post_reactions.sql 적용"))

    # 9. Web notification contract: only read catalog metadata.
    report.checked.append("web-notifications")
    for table, required in WEB_NOTIFICATION_COLUMNS.items():
        if table not in tables:
            report.issues.append(Issue("error", "web-notifications", f"{table} 테이블 없음", WEB_NOTIFICATION_FIX))
            continue
        for column in required:
            if (table, column) not in columns and (table, column) not in BASE_COLUMNS:
                report.issues.append(Issue("error", "web-notifications", f"{table}.{column} 컬럼 없음", WEB_NOTIFICATION_FIX))
    if "user_notifications" in tables:
        # Match a valid unique partial index usable by ON CONFLICT, not merely its name.
        unique_event_index = _rows(cursor, """
            SELECT 1 FROM pg_index AS i
            JOIN pg_class AS t ON t.oid = i.indrelid
            JOIN pg_namespace AS s ON s.oid = t.relnamespace
            WHERE s.nspname = 'public' AND t.relname = 'user_notifications'
              AND i.indisunique AND i.indisvalid AND i.indisready AND i.indimmediate
              AND i.indnkeyatts = 2 AND i.indexprs IS NULL
              AND pg_get_indexdef(i.indexrelid, 1, true) = 'receiver_member_id'
              AND pg_get_indexdef(i.indexrelid, 2, true) = 'event_key'
              AND regexp_replace(lower(pg_get_expr(i.indpred, i.indrelid)), '[()[:space:]]', '', 'g') = 'event_keyisnotnull'
        """)
        if not unique_event_index:
            report.issues.append(Issue("error", "web-notifications", "user_notifications 중복 방지 인덱스 없음 또는 무효", WEB_NOTIFICATION_FIX))

    # 10. 071 맛집 (음식 종류·음식점·수강생 후기·스크랩). 백엔드 배포 전에 마이그레이션을 먼저 적용한다.
    report.checked.append("071")
    for table in RESTAURANT_TABLES:
        if table not in tables:
            report.issues.append(Issue("error", "071", f"{table} 테이블 없음(맛집 API 실패)",
                                       "database/sql/071_restaurants.sql 적용"))
    if "restaurants" in tables and not _has_restaurant_source_key(cursor):
        report.issues.append(Issue(
            "error", "071", "restaurants 공공데이터 출처 복합 키 구조 누락 또는 불일치",
            "공공데이터용 071 적용 이력과 restaurants 구조 확인",
        ))
    for table, column in sorted(RESTAURANT_IMPORT_COLUMNS):
        if table in tables and (table, column) not in columns:
            report.issues.append(Issue(
                "error", "071", f"{table}.{column} 적재 이력 구조 누락",
                "공공데이터용 071 적용 이력과 적재 구조 확인",
            ))
    if "restaurant_import_runs" in tables and not _has_restaurant_import_keys(cursor):
        report.issues.append(Issue(
            "error", "071", "restaurant_import_runs 파일 해시·스냅샷 키 또는 적재 모드(INITIAL/SNAPSHOT) 제약 누락",
            "공공데이터용 071 적용 이력과 적재 구조 확인",
        ))
    if "restaurants" in tables and not _has_restaurant_visible_distance_check(cursor):
        report.issues.append(Issue(
            "error", "071", "restaurants 공개 거리 제약(ck_restaurants_visible_distance) 누락",
            "최신 071 적용 이력과 restaurants 구조 확인",
        ))
    # 11. 072 익명 쪽지: 없으면 쪽지 API만 503이고 다른 기능은 그대로 동작하므로 경고로 표시한다.
    report.checked.append("072")
    if "anonymous_messages" not in tables:
        report.issues.append(Issue("warning", "072", "anonymous_messages 테이블 없음(익명 쪽지 API 503)",
                                   "database/sql/072_anonymous_messages.sql 적용"))

    # 12. 073 차단·신고: 게시글 신고 화면이 공통 신고 API(/api/reports)를 쓰므로 content_reports가 없으면
    #     기존 게시글 신고까지 실패한다 → 오류. 차단 컬럼은 쪽지 기능에만 영향 → 경고.
    report.checked.append("073")
    if "content_reports" not in tables:
        report.issues.append(Issue("error", "073", "content_reports 테이블 없음(게시글·댓글·쪽지 신고 실패)",
                                   "072 적용 후 database/sql/073_message_blocks_reports.sql 적용"))
    if "anonymous_messages" in tables and ("anonymous_messages", "hidden_for_receiver") not in columns:
        report.issues.append(Issue("warning", "073", "anonymous_messages.hidden_for_receiver 없음(익명 쪽지 API 503)",
                                   "database/sql/073_message_blocks_reports.sql 적용"))
    if "member_blocks" in tables and ("member_blocks", "block_id") not in columns:
        report.issues.append(Issue("warning", "073", "member_blocks.block_id 없음(쪽지 차단 API 503)",
                                   "database/sql/073_message_blocks_reports.sql 적용"))

    # 13. 074 쪽지 대화방: 쪽지 화면만 영향(대화방 목록·답장 503) → 경고. 072가 없으면 072 경고만 남긴다.
    report.checked.append("074")
    if "anonymous_messages" in tables:
        missing = [table for table in ("anonymous_conversations", "anonymous_conversation_blocks")
                   if table not in tables]
        if ("anonymous_messages", "conversation_id") not in columns:
            missing.append("anonymous_messages.conversation_id")
        if missing:
            report.issues.append(Issue("warning", "074", f"{', '.join(missing)} 없음(쪽지 대화방 API 503)",
                                       "073 적용 후 database/sql/074_anonymous_conversations.sql 적용"))

    # 14. 079 익명 쪽지 DM 알림 후보(#250): 플래그가 꺼져 있으면 검사하지 않는다(079 없이도 정상 동작).
    #     켜져 있는데 079가 없거나 다르면 쪽지는 그대로 동작하고 알림 후보만 등록하지 않으므로 경고로 남긴다.
    from backend.app.core import anonymous_message_dm

    #     마지막 단계이므로, 이 검사의 SQL 오류로 트랜잭션이 중단돼도 앞선 필수 검사 결과에는 영향이 없다.
    if anonymous_message_dm.anonymous_message_dm_enabled():
        report.checked.append("079")
        fix = "074 적용 후 database/sql/079_anonymous_message_dm_notifications.sql 적용, 이후 백엔드 재시작"
        try:
            ready = anonymous_message_dm.query_schema_ready(cursor)
        except Exception as exc:
            sqlstate = _sql_error_state(exc)
            if sqlstate is None or sqlstate[:2] not in _ISOLATED_079_ERROR_CLASSES:
                raise  # 연결 끊김·DB 종료·내부 오류는 기존처럼 검사 실패로 처리한다
            report.issues.append(Issue(
                "warning", "079", f"익명 쪽지 DM 알림 스키마를 확인하지 못함(SQLSTATE {sqlstate}, 쪽지는 정상)", fix,
            ))
        else:
            if not ready:
                report.issues.append(Issue(
                    "warning", "079",
                    "익명 쪽지 DM 알림 스키마 없음 또는 불일치(쪽지는 정상, DM 알림 후보 미등록)", fix,
                ))
    return report


# 079 준비 확인에서만 경고로 낮추는 SQLSTATE 분류: 42 권한·객체·문법(예상 밖 카탈로그 차이), 0A 미지원 기능, 22 데이터 오류.
_ISOLATED_079_ERROR_CLASSES = frozenset({"42", "0A", "22"})


def _sql_error_state(exc: BaseException) -> str | None:
    """psycopg(v3)·psycopg2 서버 오류의 SQLSTATE. 서버가 보낸 SQL 오류가 아니면 None."""
    state = getattr(exc, "sqlstate", None) or getattr(exc, "pgcode", None)
    return state if isinstance(state, str) and len(state) == 5 else None


def run_check() -> Report:
    """설정된 DB에 읽기 전용으로 접속해 검사한다."""
    from backend.app.core.database import get_db_connection

    with get_db_connection() as conn:
        conn.read_only = True
        with conn.cursor() as cursor:
            return check_schema(cursor)


def check_mode() -> str:
    """off | warn | strict. 운영(APP_ENV 미설정 포함) 기본 strict, 개발 warn, 테스트 off."""
    mode = os.getenv("PLAYMATE_SCHEMA_CHECK", "").strip().lower()
    if mode in {"off", "warn", "strict"}:
        return mode
    env = os.getenv("APP_ENV", "production").lower()
    return {"test": "off", "development": "warn"}.get(env, "strict")


def startup_check() -> dict:
    """앱 기동 시 1회 실행. strict에서 오류가 있으면 RuntimeError로 기동을 막는다."""
    mode = check_mode()
    if mode == "off":
        return {"status": "skipped"}
    try:
        report = run_check()
    except Exception as exc:  # DB 접속 실패도 배포 차단 대상
        logger.error("배포 스키마 검사를 실행하지 못했습니다: %s", type(exc).__name__)
        if mode == "strict":
            raise RuntimeError("배포 스키마 검사 실패: DB에 접속할 수 없습니다.") from exc
        return {"status": "unavailable"}
    for line in report.lines():
        (logger.warning if report.issues else logger.info)("[schema-check] %s", line)
    if not report.ok and mode == "strict":
        raise RuntimeError(
            "필수 스키마·XP 정책 누락으로 기동을 중단합니다: "
            + "; ".join(issue.message for issue in report.errors)
        )
    return {
        "status": "ok" if report.ok else "error",
        "errors": len(report.errors),
        "warnings": len(report.issues) - len(report.errors),
    }
