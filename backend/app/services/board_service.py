# PLAYMATE_COURSE_BOARD_PERMISSIONS_V1
# PLAYMATE_COMMENT_ANON_EDIT_V2
# PLAYMATE_BOARD_ANONYMOUS_V1
"""게시판 업무 순서·권한·트랜잭션을 관리한다."""

# Any : 반환되는 DB 데이터(딕셔너리)의 값 타입을 유연하게 표현함.
from typing import Any
import re
from app.core.board_policy import NOTICE_BOARD_NAME, MAX_PAGE_SIZE

# HTTPException : API 요청 처리 중 HTTP 오류 응답을 발생시킴.
from fastapi import HTTPException
# errors : PostgreSQL 제약조건 위반 등의 DB 오류를 구분함.
from psycopg2 import errors

# db_cursor : DB 커서를 생성하고 조회/저장 트랜잭션을 관리함.
from app.core.db_connect import CommitOutcomeUnknownError, db_cursor
from app.core.uploads import MAX_POST_IMAGES, remove_saved_images, store_validated_images
# repository : 게시판·게시글·댓글에 대한 실제 SQL 실행을 담당함.
from backend.app.repositories import board_repository as repository
from backend.app.repositories import notification_repository as web_notifications
import logging
from backend.app.services.xp_service import (
    grant_xp,
    revoke_xp,
    grant_post_like_xp,
)
from backend.app.services.notification_writer import save_comment_notification
from backend.app.services.comment_reply_rules import decide_reply_root

logger = logging.getLogger(__name__)

# =========================================================
# 1. 게시판 및 게시글 존재 여부 확인 (공통 함수)
# =========================================================
def _require_board(cursor, board_id: int) -> dict[str, Any]:
    """게시판을 조회하고 없으면 기존 404 응답으로 처리한다."""
    # 게시판 ID로 DB에서 게시판 정보를 조회함.
    board = repository.get_board(cursor, board_id)
    # 해당 게시판이 존재하지 않으면 404(Not Found) 오류 발생
    if board is None:
        raise HTTPException(status_code=404, detail="게시판을 찾을 수 없습니다.")
    return board



def _get_board_member(cursor, member_id: int) -> dict[str, Any]:
    """세션 회원 ID로 서버 DB의 과정·기수를 조회합니다."""
    cursor.execute(
        "SELECT course, cohort, role_code FROM members WHERE member_id = %s",
        (member_id,),
    )
    member = cursor.fetchone()
    if member is None:
        raise HTTPException(status_code=401, detail="회원 정보를 찾을 수 없습니다.")
    return member


def _can_write_course_board(board: dict[str, Any], member: dict[str, Any]) -> bool:
    """일반 게시판은 그대로 두고, 과정 게시판만 과정+기수 일치를 요구합니다."""
    if board.get("course_code") is None:
        return True
    if (member.get("role_code") or "").strip().upper() == "ADMIN":
        return True
    return (
        member.get("course") == board.get("course_code")
        and member.get("cohort") == board.get("cohort")
    )


def _verified_enrollments(cursor, member_id: int) -> list[dict[str, Any]]:
    """활성 소속과 수료 소속을 조회합니다. 교육 종료일에는 접근을 제한하지 않습니다."""
    cursor.execute(
        """
        SELECT c.cohort_id, c.program_id, c.institution_id
        FROM public.member_enrollments AS e
        JOIN public.cohorts AS c ON c.cohort_id = e.cohort_id
        WHERE e.member_id = %s
          AND e.enrollment_status IN ('ACTIVE', 'COMPLETED')
        """,
        (member_id,),
    )
    return list(cursor.fetchall())


def _can_access_board(
    board: dict[str, Any],
    member: dict[str, Any],
    enrollments: list[dict[str, Any]],
    *,
    write: bool,
) -> bool:
    """LEGACY 정책은 유지하고 신규 범위는 활성/수료 소속을 기준으로 확인합니다."""
    scope = board.get("scope_type", "LEGACY")
    if scope == "LEGACY":
        return _can_write_course_board(board, member) if write else True

    if scope not in {"NATIONAL", "INSTITUTION", "PROGRAM", "COHORT"}:
        return False  # 알 수 없는 범위는 허용하지 않습니다.

    if (member.get("role_code") or "").strip().upper() == "ADMIN":
        return True

    if write:
        if board.get("write_policy") != "SCOPE_ONLY":
            return False  # STAFF_ONLY는 관리자 분기에서만 허용됩니다.
    elif board.get("read_policy") == "ALL_VERIFIED":
        return bool(enrollments)
    elif board.get("read_policy") != "SCOPE_ONLY":
        return False

    if scope == "NATIONAL":
        return bool(enrollments)

    key = {
        "INSTITUTION": "institution_id",
        "PROGRAM": "program_id",
        "COHORT": "cohort_id",
    }[scope]
    target_id = board.get(key)
    return (
        isinstance(target_id, int)
        and target_id > 0
        and any(enrollment.get(key) == target_id for enrollment in enrollments)
    )


