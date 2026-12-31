"""Opening event: PostgreSQL is authoritative for global first claims."""
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Response

from app.core.auth import get_current_member_id
from app.core.db_connect import db_cursor
from app.core.game_overview_live import mark_changed

Spot = Literal[
    "home-insight", "meetup-list", "career-reviews", "study-wrong", "study-stats",
    "linux-lobby", "shuffle-ranking", "game-records", "restaurant-list", "mypage-spec",
]
FORM_URL = "https://forms.gle/MkBNVSe1ijhkSNg16"
NO_STORE = {"Cache-Control": "no-store"}
router = APIRouter(prefix="/api/events/pli", tags=["opening-event"])


@router.get("/{spot}")
def spot_status(spot: Spot, response: Response, member_id: int = Depends(get_current_member_id)):
    response.headers.update(NO_STORE)
    with db_cursor(read_only=True) as cursor:
        cursor.execute(
            """
            SELECT s.enabled, EXISTS (
                SELECT 1 FROM public.pli_event_claims WHERE spot_id = %s
            ) AS claimed
            FROM public.pli_event_state s WHERE singleton = TRUE
            """,
            (spot,),
        )
        row = cursor.fetchone()
    if not row:
        return {"enabled": False, "claimed": False}
    return {"enabled": row["enabled"], "claimed": row["claimed"]}


@router.post("/{spot}/claim")
def claim_spot(
    spot: Spot,
    response: Response,
    member_id: int = Depends(get_current_member_id),
    x_playmate_event: str | None = Header(default=None),
):
    response.headers.update(NO_STORE)
    # Non-simple header requires a CORS preflight for cross-origin requests.
    if x_playmate_event != "1":
        raise HTTPException(403, "유효하지 않은 이벤트 요청입니다.", headers=NO_STORE)
    with db_cursor(commit=True) as cursor:
        # Serialize operator stop/start against in-flight claims.
        cursor.execute("SELECT enabled FROM public.pli_event_state WHERE singleton = TRUE FOR SHARE")
        state = cursor.fetchone()
        if not state or not state["enabled"]:
            raise HTTPException(409, "이벤트가 진행 중이 아닙니다.", headers=NO_STORE)
        # Atomic PK and UNIQUE checks, no check-then-write race.
        cursor.execute(
            """
            INSERT INTO public.pli_event_claims (spot_id, member_id)
            VALUES (%s, %s) ON CONFLICT DO NOTHING RETURNING spot_id
            """,
            (spot, member_id),
        )
        if cursor.fetchone():
            mark_changed(cursor)  # Existing DB helper publishes only after COMMIT.
        else:
            cursor.execute("SELECT member_id FROM public.pli_event_claims WHERE spot_id = %s", (spot,))
            owner = cursor.fetchone()
            if owner and owner["member_id"] == member_id:
                return {"form_url": FORM_URL}  # Idempotent retry of a lost response.
            if owner:
                raise HTTPException(409, {"code": "ALREADY_FOUND", "message": "이미 다른 회원이 발견한 플리입니다."}, headers=NO_STORE)
            raise HTTPException(409, {"code": "MEMBER_LIMIT", "message": "계정당 한 번만 참여할 수 있습니다."}, headers=NO_STORE)
    return {"form_url": FORM_URL}
