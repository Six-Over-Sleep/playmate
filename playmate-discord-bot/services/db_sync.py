"""공용 DB를 주기적으로 읽어 Discord에 반영한다 (DB polling).

0. 웹 삭제: 웹에서 삭제된(posts.post_status='DELETED') 모임의 채널을 지우고 discord_deleted_at을 기록한다.
   모임장 회원 탈퇴로 정리된 모임(post_status='HOST_WITHDRAWN', #211)의 채널은 지우지 않고 계속 관리한다 (새로 만들지는 않는다).
1. 생성: HOST(작성자)를 뺀 유효한 일반 참여자가 처음 JOINED된 모임에 Discord 채널 하나를 만들고,
   그 시점의 JOINED 참여자(HOST 포함)에게 권한을 준 뒤 채널 ID를 저장한다. 모집 마감 전후, 모임 방식
   (regular/short)과 무관하다. HOST 혼자인 모임은 만들지 않는다.
2. 참여자: JOINED에게 권한을 주고 CANCELED의 권한을 회수한다 (HOST도 일반 참여자). 이미 채널이 있는
   모임에 나중에 참여한 회원은 여기서 권한을 받는다.

놓친 모임(Bot 재시작/장애)은 같은 조회가 "참여자가 있고 채널 행이 없는 모임"을 매번 다시 찾으므로
따로 복구 작업 없이 만들어진다. 채널 행이 이미 있는 모임(무활동/웹 삭제 기록 포함)은 다시 만들지 않는다.
한꺼번에 채널이 생기지 않도록 한 번의 poll에서 config.CHANNEL_PROVISION_BATCH_LIMIT개까지만 만든다.

생성 실패 분류 (sync_error):
    - 생성 실패                           -> FAILED (자동 재시도)
    - 마감 기준을 알 수 없음              -> 'MANUAL:' (채널을 만들지 않음, 자동 재시도 안 함)
    - 생성 중 모임 방식이 대상이 아니게 됨  -> 'ABORTED:' (자동 재시도 안 함)
    - 생성 중 참여 전원 취소 / 글 삭제      -> 'RECHECK:' (채널 정리 후 조건이 다시 맞으면 자동 재시도)
    - 저장 결과 불명 / ID 불일치           -> 'MANUAL:' (채널 유지, 자동 삭제/재생성 안 함)
    - 저장이 확실히 실패                  -> 채널 삭제 후 FAILED

공개 범위는 임시로 DEFAULT_VISIBILITY(PUBLIC)를 쓴다.
"""
import asyncio
from datetime import datetime, timedelta

import discord
from discord.ext import tasks

from config import (
    CHANNEL_PROVISION_BATCH_LIMIT,
    CHANNEL_RETIRE_BATCH_LIMIT,
    DEFAULT_VISIBILITY,
    DISCORD_CALL_TIMEOUT_SECONDS,
    GUILD_ID,
    KST,
    SYNC_BACKOFF_BASE_SECONDS,
    SYNC_BACKOFF_MAX_SECONDS,
    SYNC_INTERVAL_SECONDS,
    SYNC_MAX_CHANGES_PER_POLL,
)
from repositories.meeting_repository import (
    ProvisioningRejected,
    ProvisioningUnconfirmed,
    call,
    kst_naive_now,
)
from services.lifecycle import _channel_gone, channel_lock
from services.meeting_space import (
    DELETE_REFUSED,
    PARTICIPANT_PERMISSIONS,
    create_meeting_channel,
    delete_meeting_channel,
    delete_meeting_channel_outcome,
    resolve_channel,
)
from logging_setup import mask_id
from services.official_channels import PROTECTED_CHANNEL_IDS
from services.permission_audit import StrayPermissionAudit
from services.permissions import (
    ChannelUnresolved,
    grant_participant_permissions,
    remove_participant_permissions,
)

CHANNEL_NAME_LIMIT = 100  # Discord 채널 이름 최대 길이
MISSING_MEMBER_BACKOFF = timedelta(minutes=5)  # 서버에 없는 참여자를 다시 조회하기까지의 대기
# 웹 삭제 정리에서 안전 확인(보호 채널/텍스트 아님/주제 표지 불일치)으로 거부된 채널을 다시 보기까지의 대기.
# 다시 시도해도 결과가 같으므로 로그만 드물게 남기고 사람이 확인한다 (자동으로 지우지 않는다).
RETIRE_REFUSED_BACKOFF = timedelta(hours=1)
RETIRE_DELETE_REASON = "PlayMate 웹에서 모임 삭제"


