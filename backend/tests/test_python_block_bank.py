"""Code Shuffle 문제 은행 로딩·정적 검증 테스트 (DB·HTTP·코드 실행 없음)."""
from __future__ import annotations

import dataclasses
import json

import pytest

from app.python_block import bank as bank_module
from app.python_block.bank import (
    BLOCK_RANGE,
    DIFFICULTIES,
    MAX_ANSWERS,
    ProblemBankError,
    assemble,
    distinct_arrangements,
    get_bank,
    load_bank,
    similar_pairs,
    validate_problem,
)
from backend.tests.python_block_fixtures import hard_problem, make_problem, write_bank


def errors_of(raw, **kwargs) -> str:
    with pytest.raises(ProblemBankError) as caught:
        validate_problem(raw, **kwargs)
    return "\n".join(caught.value.errors)


def bank_errors(root) -> str:
    with pytest.raises(ProblemBankError) as caught:
        load_bank(root)
    return "\n".join(caught.value.errors)


# ------------------------------------------------------------------ 실제 초기 문제 30개(전체 1,000개는 test_python_block_full_bank.py)
INITIAL_IDS = tuple(f"pb-{n:04d}" for n in range(1, 31))


def initial_problems():
    """7단계에서 문제은행을 1,000개로 늘린 뒤에도 바뀌면 안 되는 초기 30문제."""
    bank = load_bank()
    return [bank.get(pid) for pid in INITIAL_IDS]


def test_initial_bank_loads_thirty_problems_ten_per_difficulty():
    problems = initial_problems()
    assert None not in problems and all(p.active and p.version == 1 for p in problems)
    for difficulty in DIFFICULTIES:
        low, high = BLOCK_RANGE[difficulty]
        chosen = [p for p in problems if p.difficulty == difficulty]
        assert len(chosen) == 10
        for problem in chosen:
            assert low <= len(problem.blocks) <= high
            assert problem.solution == assemble(problem.block_map()[k] for k in problem.answers[0])


def test_initial_bank_ids_are_stable_and_independent_of_difficulty():
    by_difficulty = {d: [p.id for p in initial_problems() if p.difficulty == d] for d in DIFFICULTIES}
    assert by_difficulty == {"EASY": list(INITIAL_IDS[:10]), "NORMAL": list(INITIAL_IDS[10:20]),
                             "HARD": list(INITIAL_IDS[20:])}
    ids = sorted(load_bank().problems)
    assert ids[:30] == list(INITIAL_IDS)
    # ID 형식에 난이도 정보가 없다(재분류해도 ID·XP 이벤트 키가 유지되어야 한다)
    assert all(not any(tag in pid.lower() for tag in ("easy", "normal", "hard")) for pid in ids)


def test_initial_bank_covers_grading_edge_cases_and_distinct_titles():
    problems = initial_problems()
    assert sum(len(p.answers) > 1 for p in problems) >= 10
    assert sum(len({b.canon for b in p.blocks}) < len(p.blocks) for p in problems) >= 3
    assert any("\n" in b.code for p in problems for b in p.blocks)
    assert len({p.title for p in problems}) == 30
    assert len({p.topic for p in problems}) >= 15
    assert similar_pairs(problems) == []


def test_every_initial_answer_is_distinct_after_canonicalization():
    for problem in load_bank().problems.values():
        assert len(problem.canonical_answers()) == len(problem.answers), problem.id
        assert distinct_arrangements(problem.blocks) > len(problem.answers), problem.id


def test_get_bank_caches_and_clear_cache_reloads(monkeypatch, tmp_path):
    bank_module.clear_cache()
    first = get_bank()
    assert get_bank() is first
    bank_module.clear_cache()
    assert get_bank() is not first
    # 검증에 실패한 폴더는 캐시하지 않고 매번 예외로 알린다
    monkeypatch.setattr(bank_module, "PROBLEMS_DIR", write_bank(tmp_path, raw_files={"easy/x.json": "{"}))
    bank_module.clear_cache()
    for _ in range(2):
        with pytest.raises(ProblemBankError):
            get_bank()
    monkeypatch.undo()
    bank_module.clear_cache()


def test_bank_and_problems_are_read_only():
    bank = load_bank()
    problem = bank.get("pb-0001")
    with pytest.raises(TypeError):
        bank.problems["pb-9999"] = problem  # type: ignore[index]
    with pytest.raises(dataclasses.FrozenInstanceError):
        problem.title = "changed"  # type: ignore[misc]
    with pytest.raises(dataclasses.FrozenInstanceError):
        problem.blocks[0].code = "x = 0"  # type: ignore[misc]
    assert isinstance(problem.blocks, tuple) and isinstance(problem.answers[0], tuple)


