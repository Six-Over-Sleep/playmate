"""코딩 배틀 공식 제출 접수 및 제출 기회 관리."""

import json

from datetime import timedelta
from uuid import UUID

from psycopg2.extras import Json

from app.core.db_connect import db_cursor

from app.repositories.coding_battle_result_repository import (
    settle_locked_match,
)

from app.repositories.coding_battle_lobby_repository import (
    load_match,
    load_players,
    LobbyConflict,
)

from app.services.coding_battle_judge import (
    build_judge_inputs,
    evaluate_browser_results,
)


from app.services.coding_battle_policy import (
    MAX_SUBMISSIONS,
    MAX_PHYSICAL_ATTEMPTS,
    MIN_SUBMISSION_INTERVAL,
    PENDING_TIMEOUT_SECONDS,
    PENDING_STATUSES,
    CHARGED_STATUSES,
)


MAX_CODE_LENGTH = 30000
MAX_PAYLOAD_BYTES = 60000


class SubmissionConflict(RuntimeError):
    pass


class SubmissionNotFound(RuntimeError):
    pass


class InvalidJudgeReport(ValueError):
    pass


def validate_submission(request_id, code):
    try:
        identifier = str(UUID(str(request_id)))
    except (ValueError, TypeError, AttributeError) as exc:
        raise ValueError("INVALID_REQUEST_ID") from exc

    if (
        not isinstance(code, str)
        or not code.strip()
        or len(code) > MAX_CODE_LENGTH
        or "\x00" in code
    ):
        raise ValueError("INVALID_SOURCE_CODE")

    payload = {
        "source_code": code,
        "language": "python",
    }

    try:
        encoded = json.dumps(
            payload,
            ensure_ascii=False,
        ).encode("utf-8")

    except UnicodeEncodeError as exc:
        raise ValueError("INVALID_SOURCE_CODE") from exc

    if len(encoded) > MAX_PAYLOAD_BYTES:
        raise ValueError("SOURCE_CODE_TOO_LARGE")

    return identifier, payload


def get_server_now(cursor):
    cursor.execute(
        "SELECT clock_timestamp() AS server_now"
    )

    return cursor.fetchone()["server_now"]


def expire_pending(cursor, match_id, now):
    # 시간 초과된 채점 예약은 기회를 차감하지 않고 종료한다.
    cursor.execute(
        """
        UPDATE public.game_attempts
        SET
            judge_status = 'SYSTEM_ERROR',
            is_correct = NULL
        WHERE match_id = %s
          AND judge_status IN ('QUEUED', 'RUNNING')
          AND submitted_at <= %s
        """,
        (
            match_id,
            now - timedelta(
                seconds=PENDING_TIMEOUT_SECONDS
            ),
        ),
    )

    return cursor.rowcount


def get_attempt_summary(cursor, match_id, member_id):
    cursor.execute(
        """
        SELECT
            COUNT(*) AS total,
            COUNT(*) FILTER (
                WHERE judge_status = ANY(%s::text[])
            ) AS charged,
            COUNT(*) FILTER (
                WHERE judge_status IN ('QUEUED', 'RUNNING')
            ) AS pending,
            COUNT(*) FILTER (
                WHERE judge_status = 'ACCEPTED'
            ) AS accepted,
            COALESCE(MAX(attempt_no), 0) AS last_attempt_no,
            MAX(submitted_at) AS last_submitted_at
        FROM public.game_attempts
        WHERE match_id = %s
          AND member_id = %s
        """,
        (
            sorted(CHARGED_STATUSES),
            match_id,
            member_id,
        ),
    )

    return dict(cursor.fetchone())


def remaining_attempts(summary):
    return max(
        0,
        MAX_SUBMISSIONS
        - summary["charged"]
        - summary["pending"],
    )


def validate_new_submission(match, summary, now):
    if match["status"] != "RUNNING":
        raise SubmissionConflict("MATCH_NOT_RUNNING")

    if now < match["started_at"]:
        raise SubmissionConflict("MATCH_NOT_STARTED")

    if now >= match["deadline_at"]:
        raise SubmissionConflict("DEADLINE_EXCEEDED")

    if summary["accepted"]:
        raise SubmissionConflict("ALREADY_ACCEPTED")

    if summary["pending"]:
        raise SubmissionConflict("SUBMISSION_PENDING")

    if remaining_attempts(summary) == 0:
        raise SubmissionConflict("ATTEMPTS_EXHAUSTED")

    if summary["total"] >= MAX_PHYSICAL_ATTEMPTS:
        raise SubmissionConflict("SUBMISSION_LIMIT_REACHED")

    last = summary["last_submitted_at"]

    if last is not None and (
        now - last
    ).total_seconds() < MIN_SUBMISSION_INTERVAL:
        raise SubmissionConflict("SUBMISSION_TOO_FREQUENT")