def _is_member_target(target) -> bool:
    """overwrite 대상이 역할이 아니라 개별 사용자인지."""
    if isinstance(target, discord.Role):
        return False
    if isinstance(target, discord.Object):
        return target.type is not discord.Role
    return True


def _member_overwrite(location, discord_id: int):
    """채널에서 특정 사용자의 개인 overwrite. 없으면 None."""
    for target, overwrite in location.overwrites.items():
        if _is_member_target(target) and target.id == discord_id:
            return overwrite
    return None


def _member_has_access(location, discord_id: int) -> bool:
    """사용자가 이 채널에서 send_messages overwrite를 가졌는지."""
    overwrite = _member_overwrite(location, discord_id)
    return overwrite is not None and overwrite.send_messages is True


# 참여자 권한 이름 (meeting_space.PARTICIPANT_PERMISSIONS와 같은 세트).
_PARTICIPANT_FLAGS = tuple(PARTICIPANT_PERMISSIONS)


def _joined_ok(location, discord_id: int) -> bool:
    """JOINED 목표 상태: 참여자 권한이 모두 명시적으로 허용됨."""
    overwrite = _member_overwrite(location, discord_id)
    return overwrite is not None and all(
        getattr(overwrite, flag) is True for flag in _PARTICIPANT_FLAGS
    )


def _revoked_ok(location, discord_id: int, visibility: str) -> bool:
    """CANCELED 목표 상태: 쓰기 권한 없음.

    PUBLIC은 보기/읽기를 막아 두면 안 되고, PRIVATE은 보기/읽기도 남으면 안 된다.
    개인 overwrite가 없으면 @everyone 정책을 따르므로 회수된 것으로 본다.
    """
    overwrite = _member_overwrite(location, discord_id)
    if overwrite is None:
        return True
    if overwrite.send_messages is True:
        return False
    if visibility.upper() == "PRIVATE":
        return overwrite.view_channel is not True and overwrite.read_message_history is not True
    return overwrite.view_channel is not False and overwrite.read_message_history is not False


