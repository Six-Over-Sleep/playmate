"""환경변수 설정과 모임 채널의 시간 정책(생성 기준, 비활성 기준, 점검/동기화 주기, timeout)을 모아 둔다."""
import os
from datetime import time
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

load_dotenv()

TOKEN = os.getenv("DISCORD_BOT_TOKEN")
GUILD_ID = os.getenv("DISCORD_GUILD_ID")

if not TOKEN:
    raise ValueError("DISCORD_BOT_TOKEN이 .env에 없습니다.")
if not GUILD_ID:
    raise ValueError("DISCORD_GUILD_ID가 .env에 없습니다.")
GUILD_ID = int(GUILD_ID)

# 운영 기본값을 안전하게 유지한다: 테스트 모드(1분 주기)는 환경변수로 명시했을 때만 켜진다.
KST = ZoneInfo("Asia/Seoul")
TEST_MODE = os.getenv("PLAYMATE_TEST_MODE", "false").lower() == "true"

# 모임 채널 비활성 정책: INACTIVITY_DAYS일 동안 메시지가 없으면 채널에 경고하고,
# INACTIVITY_GRACE_HOURS시간 안에 메시지가 없으면 채널을 삭제한다.
INACTIVITY_DAYS = 7
INACTIVITY_GRACE_HOURS = 24
# 24시간 유예를 크게 어기지 않도록 하루 1번이 아니라 1시간마다 점검한다 (테스트 모드는 1분).
CHECK_INTERVAL_SECONDS = 60 if TEST_MODE else 60 * 60

# Discord 채널을 만드는 모임 방식. HOST(작성자)를 뺀 일반 참여자가 처음 JOINED되면 마감 전후·방식과
# 관계없이 다음 동기화에서 모임 채널 하나를 만든다. HOST 혼자인 모임은 만들지 않는다.
CHANNEL_RECRUIT_MODES = ("regular", "short")
# 놓친 모임(Bot 장애/재시작)은 같은 조회("참여자가 있고 채널 행이 없는 모임")로 복구한다.
# 배포 직후 모집 중 모임이나 오래된 데이터에 채널이 한꺼번에 생기지 않도록 한 번의 동기화(poll)에서 만드는 채널 수에 상한을 둔다.
CHANNEL_PROVISION_BATCH_LIMIT = int(os.getenv("PLAYMATE_PROVISION_BATCH_LIMIT") or 5)
# 웹에서 삭제된 모임의 채널을 한 번의 동기화에서 지우는 최대 개수 (나머지는 다음 poll).
CHANNEL_RETIRE_BATCH_LIMIT = int(os.getenv("PLAYMATE_RETIRE_BATCH_LIMIT") or 5)
# 운영자가 아주 오래된 과거 모임을 제외하고 싶다면 환경변수로 범위(일)를 지정한다: 모집 마감이 이보다 오래 전인 모임은
# 채널을 만들지 않는다. 기본값은 None(제한 없음)이다. 정책으로 확정된 값이 아니므로 코드에 고정하지 않는다.
CHANNEL_CATCHUP_DAYS = int(os.getenv("PLAYMATE_CATCHUP_DAYS") or 0) or None

# 공식 서버 구조. 모임 채널은 모임별 Category 없이 이 공용 카테고리 아래에 채널 하나씩 만든다.
# Discord 카테고리는 채널 50개가 한도라서, 가득 차면 "모임별 채널 2"처럼 공용 카테고리를 늘린다.
MEETING_CATEGORY_NAME = "모임별 채널"
MEETING_CATEGORY_CHANNEL_LIMIT = 50
# 상시 오픈채팅: 모임과 무관하게 항상 있는 채널. recruit_id와 연결하지 않고 자동 삭제하지 않는다.
OFFICIAL_CATEGORY_NAME = "상시 오픈채팅"
OFFICIAL_CHANNEL_NAMES = ("자격증-정보공유", "기술스택-정보공유", "직무-정보공유")
# 필수 상시 채널이 모두 준비될 때까지 누락된 채널을 다시 만들어 보는 간격(분).
OFFICIAL_RETRY_MINUTES = 10

# PostgreSQL (Backend와 같은 변수 이름). 네 값이 모두 있어야 DB를 쓰고, 없으면 메모리 저장소로 동작한다.
DB_HOST = os.getenv("DB_HOST")
DB_PORT = os.getenv("DB_PORT") or "5432"
DB_USER = os.getenv("DB_USER")
DB_PASSWORD = os.getenv("DB_PASSWORD")
DB_NAME = os.getenv("DB_NAME")
DB_SSLMODE = os.getenv("DB_SSLMODE") or "require"
DB_CONFIGURED = all([DB_HOST, DB_USER, DB_PASSWORD, DB_NAME])
# SQL 한 개의 서버 쪽 최대 실행 시간. 느린 DB 때문에 worker thread가 무기한 멈추지 않게 한다.
DB_STATEMENT_TIMEOUT_MS = 15000
# recruits 행 락(FOR SHARE) 세션: 락 대기 한도 / 락을 잡은 뒤 Discord 작업 전체 시간 예산 /
# Bot이 작업 중 죽었을 때 서버가 락을 풀어 주는 최후의 안전망.
DB_LOCK_TIMEOUT_MS = 5000
DISCORD_LOCK_HOLD_SECONDS = 30
DB_LOCK_IDLE_IN_TRANSACTION_MS = 60000

