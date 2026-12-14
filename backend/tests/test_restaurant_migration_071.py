"""071_restaurants.sql 정적 검토 (Issue #228). DB에 접속하지 않는다.

실제 PostgreSQL 적용 검증은 tests/integration/test_postgres_restaurants_071.py가 한다.
"""

import re
from pathlib import Path

from app.schemas.restaurant import RestaurantCategoryCode

ROOT = Path(__file__).resolve().parents[2]
SQL_DIR = ROOT / "database" / "sql"
MIGRATION = SQL_DIR / "071_restaurants.sql"
TEXT = MIGRATION.read_text(encoding="utf-8")
# 주석을 뺀 실행 SQL
CODE = "\n".join(line.split("--", 1)[0] for line in TEXT.splitlines())


def test_number_071_is_unique():
    assert [path.name for path in SQL_DIR.glob("071_*.sql")] == ["071_restaurants.sql"]


def test_single_transaction_and_rerunnable():
    assert CODE.strip().startswith("BEGIN;") and CODE.rstrip().endswith("COMMIT;")
    assert CODE.count("BEGIN;") == 1 and CODE.count("COMMIT;") == 1
    for table in ("restaurant_categories", "restaurants", "restaurant_reviews", "restaurant_scraps",
                  "restaurant_import_runs"):
        assert f"CREATE TABLE IF NOT EXISTS public.{table} (" in CODE
    # 실행 문장(줄 맨 앞)만 센다. 검증 블록의 기대 정의 문자열 안 CREATE INDEX는 제외
    statements = re.findall(r"^CREATE INDEX.*$", CODE, re.M)
    assert len(statements) == 5 and all(s.startswith("CREATE INDEX IF NOT EXISTS") for s in statements)
    assert "ON CONFLICT (category_code) DO NOTHING" in CODE


def test_only_new_tables_are_touched():
    assert not re.search(r"\b(ALTER|DROP|TRUNCATE|DELETE|UPDATE)\b", CODE, re.I), "기존 테이블·데이터를 바꾸지 않는다"
    created = set(re.findall(r"CREATE TABLE IF NOT EXISTS public\.(\w+)", CODE))
    assert created == {"restaurant_categories", "restaurants", "restaurant_reviews", "restaurant_scraps",
                       "restaurant_import_runs"}


def test_no_external_rating_review_or_image_columns():
    for word in ("kakao_rating", "source_rating", "review_count", "image", "photo", "raw_json", "external_review",
                 "phone", "license_no"):
        assert word not in CODE.lower(), word
    for table in ("restaurant_images", "restaurant_menus", "restaurant_review_images", "kakao_reviews"):
        assert table not in CODE
    assert not re.search(r"^\s*kakao_place_id\s", CODE, re.MULTILINE)


def test_required_constraints_present():
    for name in (
        "pk_restaurants", "uq_restaurants_source", "ck_restaurants_source_kind",
        "ck_restaurants_source_record_id", "fk_restaurants_category", "ck_restaurants_closed_hidden",
        "ck_restaurants_visible_distance",
        "ck_restaurants_business_status", "ck_restaurants_verification_result", "ck_restaurants_license_active_evidence",
        "ck_restaurants_visibility", "pk_restaurant_reviews", "uq_restaurant_reviews_restaurant_member",
        "ck_restaurant_reviews_rating", "ck_restaurant_reviews_content", "pk_restaurant_scraps",
        "fk_restaurant_reviews_member", "fk_restaurant_scraps_member",
    ):
        assert f"CONSTRAINT {name}" in CODE, name
    assert "CHECK (rating BETWEEN 1 AND 5)" in CODE
    assert "char_length(content) BETWEEN 1 AND 500" in CODE
    assert "visibility VARCHAR(8) NOT NULL DEFAULT 'HIDDEN'" in CODE
    assert "business_status VARCHAR(16) NOT NULL DEFAULT 'UNVERIFIED'" in CODE


def test_restaurant_rows_are_never_cascaded_away():
    assert "ON DELETE CASCADE" not in CODE, "후기·스크랩을 지키기 위해 음식점 FK는 CASCADE가 아니다"


def test_categories_match_schema_literal():
    insert = CODE.split("INSERT INTO public.restaurant_categories")[1].split("ON CONFLICT")[0]
    seeded = re.findall(r"\('([A-Z_]+)', '([^']+)', (\d)\)", insert)
    assert [code for code, _, _ in seeded] == list(RestaurantCategoryCode.__args__)
    assert [int(order) for _, _, order in seeded] == list(range(1, 9))


def test_existing_wrong_schema_is_not_hidden():
    assert "RAISE EXCEPTION '071 맛집 테이블 구조가 예상과 다름" in CODE
    assert "RAISE EXCEPTION '071 맛집 제약조건 누락 또는 정의가 다름" in CODE
    assert "RAISE EXCEPTION '071 맛집 FK에 연쇄 삭제가 있음" in CODE
    assert "RAISE EXCEPTION '071 맛집 인덱스 누락 또는 정의가 다름" in CODE
    assert "RAISE EXCEPTION '071 restaurant_categories" in CODE
    # 이름만이 아니라 실제 정의를 비교한다
    assert "pg_get_constraintdef(con.oid) = expected.definition" in CODE
    assert "pg_get_indexdef(i.indexrelid) = expected.definition" in CODE
    assert "c.character_maximum_length IS NOT DISTINCT FROM expected.max_length" in CODE
    assert "c.column_default IS NOT DISTINCT FROM expected.column_default" in CODE
    # 정의 문자열이 스키마 이름 없이 일정하게 나오도록 search_path를 이 트랜잭션에서만 고정한다
    assert "SET LOCAL search_path = pg_catalog, public;" in CODE


def test_every_named_constraint_is_verified_by_definition():
    declared = set(re.findall(r"CONSTRAINT (\w+)", CODE))
    verified = set(re.findall(r"\('restaurant\w*', '((?:pk|uq|fk|ck)_\w+)',\s*\$d\$", CODE))
    assert declared == verified


def test_license_active_check_cannot_pass_with_null_verification():
    rule = CODE[CODE.index("CONSTRAINT ck_restaurants_license_active_evidence"):]
    rule = rule[:rule.index("CONSTRAINT ck_restaurants_visibility")]
    assert ("((verification_result = 'LICENSE_DIRECT' AND source_status_code = '01' "
            "AND source_detail_status_code = '01' AND closed_date IS NULL) IS TRUE)") in " ".join(rule.split())


def test_public_list_indexes_match_visibility_rule():
    rule = "WHERE visibility = 'VISIBLE' AND business_status = 'LICENSE_ACTIVE'"
    assert CODE.count(rule) == 2
    assert "idx_restaurant_scraps_member_created" in CODE
    assert "idx_restaurant_reviews_restaurant_created" in CODE