class DbSync:
    """공용 DB와 Discord를 맞춘다 (`run_once` 한 번 = 동기화 한 번). PostgresMeetingRepository가 필요하다."""

    def __init__(self, client: discord.Client, repository, visibility: str = DEFAULT_VISIBILITY):
        self.client = client
        self.repository = repository
        self.visibility = visibility  # TODO: Backend가 모임별 값을 저장하면 그 값으로 교체
        # (채널, 회원, 목표 상태) -> (연속 실패 횟수, 다시 시도해도 되는 시각). 채널 조회 실패는 (채널, None, None).
        self._failures: dict[tuple, tuple[int, datetime]] = {}
        # 탈퇴 회원 등 자격 없는 사용자의 잔여 권한 점검 (기본 dry-run, 5분 주기)
        self._audit = StrayPermissionAudit(client, repository, visibility)
        # 웹 삭제 정리 실패 backoff: 채널 ID -> (연속 실패 횟수, 다시 시도해도 되는 시각). 메모리에만 둔다
        # (재시작하면 바로 다시 시도한다. 삭제와 기록은 멱등이라 안전하다).
        self._retire_failures: dict[int, tuple[int, datetime]] = {}

    # -- 0. 웹에서 삭제된 모임 -> Discord 채널 삭제 -------------------------------
    async def retire_deleted_meetings(self, guild: discord.Guild) -> None:
        """웹에서 삭제된 모임의 채널을 지우고 삭제 완료를 기록한다 (짧은 동기화 주기에서 처리).

        모임마다 채널 락(lifecycle과 같은 asyncio 락) -> 안전 확인 후 채널 하나 삭제(채널 ID + 주제 표지)
        -> API로 사라졌는지 확인 -> 공유 연결의 조건부 UPDATE로 discord_deleted_at 기록 (DB 락 없음).
        실제로 사라진 것이 확인되지 않으면 기록하지 않는다. Discord에서 지운 뒤 기록이 실패하면 다음 poll이
        "이미 없음"을 확인하고 기록한다. 실패는 채널별 지수 backoff(30초 -> 최대 300초)로 재시도하고,
        안전 확인에서 거부된 채널은 자동으로 지우지 않고 1시간마다 로그만 남긴다.
        """
        now = datetime.now(KST)
        blocked = {cid for cid, (_, until) in self._retire_failures.items() if until > now}
        # backoff 중인 채널이 배치를 다 차지해 다른 모임이 밀리지 않도록 그만큼 더 읽는다.
        targets = await call(self.repository.list_deleted_meeting_channels,
                             CHANNEL_RETIRE_BATCH_LIMIT + len(blocked))
        listed = {target["channel_id"] for target in targets}
        if len(targets) < CHANNEL_RETIRE_BATCH_LIMIT + len(blocked):
            # 목록이 다 나왔다: 더 이상 대상이 아닌 채널의 실패 기록은 지운다.
            for channel_id in [c for c in self._retire_failures if c not in listed]:
                del self._retire_failures[channel_id]
        done = 0
        for target in targets:
            recruit_id, channel_id = target["recruit_id"], target["channel_id"]
            if channel_id in blocked:
                continue
            if done >= CHANNEL_RETIRE_BATCH_LIMIT:
                print(f"[웹 삭제 정리] 한 번에 {CHANNEL_RETIRE_BATCH_LIMIT}개까지만 처리, 남은 모임은 다음 poll에서 처리")
                break
            done += 1
            label = f"recruit_id={recruit_id} channel_id={channel_id}"
            # DB 락(meeting_lock)은 잡지 않는다: Discord API(429 대기 포함)를 기다리는 동안 recruits 행 락과 전용
            # 연결을 붙잡으면 같은 모임의 Backend 요청(lock_timeout 없음, pool max_overflow=0)이 함께 묶인다.
            # 글이 이미 삭제된 모임이라 모임 방식 변경과 직렬화할 필요가 없고, 같은 채널의 lifecycle 작업과는
            # 채널 락으로 직렬화한다. 기록은 Discord에서 사라진 것을 확인한 뒤 조건부 UPDATE 한 번이다.
            async with channel_lock(channel_id):
                try:
                    outcome = await asyncio.wait_for(
                        self._retire_channel(guild, recruit_id, channel_id), DISCORD_CALL_TIMEOUT_SECONDS,
                    )
                    if outcome == "confirmed_gone":
                        recorded = await call(self.repository.mark_deleted, channel_id, datetime.now(KST))
                        outcome = "recorded" if recorded else "not_recorded"
                except asyncio.TimeoutError:
                    outcome = "timeout"
                except Exception as error:  # DB 오류 등: Discord에서 이미 지웠어도 다음 poll이 "이미 없음"으로 복구한다
                    outcome = f"error {type(error).__name__}"
            if outcome == "recorded":
                self._retire_failures.pop(channel_id, None)
                print(f"[웹 삭제 정리] 삭제된 모임의 채널 삭제 완료 {label}")
            elif outcome == "not_recorded":
                self._retire_failures.pop(channel_id, None)
                print(f"[웹 삭제 정리] 삭제 기록 0행(이미 기록됨/대상 아님) {label}")
            elif outcome in DELETE_REFUSED:
                count = self._retire_failures.get(channel_id, (0, now))[0] + 1
                self._retire_failures[channel_id] = (count, now + RETIRE_REFUSED_BACKOFF)
                print(f"[웹 삭제 정리] 안전 확인에서 거부({outcome}), 자동 삭제하지 않음. 운영자 확인 필요 {label}")
            else:
                count = self._retire_failures.get(channel_id, (0, now))[0] + 1
                delay = min(SYNC_BACKOFF_BASE_SECONDS * 2 ** (count - 1), SYNC_BACKOFF_MAX_SECONDS)
                self._retire_failures[channel_id] = (count, now + timedelta(seconds=delay))
                print(f"[웹 삭제 정리] 삭제 실패/불명({outcome}) 연속 {count}회 → {delay}초 후 재시도 {label}")

    async def _retire_channel(self, guild, recruit_id: int, channel_id: int) -> str:
        """Discord 쪽만: 안전 확인 후 채널 하나 삭제 -> API로 사라졌는지 확인. DB 연결·락을 쓰지 않는다.

        사라진 것이 API(NotFound)로 확인되면 "confirmed_gone", 아니면 실패/거부 사유 문자열.
        """
        outcome = await delete_meeting_channel_outcome(
            guild, channel_id, recruit_id, PROTECTED_CHANNEL_IDS, reason=RETIRE_DELETE_REASON,
        )
        if outcome in DELETE_REFUSED:
            return outcome
        # 삭제 호출의 반환값이나 캐시를 믿지 않고 API로 다시 확인한다 (NotFound일 때만 사라진 것으로 본다).
        if not await _channel_gone(guild, channel_id):
            return outcome if outcome not in ("deleted", "gone") else "still_present"
        return "confirmed_gone"

    # -- 1. 첫 일반 참여자가 확정된 모임 -> Discord 채널 -------------------------------
    async def provision_meetings(self, guild: discord.Guild) -> None:
        """채널을 만들 모임마다 선점 -> 채널 생성 -> 대상 재확인 -> ID 저장(SUCCESS) 순서로 처리한다.

        대상은 HOST·작성자를 뺀 유효한 일반 참여자가 JOINED된 모임이다 (마감 전후 무관). 마감 기준
        (deadline_at, 없는 예전 데이터는 시작일)이 전혀 없으면 채널을 만들지 않고 'MANUAL:' 실패 행을 남긴다.
        실패는 모임별로 기록하고 다음 모임으로 넘어간다 (분류는 모듈 docstring 참고).
        추적되지 않는 채널이 남거나 중복 생성되지 않는 것이 목적이다.
        """
        repo = self.repository
        stale = await call(repo.fail_stale_pending)
        if stale:
            print(f"[Discord 동기화] 중단된 PENDING {stale}건을 FAILED(MANUAL)로 표시")
        unschedulable = await call(repo.record_unschedulable_recruits)
        if unschedulable:
            print(f"[Discord 동기화] 마감 기준이 없어 채널을 만들지 않음 recruit_id={unschedulable}")

        now = kst_naive_now()
        batch = await call(repo.list_provisionable_recruits, now, CHANNEL_PROVISION_BATCH_LIMIT)
        if len(batch) >= CHANNEL_PROVISION_BATCH_LIMIT:
            print(f"[Discord 동기화] 한 번에 {CHANNEL_PROVISION_BATCH_LIMIT}개까지만 생성, 남은 모임은 다음 poll에서 처리")
        for recruit in batch:
            recruit_id = recruit["recruit_id"]
            if not await call(repo.claim_provisioning, recruit_id, now):
                continue  # 참여자가 모두 취소했거나 삭제됨, 또는 다른 worker/이전 주기가 이미 처리 중

            name = (recruit.get("title") or "").strip() or f"모임-{recruit_id}"
            name = name[:CHANNEL_NAME_LIMIT]
            try:
                participant_ids = await call(repo.list_joined_discord_ids, recruit_id)
                channel = await create_meeting_channel(
                    guild, name, recruit_id, participant_ids, self.visibility,
                )
            except Exception as error:
                # 채널 하나를 만드는 호출이라 정리할 부분 생성물이 없다. 일시 오류이므로 자동 재시도한다.
                print(f"[Discord 동기화] 생성 실패 recruit_id={recruit_id}: {error!r}")
                await self._record_failure(recruit_id, f"CREATE {type(error).__name__}: {error}")
                continue

            try:
                # SUCCESS로 확정하는 SQL이 같은 트랜잭션에서 모임 상태를 다시 확인한다 (대상 방식, 글 미삭제, 일반 참여자 확정).
                await call(repo.complete_provisioning, recruit_id, channel.id, datetime.now(KST))
            except ProvisioningRejected as rejected:
                # 채널을 만드는 동안 모임이 바뀌었다: SUCCESS로 기록하지 않고 방금 만든 이 채널만 정리한다.
                print(f"[Discord 동기화] 생성 중 대상 모임이 아니게 됨({rejected.reason}), 채널 정리 recruit_id={recruit_id}")
                cleaned = await delete_meeting_channel(guild, channel.id, recruit_id, PROTECTED_CHANNEL_IDS)
                if not cleaned:
                    await self._record_failure(
                        recruit_id, f"MANUAL: 모임 상태 변경 후 정리 실패 channel_id={channel.id}",
                    )
                elif rejected.reason == "mode":
                    await self._record_failure(
                        recruit_id, "ABORTED: 생성 중 recruit_mode가 채널 대상이 아니게 되어 채널 정리",
                    )
                else:
                    # 참여자 전원 취소나 글 삭제: 조건이 다시 맞으면(새 참여자 확정) 자동 재시도 대상이다.
                    await self._record_failure(
                        recruit_id, "RECHECK: 생성 중 참여자 전원 취소 또는 글 삭제로 채널 정리, 조건이 다시 맞으면 재시도",
                    )
                continue
            except ProvisioningUnconfirmed as error:
                # 저장이 실제로 성공했을 수 있다. 채널을 지우지 말고 사람이 확인하게 남긴다.
                print(f"[Discord 동기화] 저장 결과 불명 recruit_id={recruit_id}: {error}")
                await self._record_failure(
                    recruit_id,
                    f"MANUAL: 저장 결과 확인 불가 channel_id={channel.id}: {error}",
                )
                continue
            except Exception as error:
                # UPDATE가 적용되지 않은 것이 확실하다: DB가 추적하지 못하는 채널을 다시 지운다.
                print(f"[Discord 동기화] ID 저장 실패 recruit_id={recruit_id}: {error!r}")
                if await delete_meeting_channel(guild, channel.id, recruit_id, PROTECTED_CHANNEL_IDS):
                    await self._record_failure(recruit_id, f"SAVE {type(error).__name__}: {error}")
                else:
                    await self._record_failure(
                        recruit_id,
                        f"MANUAL: ID 저장 실패 후 정리 실패 channel_id={channel.id}",
                    )
                continue

            print(f"[Discord 동기화] 생성 완료 recruit_id={recruit_id} channel_id={channel.id}")

    async def _record_failure(self, recruit_id: int, message: str) -> None:
        """생성 실패를 기록한다. 기록이 실패해도 남은 PENDING은 나중에 fail_stale_pending이 MANUAL로 표시한다."""
        try:
            await call(self.repository.fail_provisioning, recruit_id, message)
        except Exception as error:
            print(f"[Discord 동기화] 실패 상태 저장 불가 recruit_id={recruit_id}: {error!r}")

    # -- 2. 참여자 권한 ----------------------------------------
    def _blocked(self, key, now: datetime) -> bool:
        """이전 실패 때문에 아직 다시 시도하면 안 되는 키인지."""
        entry = self._failures.get(key)
        return entry is not None and entry[1] > now

    def _note_sync_failure(self, key, now: datetime, label: str, error) -> None:
        """실패를 기록하고 다음 재시도 시각을 정한다: 30초 -> 60초 -> 120초 -> 240초 -> 최대 300초."""
        count = self._failures.get(key, (0, now))[0] + 1
        delay = min(SYNC_BACKOFF_BASE_SECONDS * 2 ** (count - 1), SYNC_BACKOFF_MAX_SECONDS)
        self._failures[key] = (count, now + timedelta(seconds=delay))
        status = getattr(error, "status", None)
        http = "" if status is None else f"(HTTP {status})"
        print(
            f"[Discord 동기화] 권한 변경 실패 {label} 연속 {count}회 "
            f"{type(error).__name__}{http} → {delay}초 후 재시도"
        )

    async def sync_participants(self, guild: discord.Guild) -> None:
        """JOINED 참여자에게 권한을 주고 CANCELED 참여자의 권한을 회수한다.

        채널은 캐시나 카테고리가 아니라 저장된 채널 ID로 찾는다. 이미 목표 상태면 건너뛰고,
        채널 조회가 불명확하면 완료로 보지 않고 backoff 뒤에 다시 시도한다.

        Discord API를 부르는 동안 DB 락이나 전용 연결을 잡지 않는다. 대상 모임과 참여 상태는
        list_participant_states가 이미 걸러 주고, 변경 직전에 공유 연결로 최신 참여 상태를 한 번 더
        읽어(participant_status) 그사이 취소/삭제된 경우는 쓰지 않는다. 그래도 남는 짧은 경쟁(읽은 직후
        취소)은 다음 poll이 같은 규칙으로 다시 맞춘다 (권한 변경은 멱등).

        실패는 (채널, 회원, 목표 상태)별로 지수 backoff하므로, 한 회원의 실패가 다른 회원을 막지 않고
        영구적인 오류(403 등)도 재시도가 몰리지 않는다. 한 poll에서 처리하는 변경 수에는 상한이 있다.
        """
        now = datetime.now(KST)
        by_channel: dict[int, list[dict]] = {}
        for state in await call(self.repository.list_participant_states):
            by_channel.setdefault(state["channel_id"], []).append(state)

        live_keys: set = set()
        attempts = deferred = 0
        # 채널 조회는 poll당 한 번만 한다 (회수/부여 두 단계에서 같은 결과를 쓴다).
        resolved: dict[int, tuple[str, object]] = {}
        # 회수(CANCELED)를 부여(JOINED)보다 먼저 처리한다: 한 poll의 상한에 걸려도 취소한 회원의 쓰기 권한이
        # 새 참여자 부여 뒤로 밀리지 않게 한다.
        for wanted in ("CANCELED", "JOINED"):
            for channel_id, states in by_channel.items():
                channel_key = (channel_id, None, None)
                live_keys.add(channel_key)
                if self._blocked(channel_key, now):
                    continue
                if channel_id not in resolved:
                    resolved[channel_id] = await resolve_channel(guild, channel_id)
                    if resolved[channel_id][0] == "unknown":
                        self._note_sync_failure(channel_key, now, f"channel_id={channel_id} 채널 조회 불명확",
                                                ChannelUnresolved("unknown"))
                    elif resolved[channel_id][0] == "present":
                        self._failures.pop(channel_key, None)
                channel_state, channel = resolved[channel_id]
                if channel_state != "present":
                    continue  # gone: lifecycle이 삭제 완료로 기록한다 / unknown: 위에서 backoff 기록
                for state in states:
                    if state["status"] != wanted:
                        continue
                    discord_id = state["discord_id"]
                    key = (channel_id, discord_id, state["status"])
                    live_keys.add(key)
                    if self._blocked(key, now):
                        continue
                    if state["status"] == "JOINED":
                        needs_change = not _joined_ok(channel, discord_id)
                    else:
                        needs_change = not _revoked_ok(channel, discord_id, self.visibility)
                    if not needs_change:
                        self._failures.pop(key, None)
                        continue
                    if attempts >= SYNC_MAX_CHANGES_PER_POLL:
                        deferred += 1  # 실패가 아니므로 backoff 없이 다음 poll에서 처리한다
                        continue
                    attempts += 1
                    recruit_id = state["recruit_id"]
                    label = f"recruit_id={recruit_id} channel_id={channel_id} member={mask_id(discord_id)}"
                    try:
                        current = await call(self.repository.participant_status, recruit_id, discord_id)
                        if current != state["status"]:
                            print(f"[Discord 동기화] 그사이 참여 상태가 바뀌었거나 대상이 아니어서 건너뜀 {label}")
                            continue
                        if state["status"] == "JOINED":
                            work = grant_participant_permissions(guild, channel_id, discord_id)
                        else:
                            work = remove_participant_permissions(guild, channel_id, discord_id, self.visibility)
                        ok = await asyncio.wait_for(work, DISCORD_CALL_TIMEOUT_SECONDS)
                    except Exception as error:
                        self._note_sync_failure(key, now, label, error)
                        continue
                    if ok:
                        self._failures.pop(key, None)
                    else:  # 서버에 없는 참여자: 잠시 다시 조회하지 않는다
                        self._failures[key] = (0, now + MISSING_MEMBER_BACKOFF)
        if deferred:
            print(f"[Discord 동기화] 한 번에 {SYNC_MAX_CHANGES_PER_POLL}건까지만 처리, 남은 {deferred}건은 다음 poll에서 처리")
        # 더 이상 대상이 아닌 키의 실패 기록은 지운다 (참여 상태가 바뀌었거나 모임/채널이 사라진 경우).
        for key in [k for k in self._failures if k not in live_keys]:
            del self._failures[key]

    # -- 한 번의 동기화 ---------------------------------------------------------------
    async def run_once(self) -> None:
        """웹 삭제 정리 -> 채널 생성 -> 참여자 권한 -> 잔여 권한 점검 -> 활동 감지 대상 목록 갱신."""
        guild = self.client.get_guild(GUILD_ID)
        if guild is None:
            print("Discord 서버를 찾을 수 없습니다.")
            return
        try:
            await self.retire_deleted_meetings(guild)
        except Exception as error:  # 삭제 정리 실패가 채널 생성/권한 동기화를 막으면 안 된다
            print(f"[웹 삭제 정리] 이번 정리 실패, 다음 주기에 재시도: {error!r}")
        await self.provision_meetings(guild)
        await self.sync_participants(guild)
        try:
            await self._audit.run(guild)
        except Exception as error:  # 점검 실패가 채널 생성/권한 동기화를 막으면 안 된다
            print(f"[권한 점검] 이번 점검 실패, 다음 주기에 재시도: {type(error).__name__}")
        await call(self.repository.refresh_known_channels)


def create_sync_task(client: discord.Client, repository):
    """SYNC_INTERVAL_SECONDS마다 동기화하는 루프. tasks.loop는 예외로 멈추므로 예외는 로그만 남긴다."""
    sync = DbSync(client, repository)

    @tasks.loop(seconds=SYNC_INTERVAL_SECONDS)
    async def sync_task():
        try:
            await sync.run_once()
        except Exception as error:
            print(f"[Discord 동기화] 검사 실패: {error!r}")

    @sync_task.before_loop
    async def before_sync():
        await client.wait_until_ready()

    return sync_task