def find_request(cursor, member_id, request_id):
    cursor.execute(
        """
        SELECT
            attempt_id,
            match_id,
            member_id,
            request_id,
            attempt_no,
            accepted_seq,
            judge_status,
            submitted_at,
            submission->>'source_code' AS source_code,
            submission->'verdict' AS verdict
        FROM public.game_attempts
        WHERE member_id = %s
          AND request_id = %s::uuid
        """,
        (member_id, request_id),
    )

    return cursor.fetchone()


def build_submission_response(
    attempt,
    summary,
    snapshot,
):
    pending = (
        attempt["judge_status"] in PENDING_STATUSES
    )

    return {
        "submission_id": str(attempt["attempt_id"]),
        "request_id": str(attempt["request_id"]),
        "match_id": str(attempt["match_id"]),
        "accepted_seq": str(attempt["accepted_seq"]),
        "attempt_no": attempt["attempt_no"],
        "judge_status": attempt["judge_status"],
        "remaining_attempts": remaining_attempts(summary),
        "pending": pending,
        "passed_count": (
            (attempt.get("verdict") or {}).get("passed_count")
        ),
        "total_count": (
            (attempt.get("verdict") or {}).get("total_count")
        ),
        "charge_attempt": (
            attempt["judge_status"] in CHARGED_STATUSES
        ),
        "submitted_at": (
            attempt["submitted_at"].isoformat()
        ),
        "expires_at": (
            attempt["submitted_at"]
            + timedelta(seconds=PENDING_TIMEOUT_SECONDS)
        ).isoformat(),
        "cases": (
            build_judge_inputs(snapshot)
            if pending else []
        ),
    }


def validate_existing_request(attempt, match_id, code):
    if (
        attempt["match_id"] != match_id
        or attempt["source_code"] != code
        or attempt["accepted_seq"] is None
        or attempt["judge_status"] is None
    ):
        raise SubmissionConflict("IDEMPOTENCY_CONFLICT")


def create_submission(
    cursor,
    match_id,
    member_id,
    request_id,
    code,
):
    identifier, payload = validate_submission(
        request_id,
        code,
    )

    # 경기 단위 잠금: 접수 순번, 제출 기회, 중복 제출 직렬화.
    match = load_match(
        cursor,
        match_id,
        member_id,
        write=True,
    )

    players = load_players(cursor, match_id)

    player = next(
        (
            item for item in players
            if item["member_id"] == member_id
        ),
        None,
    )

    if (
        player is None
        or player["member_status"] != "ACTIVE"
    ):
        raise LobbyConflict("Player unavailable")

    snapshot = match["rules_snapshot"]
    now = get_server_now(cursor)

    match = settle_locked_match(
        cursor,
        match,
        now=now,
    )

    existing = find_request(
        cursor,
        member_id,
        identifier,
    )

    summary = get_attempt_summary(
        cursor,
        match_id,
        member_id,
    )

    # 네트워크 오류로 같은 요청을 재전송해도
    # 새로운 제출 기록이나 기회를 생성하지 않는다.
    if existing is not None:
        validate_existing_request(
            existing,
            match_id,
            code,
        )

        return build_submission_response(
            existing,
            summary,
            snapshot,
        )

    if match["status"] in {"FINISHED", "CANCELLED"}:
        raise SubmissionConflict("MATCH_NOT_RUNNING")

    if player["player_status"] != "READY":
        raise SubmissionConflict("PLAYER_NOT_READY")

    validate_new_submission(
        match,
        summary,
        now,
    )

    # 잘못된 문제 스냅샷으로 제출 기회를 예약하지 않는다.
    build_judge_inputs(snapshot)

    question_id = snapshot["problem"]["question_id"]

    cursor.execute(
        """
        INSERT INTO public.game_attempts (
            match_id,
            member_id,
            question_id,
            attempt_no,
            request_id,
            submission,
            judge_status,
            accepted_seq,
            submitted_at
        )
        VALUES (
            %s, %s, %s, %s, %s::uuid, %s,
            'QUEUED',
            (
                SELECT COALESCE(MAX(accepted_seq), 0) + 1
                FROM public.game_attempts
                WHERE match_id = %s
            ),
            %s
        )
        ON CONFLICT (member_id, request_id)
        DO NOTHING
        RETURNING
            attempt_id,
            match_id,
            member_id,
            request_id,
            attempt_no,
            accepted_seq,
            judge_status,
            submitted_at
        """,
        (
            match_id,
            member_id,
            question_id,
            summary["last_attempt_no"] + 1,
            identifier,
            Json(
                payload,
                dumps=lambda value: json.dumps(
                    value,
                    ensure_ascii=False,
                ),
            ),
            match_id,
            now,
        ),
    )

    attempt = cursor.fetchone()

    if attempt is None:
        attempt = find_request(
            cursor,
            member_id,
            identifier,
        )

        if attempt is None:
            raise SubmissionConflict(
                "SUBMISSION_CONFLICT"
            )

        validate_existing_request(
            attempt,
            match_id,
            code,
        )

    summary = get_attempt_summary(
        cursor,
        match_id,
        member_id,
    )

    return build_submission_response(
        attempt,
        summary,
        snapshot,
    )