def _require_board_read_access(
    cursor, board: dict[str, Any], member_id: int
) -> None:
    """이미 조회한 게시판에 대해 추가 조회 없이(LEGACY) 접근 권한을 확인합니다."""
    if board.get("scope_type", "LEGACY") == "LEGACY":
        return

    member = _get_board_member(cursor, member_id)
    if not _can_access_board(
        board, member, _verified_enrollments(cursor, member_id), write=False
    ):
        raise HTTPException(status_code=403, detail="이 게시판을 열람할 권한이 없습니다.")


def _require_board_reader(cursor, board_id: int, member_id: int) -> dict[str, Any]:
    """게시판 상세·게시글·댓글·반응 조회의 공통 읽기 권한 검사."""
    board = _require_board(cursor, board_id)
    _require_board_read_access(cursor, board, member_id)
    return board


def _require_comment_board_reader(cursor, comment_id: int, member_id: int) -> None:
    """댓글 ID만 전달되는 조회에서도 소속 게시판의 접근 권한을 검사합니다."""
    cursor.execute(
        """
        SELECT p.board_id
        FROM public.comments AS c
        JOIN public.posts AS p ON p.post_id = c.post_id
        WHERE c.comment_id = %s AND c.deleted_at IS NULL
        """,
        (comment_id,),
    )
    row = cursor.fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="댓글을 찾을 수 없습니다.")
    _require_board_reader(cursor, row["board_id"], member_id)


def _require_course_board_writer(cursor, board_id: int, member_id: int, *, board=None, member=None) -> None:
    """기존 과정 게시판과 신규 범위 게시판의 쓰기 정책을 일관되게 검사합니다."""
    board = board if board is not None else _require_board(cursor, board_id)
    if board.get("scope_type", "LEGACY") == "LEGACY":
        if board.get("course_code") is None:
            return
        if not _can_write_course_board(board, member if member is not None else _get_board_member(cursor, member_id)):
            raise HTTPException(
                status_code=403,
                detail="이 게시판은 해당 과정·기수 수강생만 작성할 수 있습니다.",
            )
        return

    member = member if member is not None else _get_board_member(cursor, member_id)
    if not _can_access_board(
        board, member, _verified_enrollments(cursor, member_id), write=True
    ):
        raise HTTPException(status_code=403, detail="이 게시판에 작성할 권한이 없습니다.")


def _require_comment_board_writer(cursor, comment_id: int, member_id: int) -> None:
    """댓글 수정·삭제 API는 댓글 ID만 받으므로 부모 게시판을 추적합니다.

    취업 게시글(4종 공통)은 게시판이 없어 board_id가 NULL이다. 취업 댓글 작성에도 게시판 쓰기 정책이
    없으므로(_require_career_post만 확인) 같은 정책으로 게시판 검사를 건너뛴다.
    작성자 본인 여부는 이후 repository의 UPDATE 조건(author_member_id)이 그대로 검사한다(타인 403).
    """
    cursor.execute(
        """
        SELECT
            p.board_id,
            (
                p.board_id IS NULL
                AND p.post_type = 'CAREER'
                AND p.deleted_at IS NULL
                AND EXISTS (SELECT 1 FROM career AS cp WHERE cp.post_id = p.post_id)
            ) AS is_career_post
        FROM comments AS c
        JOIN posts AS p ON p.post_id = c.post_id
        WHERE c.comment_id = %s AND c.deleted_at IS NULL
        """,
        (comment_id,),
    )
    comment = cursor.fetchone()
    # 표시값이 없으면 취업 글이 아닌 것으로 보고 기존 게시판 검사를 그대로 한다(안전한 쪽).
    if comment is None or comment.get("is_career_post") is True:
        return
    _require_course_board_writer(cursor, comment["board_id"], member_id)


def _require_notice_admin(cursor, board_id: int, member_id: int, *, board=None, member=None):
    """공지사항 게시판은 관리자만 변경할 수 있도록 검사"""

    board = board if board is not None else _require_board(cursor, board_id)

    # 일반 게시판은 기존 권한 유지
    if board["name"] != "공지사항":
        return

    # 관리자 권한 확인
    if member is None:
        cursor.execute(
            """
            SELECT role_code
            FROM members
            WHERE member_id = %s
            """,
            (member_id,),
        )
        member = cursor.fetchone()

    if (
        not member
        or (member["role_code"] or "").strip().upper() != "ADMIN"
    ):
        raise HTTPException(
            status_code=403,
            detail="공지사항은 관리자만 작성, 수정, 삭제할 수 있습니다.",
        )

