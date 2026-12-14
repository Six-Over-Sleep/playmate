# 맛집 API 가이드 (Issue #228)

> **구현 상태 (2026-12-09, feature/228-restaurant-backend)**
> - **구현 완료: 1·2·3번 조회 API** (`GET /api/restaurants`, `GET /api/restaurants/categories`, `GET /api/restaurants/{restaurant_id}`)
> - **구현 완료: 4~7번 후기 API** (후기 목록·작성·수정·삭제). 처리 방식은 [3-7-1](#3-7-1-후기-처리-방식-backend-구현)
> - **구현 완료: 8~10번 스크랩 API** (스크랩 등록·취소, 마이페이지 스크랩). 처리 방식은 [3-10-1](#3-10-1-스크랩-처리-방식-backend-구현) → **예정된 10개 API 모두 구현**
> - **회원 탈퇴 연동 구현**: 탈퇴하면 그 회원의 맛집 스크랩은 모두 삭제되고 후기는 남는다 (작성자 표시만 가림). 후기·스크랩 쓰기는 인증 뒤 탈퇴한 회원을 401로 거부한다 ([3-10-2](#3-10-2-회원-탈퇴-연동-backend-구현)).
> - 서울시 일반·휴게음식점 인허가 스키마에 맞춰 목록·상세 응답을 전환했다. 운영 공개가 승인되기 전에는 목록이 비어 있을 수 있다.
> - **회원 탈퇴도 071의 `restaurant_scraps`를 사용한다.** 운영 적용은 [7. 배포 체크리스트](#7-배포-체크리스트-071--backend) 순서를 따른다.
>
> 요청·응답 형식은 `backend/app/schemas/restaurant.py`(Pydantic)와 `database/sql/071_restaurants.sql`에 맞춰 두었으며,
> Frontend는 이 계약으로 화면과 목업을 먼저 개발할 수 있다. 계약이 바뀌면 이 문서를 먼저 고친다.

## 1. 공통 규칙

| 항목 | 내용 |
|---|---|
| 기본 경로 | `/api/restaurants` |
| 인증 | **모든 API 로그인 필요.** 기존 PlayMate 세션 쿠키(Discord 로그인). `apiRequest`에 `credentials: 'include'` |
| 미로그인 / 세션 만료 | `401` `{"detail": "로그인이 필요합니다."}`, `{"detail": "유효하지 않은 로그인 세션입니다."}` 또는 `{"detail": "로그인 세션이 만료되었습니다."}` (탈퇴·로그아웃 등으로 세션이 더 이상 유효하지 않을 때, 후기·스크랩 쓰기 직전 회원 재확인에 실패할 때도 같은 문구) |
| 오류 형식 | `{"detail": "메시지"}`. 입력 검증 실패(422)는 FastAPI 기본 형식 `{"detail": [{"loc": [...], "msg": "...", "type": "..."}]}` (`apiClient`가 두 형식 모두 처리) |
| 시각 | ISO 8601 문자열, 시간대 없음 (기존 게시글·스크랩 시각과 같은 DB 기준). 예: `"2026-12-09T14:03:21"` |
| 페이지 | `page`(1부터), `page_size`(1~50) → 응답 `total`(전체 개수), `page`, `page_size`. 마지막 페이지: `page * page_size >= total` |
| 범위 밖 페이지 | `page`에는 상한이 없다. 결과보다 뒤의 페이지는 아무리 커도(예: `10**18`) **200, `items: []`, 실제 `total`**(후기 목록은 실제 평균·개수도)이고 응답 `page`는 요청한 값 그대로다. 서버는 DB 정수 범위를 넘지 않도록 내부 위치 계산만 제한한다 (목록·후기 목록·마이페이지 스크랩 모두) |
| nullable 표기 | 아래 표의 `?`는 `null`이 올 수 있다는 뜻 |

**공개 음식점**: 일반 목록·상세·후기 API에는 운영자가 공개(`visibility=VISIBLE`)했고 인허가가 확인된(`business_status=LICENSE_ACTIVE`) 음식점만 나온다.
초기 후보는 교육장 직선거리 1km 이내에서 정상 인허가·유효 좌표·허용 업태 기준을 충족한 음식점이다.
공공데이터 dry-run의 **450개**는 운영 공개 승인 전 후보 수다. 초기 자동 분류에 `GROUP_DINING`은 배정하지 않으며, 카테고리 API에는 계속 포함된다.
비공개·폐업·인허가 미확인 음식점은 목록에서 빠지고 상세·후기 API는 404다. 단, **내가 이미 스크랩한 음식점은 마이페이지 스크랩 목록에 남고 스크랩 취소도 된다**.

**데이터 안내 문구 (화면 표시 권장)**
- 예상 도보시간은 **실제 길찾기 경로가 아니라 교육장에서의 직선거리**를 분당 67m로 나눈 추정값이다 (`max(1, ceil(distance_m / 67))`).
- "인허가 확인"은 서울시 인허가 원장의 정상 상태를 뜻한다. 실제 영업 여부는 점포에서 확인할 수 있다.
- 가격대·추천 메뉴·영업시간은 공공 원본에서 제공하지 않으므로 `null`을 처리한다. 독립적으로 확보한 정보는 값이 있을 때 표시한다.
- 별점·후기는 **PlayMate 수강생 후기만** 집계한다. 지도 버튼은 **카카오맵에서 검색**으로 표시한다.

## 2. 공통 타입

### RestaurantSummary (목록·홈 미리보기 한 건)

| 필드 | 타입 | null | 설명 |
|---|---|---|---|
| `restaurant_id` | int | | 내부 ID (상세·후기·스크랩 경로에 사용) |
| `name` | string | | 가게명 |
| `category_code` | string | | `KOREAN` `CHINESE` `JAPANESE` `WESTERN` `SNACK` `CAFE` `GROUP_DINING` `ETC` |
| `category_name` | string | | 한식 / 중식 / 일식 / 양식 / 분식 / 카페 / 회식 / 기타 |
| `road_address` | string | ? | 도로명 주소 |
| `distance_m` | int | | 교육장 기준 직선거리(m) |
| `walk_minutes` | int | | 예상 도보시간(분, 1 이상, 직선거리 추정) |
| `price_range` | string | ? | 예: `"8,000원 ~ 30,000원"`, `"7,500원"` |
| `recommended_menu` | string | ? | 예: `"짬뽕 10,000원"` (가격이 붙지 않을 수도 있다) |
| `rating_avg` | number | ? | 수강생 평균 별점, 소수 첫째 자리 (1.0~5.0). **후기가 없으면 null** |
| `review_count` | int | | 수강생 후기 수. **후기가 없으면 0** |
| `business_status` | string | | `LICENSE_ACTIVE` (공개 음식점은 항상 이 값) |
| `kakao_place_url` | string | ? | 기존 장소 상세 링크 필드. 공공데이터 음식점에서는 항상 `null` |
| `map_search_url` | string | | 카카오맵 검색 결과 링크. 검색어는 **상호명 + 법정동**이다(예: `우림정 독산동`). 법정동은 지번주소(`서울특별시 금천구 독산동 302-16 …`)의 셋째 값을 먼저 쓰고, 없으면 도로명주소 맨 끝 참고항목 괄호의 첫 값(`… (독산동,(두산길54))`)을 쓴다. 법정동을 확인할 수 없으면 **상호명 + 자치구**, 지역 정보도 없으면 상호명만 쓴다. 건물명·층·호수 속의 `…동`이나 중간 괄호는 쓰지 않고, 지역을 짐작해 넣지 않는다. 상호명의 쉼표·공백은 그대로 두고 앞뒤 공백만 정리한다. 고정 HTTPS 경로에 UTF-8로 한 번만 인코딩한다. 화면의 `road_address`는 원본 그대로다. 검색 결과 페이지로 이동할 뿐 특정 음식점 검색 성공은 보장하지 않는다(상호명이 카카오 등록명과 다르면 결과가 없을 수 있다). [카카오 지도 공식 가이드](https://apis.map.kakao.com/web/guide/#searchurl) |
| `scrapped_by_me` | bool | | 현재 로그인 회원의 스크랩 여부 |

### Review (수강생 후기 한 건)

| 필드 | 타입 | null | 설명 |
|---|---|---|---|
| `review_id` | int | | |
| `rating` | int | | 1~5 |
| `content` | string | | 앞뒤 공백이 제거된 본문, 1~500자 |
| `author_id` | int | ? | 탈퇴 회원이면 null |
| `author_name` | string | | 닉네임. 탈퇴 회원은 `"탈퇴한 사용자"` (기존 커뮤니티 방식, 익명 후기 없음) |
| `author_avatar_url` | string | ? | 프로필 이미지. 없거나 탈퇴 회원이면 null |
| `is_owner` | bool | | 내가 쓴 후기인지 (수정·삭제 버튼 표시) |
| `created_at` | string | | 작성 시각 |
| `updated_at` | string | | 마지막 수정 시각 (수정하지 않았으면 `created_at`과 같다) |

## 3. API 목록

| # | Method | Endpoint | 기능 | 상태 |
|---|---|---|---|---|
| 1 | GET | `/api/restaurants` | 음식점 목록 (홈 미리보기 겸용) | **구현 완료** |
| 2 | GET | `/api/restaurants/categories` | 음식 종류 목록 | **구현 완료** |
| 3 | GET | `/api/restaurants/{restaurant_id}` | 음식점 상세 | **구현 완료** |
| 4 | GET | `/api/restaurants/{restaurant_id}/reviews` | 후기 목록 | **구현 완료** |
| 5 | POST | `/api/restaurants/{restaurant_id}/reviews` | 후기 작성 | **구현 완료** |
| 6 | PATCH | `/api/restaurants/{restaurant_id}/reviews/{review_id}` | 후기 수정 | **구현 완료** |
| 7 | DELETE | `/api/restaurants/{restaurant_id}/reviews/{review_id}` | 후기 삭제 | **구현 완료** |
| 8 | PUT | `/api/restaurants/{restaurant_id}/scrap` | 스크랩 등록 | **구현 완료** |
| 9 | DELETE | `/api/restaurants/{restaurant_id}/scrap` | 스크랩 취소 | **구현 완료** |
| 10 | GET | `/api/restaurants/scraps` | 마이페이지 내 스크랩 목록 | **구현 완료** |

---

### 3-1. 음식점 목록 — `GET /api/restaurants`

공개 음식점 목록. 홈 화면 미리보기도 이 API를 쓴다 (별도 API 없음).

**Query**

| 이름 | 타입 | 기본값 | 규칙 |
|---|---|---|---|
| `q` | string | 없음 | 가게명 부분 검색(대소문자 무시). 앞뒤 공백 제거, 비면 검색 안 함. 50자 초과 422 |
| `category` | string | 없음(전체) | 8개 코드 중 하나. 그 밖의 값은 **422** (빈 목록이 아니다) |
| `sort` | string | `distance` | `distance` / `rating` / `reviews`. 그 밖의 값 422 |
| `page` | int | 1 | 1 이상 |
| `page_size` | int | 20 | 1~50 |

**정렬 기준 (동점 처리까지 고정)**

| sort | ORDER BY |
|---|---|
| `distance` (기본) | `distance_m ASC, restaurant_id ASC` |
| `rating` | `rating_avg DESC NULLS LAST, review_count DESC, distance_m ASC, restaurant_id ASC` |
| `reviews` | `review_count DESC, rating_avg DESC NULLS LAST, distance_m ASC, restaurant_id ASC` |

후기가 없는 음식점(`rating_avg=null`)은 평점순에서 맨 뒤로 가고, 그 안에서는 거리순이다.
`rating_avg`는 응답과 같은 **소수 첫째 자리 반올림 값**으로 정렬한다 (예: 4.25와 4.33은 둘 다 4.3이므로 `review_count`로 순서를 정한다). 화면에 보이는 별점과 정렬 순서가 어긋나지 않게 하기 위해서다.
검색어의 `%`·`_`·`\`는 와일드카드가 아닌 글자 그대로 찾는다. 페이지는 OFFSET 방식이라 조회 사이에 데이터가 바뀌면 페이지 경계에서 중복·누락이 생길 수 있다 (같은 요청 안의 `items`와 `total`은 한 SQL이라 일치한다).

**응답 200**

```json
{
  "items": [
    {
      "restaurant_id": 12,
      "name": "순대국밥집",
      "category_code": "KOREAN",
      "category_name": "한식",
      "road_address": "서울특별시 금천구 가산디지털1로 25, 1층 101호 (가산동)",
      "latitude": 37.4701,
      "longitude": 126.8873,
      "distance_m": 280,
      "walk_minutes": 5,
      "price_range": "8,000원 ~ 12,000원",
      "recommended_menu": "순대국밥 9,000원",
      "rating_avg": 4.3,
      "review_count": 7,
      "business_status": "LICENSE_ACTIVE",
      "kakao_place_url": null,
      "map_search_url": "https://map.kakao.com/link/search/%EC%88%9C%EB%8C%80%EA%B5%AD%EB%B0%A5%EC%A7%91%20%EA%B0%80%EC%82%B0%EB%8F%99",
      "scrapped_by_me": false
    },
    {
      "restaurant_id": 31,
      "name": "카페 ○○",
      "category_code": "CAFE",
      "category_name": "카페",
      "road_address": "서울특별시 금천구 가산디지털1로 25, 2층 (가산동)",
      "latitude": 37.4682826508417,
      "longitude": 126.886200814697,
      "distance_m": 0,
      "walk_minutes": 1,
      "price_range": null,
      "recommended_menu": null,
      "rating_avg": null,
      "review_count": 0,
      "business_status": "LICENSE_ACTIVE",
      "kakao_place_url": null,
      "map_search_url": "https://map.kakao.com/link/search/%EC%B9%B4%ED%8E%98%20%E2%97%8B%E2%97%8B%20%EA%B0%80%EC%82%B0%EB%8F%99",
      "scrapped_by_me": true
    }
  ],
  "total": 2,
  "page": 1,
  "page_size": 20
}
```

**상태 코드**: 200 (결과가 없어도 `items: []`, `total: 0`) / 401 / 422

**홈 미리보기**: `GET /api/restaurants?sort=distance&page=1&page_size=4` — 가게명·좌표(`latitude`, `longitude`)·`walk_minutes`·`rating_avg`·`review_count`를 쓴다.

---

### 3-2. 음식 종류 목록 — `GET /api/restaurants/categories`

필터 칩을 그릴 때 쓴다. `display_order` 순서로 온다.

```json
{
  "items": [
    {"category_code": "KOREAN", "category_name": "한식", "display_order": 1},
    {"category_code": "CHINESE", "category_name": "중식", "display_order": 2},
    {"category_code": "JAPANESE", "category_name": "일식", "display_order": 3},
    {"category_code": "WESTERN", "category_name": "양식", "display_order": 4},
    {"category_code": "SNACK", "category_name": "분식", "display_order": 5},
    {"category_code": "CAFE", "category_name": "카페", "display_order": 6},
    {"category_code": "GROUP_DINING", "category_name": "회식", "display_order": 7},
    {"category_code": "ETC", "category_name": "기타", "display_order": 8}
  ]
}
```

상태 코드: 200 / 401. "전체"는 Frontend가 `category`를 빼고 목록을 부르는 것으로 표현한다.

---

### 3-3. 음식점 상세 — `GET /api/restaurants/{restaurant_id}`

**Path**: `restaurant_id` int

**응답 200** — RestaurantSummary 필드 전부 + 아래 필드

| 필드 | 타입 | null | 설명 |
|---|---|---|---|
| `business_hours` | string | ? | 수집 시점 한 주의 영업시간. 예: `"월 10:00 ~ 20:00 / 화 10:00 ~ 20:00 / … / 일 휴무"` (요일 순서가 월요일부터가 아닐 수 있다. `" / "`로 나눠 줄바꿈 표시 권장) |
| `source_collected_at` | string | | 정보 수집 시각 ("2026-10-05 기준" 안내용) |
| `my_review` | Review | ? | 내가 쓴 후기. 없으면 null → "후기 작성" 버튼, 있으면 "내 후기 수정" |

```json
{
  "restaurant_id": 12,
  "name": "순대국밥집",
  "category_code": "KOREAN",
  "category_name": "한식",
  "road_address": "서울특별시 금천구 가산디지털1로 25, 1층 101호 (가산동)",
  "distance_m": 280,
  "walk_minutes": 5,
  "price_range": "8,000원 ~ 12,000원",
  "recommended_menu": "순대국밥 9,000원",
  "rating_avg": 4.3,
  "review_count": 7,
  "business_status": "LICENSE_ACTIVE",
  "kakao_place_url": null,
  "map_search_url": "https://map.kakao.com/link/search/%EC%88%9C%EB%8C%80%EA%B5%AD%EB%B0%A5%EC%A7%91%20%EA%B0%80%EC%82%B0%EB%8F%99",
  "scrapped_by_me": false,
  "business_hours": "월 10:00 ~ 20:00 / 화 10:00 ~ 20:00 / 수 10:00 ~ 20:00 / 목 10:00 ~ 20:00 / 금 10:00 ~ 20:00 / 토 휴무 / 일 휴무",
  "latitude": 37.4801,
  "longitude": 126.8823,
  "source_collected_at": "2026-10-05T12:00:00",
  "my_review": null
}
```

**상태 코드**: 200 / 401 / 404 `{"detail": "음식점을 찾을 수 없습니다."}` (없음·비공개·폐업·인허가 미확인) / 422 (`restaurant_id`가 정수가 아님)

---

### 3-4. 후기 목록 — `GET /api/restaurants/{restaurant_id}/reviews`

**Query**: `page`(기본 1), `page_size`(기본 10, 1~50). 정렬은 최신순 고정(`created_at DESC, review_id DESC`).

```json
{
  "items": [
    {
      "review_id": 3,
      "rating": 5,
      "content": "국물이 진하고 양이 많아요.",
      "author_id": 41,
      "author_name": "가산러버",
      "author_avatar_url": "/uploads/avatars/41.png",
      "is_owner": true,
      "created_at": "2026-12-09T12:30:00",
      "updated_at": "2026-12-09T12:30:00"
    },
    {
      "review_id": 2,
      "rating": 4,
      "content": "점심시간엔 줄이 길어요.",
      "author_id": null,
      "author_name": "탈퇴한 사용자",
      "author_avatar_url": null,
      "is_owner": false,
      "created_at": "2026-12-08T13:00:00",
      "updated_at": "2026-12-08T13:00:00"
    }
  ],
  "total": 7,
  "page": 1,
  "page_size": 10,
  "rating_avg": 4.3,
  "review_count": 7
}
```

`total`과 `review_count`는 같은 값이다 (후기 수). 후기가 없으면 `items: []`, `total: 0`, `rating_avg: null`, `review_count: 0`.

**상태 코드**: 200 / 401 / 404 (음식점 없음·비공개) / 422

---

### 3-5. 후기 작성 — `POST /api/restaurants/{restaurant_id}/reviews`

**Body**

| 필드 | 타입 | 규칙 |
|---|---|---|
| `rating` | int | **정수 1~5**. `0`, `6`, `4.5`, `true`, `"5"`는 422 |
| `content` | string | 앞뒤 공백 제거 후 **1~500자**. 빈 값·공백만 있으면 422. NUL 문자(`\u0000`)가 들어 있으면 지우지 않고 **422** (`loc: ["body", "content"]`) |

정의되지 않은 필드(예: `member_id`)를 보내면 422. 작성자는 세션 회원이다.

```json
{"rating": 5, "content": "국물이 진하고 양이 많아요."}
```

**응답 201** — 작성된 후기와 갱신된 집계

```json
{
  "review": {
    "review_id": 3, "rating": 5, "content": "국물이 진하고 양이 많아요.",
    "author_id": 41, "author_name": "가산러버", "author_avatar_url": null, "is_owner": true,
    "created_at": "2026-12-09T12:30:00", "updated_at": "2026-12-09T12:30:00"
  },
  "rating_avg": 4.3,
  "review_count": 7
}
```

**상태 코드**: 201 / 401 / 404 (음식점 없음·비공개) / **409** `{"detail": "이미 이 음식점에 후기를 작성했습니다."}` (회원당 가게별 1개. 동시에 두 번 눌러도 하나만 저장된다) / 422

**주의**: 409를 받으면 상세를 다시 불러 `my_review`로 수정 화면을 띄운다.

---

### 3-6. 후기 수정 — `PATCH /api/restaurants/{restaurant_id}/reviews/{review_id}`

**Body** — 바꿀 필드만 보낸다 (보내지 않은 필드는 그대로)

| 경우 | 결과 |
|---|---|
| `{"rating": 4}` / `{"content": "…"}` / 둘 다 | 200 |
| `{}` (변경 필드 없음) | 422 |
| `{"rating": null}` 또는 `{"content": null}` (명시적 null) | **422** — null로 바꿀 수 없다. 바꾸지 않을 필드는 **보내지 않는다** |
| 값 규칙 위반 (별점 0·6·실수·불리언, 빈 본문, 500자 초과, NUL 문자 포함 본문) | 422 |

**응답 200** — 작성(201)과 같은 형식 (`review`, `rating_avg`, `review_count`)

**상태 코드**: 200 / 401 / **403** `{"detail": "본인 후기만 수정할 수 있습니다."}` / 404 (후기가 없거나 다른 음식점의 후기, 음식점 비공개) / 422

404 문구: 음식점이 없거나 비공개면 `{"detail": "음식점을 찾을 수 없습니다."}`, 후기가 없거나 다른 음식점의 후기면 `{"detail": "후기를 찾을 수 없습니다."}`.
같은 값으로 수정해도 200이며 `updated_at`은 갱신된다 (기존 게시글·댓글 수정과 같은 방식).

---

### 3-7. 후기 삭제 — `DELETE /api/restaurants/{restaurant_id}/reviews/{review_id}`

물리 삭제(복구 불가). 응답 본문이 있으므로 **200**이다.

```json
{"review_id": 3, "rating_avg": 4.2, "review_count": 6}
```

마지막 후기를 지우면 `{"review_id": 3, "rating_avg": null, "review_count": 0}`.

**상태 코드**: 200 / 401 / 403 `{"detail": "본인 후기만 삭제할 수 있습니다."}` / 404 (음식점 없음·비공개, 후기 없음·다른 음식점의 후기, **이미 삭제한 후기**) / 422 (`review_id`가 정수가 아님)

**주의**: 삭제 후 상세의 `my_review`는 null이 되므로 다시 작성할 수 있다.

---

### 3-7-1. 후기 처리 방식 (Backend 구현)

응답 형식·상태 코드는 위 계약 그대로다. Frontend가 알아야 할 동작과 한계만 정리한다.

| 항목 | 동작 |
|---|---|
| 작성자 | 항상 로그인 세션의 회원이다. 본문에 `member_id` 등을 보내면 422 |
| 공개 조건 | 4개 API 모두 공개 음식점(`VISIBLE` + `LICENSE_ACTIVE`)에서만 동작한다. 비공개·폐업·미확인이면 **본인 후기여도 조회·수정·삭제 모두 404** |
| 중복 작성 (409) | 회원당 음식점별 1개. DB의 UNIQUE(음식점, 회원) 제약이 최종 판단한다. 두 번 눌러 요청이 동시에 와도 1건만 저장되고 나머지는 409다. UNIQUE 외의 DB 오류는 409로 바꾸지 않는다 (서버 오류) |
| 작성자 권한 (403) | 수정·삭제는 작성자만 가능하다. 판단 순서: 음식점 404 → 후기 404 → 작성자 아님 403 |
| 탈퇴 회원 후기 | 지우지 않고 평균·개수에 포함한다. 표시: `author_id: null`, `author_name: "탈퇴한 사용자"`, `author_avatar_url: null`, `is_owner: false` |
| 회원 상태 재확인 | 작성·수정·삭제는 쓰기 직전에 회원이 아직 활동 중인지 다시 확인한다. 인증 뒤 탈퇴가 커밋됐거나 진행 중이면 401 `{"detail": "로그인 세션이 만료되었습니다."}`이고 아무것도 바꾸지 않는다 |
| 닉네임이 빈 회원 | `author_name: "익명"`, 프로필이 비어 있으면 `author_avatar_url: null` (기존 커뮤니티와 같다) |
| 집계 갱신 | 별도 집계 컬럼 없이 쓰기와 같은 트랜잭션에서 평균(소수 첫째 자리)·개수를 다시 계산해 응답한다. 응답 값으로 화면을 바로 갱신하면 된다 |
| 부분 수정 | 보낸 필드만 바꾼다. 별점만 / 본문만 수정이 동시에 와도 서로 덮어쓰지 않는다 |
| 삭제 | 물리 삭제. 다시 삭제하면 404. 삭제 후 같은 음식점에 다시 작성할 수 있다 (새 `review_id`) |
| 폐업 처리와 동시 | 후기 쓰기가 먼저 시작되면 폐업 처리는 그 후기가 저장된 뒤 진행된다 (후기는 남고 이후 404). 폐업 처리가 먼저 저장되면 후기 쓰기는 404다 |
| 실패 | 처리 중 오류가 나면 후기·집계 모두 반영되지 않는다 (전체 롤백) |

**잠금 방식 (Backend 참고)**: 쓰기는 한 트랜잭션에서 ⓪ 회원 행 `FOR SHARE`(`member_status='ACTIVE'` 재확인) → ① 공개 음식점 행 `FOR SHARE` → ② 작성은 `INSERT … ON CONFLICT DO NOTHING`, 수정·삭제는 후기 행 `FOR UPDATE` → ③ 집계 재계산 순서다.
`FOR SHARE`끼리는 충돌하지 않아 같은 음식점에 여러 회원이 동시에 써도 서로 기다리지 않고, 적재 스크립트의 폐업 처리(`FOR UPDATE`)와만 순서가 정해진다.
잠금 순서는 항상 회원 → 음식점 → 후기다. 적재 스크립트는 음식점만, 회원 탈퇴는 회원 → (맛집 스크랩) 순서로 잡으므로 현재 코드에서 역순 경로는 확인되지 않았다 (모든 교착 가능성이 없다고 단정하지는 않는다). 전역 잠금은 쓰지 않는다.

**한계**
- 음식점이 비공개·폐업으로 바뀌면 그 음식점에 남은 본인 후기를 수정·삭제할 방법이 없다 (계약상 404). 필요하면 이후 정책으로 정한다.
- 후기 목록은 OFFSET 페이지라 넘기는 사이 새 후기가 저장되면 항목이 다음 페이지와 겹치거나 빠질 수 있다 (목록 API와 같은 한계).
- 같은 값으로 수정해도 `updated_at`이 바뀐다 ("수정됨" 표시를 `created_at != updated_at`로 판단하면 이 경우도 수정됨으로 보인다).
- 회원 재확인은 `member_status`만 본다. 인증 뒤 로그아웃(세션 버전 증가)이 커밋된 요청은 그대로 처리된다 (3-10-2).

---

### 3-8 / 3-9. 스크랩 등록·취소 — `PUT` / `DELETE /api/restaurants/{restaurant_id}/scrap`

Body 없음. **멱등**: 이미 스크랩한 음식점의 PUT, 스크랩하지 않은 음식점의 DELETE도 200이다.

```json
{"restaurant_id": 12, "scrapped_by_me": true}
```

**상태 코드**
- PUT: 200 / 401 / 404 (음식점 없음·비공개 — 비공개 음식점은 **새로** 스크랩할 수 없다)
- DELETE: 200 / 401 / 404 (음식점 자체가 없음). **비공개·폐업이 된 음식점이라도 스크랩 취소는 200**이다.

404 문구는 `{"detail": "음식점을 찾을 수 없습니다."}`다. `restaurant_id`가 정수가 아니면 422, 0·음수·범위를 넘는 큰 정수는 없는 음식점과 같은 404다.
이미 스크랩한 음식점에 PUT을 반복해도 스크랩 시각(`scrapped_at`)은 처음 값 그대로다 (토글이 아니다).

**상태 동기화**: 응답의 `scrapped_by_me`를 목록·상세·마이페이지 상태에 그대로 반영한다 (다른 화면의 캐시도 같은 `restaurant_id`면 갱신).

---

### 3-10. 마이페이지 내 스크랩 — `GET /api/restaurants/scraps`

**Query**: `page`(기본 1), `page_size`(기본 10, 1~50). 스크랩 최신순(`created_at DESC`, 같은 시각이면 `restaurant_id DESC`로 순서 고정).

| 필드 | 타입 | null | 설명 |
|---|---|---|---|
| `item_type` | string | | 항상 `"RESTAURANT"` (게시글·뉴스 스크랩과 합칠 때 구분) |
| `restaurant_id` | int | | |
| `name` | string | | |
| `category_code` / `category_name` | string | | |
| `walk_minutes` | int | | |
| `rating_avg` | number | ? | |
| `review_count` | int | | |
| `business_status` | string | | `LICENSE_ACTIVE` / `CLOSED` / `UNVERIFIED` |
| `is_available` | bool | | 지금 일반 목록·상세에서 볼 수 있는지. **false면 상세로 이동시키지 말고 "현재 볼 수 없는 음식점" 표시 + 스크랩 취소 버튼만** |
| `scrapped_at` | string | | 스크랩 시각 (게시글·뉴스 스크랩과 같은 기준이라 합쳐 정렬할 수 있다) |

```json
{
  "items": [
    {
      "item_type": "RESTAURANT",
      "restaurant_id": 12,
      "name": "순대국밥집",
      "category_code": "KOREAN",
      "category_name": "한식",
      "walk_minutes": 5,
      "rating_avg": 4.3,
      "review_count": 7,
      "business_status": "LICENSE_ACTIVE",
      "is_available": true,
      "scrapped_at": "2026-12-09T12:40:00"
    }
  ],
  "total": 1,
  "page": 1,
  "page_size": 10
}
```

**상태 코드**: 200 / 401 / 422

**주의**: 기존 마이페이지 스크랩 화면(`frontend/src/services/myScrapsApi.js`)은 게시글·뉴스 스크랩을 Frontend에서 합친다. 맛집 스크랩을 같은 목록에 넣을지, 별도 탭으로 둘지는 Frontend 담당자가 정한다 (이 API는 두 방식 모두 지원).

### 3-10-1. 스크랩 처리 방식 (Backend 구현)

응답 형식·상태 코드는 위 계약 그대로다.

| 항목 | 동작 |
|---|---|
| 대상 회원 | 항상 로그인 세션의 회원이다. 목록에는 내 스크랩만 나오고, 취소는 내 스크랩 행만 지운다 |
| 멱등성 | PUT은 이미 있으면 아무것도 바꾸지 않고 200 (`created_at` 유지), DELETE는 없어도 200. 응답 `scrapped_by_me`는 그 요청이 확정한 상태다 (PUT=true, DELETE=false) |
| 중복 방지 | 복합 기본키(`restaurant_id`, `member_id`)가 최종 방어선이다. 같은 요청이 동시에 여러 번 와도 행은 1개이고 모두 200이다 |
| 공개 조건 | 새 스크랩(PUT)만 공개 음식점(`VISIBLE` + `LICENSE_ACTIVE`)으로 제한한다. 취소(DELETE)는 공개 여부와 무관하다 |
| 마이페이지 | 비공개·폐업·미확인 음식점의 스크랩도 남기고 `is_available=false`로 표시한다. 계약 필드(이름·음식 종류·도보시간·후기 집계·영업 상태·스크랩 시각)만 주고 주소·좌표·가격·영업시간·카카오 링크는 주지 않는다 |
| 등록·취소가 동시에 올 때 | 결과는 각 SQL이 실행될 때 보이는 행과 잠금 대기로 정해진다. 예) 취소가 행을 지우고 커밋 전이면 등록은 그 커밋을 기다린 뒤 새 행을 만든다. 등록이 커밋 전이면 취소는 그 행을 보지 못해 아무것도 지우지 않고 200으로 끝나며, 이후 등록이 커밋되어 스크랩된 상태가 된다. 응답은 그 요청이 확정한 상태(PUT=true, DELETE=false)이므로, 화면은 마지막으로 받은 응답을 반영하고 확실한 상태가 필요하면 다시 조회한다 |
| 폐업 처리와 동시 | 스크랩 등록이 먼저 시작되면 폐업 처리는 그 뒤에 진행된다 (스크랩은 남고 `is_available=false`). 폐업 처리가 먼저 저장되면 등록은 404다 |
| 회원 탈퇴와 동시 | 등록·취소 모두 쓰기 직전에 회원이 아직 활동 중인지 다시 확인한다. 인증 뒤 탈퇴가 커밋됐거나 진행 중이면 그 결과를 기다려 401 `{"detail": "로그인 세션이 만료되었습니다."}`이고 아무것도 바꾸지 않는다 |
| 실패 | 처리 중 오류가 나면 스크랩 변경이 반영되지 않는다 (전체 롤백) |

**잠금 방식 (Backend 참고)**: 등록은 한 트랜잭션에서 ① 회원 행 `FOR SHARE`(`member_status='ACTIVE'` 재확인) → ② 공개 음식점 행 `FOR SHARE` → ③ `INSERT … ON CONFLICT DO NOTHING` 순서다.
- 회원 잠금은 `FOR KEY SHARE`가 아니라 `FOR SHARE`다. `FOR KEY SHARE`는 키 컬럼을 바꾸지 않는 회원 UPDATE(예: `member_status`만 변경)와 충돌하지 않기 때문이다. 실제 탈퇴는 UNIQUE인 `discord_id`도 바꾸므로 어느 쪽과도 충돌하지만, 탈퇴 방식이 바뀌어도 보호되도록 `FOR SHARE`를 쓴다.
- 회원을 먼저 잠그는 것은 회원 탈퇴(첫 문장이 회원 UPDATE)와 순서를 맞추기 위해서다. 후기·스크랩 쓰기 5개가 모두 회원 → 음식점 순서이고 적재 스크립트는 음식점만 잠그므로, 현재 코드에서 역순으로 잡는 경로는 확인되지 않았다. 다만 앞으로 회원 행을 나중에 잠그는 다른 기능이 생기면 교착 가능성을 다시 검토해야 한다.
- `FOR SHARE`끼리는 충돌하지 않으므로 같은 회원의 다른 요청, 같은 음식점의 다른 회원 요청은 서로 기다리지 않는다. 전역 잠금은 쓰지 않는다.
- 취소는 회원 재확인(`FOR SHARE`) 뒤 음식점 존재만 확인하고(음식점 잠금 없음) 내 행을 지운다.

**한계**
- 회원 재확인은 `member_status`만 본다. 세션 버전 변경(로그아웃)과 겹친 요청은 인증 시점 기준으로 처리된다 (3-10-2).
- OFFSET 페이지라 넘기는 사이 스크랩이 추가·취소되면 항목이 겹치거나 빠질 수 있다.

---

### 3-10-2. 회원 탈퇴 연동 (Backend 구현)

| 항목 | 동작 |
|---|---|
| 탈퇴 시 삭제 | 그 회원의 `restaurant_scraps` 전부 (공개·비공개·폐업·미확인 음식점 모두) |
| 탈퇴 시 유지 | 그 회원의 `restaurant_reviews`와 평균·개수 집계, 음식점 정보, 다른 회원의 후기·스크랩. 후기 작성자는 `"탈퇴한 사용자"`로 표시하고 `author_id`·`author_avatar_url`은 null |
| 트랜잭션 | 기존 회원 탈퇴(`member_service.withdraw_member`)의 같은 트랜잭션에서 좋아요·게시글 스크랩 삭제 다음에 맛집 스크랩을 지운다. 어느 단계에서 실패해도 회원 상태·식별 정보·스크랩 등 전체가 롤백되고 다시 탈퇴할 수 있다 |
| 탈퇴 이후 요청 | 이전 세션의 모든 맛집 API는 401 (기존 인증 정책) |
| 인증 직후 탈퇴 | 후기 작성·수정·삭제, 스크랩 등록·취소는 쓰기 직전 회원 재확인으로 401이고 아무것도 바꾸지 않는다 |
| 쓰기가 먼저 시작된 경우 | 쓰기가 회원 행을 먼저 잠그면 탈퇴는 그 커밋을 기다린다. 그 뒤 탈퇴가 진행되어 방금 만든 스크랩도 지워지고, 방금 쓴 후기는 남아 작성자 표시가 가려진다. 먼저 삭제된 후기는 되살아나지 않는다 |

**잠금 순서**: 회원 탈퇴는 회원 UPDATE(UNIQUE인 `discord_id`를 바꾸므로 행 잠금 `FOR UPDATE`) → 기존 정리 → 맛집 스크랩 DELETE다.
맛집 쓰기는 회원 `FOR SHARE` → 음식점 → 후기·스크랩이므로 회원 행에서 순서가 정해진다. 탈퇴 쪽에 잠금을 추가하지 않았다.

**검증 (실제 PostgreSQL, 실제 탈퇴 코드)**: 인증 뒤 탈퇴 커밋 / 탈퇴 진행 중 대기 후 401 (쓰기 5종 각각), 쓰기가 먼저 잠근 경우(후기 작성·수정·삭제, 스크랩 등록·취소),
다른 회원 요청이 막히지 않음, 스크랩 DELETE 자체 실패와 DELETE 이후 실패의 전체 롤백 및 재시도, 탈퇴 전후 데이터 보존.

**한계 (세션 버전)**: 인증은 세션의 `discord_id`·`session_version`·회원 상태를 모두 보지만, 쓰기 직전 재확인은 회원 상태만 본다 (Service가 세션 값을 받지 않는다).
그래서 인증을 통과한 뒤 **로그아웃(세션 버전 증가)이 커밋된 요청은 그대로 반영된다** (재현 확인). 로그아웃은 회원을 비활성화하지 않으므로 '로그아웃 직전에 보낸 요청'으로 보고, 이후 요청은 401이다.
진행 중인 요청까지 막으려면 공통 인증이 세션 값을 쓰기 트랜잭션에 넘겨야 하므로 모든 도메인에 영향이 있어 이번 범위에서 바꾸지 않았다.

---

## 4. Frontend 연동 시 주의 사항 요약

1. 모든 요청에 세션 쿠키 포함(`credentials: 'include'`). 401이면 기존 로그인 흐름으로 보낸다.
2. `rating_avg`가 null이면 "아직 후기가 없어요" 등으로 표시하고 0점으로 그리지 않는다. `review_count`는 항상 숫자다.
3. `price_range`·`recommended_menu`·`business_hours`가 null이면 해당 줄을 숨기거나 "정보 없음"으로 표시한다 (이용 허가 전에는 전부 null일 수 있다).
4. 도보시간 옆에 "직선거리 기준 예상" 같은 안내를 권장한다.
5. "인허가 확인" 배지를 쓰더라도 "현재 영업 중"으로 표현하지 않는다.
6. 후기 작성·수정·삭제 응답의 `rating_avg`·`review_count`로 상세·목록 카드의 별점을 즉시 갱신한다 (다시 조회하지 않아도 된다).
7. 스크랩 버튼은 응답의 `scrapped_by_me`를 그대로 반영한다 (낙관적 갱신 후 응답으로 확정 권장).
8. 마이페이지에서 `is_available=false`인 음식점은 상세 링크를 막고 스크랩 취소만 제공한다.
9. 카테고리 필터 값은 `GET /api/restaurants/categories`의 `category_code`만 보낸다 (임의 값은 422).
10. 검색은 가게명만 대상이다 (주소·메뉴 검색 아님).
11. 음식점 정보 화면에 출처를 표시한다: "출처: 서울특별시, 서울시 일반·휴게음식점 인허가 정보 (가공)" 등. 공식 페이지의 이용조건
    표기는 "이용허락범위 제한 없음"이며 공공누리 유형 표기는 없다 (2026-12-10 확인, `docs/RESTAURANT_IMPORT_GUIDE.md`).
    원본은 가공(좌표 변환·거리 계산·분류·검수)해 제공한다는 점을 함께 밝힌다 (`docs/RESTAURANT_IMPORT_GUIDE.md` 원본 출처 절).

## 5. 변경 이력

| 날짜 | 내용 |
|---|---|
| 2026-12-08 | 최초 작성 (API 계약 확정안 — 구현 예정) |
| 2026-12-09 | 1·2·3번 조회 API 구현 (계약 변경 없음). 평점순 정렬 기준(반올림 값)·검색 와일드카드·OFFSET 페이지 한계 설명 추가 |
| 2026-12-09 | 4~7번 후기 API 구현 (계약 필드·상태 코드 변경 없음). 404·삭제 403 문구, 같은 값 수정 시 `updated_at` 갱신, 처리 방식(3-7-1) 추가 |
| 2026-12-09 | 8~10번 스크랩 API 구현 (계약 필드·상태 코드 변경 없음). 마이페이지 동점 정렬(`restaurant_id DESC`), 처리 방식(3-10-1) 추가. 후기 처리 방식 절 번호를 3-10 → 3-7-1로 변경 (마이페이지 절과 번호 중복) |
| 2026-12-09 | 회원 탈퇴 연동 (계약 변경 없음): 탈퇴 시 맛집 스크랩 삭제, 후기·스크랩 쓰기 5개에 회원 상태 재확인(인증 뒤 탈퇴 → 401) 추가, 3-10-2 추가 |
| 2026-12-09 | 코드 리뷰 결함 수정 (요청·응답 필드 변경 없음): 아주 큰 `page`에서 후기 목록·마이페이지 스크랩·목록이 500이던 문제 수정(범위 밖 페이지 정책 명시), 후기 본문 NUL 문자 422 명시, 401 문구 목록 보완, 배포 체크리스트(7) 추가 |
| 2026-12-09 | 독립 리뷰 결함 수정 (요청·응답 필드·경로 변경 없음): `map_search_url` 검색어를 상호 + 기본 주소로 단순화(층·호·괄호 제외), 예시 주소를 실제 원본 형식으로 교체. 공개 음식점은 DB 제약으로 표시 거리 1000m 이하만 허용. 배포 체크리스트(7)를 11단계로 보강 |
| 2026-12-10 | 지도 검색어 개선 (요청·응답 필드 변경 없음): 실제 카카오맵 확인 결과 "상호 + 도로명 기본 주소"는 건물·주소 검색으로 바뀌는 경우가 많아, `map_search_url` 검색어를 상호 + 법정동(없으면 자치구, 그것도 없으면 상호만)으로 변경. 예시 URL 갱신 |
| 2026-12-10 | 실제 공공데이터 적재 준비 (API 계약 변경 없음): 출처 표시 안내(4-11) 추가, 배포 체크리스트 10을 검수·승인 파일 기반 적재 절차로 갱신 |
| 2026-12-10 | 최초 적재 정책·이용조건 정정 (API 계약 변경 없음): 출처 표시 안내(4-11)의 이용조건을 공식 표기("이용허락범위 제한 없음")로 정정, 적재 이력에 `import_mode`(INITIAL/SNAPSHOT) 추가에 따른 배포 체크리스트 3·10 갱신 |

## 6. 조회·후기·스크랩 API 테스트 방법 (Backend)

```powershell
# 저장소 루트에서 실행. DB 없이 응답 모델, OpenAPI, 요청 검증과 SQL 계약 확인
uv run --locked --no-sync --with pytest python -m pytest -q backend/tests/test_restaurant_schema_228.py backend/tests/test_restaurant_api_228.py backend/tests/test_restaurant_review_228.py backend/tests/test_restaurant_scrap_228.py

# 로컬 컨테이너에서 일회용 DB를 만들어 071을 적용하고 실제 HTTP 호출을 검증
$env:PLAYMATE_LOCAL_TEST_DB_URL = "postgresql://<user>:<password>@127.0.0.1:55432/playmate_test"
uv run --locked --no-sync --with pytest python -m pytest -q backend/tests/integration/test_postgres_restaurant_api_228.py backend/tests/integration/test_postgres_restaurant_review_228.py backend/tests/integration/test_postgres_restaurant_scrap_228.py backend/tests/integration/test_postgres_restaurant_withdrawal_228.py
```

로그인한 브라우저(세션 쿠키)에서 직접 확인할 때의 예:

```
GET /api/restaurants?sort=distance&page=1&page_size=4          # 홈 미리보기
GET /api/restaurants?q=국밥&category=KOREAN&sort=rating&page=1   # 검색 + 카테고리 + 평점순
GET /api/restaurants/categories
GET /api/restaurants/12
GET /api/restaurants/12/reviews?page=1&page_size=10
GET /api/restaurants/scraps?page=1&page_size=10
```

## 7. 배포 체크리스트 (071 → Backend)

`deploy-backend.yml`은 `main` push 때 코드 동기화·재시작만 하고 **마이그레이션을 실행하지 않는다.** 신규 Backend는 strict
기동 검사(`PLAYMATE_SCHEMA_CHECK=strict`)에서 071이 없거나 이전 071 구조이면 **기동하지 않는다** (맛집뿐 아니라 Backend 전체).
또한 신규 `withdraw_member`가 `restaurant_scraps`를 지우므로 071 권한이 없으면 회원 탈퇴가 실패한다. 아래 순서를 지킨다.
운영 명령은 배포 담당자가 승인 후 실행한다 (이 문서 작성 중 운영에 접속하지 않았다).

1. **백업·복구 확인**: 운영 DB 스냅샷 또는 `pg_dump`를 만들고, 복구 절차(복원 대상·소요 시간·담당자)를 확인한다.
2. **마이그레이션 번호 충돌 확인**: 최신 `develop`/`main`과 진행 중 브랜치의 `database/sql/`에서 071을 다른 작업이 쓰지 않는지 본다.
   운영 PostgreSQL 버전도 다시 확인한다 (검증 기준 18.7, 071은 제약·인덱스 출력 정의까지 비교한다).
3. **팀원 공유·개발 DB의 기존 071 확인**: 이전 버전 071(적재 이력 `import_mode` 없음, 스냅샷 시각 NULL 허용, 공개 거리 제약 없음,
   또는 kakao_place_id)을
   적용한 DB에서는 현재 071 재실행이 구조 검증에서 실패한다. 원격 Git으로는 알 수 없으므로 담당자에게 확인하고,
   해당 DB는 재구성(맛집 테이블 DROP 후 재적용, 실데이터가 없을 때만) 또는 별도 전진 마이그레이션을 결정한다.
4. **기존 테이블과 같은 소유 역할로 071 적용**: 071에는 GRANT가 없다. 기존 `members` 등과 같은 소유 역할(예: 앱 역할이
   소유자라면 그 역할)로 실행한다. superuser 등 다른 역할로 만들면 앱 역할에 권한이 없어 맛집 API와 회원 탈퇴가 실패하고,
   앱 역할의 strict 기동 검사가 맛집 표를 "테이블 없음"으로 판정해 Backend 전체가 기동하지 않는다 (로컬 재현).
   관리자 세션에서 `psql -X -v ON_ERROR_STOP=1 -d playmate -c 'SET ROLE <소유 역할>' -f database/sql/071_restaurants.sql`로
   적용한다 (`docs/RESTAURANT_IMPORT_GUIDE.md` "071 적용 역할").
   ```sql
   -- 적용 전: 기존 테이블 소유자 확인
   SELECT tablename, tableowner FROM pg_tables WHERE schemaname = 'public' AND tablename IN ('members', 'posts');
   ```
5. **신규 테이블·시퀀스·권한 확인** (`<app_role>` = 운영 앱 접속 역할):
   ```sql
   SELECT t, has_table_privilege('<app_role>', t, 'SELECT') AS sel,
          has_table_privilege('<app_role>', t, 'INSERT') AS ins,
          has_table_privilege('<app_role>', t, 'UPDATE') AS upd,
          has_table_privilege('<app_role>', t, 'DELETE') AS del
   FROM unnest(ARRAY['public.restaurant_categories', 'public.restaurants', 'public.restaurant_reviews',
                     'public.restaurant_scraps', 'public.restaurant_import_runs']) AS t;
   -- 후기 작성(IDENTITY)·FOR SHARE 잠금에 필요한 권한
   SELECT has_sequence_privilege('<app_role>', pg_get_serial_sequence('public.restaurant_reviews', 'review_id'), 'USAGE');
   SELECT tablename, tableowner FROM pg_tables WHERE schemaname = 'public' AND tablename LIKE 'restaurant%';
   ```
   API에 필요한 권한: 음식 종류 SELECT, 음식점 SELECT와 **UPDATE**(후기·스크랩 API가 음식점 행을 `FOR SHARE`로 잠그며,
   PostgreSQL은 `FOR SHARE`에 SELECT와 함께 최소 한 컬럼의 UPDATE 권한을 요구한다), 후기 SELECT·INSERT·UPDATE·DELETE와
   시퀀스 USAGE, 스크랩 SELECT·INSERT·DELETE, 회원 탈퇴의 스크랩 DELETE. 소유 역할이면 모두 충족된다.
   그래서 직접 SQL 우회를 막겠다고 앱 역할의 음식점 UPDATE 권한을 그냥 회수하면 후기·스크랩 API가 실패한다.
   권한을 줄이거나 바꾸는 작업은 별도 검토 없이 하지 않는다.
6. **신규 코드 기준 strict 검사**: 신규 코드에서 운영 DB에 읽기 전용 검사를 실행해 `071`까지 통과하는지 확인한다.
   `python -m backend.scripts.check_deploy_schema`. 병합 전 `/opt/playmate`에는 기존 코드뿐이므로, 리뷰한 커밋의 임시 체크아웃과
   배포된 `/opt/playmate/.venv`(잠금 파일 해시 대조)로 앱 역할 접속에서 실행한다 (`docs/RESTAURANT_IMPORT_GUIDE.md`
   "병합 전 신규 스키마 검사"). `/opt/playmate`의 기존 검사 통과는 071 검증 근거가 아니다.
   주의: 지금 떠 있는 **기존 Backend의 `/health/schema` 200은 071 구조를 보장하지 않는다** (기존 코드는 071을 검사하지 않는다).
7. **main Merge 및 자동 배포**: 1~6이 끝난 뒤에만 Merge한다 (main push가 곧 자동 배포). 6단계의 검사는 슈퍼유저가 아니라
   앱 역할(`/etc/playmate/api.env`의 `DB_*`)로 실행한 결과여야 한다.
8. **기동 확인**: 신규 Backend의 `/health/schema`가 200이고 서버 로그의 검사 결과에 `071`이 포함됐는지, 맛집 API가
   401(비로그인)·빈 목록(로그인)으로 응답하는지 확인한다. `APP_ENV=production`과 strict 설정도 다시 확인한다.
9. **회원 탈퇴 회귀**: 테스트 계정 탈퇴로 맛집 스크랩 삭제·후기 보존(작성자 '탈퇴한 사용자')과 기존 #211 모임 정리를 확인한다.
10. **승인된 실제 공공데이터 적재**: `import_seoul_restaurants` 도구로 검수 목록 → 승인 파일 → 검증 dry-run → 적용 순서를 따른다.
    공급자 스냅샷 시각과 근거가 없으면 SNAPSHOT 승인 파일을 만들 수 없다. 빈 출처에 한해 `--initial-load` 최초 적재(INITIAL)만
    가능하며, 그 출처의 후속 갱신은 기준선 확정 절차 전까지 막힌다. 운영 적재는 `--target production` INITIAL 경로로, 배포된
    `/opt/playmate` 코드에서 사용자 별도 승인 뒤 실행한다. 운영 EC2 메모리 때문에 원본 CSV 대신 로컬에서 만든 **정제 패키지**
    (`--package`)로 적재한다 (`docs/RESTAURANT_IMPORT_GUIDE.md` "운영 최초 적재 (9)"의 결과 상태·복구와 "정제 패키지 경량 적재 (12)").
11. **실서비스 기능 검증**: 공개 후보 수동 검수 후 목록·상세·검색·후기·스크랩·마이페이지와 지도 검색 링크를 확인한다.

운영 코드에는 테이블이 없을 때 넘어가는 우회 로직(`to_regclass` 등)을 두지 않는다. 071 미적용은 배포 순서 문제로 다룬다.