# ------------------------------------------------------------------ 파일·은행 단위 오류
def test_invalid_json_is_reported_with_position(tmp_path):
    root = write_bank(tmp_path, raw_files={"easy/broken.json": '{"schema_version": 1, "problems": [}'})
    assert "easy/broken.json: JSON 파싱 오류 line 1" in bank_errors(root)


def test_wrong_top_level_shape_and_schema_version(tmp_path):
    root = write_bank(tmp_path, raw_files={
        "easy/a.json": json.dumps({"problems": []}),
        "easy/b.json": json.dumps({"schema_version": 2, "problems": [make_problem()]}),
        "easy/c.json": json.dumps({"schema_version": 1, "problems": []}),
    })
    text = bank_errors(root)
    assert "easy/a.json: 최상위는" in text
    assert "지원하지 않는 schema_version 2" in text
    assert "easy/c.json: problems는 비어 있지 않은 배열" in text


def test_duplicate_problem_id_across_files(tmp_path):
    root = write_bank(tmp_path, {
        "easy/one.json": [make_problem("pb-9001")],
        "easy/two.json": [make_problem("pb-9001", title="다른 제목", blocks=[
            {"key": "a", "indent": 0, "code": "other = 1"},
            {"key": "b", "indent": 0, "code": "other += 2"},
            {"key": "c", "indent": 0, "code": "print(other)"},
        ], solution="other = 1\nother += 2\nprint(other)")],
    })
    assert "문제 ID pb-9001 중복(처음 정의: easy/one.json)" in bank_errors(root)


def test_duplicate_solution_code_across_problems(tmp_path):
    first = make_problem("pb-9001")
    second = make_problem("pb-9002", blocks=first["blocks"], solution=first["solution"])
    root = write_bank(tmp_path, {"easy/a.json": [first, second]})
    assert "pb-9002 정답 코드가 pb-9001와 같습니다" in bank_errors(root)


def test_difficulty_must_match_folder_and_unknown_folder_is_rejected(tmp_path):
    root = write_bank(tmp_path, {
        "normal/a.json": [make_problem("pb-9001")],
        "expert/a.json": [make_problem("pb-9002")],
    })
    text = bank_errors(root)
    assert "difficulty EASY가 폴더 난이도 NORMAL와 다릅니다" in text
    assert "알 수 없는 난이도 폴더 ['expert']" in text


def test_missing_or_empty_problem_folder(tmp_path):
    assert "문제 폴더가 없습니다" in bank_errors(tmp_path / "none")
    assert "문제 파일이 없습니다" in bank_errors(tmp_path)


def test_all_errors_are_collected_in_one_report(tmp_path):
    root = write_bank(tmp_path, {"easy/a.json": [
        make_problem("pb-9001", topic="unknown"),
        make_problem("pb-9002", version=0),
    ]})
    text = bank_errors(root)
    assert "pb-9001: 허용되지 않은 topic" in text and "pb-9002: version은 1 이상" in text


# ------------------------------------------------------------------ 필수 필드·타입·값
def test_valid_fixture_passes():
    problem = validate_problem(make_problem())
    assert problem.id == "pb-9001" and problem.active and len(problem.content_hash) == 64


def test_missing_and_unknown_fields():
    raw = make_problem()
    del raw["explanation"]
    raw["answer_hint"] = "x"
    text = errors_of(raw)
    assert "필수 필드 누락 ['explanation']" in text and "알 수 없는 필드 ['answer_hint']" in text


@pytest.mark.parametrize(
    ("override", "message"),
    [
        ({"id": "pb-12"}, "id는 'pb-0000' 형식"),
        ({"id": "EASY-0001"}, "id는 'pb-0000' 형식"),
        ({"version": True}, "version은 1 이상의 정수"),
        ({"version": "1"}, "version은 1 이상의 정수"),
        ({"difficulty": "VERY_HARD"}, "difficulty는"),
        ({"difficulty": "easy"}, "difficulty는"),
        ({"topic": "astrology"}, "허용되지 않은 topic"),
        ({"status": "deleted"}, "status는"),
        ({"title": "  "}, "title는 비어 있지 않은 문자열"),
        ({"title": "두\n줄"}, "title는 한 줄"),
        ({"description": "가" * 601}, "description 길이 601 > 600"),
        ({"explanation": None}, "explanation는 비어 있지 않은 문자열"),
        ({"expected_output": 5}, "expected_output은"),
        ({"solution": ""}, "solution은 비어 있지 않은 문자열"),
        ({"blocks": "a"}, "blocks는 배열"),
        ({"answers": []}, "answers는 비어 있지 않은 배열"),
    ],
)
def test_field_type_and_value_errors(override, message):
    assert message in errors_of(make_problem(**override))