def _require_post(cursor, board_id: int, post_id: int) -> None:
    """댓글·좋아요·스크랩 처리에 필요한 게시글 존재 여부만 검증한다."""
    # 게시판에 속하는 유효한 게시글이 있는지만 확인함.
    if not repository.post_exists(cursor, board_id, post_id):
        raise HTTPException(status_code=404, detail="게시글을 찾을 수 없습니다.")


def _require_post_writer(cursor, board_id: int, member_id: int):
    """게시판 한 번 조회로 공지·과정·범위별 쓰기 검사를 공유한다."""
    board = _require_board(cursor, board_id)
    needs_member = (
        board.get("scope_type", "LEGACY") != "LEGACY"
        or board.get("course_code") is not None
        or board.get("name") == NOTICE_BOARD_NAME
    )
    member = _get_board_member(cursor, member_id) if needs_member else None
    _require_course_board_writer(cursor, board_id, member_id, board=board, member=member)
    _require_notice_admin(cursor, board_id, member_id, board=board, member=member)
    return board


def _post_detail(cursor, board_id: int, post_id: int, member_id: int) -> dict[str, Any]:
    """주어진 커서로 게시글 응답을 구성하고 누락 시 404를 발생시킨다."""
    # 게시글 상세 정보와 작성자 여부, 이미지 등을 조회함.
    post = repository.get_post(cursor, board_id, post_id, member_id)
    if post is None:
        raise HTTPException(status_code=404, detail="게시글을 찾을 수 없습니다.")
    return post


def _comment_detail(cursor, comment_id: int, member_id: int) -> dict[str, Any]:
    """주어진 커서로 댓글 응답을 구성하고 누락 시 404를 발생시킨다."""
    # 댓글 ID에 해당하는 상세 정보를 조회함.
    comment = repository.get_comment(cursor, comment_id, member_id)
    if comment is None:
        raise HTTPException(status_code=404, detail="댓글을 찾을 수 없습니다.")
    return comment


# =========================================================
# 2. 게시판 목록·생성·상세 조회
# =========================================================

def _is_member_course_board(board, member, enrollments) -> bool:
    """Identify the member's actual cohort, regardless of admin rights."""
    scope = board.get("scope_type") or "LEGACY"

    if scope == "COHORT":
        cohort_id = board.get("cohort_id")
        return cohort_id is not None and any(
            enrollment.get("cohort_id") == cohort_id
            for enrollment in enrollments
        )

    if scope == "LEGACY" and board.get("course_code") is not None:
        return (
            member.get("course") == board.get("course_code")
            and member.get("cohort") == board.get("cohort")
        )

    return False


def list_boards(member_id: int | None = None) -> list[dict[str, Any]]:
    """읽을 수 있는 게시판만 반환하며 작성 권한을 계산합니다."""
    with db_cursor(read_only=True) as cursor:
        boards = repository.list_boards(cursor, member_id)
        if member_id is None:
            return [
                {**b, "can_delete": False}
                for b in boards
                if b.get("scope_type", "LEGACY") == "LEGACY"
            ]

        member = _get_board_member(cursor, member_id)
        is_admin = _is_admin(member)
        needs_enrollment = any(
            b.get("scope_type", "LEGACY") != "LEGACY" for b in boards
        )
        enrollments = _verified_enrollments(cursor, member_id) if needs_enrollment else []
        visible = []
        for board in boards:
            if not _can_access_board(board, member, enrollments, write=False):
                continue
            board["is_my_course"] = _is_member_course_board(board, member, enrollments)
            board["can_write"] = _can_access_board(
                board, member, enrollments, write=True
            )
            # 공지사항은 별도의 관리자 전용 작성 정책을 유지합니다.
            if board.get("name") == "공지사항":
                board["can_write"] = is_admin
            # 관리자는 회원이 만든 일반 게시판만 삭제할 수 있다(069).
            deletable = bool(board.pop("deletable", False))
            board["can_delete"] = is_admin and deletable
            visible.append(board)
        return visible


def create_board(
    name: str, description: str | None, creation_reason: str | None, member_id: int
) -> dict[str, Any]:
    """게시판 저장·응답 조회를 한 트랜잭션으로 처리한다. 이름 중복은 409이다."""
    reserved = re.fullmatch(
        r"(?:패밀리 AI|멀티 에이전트|데이터 엔지니어링|데이터·머신러닝) [1-9][0-9]*기",
        name.strip(),
    )
    if name.strip().casefold() in {"공지사항", "명예의 전당", "hot 게시판"} or reserved:
        raise HTTPException(status_code=403, detail="운영 전용 게시판 이름입니다.")
    try:
        with db_cursor(commit=True) as cursor:
            board_id = repository.create_board(
                cursor, name, description or None, creation_reason or None, member_id
            )
            return _require_board(cursor, board_id)
    except errors.UniqueViolation as exc:
        raise HTTPException(
            status_code=409, detail="이미 같은 이름의 게시판이 있습니다."
        ) from exc






