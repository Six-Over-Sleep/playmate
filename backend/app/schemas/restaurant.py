"""맛집 API 요청·응답 형식 (Issue #228).

데이터는 database/sql/071_restaurants.sql의 restaurant_categories / restaurants / restaurant_reviews / restaurant_scraps를 쓴다.
외부(카카오) 평점·리뷰 수·리뷰 본문·이미지 필드는 두지 않는다 (데이터 이용 정책).
일반 회원에게는 visibility='VISIBLE' AND business_status='LICENSE_ACTIVE'인 음식점만 보인다.
Frontend 공유 문서: docs/RESTAURANT_API_GUIDE.md
"""

import re
from datetime import datetime
from typing import Any, Literal
from urllib.parse import quote

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator, model_validator


# -- 상수 ---------------------------------------------------------------------------------------------------------
# 071 restaurant_categories의 8종과 같다. 이 목록 밖의 category 값은 422로 거부한다.
RestaurantCategoryCode = Literal[
    "KOREAN", "CHINESE", "JAPANESE", "WESTERN", "SNACK", "CAFE", "GROUP_DINING", "ETC",
]
RestaurantSort = Literal["distance", "rating", "reviews"]
BusinessStatus = Literal["LICENSE_ACTIVE", "CLOSED", "UNVERIFIED"]

KAKAO_SEARCH_BASE = "https://map.kakao.com/link/search/"
SEARCH_MAX_LENGTH = 50
REVIEW_CONTENT_MAX_LENGTH = 500
PAGE_SIZE_MAX = 50
LIST_PAGE_SIZE_DEFAULT = 20
REVIEW_PAGE_SIZE_DEFAULT = 10
SCRAP_PAGE_SIZE_DEFAULT = 10


# 지도 검색어 전용 지역명 추출 (API의 road_address·lot_address 표시값은 원본 그대로 둔다).
# 검색어는 "상호명 법정동"을 쓰고, 법정동이 없으면 "상호명 자치구", 지역 정보도 없으면 상호명만 쓴다.
# 실제 서울시 인허가 원본(영업 157,276건) 기준:
# - 지번주소는 "서울특별시 금천구 가산동 345-50 건물명 호"처럼 셋째 토큰이 법정동이다(99.8%).
#   "동·가"로 끝나지 않는 서울 법정동은 세종로 하나뿐이다.
# - 도로명주소는 맨 끝 괄호(참고항목)의 첫 값이 법정동이다: "… 88, 건물 104호 (가산동)", "… (독산동,(두산길54))".
#   참고항목 괄호는 항상 공백 뒤에 온다. 붙어 있거나 중간에 있는 괄호("태승빌딩(의류상가)", "(1층 116호)호")는
#   건물명·호수라 쓰지 않는다.
_SIDO = re.compile(r"[가-힣]+(?:특별시|광역시|특별자치시|특별자치도|도)")
_GU = re.compile(r"[가-힣]+구")
_LEGAL_DONG = re.compile(r"[가-힣]+[0-9]*(?:동|가)|세종로")
_LOT_NUMBER = re.compile(r"산|[0-9]")
_ROAD_TAIL_NOTE = re.compile(r"\s\(([^()]*(?:\([^()]*\)[^()]*)*)\)$")


def _address_tokens(address: str | None) -> list[str]:
    tokens = (address or "").split()
    return tokens if len(tokens) >= 3 and _SIDO.fullmatch(tokens[0]) and _GU.fullmatch(tokens[1]) else []


def _lot_legal_dong(lot_address: str | None) -> str | None:
    """지번주소 "시도 구 법정동 [산] 번지 …"의 법정동. 법정동 다음은 없거나 번지(숫자·산)여야 한다."""
    tokens = _address_tokens(lot_address)
    if tokens and _LEGAL_DONG.fullmatch(tokens[2]) and (len(tokens) == 3 or _LOT_NUMBER.match(tokens[3])):
        return tokens[2]
    return None


