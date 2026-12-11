"""Discord 회원 조회·가입과 전국 교육기관 소속 등록."""

import logging

from fastapi import HTTPException

from app.core.db_connect import db_cursor
from app.schemas.member import MemberSignup

logger = logging.getLogger(__name__)

# 기존 코드의 고정 과정명은 레거시 게시판 유지에만 사용합니다.
COURSE_NAMES = {
    "family-ai": "패밀리 AI",
    "multi-agent": "멀티 에이전트",
    "data-engineering": "데이터 엔지니어링",
    "data-ml": "데이터·머신러닝",
}


def get_member(discord_id: str) -> dict | None:


    with db_cursor(read_only=True) as cursor:
        cursor.execute(
            """
            SELECT member_id, discord_id, nickname, course, cohort,
                   role_code, profile_image_url, session_version
            FROM public.members
            WHERE discord_id = %s AND member_status = 'ACTIVE'
            """,
            (discord_id,),
        )
        row = cursor.fetchone()
    return dict(row) if row else None


def get_session_version(member_id: int, discord_id: str) -> int | None:
    """회원의 현재 세션 버전을 조회합니다."""
    with db_cursor(read_only=True) as cursor:
        cursor.execute(
            """
            SELECT session_version
            FROM public.members
            WHERE member_id = %s
              AND discord_id = %s
              AND member_status = 'ACTIVE'
            """,
            (member_id, discord_id),
        )
        row = cursor.fetchone()

    return int(row["session_version"]) if row else None


def revoke_member_session(
    member_id: int,
    discord_id: str,
    session_version: int,
) -> bool:
    """현재 유효한 세션 버전을 증가시켜 이전 쿠키를 무효화합니다."""
    with db_cursor(commit=True) as cursor:
        cursor.execute(
            """
            UPDATE public.members
            SET session_version = session_version + 1
            WHERE member_id = %s
              AND discord_id = %s
              AND member_status = 'ACTIVE'
              AND session_version = %s
            RETURNING member_id
            """,
            (member_id, discord_id, session_version),
        )

        return cursor.fetchone() is not None

def get_education_options() -> list[dict]:
    """현재 등록 가능한 학교/과정/기수를 한 번에 조회합니다."""
    with db_cursor(read_only=True) as cursor:
        cursor.execute(
            """
            SELECT c.cohort_id, c.cohort_no,
                   i.institution_id, i.institution_name,
                   p.program_id, p.program_name,
                   campus.campus_name
            FROM public.cohorts AS c
            JOIN public.programs AS p ON p.program_id = c.program_id
            JOIN public.institutions AS i ON i.institution_id = c.institution_id
            LEFT JOIN public.campuses AS campus ON campus.campus_id = c.campus_id
            WHERE i.status = 'ACTIVE' AND p.status = 'ACTIVE'
            ORDER BY i.institution_name, p.program_name, c.cohort_no, c.cohort_id
            """
        )
        return [dict(row) for row in cursor.fetchall()]


def sync_member_avatar(member_id: int, avatar_url: str | None) -> None:
    with db_cursor(commit=True) as cursor:
        cursor.execute(
            """
            UPDATE public.members
            SET profile_image_url = %s
            WHERE member_id = %s
              AND profile_image_url IS DISTINCT FROM %s
            """,
            (avatar_url, member_id, avatar_url),
        )


def _lookup_cohort(cursor, cohort_id: int) -> dict:
    """클라이언트가 넘긴 숫자를 신뢰하지 않고 실제 등록된 기수인지 검사합니다."""
    cursor.execute(
        """
        SELECT c.cohort_id, c.cohort_no, c.campus_id,
               p.program_id, p.program_code, p.program_name,
               i.institution_id, i.institution_code, i.institution_name,
               campus.campus_name
        FROM public.cohorts AS c
        JOIN public.programs AS p ON p.program_id = c.program_id
        JOIN public.institutions AS i ON i.institution_id = c.institution_id
        LEFT JOIN public.campuses AS campus ON campus.campus_id = c.campus_id
        WHERE c.cohort_id = %s
          AND i.status = 'ACTIVE'
          AND p.status = 'ACTIVE'
        """,
        (cohort_id,),
    )
    row = cursor.fetchone()
    if row is None:
        raise HTTPException(422, "가입할 수 없는 교육과정 또는 기수입니다.")
    return dict(row)


def _legacy_family_ai_board(info: dict) -> bool:
    """기존 36기 게시판 8번은 권한 전환(031) 전까지 그대로 둡니다."""
    return (
        info["institution_code"] == "playdata"
        and info["program_code"] == "family-ai"
        and info["cohort_no"] == 36
        and info["campus_id"] is None
    )