def _is_admin(member: dict[str, Any] | None) -> bool:
    return bool(member) and (member.get("role_code") or "").strip().upper() == "ADMIN"


def delete_board(board_id: int, member_id: int) -> None:
    """관리자가 회원이 만든 게시판을 논리 삭제한다. 그 게시판의 게시글도 함께 숨긴다.

    관리자가 아니면 403, 없거나 이미 삭제됐으면 404, 운영 게시판이면 409이다.
    """
    with db_cursor(commit=True) as cursor:
        member = _get_board_member(cursor, member_id)
        if not _is_admin(member):
            raise HTTPException(status_code=403, detail="게시판은 관리자만 삭제할 수 있습니다.")
        board = repository.get_board_for_delete(cursor, board_id)
        if board is None:
            raise HTTPException(status_code=404, detail="게시판을 찾을 수 없습니다.")
        if not board["deletable"]:
            raise HTTPException(status_code=409, detail="운영 게시판은 삭제할 수 없습니다.")
        hidden_posts = repository.soft_delete_board(cursor, board_id, member_id)
    logger.info(
        "관리자 게시판 삭제: board_id=%s admin_member_id=%s hidden_posts=%s",
        board_id, member_id, hidden_posts,
    )


def get_board(board_id: int, member_id: int | None = None) -> dict[str, Any]:
    """게시판 상세 조회에서도 권한 검사를 수행합니다."""
    with db_cursor(read_only=True) as cursor:
        board = _require_board(cursor, board_id)
        if member_id is None:
            if board.get("scope_type", "LEGACY") != "LEGACY":
                raise HTTPException(status_code=403, detail="로그인이 필요합니다.")
            return board

        member = _get_board_member(cursor, member_id)
        enrollments = (
            _verified_enrollments(cursor, member_id)
            if board.get("scope_type", "LEGACY") != "LEGACY"
            else []
        )
        if not _can_access_board(board, member, enrollments, write=False):
            raise HTTPException(status_code=403, detail="이 게시판을 열람할 권한이 없습니다.")
        board["is_my_course"] = _is_member_course_board(board, member, enrollments)
        board["can_write"] = _can_access_board(board, member, enrollments, write=True)
        if board.get("name") == "공지사항":
            board["can_write"] = (
                (member.get("role_code") or "").strip().upper() == "ADMIN"
            )
        return board


# =========================================================
# 3. 게시글 목록·생성·상세 조회
# =========================================================
def list_posts(
    board_id: int, q: str | None, sort: str, member_id: int,
    *, limit: int | None = None, offset: int = 0, summary: bool = False,
) -> list[dict[str, Any]]:
    """권한 확인 후 전체 결과 기준 정렬·검색·선택적 페이지를 반환한다.

    q는 공백을 제거하고 member_id는 작성자 표시 계산에 사용한다.
    게시판·목록·이미지 조회는 한 연결을 사용하며 이미지 N+1을 방지한다.
    """
    # 임의 SQL 정렬 문자열을 허용하지 않는다.
    if sort not in {"latest", "oldest"}:
        raise HTTPException(status_code=422, detail="지원하지 않는 정렬입니다.")
    if (limit is not None and not 1 <= limit <= MAX_PAGE_SIZE) or offset < 0:
        raise HTTPException(422, "조회 범위가 올바르지 않습니다.")
    with db_cursor(read_only=True) as cursor:
        # 이미 조회한 게시판을 재사용하여 LEGACY에서 추가 DB 왕복을 피합니다.
        board = _require_board(cursor, board_id)
        _require_board_read_access(cursor, board, member_id)
        # 검색어가 없으면 빈 문자열 사용, 있으면 양쪽 공백 제거 후 조회함.
        if limit is None and offset == 0 and sort == "latest" and not summary:
            return repository.list_posts(cursor, board_id, (q or "").strip(), member_id)
        return repository.list_posts(cursor, board_id, (q or "").strip(), member_id,
                                     limit=limit, offset=offset, sort=sort, summary=summary)


def list_featured_posts(
    kind: str, q: str | None, member_id: int, *, limit: int | None = None, period: str | None = None,
) -> list[dict[str, Any]]:
    """좋아요 집계 기반 읽기 전용 인기 목록."""
    if kind not in {"hall-of-fame", "hot"}:
        raise HTTPException(status_code=404, detail="인기 게시판을 찾을 수 없습니다.")
    with db_cursor(read_only=True) as cursor:
        # DB 쿼리의 LIMIT 100 전에 권한으로 게시판을 제한해야
        # 비공개 게시글이 HOT/명예의 전당에서 노출되거나 랭킹을 밀어내지 않습니다.
        boards = repository.list_boards(cursor)
        member = _get_board_member(cursor, member_id)
        needs_enrollment = any(
            b.get("scope_type", "LEGACY") != "LEGACY" for b in boards
        )
        enrollments = _verified_enrollments(cursor, member_id) if needs_enrollment else []
        allowed_ids = [
            b["id"] for b in boards
            if _can_access_board(b, member, enrollments, write=False)
        ]
        return repository.list_featured_posts(
            cursor, kind, (q or "").strip(), member_id,
            allowed_board_ids=allowed_ids,
            period=period,
            **({"limit": limit} if limit is not None else {}),
        )