def test_block_count_must_match_difficulty():
    raw = make_problem(blocks=make_problem()["blocks"][:2], answers=[["a", "b"]], solution="value = 9001\nvalue += 1")
    assert "EASY 블록 수는 3~5개" in errors_of(raw)
    assert "HARD 블록 수는 10~15개여야 합니다(현재 9)" in errors_of(hard_problem(count=9))
    assert "HARD 블록 수는 10~15개여야 합니다(현재 16)" in errors_of(hard_problem(count=16))
    assert validate_problem(hard_problem(count=15)).difficulty == "HARD"


def test_duplicate_block_key():
    raw = make_problem()
    raw["blocks"][2]["key"] = "a"
    assert "블록 key 중복 ['a']" in errors_of(raw)


@pytest.mark.parametrize(
    ("block", "message"),
    [
        ({"key": "c", "indent": 0, "code": "\tprint(value)"}, "탭/CR"),
        ({"key": "c", "indent": 0, "code": "print(value)\r"}, "탭/CR"),
        ({"key": "c", "indent": 0, "code": "print(value) "}, "줄 끝에 공백"),
        ({"key": "c", "indent": 0, "code": "  print(value)"}, "첫 줄 앞에 공백"),
        ({"key": "c", "indent": 9, "code": "print(value)"}, "indent는 0~8"),
        ({"key": "c", "indent": -1, "code": "print(value)"}, "indent는 0~8"),
        ({"key": "c", "indent": True, "code": "print(value)"}, "indent는 0~8"),
        ({"key": "c", "indent": 0, "code": ""}, "code는 비어 있지 않은 문자열"),
        ({"key": "C", "indent": 0, "code": "print(value)"}, "key는 소문자"),
        ({"key": "c", "indent": 0, "code": "print(value)", "hint": 1}, "알 수 없는 필드 ['hint']"),
        ({"key": "c", "indent": 0, "code": "if True:\n  print(value)"}, "공백 4칸 단위"),
        ({"key": "c", "indent": 0, "code": "print(1)\n\nprint(2)"}, "2번째 줄이 비어"),
        ({"key": "c", "indent": 0, "code": "\n".join(["print(1)"] * 7)}, "블록 줄 수 7 > 6"),
        ({"key": "c", "indent": 0, "code": "print(" + "1" * 240 + ")"}, "code 길이"),
    ],
)
def test_block_indent_and_whitespace_rules(block, message):
    raw = make_problem()
    raw["blocks"][2] = block
    assert message in errors_of(raw)


@pytest.mark.parametrize(
    "answer",
    [["a", "b"], ["a", "b", "b"], ["a", "b", "z"], ["a", "b", "c", "c"], "abc", [1, 2, 3]],
)
def test_invalid_answer_permutation(answer):
    assert "모든 블록 key를 정확히 한 번씩 쓰는 순열" in errors_of(make_problem(answers=[["a", "b", "c"], answer]))


def test_duplicate_answers_including_identical_block_swap():
    assert "answers[1]가 answers[0]와 같은 배열" in errors_of(make_problem(answers=[["a", "b", "c"], ["a", "b", "c"]]))
    raw = make_problem(blocks=[
        {"key": "a", "indent": 0, "code": "print(\"=\")"},
        {"key": "b", "indent": 0, "code": "print(\"title\")"},
        {"key": "c", "indent": 0, "code": "print(\"=\")"},
    ], solution="print(\"=\")\nprint(\"title\")\nprint(\"=\")")
    raw["answers"] = [["a", "b", "c"], ["c", "b", "a"]]  # 동일 블록 교환은 자동 인정되므로 중복 등록 금지
    assert "answers[1]가 answers[0]와 같은 배열" in errors_of(raw)


