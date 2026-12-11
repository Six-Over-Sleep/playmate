"""게시글·댓글·쪽지 공통 신고 API와 관리자 검토 API(#213 추가 개발).

- POST  /api/reports                              로그인 회원의 신고 {target_type, target_id, reason_code, detail}
- GET   /api/admin/content-reports?status=&page=  관리자: 댓글·쪽지 신고 목록
- GET   /api/admin/content-reports/{report_id}    관리자: 신고 상세(신고 시점 본문 포함)
- PATCH /api/admin/content-reports/{report_id}    관리자: 미처리/처리 완료 변경

게시글 신고 목록·숨김/복구는 기존 관리자 API(/api/admin/board-reports/details, /api/admin/posts/{id}/visibility)를 쓴다.
관리자 API는 기존 admin_service.assert_admin(DB role_code = ADMIN)으로 검사한다.
"""
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Path, Query, status

from app.core.auth import get_current_member_id
from app.schemas.report import (
    ContentReportDetail,
    ContentReportPage,
    ContentReportStatusUpdate,
    ReportCreate,
    ReportReceived,
)
from app.services import admin_service, report_service

router = APIRouter(prefix="/api", tags=["reports"])
admin_router = APIRouter(prefix="/api/admin", tags=["reports-admin"])

ReportId = Annotated[int, Path(ge=1, le=9_223_372_036_854_775_807)]


@router.post("/reports", response_model=ReportReceived, status_code=status.HTTP_201_CREATED)
def create_report(payload: ReportCreate, member_id: int = Depends(get_current_member_id)):
    return report_service.submit(
        member_id, payload.target_type, payload.target_id, payload.reason_code, payload.detail or None
    )


@admin_router.get("/content-reports", response_model=ContentReportPage)
def list_content_reports(
    member_id: int = Depends(get_current_member_id),
    status_filter: Annotated[Literal["ALL", "PENDING", "RESOLVED"], Query(alias="status")] = "PENDING",
    page: Annotated[int, Query(ge=1, le=10000)] = 1,
):
    admin_service.assert_admin(member_id)
    return report_service.admin_list(status_filter, page)


@admin_router.get("/content-reports/{report_id}", response_model=ContentReportDetail)
def get_content_report(report_id: ReportId, member_id: int = Depends(get_current_member_id)):
    admin_service.assert_admin(member_id)
    return report_service.admin_detail(report_id)


@admin_router.patch("/content-reports/{report_id}", response_model=ContentReportDetail)
def update_content_report(
    report_id: ReportId,
    payload: ContentReportStatusUpdate,
    member_id: int = Depends(get_current_member_id),
):
    admin_service.assert_admin(member_id)
    return report_service.admin_update_status(report_id, payload.status, member_id)
