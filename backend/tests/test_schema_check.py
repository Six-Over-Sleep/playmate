"""배포 전 필수 스키마·XP 정책 검사(core/schema_check.py). DB에 접속하지 않는다."""

import re

import pytest

from backend.app.core import schema_check
from backend.app.core.schema_check import REQUIRED_LIMITS, check_schema, required_award_types


@pytest.fixture(autouse=True)
def isolate_anonymous_message_dm_flag(monkeypatch):
    """외부 프로세스의 #250 플래그가 기존 검사에 섞이지 않게 한다(079 ON/OFF는 test_anonymous_message_dm_250에서 검증)."""
    monkeypatch.delenv("PLAYMATE_ANONYMOUS_MESSAGE_DM_ENABLED", raising=False)


OVERALL = [(1, 0), (2, 100), (3, 500), (4, 1500)]
SKILL = [(1, 0), (2, 50), (3, 150), (4, 300), (5, 500)]


class FakeCursor:
    """information_schema·정책 테이블 조회만 흉내 내는 읽기 전용 커서."""

    def __init__(self, tables, awards=None, limits=None, levels=None, capped=False, missing_column=None,
                 restaurant_source_key=True, restaurant_import_keys=True, restaurant_visible_distance=True,
                 web_index=True):
        self.tables = set(tables)
        self.awards = awards if awards is not None else list(required_award_types())
        self.limits = limits if limits is not None else list(REQUIRED_LIMITS)
        self.levels = levels if levels is not None else {"OVERALL": OVERALL, "SKILL": SKILL}
        self.capped = capped
        self.missing_column = missing_column
        self.restaurant_source_key = restaurant_source_key
        self.restaurant_import_keys = restaurant_import_keys
        self.restaurant_visible_distance = restaurant_visible_distance
        self.web_index = web_index
        self.sql = []
        self.result = []

    def execute(self, sql, params=None):
        self.sql.append(" ".join(sql.split()))
        text = sql.lower()
        assert not re.search(r"\b(insert|update|delete|alter|create|drop)\b", text)
        if "information_schema.tables" in text:
            self.result = [(t,) for t in self.tables]
        elif "information_schema.columns" in text:
            self.result = list(schema_check.BASE_COLUMNS) + list(schema_check.RESTAURANT_IMPORT_COLUMNS) + [
                ("member_xp_history", "history_id"), ("member_xp_history", "created_at"),
                ("comments", "parent_comment_id"), ("comments", "reply_to_comment_id"),
                ("boards", "course_code"), ("boards", "cohort"),
                ("recruits", "details"),
                ("recruit_programs", "meetup_curriculum_version"),
                ("recruit_programs", "meetup_curriculum_items"),
                ("member_board_visit_events", "board_id"),
                ("anonymous_messages", "hidden_for_receiver"), ("member_blocks", "block_id"),
                ("anonymous_messages", "conversation_id"),
            ]
            self.result += [(table, column) for table, names in schema_check.WEB_NOTIFICATION_COLUMNS.items() for column in names]
            if self.missing_column in self.result:
                self.result = [column for column in self.result if column != self.missing_column]
        elif "from xp_award_policies" in text:
            self.result = [(a,) for a in self.awards]
        elif "from xp_limit_policies" in text:
            self.result = [(k,) for k in self.limits]
        elif "from level_policies" in text:
            self.result = list(self.levels.get(params[0], []))
        elif "source_record_id" in text and "pg_constraint" in text:
            self.result = [(1,)] if self.restaurant_source_key else []
        elif "restaurant_import_runs" in text and "pg_constraint" in text:
            self.result = sorted(schema_check.RESTAURANT_IMPORT_KEYS) if self.restaurant_import_keys else [
                # 이전 071: 키는 있으나 적재 모드 열·모드별 스냅샷 제약·INITIAL 1건 인덱스가 없다
                ("p", "PRIMARY KEY (source_kind, source_sha256)"),
                ("u", "UNIQUE (source_kind, source_snapshot_at)"),
            ]
        elif "ck_restaurants_visible_distance" in text:
            assert params == (schema_check.VISIBLE_DISTANCE_CHECK,)
            self.result = [(1,)] if self.restaurant_visible_distance else []
        elif "t.relname = 'user_notifications'" in text:
            assert "i.indisunique" in text and "i.indisvalid" in text
            assert "i.indpred" in text and "i.indnkeyatts = 2" in text
            self.result = [(1,)] if self.web_index else []
        elif "pg_constraint" in text:
            self.result = [(1,)] if self.capped else []
        else:
            raise AssertionError(sql)

    def fetchall(self):
        return self.result