def _road_legal_dong(road_address: str | None) -> str | None:
    """도로명주소 맨 끝 괄호(참고항목)의 첫 값이 법정동 형식일 때만 쓴다."""
    match = _ROAD_TAIL_NOTE.search(" ".join((road_address or "").split()))
    if not match:
        return None
    head = match.group(1).split(",", 1)[0].strip()
    return head if _LEGAL_DONG.fullmatch(head) else None


def map_search_region(road_address: str | None, lot_address: str | None) -> str:
    """지도 검색어에 붙일 지역명: 지번 법정동 → 도로명 참고항목 법정동 → 자치구 → 빈 문자열.

    지역명을 확인할 수 없으면 다른 지역을 짐작해 넣지 않는다.
    """
    dong = _lot_legal_dong(lot_address) or _road_legal_dong(road_address)
    if dong:
        return dong
    for address in (lot_address, road_address):
        tokens = _address_tokens(address)
        if tokens:
            return tokens[1]
    return ""


def map_search_url(name: str, road_address: str | None, lot_address: str | None) -> str:
    """공공 상호·지역명을 고정된 카카오맵 검색 경로의 한 세그먼트로 한 번 인코딩한다.

    상호명은 앞뒤 공백만 정리하고 쉼표·공백은 그대로 둔다. 특정 음식점이 검색된다는 보장은 없다.
    """
    region = map_search_region(road_address, lot_address)
    keyword = f"{name.strip()} {region}" if region else name.strip()
    if keyword in {".", ".."}:
        # 브라우저가 검색어를 경로 이동으로 해석하지 않도록 공백을 포함한다.
        keyword += " "
    return KAKAO_SEARCH_BASE + quote(keyword, safe="", encoding="utf-8")


# -- 요청: 목록·페이지 조회 조건 ------------------------------------------------------------------------------------
class PageQuery(BaseModel):
    """page / page_size 공통 검증. Router에서는 Query(ge=..., le=...)로 같은 범위를 쓴다."""

    model_config = ConfigDict(extra="forbid")

    page: StrictInt = Field(default=1, ge=1)
    page_size: StrictInt = Field(default=REVIEW_PAGE_SIZE_DEFAULT, ge=1, le=PAGE_SIZE_MAX)


class RestaurantListQuery(PageQuery):
    """GET /api/restaurants 조회 조건.

    q        : 가게명 검색어. 앞뒤 공백을 지우고 비면 검색하지 않는다 (None). 50자 초과는 422.
    category : 음식 종류 코드. 8종 외의 값은 422 (빈 결과가 아니라 오류로 알린다).
    sort     : distance(기본) / rating / reviews. 그 밖의 값은 422.
    """

    q: str | None = None
    category: RestaurantCategoryCode | None = None
    sort: RestaurantSort = "distance"
    page_size: StrictInt = Field(default=LIST_PAGE_SIZE_DEFAULT, ge=1, le=PAGE_SIZE_MAX)

    @field_validator("q", mode="before")
    @classmethod
    def normalize_search(cls, value: Any) -> Any:
        if isinstance(value, str):
            value = value.strip()
            return value or None
        return value

    @field_validator("q")
    @classmethod
    def limit_search(cls, value: str | None) -> str | None:
        if value is not None and len(value) > SEARCH_MAX_LENGTH:
            raise ValueError(f"검색어는 {SEARCH_MAX_LENGTH}자 이하여야 합니다.")
        return value


# -- 요청: 후기 ----------------------------------------------------------------------------------------------------
def _clean_content(value: Any) -> Any:
    """앞뒤 공백(줄바꿈 포함)을 지운다. 지운 뒤 비거나 500자를 넘으면 Field 제약으로 422."""
    return value.strip() if isinstance(value, str) else value


def _reject_nul(value: str | None) -> str | None:
    """NUL 문자(U+0000)는 PostgreSQL 문자열에 저장할 수 없으므로 지우지 않고 422로 거부한다."""
    if value is not None and "\x00" in value:
        raise ValueError("후기 본문에 사용할 수 없는 문자(NUL)가 있습니다.")
    return value