# DB polling 주기(초).
SYNC_INTERVAL_SECONDS = int(os.getenv("PLAYMATE_SYNC_INTERVAL_SECONDS") or "10")
# 참여자 권한 변경 한 번의 Discord 작업 시간 예산(초). 이 동안 DB 락은 잡지 않는다.
DISCORD_CALL_TIMEOUT_SECONDS = 30
# 권한 변경 실패 backoff: 30 -> 60 -> 120 -> 240 -> 최대 300초. 한 poll에서 처리하는 변경 수 상한.
SYNC_BACKOFF_BASE_SECONDS = 30
SYNC_BACKOFF_MAX_SECONDS = 300
SYNC_MAX_CHANGES_PER_POLL = int(os.getenv("PLAYMATE_SYNC_MAX_CHANGES") or "20")
# 탈퇴 회원 등 자격 없는 사용자의 잔여 채널 권한 점검. 기본은 dry-run(로그만 남기고 권한은 바꾸지 않는다).
# 실제 회수는 PLAYMATE_STRAY_REVOKE_ENABLED=true로 명시했을 때만 한다. 점검 주기는 기본 300초.
STRAY_REVOKE_ENABLED = (os.getenv("PLAYMATE_STRAY_REVOKE_ENABLED") or "false").strip().lower() == "true"
STRAY_AUDIT_INTERVAL_SECONDS = int(os.getenv("PLAYMATE_STRAY_AUDIT_INTERVAL_SECONDS") or "300")
# 탈퇴 회원의 잔여 권한이라고 볼 수 있는 기간(일): 탈퇴한 지 이 기간이 지난 기록은 회수 근거로 쓰지 않는다
# (그 뒤에 남은 overwrite는 운영자가 수동으로 준 권한일 가능성이 크므로 "수동 확인 필요"로만 기록한다).
STRAY_WITHDRAWN_WINDOW_DAYS = int(os.getenv("PLAYMATE_STRAY_WITHDRAWN_WINDOW_DAYS") or "7")


def _id_set(name: str) -> frozenset[int]:
    """쉼표로 구분한 Discord ID 목록 환경변수. 숫자가 아닌 값은 무시한다."""
    values = [part.strip() for part in (os.getenv(name) or "").split(",") if part.strip()]
    ids = frozenset(int(v) for v in values if v.isdigit())
    if len(ids) != len(values):
        print(f"{name}에 숫자가 아닌 값이 있어 무시합니다.")
    return ids


# 기능 스위치 값. 대소문자·앞뒤 공백은 무시한다. runtime/start_gateway.py도 같은 목록으로 먼저 검사한다.
SWITCH_TRUE = ("true", "1", "yes", "on")
SWITCH_FALSE = ("false", "0", "no", "off")


def _switch(name: str, default: bool) -> bool:
    """켜고 끄는 환경변수. 없거나 빈 값이면 default, 허용 값이 아니면 Discord 연결 전에 설정 오류로 멈춘다.

    오타(예: fasle)를 켜짐으로 보면 서버리스 전환 뒤 Gateway가 같은 공지·DM을 다시 보낼 수 있다.
    오류 메시지에는 설정 이름과 허용 값만 넣는다 (입력값은 넣지 않는다).
    """
    value = (os.getenv(name) or "").strip().lower()
    if not value:
        return default
    if value in SWITCH_TRUE:
        return True
    if value in SWITCH_FALSE:
        return False
    raise ValueError(f"{name} 설정값이 올바르지 않습니다. true 또는 false로 지정하세요 "
                     f"(허용: {'/'.join(SWITCH_TRUE + SWITCH_FALSE)}).")


# 잔여 권한 점검이 절대 회수하지 않는 대상: 운영진 역할 ID, 사용자 ID (운영 권한이 없어도 수동으로 권한을 받은 운영진 보호).
STRAY_STAFF_ROLE_IDS = _id_set("PLAYMATE_STAFF_ROLE_IDS")
STRAY_PROTECTED_USER_IDS = _id_set("PLAYMATE_PROTECTED_USER_IDS")
# FAILED 생성의 자동 재시도 대기(MANUAL/ABORTED 제외) / 이보다 오래된 PENDING은 중단으로 보고 MANUAL 처리.
SYNC_RETRY_AFTER_SECONDS = 300
SYNC_STALE_PENDING_SECONDS = 600

# TODO(임시 정책): Backend에 PUBLIC/PRIVATE 저장 위치가 없어 모두 PUBLIC으로 만든다.
# PRIVATE 권한 로직은 meeting_space.py / permissions.py에 구현되어 있다.
DEFAULT_VISIBILITY = "PUBLIC"


