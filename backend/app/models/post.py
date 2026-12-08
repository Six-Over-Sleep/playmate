
# 게시글의 제목, 본문, 작성자, 조회수 및 게시 상태 등을 관리하는 모델
from sqlalchemy import Column, BigInteger, Integer, String, Text, DateTime, ForeignKey, or_
from backend.app.core.database import Base


class Post(Base):
    __tablename__ = "posts"

    # post_id : 게시글 고유 번호 (기본키)
    # board_id : 게시글이 속한 게시판 번호
    post_id = Column(BigInteger, primary_key=True)
    board_id = Column(BigInteger)

    # author_member_id : 게시글 작성자 회원 번호
    # ForeignKey() : members 테이블의 member_id와 연결
    # post_type : 게시글 유형 (일반 게시글, 모임 게시글 등)
    author_member_id = Column(BigInteger, ForeignKey("members.member_id"), nullable=False)
    post_type = Column(String(30))

    # title : 게시글 제목 (필수 입력)
    # body : 게시글 본문
    # tag_name : 게시글 분류 및 검색용 태그
    title = Column(String(100), nullable=False)
    body = Column(Text)
    tag_name = Column(String(30))

    # source_type : 게시글 작성 또는 수집 출처 구분
    # post_status : 게시글 상태 (게시, 숨김, 삭제 등)
    source_type = Column(String(20))
    post_status = Column(String(20))

    # view_count : 게시글 조회수
    view_count = Column(Integer)

    # published_at : 게시글 공개 시간
    # created_at : 게시글 최초 생성 시간
    # updated_at : 게시글 마지막 수정 시간
    # deleted_at : 게시글 삭제 처리 시간
    published_at = Column(DateTime)
    created_at = Column(DateTime)
    updated_at = Column(DateTime)
    deleted_at = Column(DateTime)


# 모임 모집글의 숨김 상태 (Issue #211).
#   DELETED        : 모임장이 직접 삭제. Discord Bot이 연결 채널도 삭제한다 (#209).
#   HOST_WITHDRAWN : 모임장 회원 탈퇴로 모집글만 정리. 이미 만든 Discord 채널은 유지한다.
# 둘 다 모집 게시판·상세·수정·참여에서 숨긴다. deleted_at은 직접 삭제만 기록하므로
# 마이페이지 활동 이력(deleted_at 기준)은 모임장 탈퇴로 사라지지 않는다.
POST_STATUS_DELETED = "DELETED"
POST_STATUS_HOST_WITHDRAWN = "HOST_WITHDRAWN"
HIDDEN_RECRUIT_POST_STATUSES = (POST_STATUS_DELETED, POST_STATUS_HOST_WITHDRAWN)


def recruit_post_visible():
    """모집 게시판·상세에 보일 수 있는 모임 게시글 조건 (상태값이 없는 예전 글 포함)."""
    return or_(Post.post_status.is_(None), Post.post_status.notin_(HIDDEN_RECRUIT_POST_STATUSES))


def is_hidden_recruit_post(post) -> bool:
    """이미 읽은 게시글이 모집 화면에서 숨김 상태인지 (직접 삭제 또는 모임장 탈퇴 정리)."""
    return post.post_status in HIDDEN_RECRUIT_POST_STATUSES