class ReviewCreateRequest(BaseModel):
    """POST /api/restaurants/{restaurant_id}/reviews

    rating  : 정수 1~5. 0·6, 실수(4.5), 불리언(true), 문자열("5")은 422.
    content : 앞뒤 공백 제거 후 1~500자. 빈 값·공백만 있는 값, NUL 문자(U+0000)가 있는 값은 422.
    """

    model_config = ConfigDict(extra="forbid")

    rating: StrictInt = Field(ge=1, le=5)
    content: str = Field(min_length=1, max_length=REVIEW_CONTENT_MAX_LENGTH)

    @field_validator("content", mode="before")
    @classmethod
    def strip_content(cls, value: Any) -> Any:
        return _clean_content(value)

    @field_validator("content")
    @classmethod
    def reject_nul(cls, value: str) -> str:
        return _reject_nul(value)


class ReviewUpdateRequest(BaseModel):
    """PATCH /api/restaurants/{restaurant_id}/reviews/{review_id}

    바꿀 필드만 보낸다. 보내지 않은 필드는 그대로 둔다.
    - 필드가 하나도 없으면 422
    - 명시적 null(`"rating": null`, `"content": null`)은 422 (두 필드 모두 비울 수 없는 값이다)
    - 값 규칙은 작성과 같다 (NUL 문자 포함 본문 422)
    """

    model_config = ConfigDict(extra="forbid")

    rating: StrictInt | None = Field(default=None, ge=1, le=5)
    content: str | None = Field(default=None, min_length=1, max_length=REVIEW_CONTENT_MAX_LENGTH)

    @field_validator("content", mode="before")
    @classmethod
    def strip_content(cls, value: Any) -> Any:
        return _clean_content(value)

    @field_validator("content")
    @classmethod
    def reject_nul(cls, value: str | None) -> str | None:
        return _reject_nul(value)

    @model_validator(mode="before")
    @classmethod
    def reject_null_fields(cls, data: Any) -> Any:
        if isinstance(data, dict):
            nulls = [key for key in ("rating", "content") if key in data and data[key] is None]
            if nulls:
                raise ValueError(f"null로 바꿀 수 없는 필드입니다: {', '.join(nulls)} (변경하지 않을 필드는 보내지 않습니다)")
        return data

    @model_validator(mode="after")
    def require_change(self) -> "ReviewUpdateRequest":
        if not self.model_fields_set:
            raise ValueError("변경할 필드(rating 또는 content)가 하나 이상 필요합니다.")
        return self

    def changes(self) -> dict[str, Any]:
        """실제로 보낸 필드만 (Service가 UPDATE에 쓴다)."""
        return {key: getattr(self, key) for key in self.model_fields_set}


# -- 응답: 음식점 ----------------------------------------------------------------------------------------------------
class RestaurantCategory(BaseModel):
    category_code: RestaurantCategoryCode
    category_name: str
    display_order: int


class RestaurantCategoryListResponse(BaseModel):
    items: list[RestaurantCategory]


class RestaurantSummary(BaseModel):
    """목록·홈 미리보기 한 건."""

    restaurant_id: int
    name: str
    category_code: RestaurantCategoryCode
    category_name: str
    road_address: str | None
    distance_m: int = Field(ge=0)            # 교육장 기준 직선거리
    walk_minutes: int = Field(ge=1)          # 직선거리 ÷ 67m/분 올림 (실제 경로 아님)
    price_range: str | None                  # 예: "8,000원 ~ 30,000원" / 없거나 이용 허가 전이면 null
    recommended_menu: str | None             # 예: "짬뽕 10,000원" / 없거나 이용 허가 전이면 null
    rating_avg: float | None = Field(default=None, ge=1, le=5)   # 수강생 후기 평균 (소수 첫째 자리), 후기 없으면 null
    review_count: int = Field(ge=0)          # 수강생 후기 수, 없으면 0
    business_status: BusinessStatus          # 공개 음식점은 항상 LICENSE_ACTIVE
    kakao_place_url: str | None
    map_search_url: str
    scrapped_by_me: bool


