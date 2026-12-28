"""코딩 배틀 공식 제출 및 브라우저 채점 결과 API."""

import logging

from uuid import UUID

import psycopg2

from fastapi import (
    APIRouter, Depends, HTTPException, Path, Request,
)

from fastapi.concurrency import run_in_threadpool

from pydantic import (
    BaseModel, ConfigDict, Field, ValidationError,
)

from redis.exceptions import RedisError

from app.core.auth import get_current_member_id

from app.routers.coding_battle import (
    get_service,
    verify_origin,
)

from app.repositories.coding_battle_lobby_repository import (
    LobbyNotFound,
    LobbyConflict,
)

from app.repositories import (
    coding_battle_submission_repository as repo,
)

from app.services.coding_battle_judge import BrowserJudgeReport


logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/coding-battle/matches",
    tags=["coding-battle-submission"],
)

MAX_ID = 2**63 - 1

MAX_SUBMISSION_BODY = 256 * 1024
MAX_REPORT_BODY = 3 * 1024 * 1024
MAX_STDOUT_BYTES = 32768


class SubmitRequest(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        strict=True,
    )

    request_id: UUID
    code: str = Field(
        min_length=1,
        max_length=30000,
    )


async def read_payload(request, model, max_bytes):
    content_type = request.headers.get(
        "content-type", ""
    ).split(";", 1)[0].strip().lower()

    if content_type != "application/json":
        raise HTTPException(
            415, detail="JSON_REQUIRED"
        )

    # Content-Length가 없는 요청도 실제 수신 크기를 제한한다.
    body = bytearray()

    async for chunk in request.stream():
        if len(body) + len(chunk) > max_bytes:
            raise HTTPException(
                413, detail="PAYLOAD_TOO_LARGE"
            )

        body.extend(chunk)

    try:
        return model.model_validate_json(bytes(body))

    except ValidationError as exc:
        raise HTTPException(
            422, detail="INVALID_PAYLOAD"
        ) from exc


async def execute(operation, service, *args):
    try:
        result, recipients = await run_in_threadpool(
            operation,
            *args,
        )

    except (LobbyNotFound, repo.SubmissionNotFound) as exc:
        raise HTTPException(
            404,
            detail="RESOURCE_NOT_FOUND",
        ) from exc

    except repo.SubmissionConflict as exc:
        status = (
            429
            if str(exc) == "SUBMISSION_TOO_FREQUENT"
            else 409
        )

        raise HTTPException(
            status,
            detail=str(exc),
        ) from exc

    except LobbyConflict as exc:
        raise HTTPException(
            409, detail="MATCH_STATE_CONFLICT"
        ) from exc

    except repo.InvalidJudgeReport as exc:
        raise HTTPException(
            422, detail="INVALID_JUDGE_REPORT"
        ) from exc

    except (
        psycopg2.Error,
        RuntimeError,
        ValueError,
        KeyError,
    ) as exc:
        logger.warning(
            "Battle submission failure: %s",
            type(exc).__name__,
        )

        raise HTTPException(
            503,
            detail="BATTLE_TEMPORARILY_UNAVAILABLE",
        ) from exc

    if recipients:
        try:
            await service.notify_members(recipients)

        except RedisError:
            logger.warning(
                "Battle submission notification failed"
            )

    return result


@router.post(
    "/{match_id}/submissions",
    dependencies=[Depends(verify_origin)],
)
async def submit(
    request: Request,
    match_id: int = Path(gt=0, le=MAX_ID),
    member_id: int = Depends(get_current_member_id),
    service=Depends(get_service),
):
    payload = await read_payload(
        request,
        SubmitRequest,
        MAX_SUBMISSION_BODY,
    )

    try:
        repo.validate_submission(
            payload.request_id,
            payload.code,
        )
    except ValueError as exc:
        raise HTTPException(
            422,
            detail="INVALID_SOURCE_CODE",
        ) from exc

    return await execute(
        repo.submit_code,
        service,
        match_id,
        member_id,
        str(payload.request_id),
        payload.code,
    )


@router.get(
    "/{match_id}/submissions/{submission_id}"
)
async def submission_status(
    match_id: int = Path(gt=0, le=MAX_ID),
    submission_id: int = Path(gt=0, le=MAX_ID),
    member_id: int = Depends(get_current_member_id),
    service=Depends(get_service),
):
    return await execute(
        repo.read_submission,
        service,
        match_id,
        member_id,
        submission_id,
    )


@router.post(
    "/{match_id}/submissions/{submission_id}/report",
    dependencies=[Depends(verify_origin)],
)
async def report_result(
    request: Request,
    match_id: int = Path(gt=0, le=MAX_ID),
    submission_id: int = Path(gt=0, le=MAX_ID),
    member_id: int = Depends(get_current_member_id),
    service=Depends(get_service),
):
    report = await read_payload(
        request,
        BrowserJudgeReport,
        MAX_REPORT_BODY,
    )

    try:
        valid_size = all(
            len(item.stdout.encode("utf-8"))
            <= MAX_STDOUT_BYTES
            for item in report.results
        )
    except UnicodeEncodeError:
        valid_size = False

    if not valid_size:
        raise HTTPException(
            422, detail="INVALID_STDOUT"
        )

    return await execute(
        repo.save_judge_report,
        service,
        match_id,
        member_id,
        submission_id,
        report,
    )