# -- 알림 / 공식 채널 기능 ------------------------------------------------------
# 아래 값은 모두 선택 사항이다. 비어 있거나 숫자가 아니면 해당 기능만 꺼지고 Bot은 계속 동작한다.
def _optional_id(name: str) -> int | None:
    value = (os.getenv(name) or "").strip()
    if not value:
        return None
    if not value.isdigit():
        print(f"{name} 값이 숫자가 아니어서 무시합니다.")
        return None
    return int(value)


# /게시글추천을 실행할 수 있는 Discord 역할. 없으면 아무도 실행할 수 없다.
ADMIN_ROLE_ID = _optional_id("PLAYMATE_ADMIN_ROLE_ID")
# #핫플레이메이트, #취업-소식 채널. 없으면 해당 채널 게시를 하지 않는다.
HOT_CHANNEL_ID = _optional_id("PLAYMATE_HOT_CHANNEL_ID")
CAREER_CHANNEL_ID = _optional_id("PLAYMATE_CAREER_CHANNEL_ID")

LOCAL_HOSTS = ("localhost", "127.0.0.1", "0.0.0.0", "[::1]")


def _web_base_url(value: str | None, allow_local: bool) -> str | None:
    """Discord 메시지의 상세 링크에 쓸 웹 주소. http(s)가 아니거나, 운영에서 localhost면 링크를 붙이지 않는다."""
    value = (value or "").strip().rstrip("/")
    if not value:
        return None
    scheme, _, rest = value.partition("://")
    host = rest.split("/")[0].split("@")[-1].lower()
    if host.startswith("["):
        host = host.split("]")[0] + "]"
    else:
        host = host.split(":")[0]
    if scheme.lower() not in ("http", "https") or not host:
        print("PLAYMATE_WEB_BASE_URL 값이 http(s) 주소가 아니어서 상세 링크를 붙이지 않습니다.")
        return None
    if host in LOCAL_HOSTS and not allow_local:
        print("PLAYMATE_WEB_BASE_URL이 localhost라 상세 링크를 붙이지 않습니다 (테스트 모드에서만 허용).")
        return None
    return value


# 프론트 웹 주소. /게시글추천 Embed의 상세 페이지 링크에 쓴다. 비어 있으면 링크 없이 게시한다.
WEB_BASE_URL = _web_base_url(os.getenv("PLAYMATE_WEB_BASE_URL"), allow_local=TEST_MODE)

# notifications PENDING 행을 확인하는 주기(초). 모임 DB 동기화 루프와는 별개다.
NOTIFICATION_POLL_SECONDS = 10
NOTIFICATION_BATCH_SIZE = 20
# DM 전송 실패 시 총 시도 횟수 한도(도달하면 FAILED)와, 실패한 알림을 다시 시도하기까지의 간격(초).
NOTIFICATION_MAX_ATTEMPTS = 3
NOTIFICATION_RETRY_DELAY_SECONDS = 60
# DM Lambda(dm_share, Issue #171)로 넘어갈 때 Gateway의 DM 폴링만 끄는 스위치. 기본은 켜짐(기존 동작 유지):
# 값이 비었거나 없으면 켜지고, false/0/no/off면 꺼지며, 그 밖의 값이면 시작하지 않는다 (_switch).
# /알림설정 명령은 이 값과 무관하게 계속 Gateway가 처리한다.
DM_POLL_ENABLED = _switch("PLAYMATE_DM_POLL_ENABLED", True)
# 공동 선점(053) 후 Gateway가 결과를 남기지 못하면 이 시간 뒤 재발송 없이 FAILED로 마감한다 (전송 소요보다 넉넉하게).
DM_GATEWAY_CLAIM_SECONDS = 600

# 취업게시판 신규 글 자동 공지: 매일 18:00 (KST), 취준 도감·커리어 연구소, 하루 최대 5개.
# 채널은 PLAYMATE_CAREER_CHANNEL_ID(#취업-소식)를 쓴다. 실패한 글은 다음 실행에서 총 3회까지 다시 시도한다.
# 서버리스 공유(career_share, Issue #163)로 넘어갈 때 18:00 공지만 끄는 스위치. 기본은 켜짐(기존 동작 유지):
# 값이 비었거나 없으면 켜지고, false/0/no/off면 꺼지며, 그 밖의 값이면 시작하지 않는다 (_switch).
# PLAYMATE_CAREER_CHANNEL_ID(공식 채널 보호 목록)는 건드리지 않는다.
CAREER_NOTICE_ENABLED = _switch("PLAYMATE_CAREER_NOTICE_ENABLED", True)
CAREER_NOTICE_TIME = time(18, 0, tzinfo=KST)
CAREER_NOTICE_CATEGORIES = ("reviews", "lab")
CAREER_NOTICE_DAILY_LIMIT = 5
CAREER_NOTICE_MAX_ATTEMPTS = 3

# 취업 소식: 신규 콘텐츠 확인 주기와 채용공고 마감 재노출 규칙 (D-3, D-1 13:00).
CAREER_POLL_SECONDS = 60
CAREER_REMINDER_TIME = time(13, 0, tzinfo=KST)
CAREER_REMINDER_DAYS = (3, 1)