def find_submission(
    cursor,
    match_id,
    member_id,
    submission_id,
):
    cursor.execute(
        """
        SELECT
            attempt_id,
            match_id,
            member_id,
            request_id,
            attempt_no,
            accepted_seq,
            judge_status,
            submitted_at,
            submission->>'source_code' AS source_code,
            submission->'verdict' AS verdict
        FROM public.game_attempts
        WHERE attempt_id = %s
          AND match_id = %s
          AND member_id = %s
          AND judge_status IS NOT NULL
        """,
        (submission_id, match_id, member_id),
    )

    attempt = cursor.fetchone()

    if attempt is None:
        raise SubmissionNotFound("SUBMISSION_NOT_FOUND")

    return attempt


def load_submission_context(
    cursor,
    match_id,
    member_id,
    submission_id,
):
    match = load_match(
        cursor,
        match_id,
        member_id,
        write=True,
    )

    # 본인 제출인지 먼저 검증한다.
    find_submission(
        cursor,
        match_id,
        member_id,
        submission_id,
    )

    now = get_server_now(cursor)

    match = settle_locked_match(
        cursor,
        match,
        now=now,
    )

    attempt = find_submission(
        cursor,
        match_id,
        member_id,
        submission_id,
    )

    return match, attempt


def get_submission(
    cursor,
    match_id,
    member_id,
    submission_id,
):
    match, attempt = load_submission_context(
        cursor,
        match_id,
        member_id,
        submission_id,
    )

    summary = get_attempt_summary(
        cursor,
        match_id,
        member_id,
    )

    response = build_submission_response(
        attempt,
        summary,
        match["rules_snapshot"],
    )

    # 본인 제출 조회 API에만 원본 코드를 포함한다.
    # 상대방의 제출은 find_submission에서 접근을 차단한다.
    response["source_code"] = attempt["source_code"]

    return response


def report_submission(
    cursor,
    match_id,
    member_id,
    submission_id,
    report,
):
    match, attempt = load_submission_context(
        cursor,
        match_id,
        member_id,
        submission_id,
    )

    snapshot = match["rules_snapshot"]

    # 이미 확정된 결과는 재채점하거나 변경하지 않는다.
    if attempt["judge_status"] not in PENDING_STATUSES:
        summary = get_attempt_summary(
            cursor, match_id, member_id
        )

        return build_submission_response(
            attempt, summary, snapshot
        )

    if match["status"] != "RUNNING":
        raise SubmissionConflict("MATCH_NOT_RUNNING")

    # 스냅샷 내부 오류와 사용자 결과 형식 오류를 구분한다.
    build_judge_inputs(snapshot)

    try:
        verdict = evaluate_browser_results(
            snapshot,
            report,
        )
    except ValueError as exc:
        raise InvalidJudgeReport(
            "INVALID_JUDGE_REPORT"
        ) from exc

    # 원본 stdout이나 비공개 기대 출력은 저장하지 않는다.
    metadata = {
        "verdict": {
            "passed_count": verdict["passed_count"],
            "total_count": verdict["total_count"],
            "charge_attempt": verdict["charge_attempt"],
        }
    }

    cursor.execute(
        """
        UPDATE public.game_attempts
        SET
            judge_status = %s,
            is_correct = %s,
            submission = submission || %s::jsonb
        WHERE attempt_id = %s
          AND match_id = %s
          AND member_id = %s
          AND judge_status IN ('QUEUED', 'RUNNING')
        """,
        (
            verdict["judge_status"],
            verdict["is_correct"],
            Json(metadata),
            submission_id,
            match_id,
            member_id,
        ),
    )

    if cursor.rowcount != 1:
        raise RuntimeError(
            "Unexpected submission state"
        )

    # 채점 결과와 승패 확정은 동일 트랜잭션으로 저장한다.
    settle_locked_match(cursor, match)

    attempt = find_submission(
        cursor,
        match_id,
        member_id,
        submission_id,
    )

    summary = get_attempt_summary(
        cursor,
        match_id,
        member_id,
    )

    return build_submission_response(
        attempt,
        summary,
        snapshot,
    )