def _ensure_cohort_board(cursor, info: dict) -> None:
    """기수 행 잠금을 이용해 동시 가입에서도 게시판을 한 번만 만듭니다."""
    cursor.execute(
        "SELECT cohort_id FROM public.cohorts WHERE cohort_id = %s FOR UPDATE",
        (info["cohort_id"],),
    )
    if cursor.fetchone() is None:
        raise HTTPException(422, "가입할 수 없는 교육과정 또는 기수입니다.")

    cursor.execute(
        "SELECT board_id FROM public.boards WHERE scope_type = 'COHORT' AND cohort_id = %s",
        (info["cohort_id"],),
    )
    if cursor.fetchone():
        return

    if _legacy_family_ai_board(info):
        # 기존 36기 게시판이 이미 운영 중이므로 그대로 연결합니다.
        cursor.execute(
            """
            SELECT board_id FROM public.boards
            WHERE board_id = 8 AND course_code = 'family-ai' AND cohort = 36
            """
        )
        if cursor.fetchone() is not None:
            return

        # 신규 RDS에 레거시 게시판이 없다면
        # 아래 공통 COHORT 게시판 생성 로직으로 진행합니다.

    # 신규 과정은 LEGACY course_code를 사용하지 않아 기관 간 쓰기 권한 충돌을 방지합니다.
    campus_suffix = f" {info['campus_name']}" if info.get("campus_name") else ""
    # boards.board_name은 VARCHAR(40). 기수 ID를 접미사로 넣어 충돌을 방지합니다.
    tail = f" {info['cohort_no']}기"
    prefix = f"{info['institution_name']} {info['program_name']}{campus_suffix}"
    board_name = prefix[:40 - len(tail)] + tail
    if len(board_name) > 40 or len(tail) >= 40:
        raise HTTPException(422, "교육과정 식별자가 너무 길어 게시판을 생성할 수 없습니다.")
    cursor.execute(
        """
        INSERT INTO public.boards (
            board_name, description, creation_reason, created_by,
            scope_type, cohort_id, read_policy, write_policy, is_default
        )
        VALUES (%s, %s, '회원가입 시 기수별 자동 생성', NULL,
                'COHORT', %s, 'ALL_VERIFIED', 'SCOPE_ONLY', FALSE)
        """,
        (
            board_name,
            "가입한 기수는 글·댓글을 작성할 수 있고 다른 등록 회원도 열람할 수 있습니다.",
            info["cohort_id"],
        ),
    )


def register_member(discord_id: str, signup_data: MemberSignup) -> dict:
    """회원+소속+게시판을 단일 트랜잭션으로 저장합니다. 관리자 승인 절차는 없습니다."""
    with db_cursor(commit=True) as cursor:
        info = _lookup_cohort(cursor, signup_data.cohort_id)
        # 종전 과정 문자열은 기존 API 호환용입니다. 타 기관의 코드 충돌을 차단합니다.
        legacy_code = (
            info["program_code"] if _legacy_family_ai_board(info)
            else f"program:{info['program_id']}"
        )
        cursor.execute(
            """
            INSERT INTO public.members (
                discord_id, nickname, course, cohort, role_code, external_dm_opt_in
            ) VALUES (%s, %s, %s, %s, 'USER', TRUE)
            RETURNING member_id, discord_id, nickname, course, cohort, role_code, session_version
            """,
            (discord_id, signup_data.nickname, legacy_code, info["cohort_no"]),
        )
        member = dict(cursor.fetchone())
        cursor.execute(
            """
            INSERT INTO public.member_enrollments (
                member_id, cohort_id, enrollment_status
            ) VALUES (%s, %s, 'ACTIVE')
            """,
            (member["member_id"], info["cohort_id"]),
        )
        _ensure_cohort_board(cursor, info)
    return member


# 모임장 회원 탈퇴로 정리한 모임 모집글의 상태 (backend.app.models.post.POST_STATUS_HOST_WITHDRAWN과 같은 값).
# 직접 삭제(DELETED)와 달리 Discord Bot은 이미 만든 채널을 지우지 않고, 아직 없는 채널은 새로 만들지 않는다.
HOST_WITHDRAWN = "HOST_WITHDRAWN"