ALL_TABLES = set(schema_check.BASE_TABLES) | {
    "xp_award_policies", "member_board_visit_events", "post_attachments", "post_reactions",
    "level_policies", "xp_limit_policies", "recruit_programs", "career", "career_lab_poll_votes",
    "anonymous_messages", "member_blocks", "content_reports",
    "anonymous_conversations", "anonymous_conversation_blocks",
} | set(schema_check.RESTAURANT_TABLES)

ALL_TABLES |= set(schema_check.WEB_NOTIFICATION_COLUMNS)


def test_complete_schema_passes_in_order_without_writes():
    cursor = FakeCursor(ALL_TABLES)
    report = check_schema(cursor)
    assert report.ok and report.issues == []
    assert report.checked == ["000·001", "023", "024", "025", "027", "037", "040", "044", "045", "web-notifications", "071", "072", "073", "074"]


@pytest.mark.parametrize("table", schema_check.RESTAURANT_TABLES)
def test_missing_restaurant_table_is_error_with_071(table):
    report = check_schema(FakeCursor(ALL_TABLES - {table}))
    assert not report.ok
    assert [(i.step, i.fix) for i in report.errors] == [("071", "database/sql/071_restaurants.sql 적용")]
    assert table in report.errors[0].message


def test_strict_startup_blocks_on_missing_restaurant_source_key(monkeypatch):
    monkeypatch.setattr(schema_check, "check_mode", lambda: "strict")
    monkeypatch.setattr(schema_check, "run_check", lambda: check_schema(
        FakeCursor(ALL_TABLES, restaurant_source_key=False)))
    report = schema_check.run_check()
    assert [issue.step for issue in report.errors] == ["071"]
    with pytest.raises(RuntimeError, match="restaurants"):
        schema_check.startup_check()


@pytest.mark.parametrize("column", sorted(schema_check.RESTAURANT_IMPORT_COLUMNS))
def test_missing_import_history_column_is_071_error(column):
    report = check_schema(FakeCursor(ALL_TABLES, missing_column=column))
    assert len(report.errors) == 1
    assert report.errors[0].step == "071"
    assert ".".join(column) in report.errors[0].message


def test_missing_import_history_keys_are_071_error():
    report = check_schema(FakeCursor(ALL_TABLES, restaurant_import_keys=False))
    assert len(report.errors) == 1
    assert report.errors[0].step == "071"
    assert "restaurant_import_runs" in report.errors[0].message
    assert "적재 모드" in report.errors[0].message


@pytest.mark.parametrize("missing", sorted(schema_check.RESTAURANT_IMPORT_KEYS))
def test_each_import_mode_key_is_required(monkeypatch, missing):
    # 모드 열 NOT NULL, 모드 값 CHECK, 모드별 스냅샷 NULL CHECK, 출처별 INITIAL 1건 인덱스 중 하나라도 없으면 071 오류
    cursor = FakeCursor(ALL_TABLES)
    execute = cursor.execute

    def without(sql, params=None):
        execute(sql, params)
        if "restaurant_import_runs" in sql and "pg_constraint" in sql:
            cursor.result = [row for row in cursor.result if row != missing]
    monkeypatch.setattr(cursor, "execute", without)
    report = check_schema(cursor)
    assert [issue.step for issue in report.errors] == ["071"]


def test_missing_visible_distance_check_is_071_error():
    # 이전 071(공개 거리 제약 없음)을 적용한 DB는 strict 기동 검사에서 막는다
    report = check_schema(FakeCursor(ALL_TABLES, restaurant_visible_distance=False))
    assert [(issue.step, issue.message) for issue in report.errors] == [
        ("071", "restaurants 공개 거리 제약(ck_restaurants_visible_distance) 누락")]


@pytest.mark.parametrize("column", ["course_code", "cohort"])
def test_missing_board_column_points_to_018(column):
    report = check_schema(FakeCursor(ALL_TABLES, missing_column=("boards", column)))
    assert not report.ok
    assert f"boards.{column}" in report.errors[0].message
    assert "018_course_cohort_boards.sql" in report.errors[0].fix


def test_missing_reply_target_column_points_to_041():
    """답글 대상 컬럼이 없으면(041 미적용) 기동 전에 오류로 알리고 041 파일을 안내한다."""
    report = check_schema(FakeCursor(ALL_TABLES, missing_column=("comments", "reply_to_comment_id")))
    assert not report.ok
    assert "comments.reply_to_comment_id" in report.errors[0].message
    assert "041_comment_reply_target.sql" in report.errors[0].fix
    # 출처도 000·001이 아니라 041로 표시한다(운영 기동 로그에서 원인 파일을 바로 알 수 있게).
    assert report.errors[0].step == "041"
    assert "[오류][041] comments.reply_to_comment_id 컬럼 없음" in "\n".join(report.lines())