def create_post(
    board_id: int,
    title: str,
    body: str,
    member_id: int,
    images: list[dict[str, Any]] | None = None,
    is_anonymous: bool = False,
) -> dict[str, Any]:
    """게시글 생성 및 작성 XP 지급"""

    # 1. 게시글 저장
    with db_cursor(commit=True) as cursor:

        # 과정 게시판은 해당 과정·기수만 작성 가능
        board = _require_post_writer(cursor, board_id, member_id)

        # 공지사항은 관리자 이름으로 작성되며 익명 선택 불가
        if is_anonymous and board["name"] == NOTICE_BOARD_NAME:
            raise HTTPException(status_code=422, detail="공지사항은 익명으로 작성할 수 없습니다.")

        # 게시글 DB 저장
        post_id = repository.create_post(
            cursor,
            board_id,
            title,
            body,
            member_id,
            images,
            is_anonymous,
        )

        # 저장한 게시글 정보 조회
        post = _post_detail(
            cursor,
            board_id,
            post_id,
            member_id,
        )

    # 2. 게시글 작성 XP 지급
    if member_id > 0:
        try:
            result = grant_xp(
                member_id,
                "POST",
                post_id,
            )

            if result.get("awarded"):
                logger.info(
                    "게시글 작성 XP 지급 완료: member_id=%s, post_id=%s, xp=%s",
                    member_id,
                    post_id,
                    result.get("earned_xp"),
                )
            else:
                logger.info(
                    "게시글 작성 XP 미지급: member_id=%s, post_id=%s, reason=%s",
                    member_id,
                    post_id,
                    result.get("reason"),
                )

        except Exception:
            logger.exception(
                "게시글 XP 지급 실패: post_id=%s",
                post_id,
            )

    # 3. 생성된 게시글 반환
    return post


def get_post(board_id: int, post_id: int, member_id: int) -> dict[str, Any]:
    """게시판·게시글 ID의 상세를 반환한다. 삭제·모임 게시글은 404이다."""
    with db_cursor(read_only=True) as cursor:
        _require_board_reader(cursor, board_id, member_id)
        # Repository의 게시글 조회 조건으로 삭제·모임 게시글을 제외함.
        return _post_detail(cursor, board_id, post_id, member_id)


# =========================================================
# 4. 게시글 수정·삭제 및 작성자 권한 확인
# =========================================================
def _raise_post_permission(cursor, board_id: int, post_id: int) -> None:
    """변경 실패 시 존재하는 글은 403, 없는 글은 404로 구분한다."""
    # 글이 없으면 _require_post()에서 404를 발생시킴.
    _require_post(cursor, board_id, post_id)
    # 글은 존재하지만 수정·삭제 조건에 맞지 않으면 403(Forbidden) 반환
    raise HTTPException(
        status_code=403, detail="작성자만 수정하거나 삭제할 수 있습니다."
    )