def test_solution_must_match_first_answer():
    assert "solution이 answers[0] 순서로 조립한 코드와 다릅니다" in errors_of(
        make_problem(solution="value = 9001\nvalue += 2\nprint(value)"))
    # 공백만 다른 정답 코드도 일치로 보지 않는다(임의 정규화 금지)
    assert "solution이" in errors_of(make_problem(solution="value = 9001\nvalue += 1\nprint(value)\n"))


def test_syntax_error_in_any_answer_is_reported():
    raw = make_problem(blocks=[
        {"key": "a", "indent": 0, "code": "for n in range(3):"},
        {"key": "b", "indent": 0, "code": "print(n)"},
        {"key": "c", "indent": 0, "code": "print(\"done\")"},
    ], solution="for n in range(3):\nprint(n)\nprint(\"done\")")
    assert "answers[0] 조립 코드 문법 오류" in errors_of(raw)
    raw = make_problem(answers=[["a", "b", "c"], ["b", "c", "a"]])
    raw["blocks"][1]["code"] = "value +="  # 어떤 순서든 문법 오류
    assert "조립 코드 문법 오류" in errors_of(raw)


def test_syntax_check_does_not_execute_code(tmp_path):
    marker = tmp_path / "executed.txt"
    raw = make_problem(blocks=[
        {"key": "a", "indent": 0, "code": "import pathlib"},
        {"key": "b", "indent": 0, "code": f"pathlib.Path({str(marker)!r}).write_text('x')"},
        {"key": "c", "indent": 0, "code": "print(1)"},
    ], solution=f"import pathlib\npathlib.Path({str(marker)!r}).write_text('x')\nprint(1)")
    validate_problem(raw)
    assert not marker.exists()


def test_unservable_problems_are_rejected():
    same = [{"key": k, "indent": 0, "code": "print(1)"} for k in "abc"]
    assert "모든 블록이 같아 섞을 수 없습니다" in errors_of(
        make_problem(blocks=same, solution="print(1)\nprint(1)\nprint(1)"))
    # 서로 다른 배열이 3개(=3!/2!)뿐인데 정답이 3개면 정답이 아닌 배열이 없다
    raw = make_problem(blocks=[
        {"key": "a", "indent": 0, "code": "print(1)"},
        {"key": "b", "indent": 0, "code": "print(1)"},
        {"key": "c", "indent": 0, "code": "print(2)"},
    ], answers=[["a", "b", "c"], ["a", "c", "b"], ["c", "a", "b"]], solution="print(1)\nprint(1)\nprint(2)")
    assert "정답이 아닌 배열이 없어 출제할 수 없습니다" in errors_of(raw)


def test_answer_list_and_problem_size_limits(monkeypatch):
    blocks = [{"key": k, "indent": 0, "code": f"{k} = {i}"} for i, k in enumerate("abcd")]
    orders = [list(p) for p in ("abcd", "abdc", "acbd", "acdb", "adbc", "adcb", "bacd", "badc", "bcad")]
    raw = make_problem(blocks=blocks, answers=orders, solution="a = 0\nb = 1\nc = 2\nd = 3")
    assert len(orders) == MAX_ANSWERS + 1
    assert f"허용 정답 {MAX_ANSWERS + 1}개 > {MAX_ANSWERS}" in errors_of(raw)
    assert validate_problem(make_problem(blocks=blocks, answers=orders[:MAX_ANSWERS],
                                         solution="a = 0\nb = 1\nc = 2\nd = 3"))
    monkeypatch.setattr(bank_module, "MAX_PROBLEM_BYTES", 200)
    assert "바이트 > 200" in errors_of(make_problem())


def test_file_size_limit(monkeypatch, tmp_path):
    root = write_bank(tmp_path, {"easy/a.json": [make_problem()]})
    monkeypatch.setattr(bank_module, "MAX_FILE_BYTES", 10)
    assert "파일 크기" in bank_errors(root)


def test_retired_problem_is_validated_but_not_offered(tmp_path):
    root = write_bank(tmp_path, {"easy/a.json": [make_problem("pb-9001"), make_problem("pb-9002", status="retired")]})
    bank = load_bank(root)
    assert set(bank.problems) == {"pb-9001", "pb-9002"}
    assert [p.id for p in bank.active("EASY")] == ["pb-9001"]
    assert bank.get("pb-9002").active is False
    root2 = write_bank(tmp_path / "bad", {"easy/a.json": [make_problem("pb-9003", status="retired", topic="nope")]})
    assert "허용되지 않은 topic" in bank_errors(root2)