def _close_hosted_meetups(cursor, member_id: int) -> list[int]:
    """탈퇴 회원이 개설자이자 HOST인 일반 모임의 모집글을 HOST_WITHDRAWN으로 정리하고 모집을 닫는다 (Issue #211).

    - 일반 모임만: 프로그램형(recruit_programs 행이 있는 모임, 회원·관리자 개설 모두)은 제외한다.
      recruit_mode(regular/short)는 프로그램형도 같이 쓰므로 판별에 쓰지 않는다.
    - 이미 DELETED(직접 삭제)인 글은 그대로 둔다. 다른 회원의 모임, 일반 게시글, 댓글은 건드리지 않는다.
    - deleted_at은 기록하지 않는다: 참여자의 마이페이지 활동 이력(deleted_at 기준)을 보존한다.
    - 잠금 순서는 recruits → posts다 (참여·참여 취소·직접 삭제·Bot 채널 생성 확정과 같은 순서).
      recruits 행을 먼저 잠그므로 진행 중인 참여나 Bot의 채널 확정이 끝난 뒤에 정리하고,
      정리가 먼저 확정되면 그 뒤의 참여(state 확인)와 채널 확정(글 상태 재확인)이 거부된다.
    호출자의 트랜잭션 안에서 실행하므로 탈퇴가 실패하면 함께 롤백된다. 정리한 recruit_id 목록을 돌려준다.
    """
    cursor.execute("SELECT to_regclass('public.recruit_programs') IS NOT NULL AS has_programs")
    program_filter = ""
    if cursor.fetchone()["has_programs"]:
        program_filter = (
            "AND NOT EXISTS (SELECT 1 FROM public.recruit_programs g WHERE g.recruit_id = r.recruit_id)"
        )
    cursor.execute(
        f"""
        SELECT r.recruit_id
          FROM public.recruits r
          JOIN public.posts p ON p.post_id = r.post_id
         WHERE p.author_member_id = %(member_id)s
           AND COALESCE(p.post_status, '') NOT IN ('DELETED', %(status)s)
           AND EXISTS (SELECT 1 FROM public.recruit_members h
                        WHERE h.recruit_id = r.recruit_id AND h.member_id = %(member_id)s AND h.role = 'HOST')
           {program_filter}
         ORDER BY r.recruit_id
           FOR UPDATE OF r
        """,
        {"member_id": member_id, "status": HOST_WITHDRAWN},
    )
    locked = [row["recruit_id"] for row in cursor.fetchall()]
    if not locked:
        return []
    # 잠금을 기다리는 동안 직접 삭제가 확정되었을 수 있으므로 글 상태를 이 문장에서 다시 확인한다.
    cursor.execute(
        """
        UPDATE public.posts p
           SET post_status = %(status)s, updated_at = CURRENT_TIMESTAMP
          FROM public.recruits r
         WHERE r.post_id = p.post_id
           AND r.recruit_id = ANY(%(ids)s)
           AND COALESCE(p.post_status, '') NOT IN ('DELETED', %(status)s)
        RETURNING r.recruit_id
        """,
        {"status": HOST_WITHDRAWN, "ids": locked},
    )
    closed = sorted(row["recruit_id"] for row in cursor.fetchall())
    if closed:
        # 직접 삭제와 같이 모집을 닫는다. 참여는 잠금 후 state를 다시 읽으므로 정리 뒤의 참여는 거부된다.
        cursor.execute(
            "UPDATE public.recruits SET state = 'CLOSED', updated_at = CURRENT_TIMESTAMP"
            " WHERE recruit_id = ANY(%s)",
            (closed,),
        )
    return closed


def withdraw_member(member_id: int, discord_id: str) -> bool:
    """탈퇴 시 기존 비식별화에 더해 새 교육기관 소속 정보를 정리합니다.

    모임장으로 개설한 일반 모임의 모집글도 같은 트랜잭션에서 정리합니다 (Issue #211, _close_hosted_meetups).
    """
    with db_cursor(commit=True) as cursor:
        cursor.execute(
            """
            UPDATE public.members
            SET discord_id = 'w' || member_id::text,
                nickname = substring(md5('withdrawn:' || member_id::text), 1, 20),
                member_status = 'WITHDRAWN', role_code = 'USER',
                course = 'withdrawn', cohort = 0,
                profile_image_url = NULL, external_dm_opt_in = FALSE,
                updated_at = CURRENT_TIMESTAMP
            WHERE member_id = %s AND discord_id = %s AND member_status = 'ACTIVE'
            RETURNING member_id
            """,
            (member_id, discord_id),
        )
        if cursor.fetchone() is None:
            return False
        closed = _close_hosted_meetups(cursor, member_id)
        if closed:
            logger.info("모임장 탈퇴로 모임 모집글 정리: %d건", len(closed))
        # 기존 FK의 기본 정책이 RESTRICT이므로 검증 이력부터 삭제합니다.
        cursor.execute(
            """
            DELETE FROM public.enrollment_verifications
            WHERE enrollment_id IN (
                SELECT enrollment_id FROM public.member_enrollments WHERE member_id = %s
            )
            """,
            (member_id,),
        )
        cursor.execute(
            "DELETE FROM public.member_enrollments WHERE member_id = %s",
            (member_id,),
        )
        cursor.execute("DELETE FROM public.member_career_specs WHERE member_id = %s", (member_id,))
        cursor.execute(
            "DELETE FROM public.notifications WHERE receiver_member_id = %s OR actor_member_id = %s",
            (member_id, member_id),
        )
        # 웹 알림은 Discord 전송 큐와 분리하여 같은 탈퇴 트랜잭션에서 정리한다.
        cursor.execute(
            "DELETE FROM public.user_notifications WHERE receiver_member_id = %s OR actor_member_id = %s",
            (member_id, member_id),
        )
        # 좋아요·스크랩만 지운다. 신고 기록(REPORT)은 기존 post_reports처럼 남긴다.
        cursor.execute(
            "DELETE FROM public.post_reactions WHERE member_id = %s AND reaction_type IN ('LIKE', 'SCRAP')",
            (member_id,),
        )
        # 맛집 스크랩도 지운다 (Issue #228). 맛집 후기는 남기고 작성자 표시만 가린다.
        # 위 회원 UPDATE가 회원 행을 잠그므로, 회원 행을 FOR SHARE로 재확인하는 맛집 스크랩 등록과 순서가 정해진다.
        cursor.execute("DELETE FROM public.restaurant_scraps WHERE member_id = %s", (member_id,))
    return True