def update_post(
    board_id: int, post_id: int, title: str, body: str, member_id: int,
    is_anonymous: bool | None = None,
    *,
    original_image_ids: list[int] | None = None,
    keep_image_ids: list[int] | None = None,
    new_images: list[tuple[dict, bytes]] | None = None,
) -> dict[str, Any]:
    """작성자 조건으로 수정 후 응답을 조회한다. 실패 시 전체 롤백한다."""
    def check_images(cursor):
        current_ids = repository.post_image_ids(cursor, post_id)
        keep = keep_image_ids or []
        if len(set(keep)) != len(keep) or not set(keep) <= set(original_image_ids):
            raise HTTPException(422, "유지할 이미지 정보가 올바르지 않습니다.")
        if set(original_image_ids) != current_ids:
            raise HTTPException(409, "첨부 이미지가 변경되었습니다. 새로고침 후 다시 수정해 주세요.")
        if len(keep) + len(new_images or []) > MAX_POST_IMAGES:
            raise HTTPException(422, f"이미지는 최대 {MAX_POST_IMAGES}장까지 첨부할 수 있습니다.")
        return keep

    def check_board(cursor):
        board = _require_post_writer(cursor, board_id, member_id)
        if is_anonymous and board["name"] == NOTICE_BOARD_NAME:
            raise HTTPException(422, "공지사항은 익명으로 작성할 수 없습니다.")

    removed, saved = [], []
    try:
        if original_image_ids is not None:
            with db_cursor(read_only=True) as cursor:
                check_board(cursor)
                # No UPDATE/row lock while storage performs potentially slow I/O.
                cursor.execute("SELECT author_member_id FROM posts AS p WHERE p.board_id = %s "
                               "AND p.post_id = %s AND " + repository._board_post_guard(), (board_id, post_id))
                owner = cursor.fetchone()
                if owner is None:
                    raise HTTPException(404, "게시글을 찾을 수 없습니다.")
                if owner["author_member_id"] != member_id:
                    raise HTTPException(403, "작성자만 수정하거나 삭제할 수 있습니다.")
                check_images(cursor)
            saved = store_validated_images(new_images or [])

        with db_cursor(commit=True) as cursor:
            check_board(cursor)
            # UPDATE locks the row, then checks the current committed attachment set.
            if not repository.update_post(cursor, board_id, post_id, title, body, member_id, is_anonymous):
                _raise_post_permission(cursor, board_id, post_id)
            if original_image_ids is not None:
                keep = check_images(cursor)
                removed = repository.remove_post_images(cursor, post_id, keep)
                repository.insert_post_images(cursor, post_id, saved, start_order=len(keep))
            result = _post_detail(cursor, board_id, post_id, member_id)
    except CommitOutcomeUnknownError:
        raise
    except Exception:
        try:
            remove_saved_images(saved)
        except Exception:
            logger.exception("수정 실패 후 새 이미지 정리 실패: post_id=%s", post_id)
        raise
    try:
        remove_saved_images(removed)
    except Exception:
        logger.exception("수정 커밋 후 기존 이미지 정리 실패: post_id=%s", post_id)
    return result




# 게시글 삭제 및 XP 회수
def delete_post(board_id: int, post_id: int, member_id: int) -> None:
    with db_cursor(commit=True) as cursor:
        _require_post_writer(cursor, board_id, member_id)

        # 1. 게시글 논리 삭제
        if not repository.delete_post(cursor, board_id, post_id, member_id):
            _raise_post_permission(cursor, board_id, post_id)

        # 2. 게시글 작성 XP 회수
        revoke_xp(cursor, member_id, "POST", post_id)

# =========================================================
# 5. 게시글 좋아요·스크랩
# =========================================================
# 게시글 좋아요 및 작성자 XP 지급
def like_post(
    board_id: int,
    post_id: int,
    member_id: int,
) -> dict[str, Any]:

    with db_cursor(commit=True) as cursor:

        _require_board_reader(cursor, board_id, member_id)
        # 1. 게시글 존재 여부 확인
        _require_post(cursor, board_id, post_id)

        # 본인 글에는 좋아요를 누를 수 없다 (취소는 허용)
        if repository.get_post_author_id(cursor, post_id) == member_id:
            raise HTTPException(status_code=403, detail=OWN_POST_LIKE_MESSAGE)

        # 2. 좋아요 등록
        # 처음 등록하면 True, 중복 요청이면 False
        is_new_like = repository.like_post(
            cursor, post_id, member_id
        )

        # 3. 새로운 좋아요일 때만 XP 지급
        if is_new_like:
            grant_post_like_xp(
                cursor,
                post_id,
                member_id,
            )
            web_notifications.create_post_like_notification(cursor, post_id, member_id)

        # 4. 현재 좋아요 상태 반환
        return repository.get_post_like(
            cursor, post_id, member_id
        )

def unlike_post(board_id: int, post_id: int, member_id: int) -> dict[str, Any]:
    """게시글 확인 후 좋아요를 취소하고 응답을 조회한다. 좋아요가 없어도 성공한다."""
    with db_cursor(commit=True) as cursor:
        _require_board_reader(cursor, board_id, member_id)
        _require_post(cursor, board_id, post_id)
        if repository.unlike_post(cursor, post_id, member_id):
            web_notifications.delete_post_like_notification(cursor, post_id, member_id)
        return repository.get_post_like(cursor, post_id, member_id)


OWN_POST_LIKE_MESSAGE = "내가 쓴 글은 공감할 수 없습니다."
OWN_COMMENT_LIKE_MESSAGE = "내가 쓴 댓글은 공감할 수 없습니다."


def _require_likeable_comment(cursor, comment_id: int, member_id: int) -> dict[str, Any]:
    """게시판 댓글인지와 읽기 권한을 확인한다. 모임·취업 댓글이나 삭제 댓글은 404."""
    comment = repository.get_board_comment_for_like(cursor, comment_id)
    if comment is None:
        raise HTTPException(status_code=404, detail="댓글을 찾을 수 없습니다.")
    _require_board_reader(cursor, comment["board_id"], member_id)
    return comment