@pytest.mark.parametrize("table,column,step", [
    ("career", "details", "040"),
    ("career", "poll_options", "040"),
    ("posts", "is_anonymous", "037"),
    ("post_attachments", "attachment_scope", "037"),
    ("recruits", "details", "042"),
    ("recruit_programs", "meetup_curriculum_version", "043"),
    ("recruit_programs", "meetup_curriculum_items", "043"),
])
def test_missing_meetup_column_points_to_migration(table, column, step):
    report = check_schema(FakeCursor(ALL_TABLES, missing_column=(table, column)))
    assert not report.ok
    assert any(i.step == step and f"{table}.{column}" in i.message for i in report.errors)


def test_missing_base_column_keeps_baseline_source():
    """041 외 기본 컬럼의 출처·안내 문구는 기존 그대로다."""
    report = check_schema(FakeCursor(ALL_TABLES, missing_column=("comments", "parent_comment_id")))
    assert not report.ok
    assert report.errors[0].step == "000·001"
    assert report.errors[0].fix == "database/sql/000_baseline_schema.sql·026_baseline_followups.sql 재실행"


def test_missing_027_table_is_error_with_sql_file():
    report = check_schema(FakeCursor(ALL_TABLES - {"xp_limit_policies"}))
    assert not report.ok
    assert any(i.step == "027" and "027_xp_rule_policies.sql" in i.fix for i in report.errors)


@pytest.mark.parametrize("missing", REQUIRED_LIMITS)
def test_each_missing_027_row_is_named(missing):
    report = check_schema(FakeCursor(ALL_TABLES, limits=[k for k in REQUIRED_LIMITS if k != missing]))
    assert [i.message for i in report.errors] == [f"지급 한도 행 {missing} 없음"]


def test_missing_award_row_points_to_its_migration():
    awards = [a for a in required_award_types() if a not in {"POST", "SKILL_QUIZ"}]
    report = check_schema(FakeCursor(ALL_TABLES, awards=awards))
    fixes = {i.message: i.fix for i in report.errors}
    assert "023_xp_award_policies.sql" in fixes["지급 정책 행 POST 없음"]
    assert "027_xp_rule_policies.sql" in fixes["지급 정책 행 SKILL_QUIZ 없음"]


def test_missing_044_visit_board_column_is_error():
    """024 방문 기록은 있는데 044(board_id)가 없으면 회원별 정렬이 멈추므로 기동 전에 알린다."""
    report = check_schema(FakeCursor(ALL_TABLES, missing_column=("member_board_visit_events", "board_id")))
    assert not report.ok
    assert report.errors[0].step == "044"
    assert "044_board_table_cleanup.sql" in report.errors[0].fix


def test_missing_post_attachments_is_error_with_037():
    report = check_schema(FakeCursor(ALL_TABLES - {"post_attachments"}))
    assert not report.ok
    assert any(i.step == "037" and "037_career_board_consolidation.sql" in i.fix for i in report.errors)


def test_missing_post_reactions_is_error_with_045():
    report = check_schema(FakeCursor(ALL_TABLES - {"post_reactions"}))
    assert not report.ok
    assert any(i.step == "045" and "045_post_reactions.sql" in i.fix for i in report.errors)


def test_old_reaction_tables_are_no_longer_required():
    """045에서 합친 예전 테이블은 없어도 오류가 아니다."""
    for table in ("post_likes", "post_scraps", "post_reports"):
        assert table not in schema_check.BASE_TABLES
    assert check_schema(FakeCursor(ALL_TABLES - {"post_likes", "post_scraps", "post_reports"})).ok


def test_post_images_view_is_no_longer_required():
    """044에서 post_images 호환 뷰를 제거했으므로 없어도 오류가 아니다."""
    assert "post_images" not in schema_check.BASE_TABLES
    assert check_schema(FakeCursor(ALL_TABLES - {"post_images"})).ok


def test_missing_024_is_warning_only():
    report = check_schema(FakeCursor(ALL_TABLES - {"member_board_visit_events"}))
    assert report.ok
    assert {i.level for i in report.issues} == {"warning"}


def test_invalid_or_capped_level_policy_is_error():
    report = check_schema(FakeCursor(ALL_TABLES, levels={"OVERALL": [(1, 0), (3, 500)], "SKILL": SKILL}))
    assert any(i.step == "025" for i in report.errors)
    five = OVERALL + [(5, 3000)]
    report = check_schema(FakeCursor(ALL_TABLES, levels={"OVERALL": five, "SKILL": SKILL}, capped=True))
    assert any("상한" in i.message for i in report.errors)


@pytest.mark.parametrize(
    "app_env,override,expected",
    [("production", "", "strict"), ("", "", "strict"), ("development", "", "warn"),
     ("test", "", "off"), ("production", "warn", "warn"), ("development", "strict", "strict")],
)
def test_check_mode(monkeypatch, app_env, override, expected):
    monkeypatch.setenv("APP_ENV", app_env) if app_env else monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.setenv("PLAYMATE_SCHEMA_CHECK", override)
    assert schema_check.check_mode() == expected