def test_similar_problem_warning_detects_number_only_variants():
    left = validate_problem(make_problem("pb-9001"))
    right = validate_problem(make_problem("pb-9002"))
    other = validate_problem(hard_problem("pb-9101"))
    pairs = similar_pairs([left, right, other])
    assert [(a, b) for a, b, _ in pairs] == [("pb-9001", "pb-9002")]


def test_content_hash_changes_with_content_only():
    base = validate_problem(make_problem())
    assert validate_problem(make_problem()).content_hash == base.content_hash
    assert validate_problem(make_problem(explanation="바뀐 해설")).content_hash != base.content_hash


# ------------------------------------------------------------------ v2 검수 지적 회귀
def _three_blocks(first_code: str = "value = 9001", first_key: str = "a") -> dict:
    blocks = [{"key": first_key, "indent": 0, "code": first_code},
              {"key": "b", "indent": 0, "code": "value += 1"},
              {"key": "c", "indent": 0, "code": "print(value)"}]
    return make_problem(blocks=blocks, answers=[[first_key, "b", "c"]],
                        solution="\n".join(block["code"] for block in blocks))


@pytest.mark.parametrize("field, value", [
    ("topic", []), ("topic", {}), ("topic", 3), ("difficulty", {}), ("difficulty", []), ("difficulty", None),
    ("status", []), ("status", {"a": 1}), ("id", []), ("id", {}), ("version", []), ("version", "1"),
    ("title", ["제목"]), ("description", {}), ("explanation", 1), ("expected_output", []), ("solution", {}),
    ("blocks", {}), ("blocks", "abc"), ("answers", {}), ("answers", [{}]), ("answers", [[[]]]),
], ids=lambda value: repr(value)[:20])
def test_wrong_types_raise_problem_bank_error_not_type_error(field, value):
    """잘못된 타입은 TypeError 등이 밖으로 새지 않고 ProblemBankError로만 보고된다."""
    raw = make_problem()
    raw[field] = value
    assert errors_of(raw)


@pytest.mark.parametrize("block", [
    {"key": [], "indent": 0, "code": "x = 1"}, {"key": "a", "indent": [], "code": "x = 1"},
    {"key": "a", "indent": 0, "code": []}, {"key": {}, "indent": {}, "code": {}}, [], "a", None,
])
def test_wrong_block_types_raise_problem_bank_error(block):
    raw = _three_blocks()
    raw["blocks"][0] = block
    assert errors_of(raw)


def test_non_string_keys_and_non_json_values_are_rejected():
    raw = make_problem()
    raw[1] = "x"
    assert "키는 문자열" in errors_of(raw)
    raw = make_problem()
    raw["blocks"][0][("tuple",)] = 1
    assert "키는 문자열" in errors_of(raw)
    assert "JSON으로 표현할 수 없는 값" in errors_of(make_problem(version=1.5 + 0j))
    assert "NaN" in errors_of(make_problem(version=float("nan")))


@pytest.mark.parametrize("pid", ["pb-0001\n", "pb-0001\r", "pb-0001 ", " pb-0001", "pb-00011", "pb-٠٠٠١"])
def test_id_pattern_requires_exact_full_match(pid):
    assert "id는 'pb-0000' 형식" in errors_of(make_problem(pid, title="제목"))


@pytest.mark.parametrize("key", ["a\n", "a ", "A", "abcde", "1a", "가"])
def test_key_pattern_requires_exact_full_match(key):
    assert "key는 소문자로 시작" in errors_of(_three_blocks(first_key=key))


@pytest.mark.parametrize("version, ok", [
    (2_147_483_647, True), (2_147_483_648, False), (10 ** 30, False), (0, False), (-1, False), (True, False),
])
def test_version_must_fit_postgresql_integer(version, ok):
    raw = make_problem(version=version)
    if ok:
        assert validate_problem(raw).version == bank_module.MAX_VERSION
    else:
        assert "version은 1 이상의 정수여야 합니다(최대 2147483647)" in errors_of(raw)


@pytest.mark.parametrize("field, value", [
    ("title", "제목\x00"), ("description", "설명\x00"), ("explanation", "\x00해설"), ("expected_output", "9002\x00"),
    ("solution", "value = 9001\x00"), ("title", "제목\ud800"), ("description", "설명\udfff"),
    ("expected_output", "\udc80"), ("explanation", "해설\ud83d"),
])
def test_nul_and_invalid_unicode_are_rejected(field, value):
    message = errors_of(make_problem(**{field: value}))
    assert "NUL(U+0000)" in message or "잘못된 Unicode" in message


