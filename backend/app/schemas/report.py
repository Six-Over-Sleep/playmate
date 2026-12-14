"""신고 API 요청·응답 형식(#213 추가 개발).

신고 대상은 콘텐츠 ID(게시글·댓글·쪽지)로만 지정한다. 신고자·피신고자 회원 ID는 요청에 둘 수 없고(extra=forbid)
서버가 로그인 세션과 콘텐츠로 결정한다. 일반 사용자 응답에는 접수 여부만 담는다.
관리자 응답(ContentReport*)만 신고자·작성자 닉네임과 신고 시점 본문을 포함한다.
"""
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.core.report_policy import DETAIL_MAX_LENGTH

ReasonCode = Literal["ABUSE", "SPAM", "SEXUAL", "PRIVACY", "INAPPROPRIATE", "OTHER"]


class ReportCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    target_type: Literal["POST", "COMMENT", "MESSAGE"]
    target_id: int = Field(ge=1, le=9_223_372_036_854_775_807)
    reason_code: ReasonCode
    detail: str | None = Field(default=None, max_length=DETAIL_MAX_LENGTH)


class ReportReceived(BaseModel):
    status: Literal["RECEIVED"] = "RECEIVED"
    # 게시글 신고 누적(기존 정책 3건)으로 자동 비노출되었는지. 댓글·쪽지는 항상 False.
    hidden: bool = False


class ContentReportSummary(BaseModel):
    report_id: int
    target_type: Literal["COMMENT", "MESSAGE"]
    target_id: int
    reason: str
    details: str | None = None
    preview: str
    status: Literal["PENDING", "RESOLVED"]
    created_at: datetime
    resolved_at: datetime | None = None
    reporter_name: str
    reported_name: str
    # 원문 게시글이 공개 상태일 때만 이동 링크용 ID를 준다.
    board_id: int | None = None
    post_id: int | None = None


class ContentReportDetail(ContentReportSummary):
    content_snapshot: str
    target_exists: bool


class ContentReportPage(BaseModel):
    items: list[ContentReportSummary]
    page: int
    has_next: bool
    pending_total: int


class ContentReportStatusUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["PENDING", "RESOLVED"]