def execute_transaction(
    operation,
    match_id,
    member_id,
    *args,
    notify=True,
):
    rejected = None
    result = None
    recipients = []

    with db_cursor(commit=True) as cursor:
        cursor.execute(
            "SET LOCAL lock_timeout = '3s'"
        )

        cursor.execute(
            "SET LOCAL statement_timeout = '10s'"
        )

        try:
            result = operation(
                cursor,
                match_id,
                member_id,
                *args,
            )

        except (
            SubmissionConflict,
            InvalidJudgeReport,
        ) as exc:
            # 정상적인 정책 거절 이전에 처리한
            # 예약 만료 변경은 커밋한다.
            rejected = exc

        if rejected is None and notify:
            players = load_players(cursor, match_id)

            recipients = [
                str(player["member_id"])
                for player in players
            ]

    # 만료 처리까지 커밋된 이후 정책 오류를 반환한다.
    if rejected is not None:
        raise rejected

    return result, recipients


def submit_code(
    match_id,
    member_id,
    request_id,
    code,
):
    return execute_transaction(
        create_submission,
        match_id,
        member_id,
        request_id,
        code,
    )


def read_submission(
    match_id,
    member_id,
    submission_id,
):
    return execute_transaction(
        get_submission,
        match_id,
        member_id,
        submission_id,
        notify=False,
    )


def save_judge_report(
    match_id,
    member_id,
    submission_id,
    report,
):
    return execute_transaction(
        report_submission,
        match_id,
        member_id,
        submission_id,
        report,
    )

def get_player_progress(cursor, match_id):
    """두 참가자의 공개 가능한 제출 상태를 한 번에 조회한다."""

    cursor.execute(
        """
        SELECT
            member_id,
            COUNT(*) AS total,
            COUNT(*) FILTER (
                WHERE judge_status = ANY(%s::text[])
            ) AS charged,
            COUNT(*) FILTER (
                WHERE judge_status IN ('QUEUED', 'RUNNING')
            ) AS pending,
            COUNT(*) FILTER (
                WHERE judge_status = 'ACCEPTED'
            ) AS accepted,
            (
                ARRAY_AGG(
                    judge_status
                    ORDER BY accepted_seq DESC
                )
            )[1] AS latest_status,
            MAX(attempt_id) FILTER (
                WHERE judge_status IN ('QUEUED', 'RUNNING')
            ) AS pending_id
        FROM public.game_attempts
        WHERE match_id = %s
          AND judge_status IS NOT NULL
        GROUP BY member_id
        """,
        (
            sorted(CHARGED_STATUSES),
            match_id,
        ),
    )

    return {
        row["member_id"]: dict(row)
        for row in cursor.fetchall()
    }


def public_player_progress(progress, *, is_me, phase):
    progress = progress or {}

    charged = int(progress.get("charged", 0))
    pending = bool(progress.get("pending", 0))
    accepted = bool(progress.get("accepted", 0))
    total = int(progress.get("total", 0))

    remaining = max(
        0,
        MAX_SUBMISSIONS - charged - int(pending),
    )

    result = {
        "remaining_attempts": remaining,
        "used_attempts": charged,
        "submission_pending": pending,
        "submission_status": progress.get("latest_status"),
        "accepted": accepted,
        "can_submit": (
            phase == "playing"
            and not pending
            and not accepted
            and remaining > 0
            and total < MAX_PHYSICAL_ATTEMPTS
        ),
    }

    # 제출 ID는 본인의 채점 복구에만 사용한다.
    if is_me:
        pending_id = progress.get("pending_id")

        result["pending_submission_id"] = (
            str(pending_id)
            if pending_id is not None else None
        )

    return result


def has_expired_pending(cursor, match_id, member_id):
    """참가자에게 속한 경기의 만료 예약 존재 여부를 확인한다."""

    cursor.execute(
        """
        SELECT EXISTS (
            SELECT 1
            FROM public.game_attempts a
            WHERE a.match_id = %s
              AND a.judge_status IN ('QUEUED', 'RUNNING')
              AND a.submitted_at <= clock_timestamp()
                  - make_interval(secs => %s)
              AND EXISTS (
                  SELECT 1
                  FROM public.game_match_players p
                  WHERE p.match_id = a.match_id
                    AND p.member_id = %s
              )
        ) AS expired
        """,
        (
            match_id,
            PENDING_TIMEOUT_SECONDS,
            member_id,
        ),
    )

    return cursor.fetchone()["expired"]