def like_comment(comment_id: int, member_id: int) -> dict[str, Any]:
    """게시판 댓글 좋아요. 본인 댓글은 403, 신규 좋아요만 웹 알림 생성. XP는 없다."""
    with db_cursor(commit=True) as cursor:
        comment = _require_likeable_comment(cursor, comment_id, member_id)
        if comment["author_member_id"] == member_id:
            raise HTTPException(status_code=403, detail=OWN_COMMENT_LIKE_MESSAGE)
        if repository.like_comment(cursor, comment_id, member_id):
            web_notifications.create_comment_like_notification(cursor, comment_id, member_id)
        return repository.get_comment_like(cursor, comment_id, member_id)


def unlike_comment(comment_id: int, member_id: int) -> dict[str, Any]:
    """게시판 댓글 좋아요 취소. 누른 적이 없어도 성공한다."""
    with db_cursor(commit=True) as cursor:
        _require_likeable_comment(cursor, comment_id, member_id)
        if repository.unlike_comment(cursor, comment_id, member_id):
            web_notifications.delete_comment_like_notification(cursor, comment_id, member_id)
        return repository.get_comment_like(cursor, comment_id, member_id)


def scrap_post(board_id: int, post_id: int, member_id: int) -> dict[str, Any]:
    """게시글 확인·스크랩 저장·응답 조회를 한 트랜잭션에서 수행한다.

    이미 스크랩한 글에 다시 요청해도 행을 추가하지 않고 현재 상태를 반환한다.
    삭제·모임 게시글은 404이다.
    """
    with db_cursor(commit=True) as cursor:
        _require_board_reader(cursor, board_id, member_id)
        _require_post(cursor, board_id, post_id)
        repository.scrap_post(cursor, post_id, member_id)
        return repository.get_post_scrap(cursor, post_id, member_id)


def unscrap_post(board_id: int, post_id: int, member_id: int) -> dict[str, Any]:
    """게시글 확인 후 스크랩을 취소하고 응답을 조회한다. 스크랩이 없어도 성공한다."""
    with db_cursor(commit=True) as cursor:
        _require_board_reader(cursor, board_id, member_id)
        _require_post(cursor, board_id, post_id)
        repository.unscrap_post(cursor, post_id, member_id)
        return repository.get_post_scrap(cursor, post_id, member_id)



# =========================================================
# 6. 댓글 목록·생성·상세 조회
# =========================================================
def list_comments(board_id: int, post_id: int, member_id: int) -> list[dict[str, Any]]:
    """게시글 확인 후 댓글을 반환한다. 불필요한 상세·이미지 조회를 생략한다."""
    with db_cursor(read_only=True) as cursor:
        _require_board_reader(cursor, board_id, member_id)
        # 댓글이 속한 게시글이 실제로 존재하는지 확인함.
        _require_post(cursor, board_id, post_id)
        # 삭제되지 않은 댓글 목록을 조회함.
        return repository.list_comments(cursor, post_id, member_id)


def _require_parent_comment(cursor, post_id: int, parent_comment_id: int) -> None:
    """대댓글의 부모가 같은 글의 삭제되지 않은 최상위 댓글인지 검증한다.

    없거나 삭제된 부모는 404, 다른 글의 댓글이거나 대댓글에 다시 답글을 달면 422이다.
    """
    parent = repository.get_parent_comment(cursor, parent_comment_id)
    if parent is None:
        raise HTTPException(status_code=404, detail="부모 댓글을 찾을 수 없습니다.")

    # 다른 게시글의 댓글에는 답글 작성 불가
    if parent["post_id"] != post_id:
        raise HTTPException(
            status_code=422,
            detail="같은 게시글의 댓글에만 답글을 작성할 수 있습니다.",
        )

    # 대댓글에 다시 답글 작성 불가 (1단계까지만 허용)
    if parent["parent_comment_id"] is not None:
        raise HTTPException(
            status_code=422, detail="대댓글에는 답글을 작성할 수 없습니다."
        )


def resolve_reply_target(
    cursor,
    post_id: int,
    parent_comment_id: int | None,
    reply_to_comment_id: int | None,
) -> tuple[int | None, int | None]:
    """요청의 답글 관계를 검증하고 저장할 (parent_comment_id, reply_to_comment_id)를 정한다.

    - 둘 다 없음: 원댓글 → (None, None)
    - parent_comment_id만: 기존 방식. 최상위 댓글만 허용하는 기존 규칙·오류를 그대로 쓴다 → (parent, None)
    - reply_to_comment_id: 그 댓글에 직접 답글. 서버가 최상위 원댓글을 계산해 항상 2단계로 저장한다.
      대상이 없거나 삭제됐으면 404, 다른 게시글·깨진 스레드·parent_comment_id와 불일치면 422.
    일반 게시판과 취업 게시판이 함께 쓴다.
    """
    if reply_to_comment_id is None:
        if parent_comment_id is not None:
            _require_parent_comment(cursor, post_id, parent_comment_id)
        return parent_comment_id, None

    # 대상 행을 FOR SHARE로 잠근 뒤 모임 댓글과 같은 규칙으로 검증한다.
    target = repository.get_reply_target(cursor, reply_to_comment_id)
    root_comment_id = decide_reply_root(post_id, parent_comment_id, target)
    return root_comment_id, reply_to_comment_id