def test_strict_startup_blocks_on_missing_policy(monkeypatch):
    monkeypatch.setenv("PLAYMATE_SCHEMA_CHECK", "strict")
    monkeypatch.setattr(schema_check, "run_check",
                        lambda: check_schema(FakeCursor(ALL_TABLES - {"xp_limit_policies"})))
    with pytest.raises(RuntimeError, match="xp_limit_policies"):
        schema_check.startup_check()


def test_warn_startup_reports_without_blocking(monkeypatch):
    monkeypatch.setenv("PLAYMATE_SCHEMA_CHECK", "warn")
    monkeypatch.setattr(schema_check, "run_check",
                        lambda: check_schema(FakeCursor(ALL_TABLES - {"xp_limit_policies"})))
    assert schema_check.startup_check() == {"status": "error", "errors": 1, "warnings": 0}


def test_strict_startup_blocks_when_db_unreachable(monkeypatch):
    monkeypatch.setenv("PLAYMATE_SCHEMA_CHECK", "strict")

    def unreachable():
        raise OSError("connection refused")

    monkeypatch.setattr(schema_check, "run_check", unreachable)
    with pytest.raises(RuntimeError, match="DB"):
        schema_check.startup_check()


@pytest.mark.parametrize("table", ["user_notifications", "notification_preferences", "comment_likes"])
def test_web_notification_missing_table_blocks_deploy(table):
    report = check_schema(FakeCursor(ALL_TABLES - {table}))
    assert not report.ok
    assert any(i.step == "web-notifications" and table in i.message for i in report.errors)


@pytest.mark.parametrize("column", [
    ("user_notifications", "event_key"), ("user_notifications", "read_at"),
    ("notification_preferences", "enabled"), ("comments", "is_anonymous"),
    ("boards", "read_policy"), ("member_enrollments", "enrollment_status"),
])
def test_web_notification_missing_column_blocks_deploy(column):
    report = check_schema(FakeCursor(ALL_TABLES, missing_column=column))
    assert not report.ok
    assert any(i.step == "web-notifications" and ".".join(column) in i.message for i in report.errors)


def test_web_notification_unique_partial_index_is_required():
    report = check_schema(FakeCursor(ALL_TABLES, web_index=False))
    assert not report.ok
    assert any(i.step == "web-notifications" and "인덱스" in i.message for i in report.errors)


def test_missing_anonymous_messages_is_warning_only():
    """072 익명 쪽지 테이블이 없으면 경고만 남기고 기동은 막지 않는다(#213)."""
    report = check_schema(FakeCursor(ALL_TABLES - {"anonymous_messages"}))
    assert report.ok
    assert [(i.level, i.step) for i in report.issues] == [("warning", "072")]
    assert "072_anonymous_messages.sql" in report.issues[0].fix


def test_missing_content_reports_blocks_deploy():
    """게시글 신고 화면이 공통 신고 API를 쓰므로 073 신고 테이블이 없으면 기존 게시글 신고도 실패한다."""
    report = check_schema(FakeCursor(ALL_TABLES - {"content_reports"}))
    assert not report.ok
    assert [(issue.level, issue.step) for issue in report.issues] == [("error", "073")]
    assert "073_message_blocks_reports.sql" in report.issues[0].fix


@pytest.mark.parametrize("missing", [("anonymous_messages", "hidden_for_receiver"), ("member_blocks", "block_id")])
def test_missing_073_message_columns_are_warnings(missing):
    report = check_schema(FakeCursor(ALL_TABLES, missing_column=missing))
    assert report.ok
    assert [(issue.level, issue.step) for issue in report.issues] == [("warning", "073")]


@pytest.mark.parametrize("table", ["anonymous_conversations", "anonymous_conversation_blocks"])
def test_missing_074_conversation_tables_are_warnings(table):
    """074 대화방 구조가 없으면 쪽지 화면만 영향받으므로 경고로 남기고 기동은 막지 않는다(#213)."""
    report = check_schema(FakeCursor(ALL_TABLES - {table}))
    assert report.ok
    assert [(issue.level, issue.step) for issue in report.issues] == [("warning", "074")]
    assert table in report.issues[0].message and "074_anonymous_conversations.sql" in report.issues[0].fix


def test_missing_074_conversation_column_is_warning():
    report = check_schema(FakeCursor(ALL_TABLES, missing_column=("anonymous_messages", "conversation_id")))
    assert report.ok
    assert [(issue.level, issue.step) for issue in report.issues] == [("warning", "074")]
    assert "anonymous_messages.conversation_id" in report.issues[0].message