class RestaurantListResponse(BaseModel):
    items: list[RestaurantSummary]
    total: int = Field(ge=0)
    page: int = Field(ge=1)
    page_size: int = Field(ge=1, le=PAGE_SIZE_MAX)


# -- 응답: 후기 ----------------------------------------------------------------------------------------------------
class RestaurantReview(BaseModel):
    """수강생 후기 한 건. 작성자 표시는 기존 커뮤니티 방식 (익명 없음).

    탈퇴 회원: author_id=null, author_avatar_url=null, author_name='탈퇴한 사용자'
    """

    review_id: int
    rating: int = Field(ge=1, le=5)
    content: str
    author_id: int | None
    author_name: str
    author_avatar_url: str | None
    is_owner: bool
    created_at: datetime
    updated_at: datetime


class RestaurantDetail(RestaurantSummary):
    """GET /api/restaurants/{restaurant_id}"""

    business_hours: str | None               # 수집 시점 한 주의 영업시간 문자열 / 없거나 이용 허가 전이면 null
    latitude: float
    longitude: float
    source_collected_at: datetime            # 원본 수집 시각 (정보 기준 시점 안내용)
    my_review: RestaurantReview | None       # 내가 쓴 후기, 없으면 null


class ReviewListResponse(BaseModel):
    """GET /api/restaurants/{restaurant_id}/reviews (최신순)."""

    items: list[RestaurantReview]
    total: int = Field(ge=0)
    page: int = Field(ge=1)
    page_size: int = Field(ge=1, le=PAGE_SIZE_MAX)
    rating_avg: float | None = Field(default=None, ge=1, le=5)
    review_count: int = Field(ge=0)


class ReviewMutationResponse(BaseModel):
    """후기 작성(201)·수정(200) 결과와 갱신된 집계."""

    review: RestaurantReview
    rating_avg: float | None = Field(default=None, ge=1, le=5)
    review_count: int = Field(ge=0)


class ReviewDeleteResponse(BaseModel):
    """후기 삭제(200, 물리 삭제) 후 갱신된 집계. 마지막 후기를 지우면 rating_avg=null, review_count=0."""

    review_id: int
    rating_avg: float | None = Field(default=None, ge=1, le=5)
    review_count: int = Field(ge=0)


# -- 응답: 스크랩 ---------------------------------------------------------------------------------------------------
class RestaurantScrapResponse(BaseModel):
    """PUT/DELETE /api/restaurants/{restaurant_id}/scrap (중복 등록·없는 스크랩 취소도 200)."""

    restaurant_id: int
    scrapped_by_me: bool


class MyRestaurantScrapItem(BaseModel):
    """마이페이지 스크랩 한 건. 게시글·뉴스 스크랩과 합칠 수 있도록 item_type / scrapped_at을 둔다."""

    item_type: Literal["RESTAURANT"] = "RESTAURANT"
    restaurant_id: int
    name: str
    category_code: RestaurantCategoryCode
    category_name: str
    walk_minutes: int = Field(ge=1)
    rating_avg: float | None = Field(default=None, ge=1, le=5)
    review_count: int = Field(ge=0)
    business_status: BusinessStatus
    # 지금도 일반 목록·상세에서 볼 수 있는가 (visibility='VISIBLE' AND business_status='LICENSE_ACTIVE').
    # false면 상세로 이동시키지 말고 스크랩 취소만 제공한다.
    is_available: bool
    scrapped_at: datetime


class MyRestaurantScrapListResponse(BaseModel):
    items: list[MyRestaurantScrapItem]
    total: int = Field(ge=0)
    page: int = Field(ge=1)
    page_size: int = Field(ge=1, le=PAGE_SIZE_MAX)