# 댓글 및 대댓글 작성
def create_comment(
    board_id: int,
    post_id: int,
    body: str,
    member_id: int,
    parent_comment_id: int | None = None,
    is_anonymous: bool = False,
    reply_to_comment_id: int | None = None,
) -> dict[str, Any]:
    """게시글·답글 대상 확인, 댓글 저장, 응답 조회를 한 트랜잭션에서 수행한다."""
    with db_cursor(commit=True) as cursor:
        # 1. 게시글 및 과정·기수 작성 권한 확인
        _require_post(cursor, board_id, post_id)
        _require_course_board_writer(cursor, board_id, member_id)

        # 2. 대댓글이면 답글 관계 검증 → 저장할 원댓글·실제 대상 결정
        parent_comment_id, reply_to_comment_id = resolve_reply_target(
            cursor, post_id, parent_comment_id, reply_to_comment_id
        )

        # 3. 댓글 또는 대댓글 저장
        comment_id = repository.create_comment(
            cursor,
            post_id,
            body,
            member_id,
            parent_comment_id,
            is_anonymous,
            reply_to_comment_id,
        )

        # Web notification participates in the comment transaction.
        web_notifications.create_comment_notification(cursor, comment_id, member_id)
        comment = _comment_detail(
            cursor, comment_id, member_id
        )

    # 4. DB 저장 완료 후 XP 지급
    if member_id > 0:
        activity_type = (
            "REPLY" if parent_comment_id is not None
            else "COMMENT"
        )

        try:
            grant_xp(member_id, activity_type, comment_id)
        except Exception:
            logger.exception(
                "댓글 XP 지급 실패: comment_id=%s",
                comment_id
            )

    # 5. DB 저장 완료 후 Discord DM 알림 대기 행 저장 (실패해도 댓글은 유지)
    #    parent_comment_id는 서버가 계산한 원댓글이다. 받는 사람(실제 답글 대상 작성자)은
    #    notification_writer가 저장된 댓글 관계로 다시 계산한다.
    try:
        save_comment_notification(post_id, comment_id, member_id, parent_comment_id)
    except Exception:
        logger.exception(
            "댓글 알림 저장 실패: comment_id=%s",
            comment_id
        )

    return comment


def get_comment(comment_id: int, member_id: int) -> dict[str, Any]:
    """댓글 상세를 반환한다. 없거나 접근 불가한 댓글은 조회하지 않습니다."""
    with db_cursor(read_only=True) as cursor:
        _require_comment_board_reader(cursor, comment_id, member_id)
        return _comment_detail(cursor, comment_id, member_id)


# =========================================================
# 7. 댓글 수정·삭제 및 작성자 권한 확인
# =========================================================
def _raise_comment_permission(cursor, comment_id: int) -> None:
    """댓글 변경 실패를 작성자 권한 부족과 데이터 누락으로 구분한다."""
    # 댓글이 남아 있으면 작성자 권한이 없다고 판단하여 403 반환
    if repository.comment_exists(cursor, comment_id):
        raise HTTPException(
            status_code=403, detail="작성자만 수정하거나 삭제할 수 있습니다."
        )
    # 존재하지 않거나 이미 삭제된 댓글이면 404 반환
    raise HTTPException(status_code=404, detail="댓글을 찾을 수 없습니다.")


def update_comment(
    comment_id: int,
    body: str,
    member_id: int,
    is_anonymous: bool | None = None,
) -> dict[str, Any]:
    """작성자만 본문/익명 여부를 수정합니다. None이면 익명 여부를 유지합니다."""
    with db_cursor(commit=True) as cursor:
        _require_comment_board_writer(cursor, comment_id, member_id)
        if not repository.update_comment(
            cursor, comment_id, body, member_id, is_anonymous
        ):
            _raise_comment_permission(cursor, comment_id)
        return _comment_detail(cursor, comment_id, member_id)


# 댓글 및 대댓글 삭제 시 XP 회수
def delete_comment(comment_id: int, member_id: int) -> None:
    with db_cursor(commit=True) as cursor:
        _require_comment_board_writer(cursor, comment_id, member_id)

        # 1. 댓글 논리 삭제
        if not repository.delete_comment(cursor, comment_id, member_id):
            _raise_comment_permission(cursor, comment_id)

        # 2. 댓글 작성 XP 회수
        revoke_xp(cursor, member_id, "COMMENT", comment_id)