def test_nul_and_invalid_unicode_in_block_code_and_key_are_rejected():
    assert "NUL(U+0000)" in errors_of(_three_blocks("value = 9001  # \x00"))
    assert "잘못된 Unicode" in errors_of(_three_blocks("value = 9001  # \ud800"))
    assert "NUL(U+0000)" in errors_of(_three_blocks(first_key="a\x00"))


def test_valid_non_bmp_unicode_is_still_allowed():
    """정상 Unicode(이모지 등 BMP 밖 문자)는 그대로 허용한다."""
    problem = validate_problem(make_problem(title="문제 🐍", description="설명 😀"))
    assert problem.title == "문제 🐍"


@pytest.mark.parametrize("schema_version", ["true", "1.0", "\"1\"", "2", "null", "[1]"])
def test_schema_version_must_be_integer_one(tmp_path, schema_version):
    text = '{"schema_version": %s, "problems": [%s]}' % (schema_version, json.dumps(make_problem()))
    write_bank(tmp_path, raw_files={"easy/a.json": text})
    assert "지원하지 않는 schema_version" in bank_errors(tmp_path)


@pytest.mark.parametrize("text, message", [
    ('{"schema_version": 1, "schema_version": 1, "problems": [%s]}', "JSON 중복 키 'schema_version'"),
    ('{"schema_version": 1, "problems": [%s]}', None),
], ids=["top-level-duplicate", "control"])
def test_duplicate_json_keys_at_top_level(tmp_path, text, message):
    write_bank(tmp_path, raw_files={"easy/a.json": text % json.dumps(make_problem(), ensure_ascii=False)})
    if message is None:
        assert load_bank(tmp_path).get("pb-9001") is not None
    else:
        assert message in bank_errors(tmp_path)


def test_duplicate_json_keys_inside_problem_and_block(tmp_path):
    problem = json.dumps(make_problem(), ensure_ascii=False)
    nested = problem.replace('"title": ', '"title": "중복", "title": ', 1)
    write_bank(tmp_path, raw_files={"easy/a.json": '{"schema_version": 1, "problems": [%s]}' % nested})
    assert "JSON 중복 키 'title'" in bank_errors(tmp_path)
    block = problem.replace('"key": "a"', '"key": "a", "key": "z"', 1)
    write_bank(tmp_path, raw_files={"easy/a.json": '{"schema_version": 1, "problems": [%s]}' % block})
    assert "JSON 중복 키 'key'" in bank_errors(tmp_path)


@pytest.mark.parametrize("constant", ["NaN", "Infinity", "-Infinity"])
def test_non_standard_json_numbers_are_rejected(tmp_path, constant):
    problem = json.dumps(make_problem(), ensure_ascii=False).replace('"version": 1', f'"version": {constant}', 1)
    write_bank(tmp_path, raw_files={"easy/a.json": '{"schema_version": 1, "problems": [%s]}' % problem})
    assert f"비표준 숫자 {constant}" in bank_errors(tmp_path)


def test_escaped_lone_surrogate_in_json_file_is_rejected(tmp_path):
    problem = json.dumps(make_problem(), ensure_ascii=True).replace('"title": "', '"title": "\\ud800', 1)
    write_bank(tmp_path, raw_files={"easy/a.json": '{"schema_version": 1, "problems": [%s]}' % problem})
    assert "잘못된 Unicode" in bank_errors(tmp_path)
    escaped_nul = json.dumps(make_problem(), ensure_ascii=True).replace('"title": "', '"title": "\\u0000', 1)
    write_bank(tmp_path, raw_files={"easy/a.json": '{"schema_version": 1, "problems": [%s]}' % escaped_nul})
    assert "NUL(U+0000)" in bank_errors(tmp_path)


def test_initial_bank_content_and_hashes_are_unchanged_by_stricter_validation():
    """검증 강화 후에도 기존 30문제는 그대로 통과하고 내용 해시도 변하지 않는다(v1 패키지 기준)."""
    problems = initial_problems()
    assert len(problems) == 30
    digest = bank_module.hashlib.sha256(
        "".join(f"{p.id}:{p.content_hash}\n" for p in problems).encode()).hexdigest()
    assert digest == EXPECTED_BANK_DIGEST


EXPECTED_BANK_DIGEST = "dca58e5c9b5eacb233872a200987706aecdc5a8322c2b55a2c1b42b4d1873645"
