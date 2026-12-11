// 익명 쪽지(#213) 화면에서 쓰는 순수 함수와 화면 간 알림. JSON·React에 의존하지 않아 node --test로 검증한다.

const UNREAD_EVENT = 'playmate:messages-unread'
const REFRESH_EVENT = 'playmate:messages-refresh'

/** 서버(MessageSend)와 같은 기준: 앞뒤 공백 제거 후 1자 이상, 최대 글자 수 이하. */
export function validateMessageBody(body, maxLength) {
  const trimmed = String(body ?? '').trim()
  if (!trimmed) return '쪽지 내용을 입력해주세요.'
  if (trimmed.length > maxLength) return `쪽지는 최대 ${maxLength.toLocaleString()}자까지 보낼 수 있어요.`
  return ''
}

/** 재전송 시 같은 쪽지로 처리하기 위한 키. HTTP(모바일 사설 IP 접속)에서도 동작하도록 대체 구현을 둔다. */
export function createClientMessageId(cryptoApi = globalThis.crypto) {
  if (typeof cryptoApi?.randomUUID === 'function') return cryptoApi.randomUUID()
  const bytes = new Uint8Array(16)
  cryptoApi.getRandomValues(bytes)
  bytes[6] = (bytes[6] & 0x0f) | 0x40
  bytes[8] = (bytes[8] & 0x3f) | 0x80
  const hex = [...bytes].map((value) => value.toString(16).padStart(2, '0')).join('')
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`
}

/** Badge 표시. 0이면 표시하지 않고, 99를 넘거나 서버 상한에 걸리면 99+. */
export function unreadBadgeLabel(count, capped = false) {
  const value = Number(count) || 0
  if (value <= 0) return ''
  return capped || value > 99 ? '99+' : String(value)
}

/** 작성자 메뉴 표시 조건. 실제 허용 여부는 서버가 다시 검사한다. */
export function canMessageAuthor(item) {
  if (!item || item.is_owner || item.is_deleted) return false
  return item.author_name !== '탈퇴한 사용자'
}

/**
 * 쪽지 화면 경로를 화면 상태로 바꾼다.
 * /messages → 대화 목록, /messages/:conversationId → 대화방, /messages/blocks → 차단 관리
 */
export function parseMessagesPath(pathname) {
  const path = String(pathname ?? '')
  const room = path.match(/^\/messages\/(\d{1,15})\/?$/)
  if (room && Number(room[1]) > 0) return { view: 'room', conversationId: Number(room[1]) }
  if (/^\/messages\/blocks\/?$/.test(path)) return { view: 'blocks', conversationId: null }
  return { view: 'list', conversationId: null }
}

/** 서버 오류를 사용자 안내 문구로 바꾼다. 서버 문구가 있으면 그대로 쓴다. */
export function messageErrorText(error, fallback = '쪽지를 보내지 못했습니다. 잠시 후 다시 시도해주세요.') {
  if (error?.status === 401) return '로그인이 필요합니다. 다시 로그인해주세요.'
  if (error?.status === 503) return '일시적인 서버 오류입니다. 잠시 후 다시 시도해주세요.'
  return error?.message || fallback
}

/** 커서 페이지를 이어 붙인다. 같은 쪽지가 두 번 들어와도 한 번만 표시한다. */
export function appendPage(items, page) {
  const seen = new Set(items.map((item) => item.id))
  return [...items, ...(page?.items || []).filter((item) => !seen.has(item.id))]
}

/** 읽음 처리 후 헤더 Badge를 추가 조회 없이 갱신한다(읽음 응답의 total_unread_count·capped 사용). */
export function notifyUnreadCount(count, target = globalThis, capped = false) {
  target.dispatchEvent(new CustomEvent(UNREAD_EVENT, { detail: { count, capped } }))
}

export function onUnreadCount(listener, target = globalThis) {
  const handler = (event) => listener(event.detail.count, Boolean(event.detail.capped))
  target.addEventListener(UNREAD_EVENT, handler)
  return () => target.removeEventListener(UNREAD_EVENT, handler)
}

/** 쪽지함 화면 진입 등 서버 값을 다시 확인해야 할 때 헤더에 알린다. */
export function requestUnreadRefresh(target = globalThis) {
  target.dispatchEvent(new CustomEvent(REFRESH_EVENT))
}

export function onUnreadRefresh(listener, target = globalThis) {
  target.addEventListener(REFRESH_EVENT, listener)
  return () => target.removeEventListener(REFRESH_EVENT, listener)
}

/**
 * 짧은 시간 안의 반복 조회(포커스 전환, 여러 화면의 요청)를 하나로 합친다.
 * - 진행 중 요청이 있으면 그 결과를 공유한다.
 * - force가 아니면 minIntervalMs 안에서는 다시 요청하지 않는다.
 */
export function createThrottledLoader(load, minIntervalMs, now = () => Date.now()) {
  let pending = null
  let lastStartedAt = -Infinity
  return function run({ force = false } = {}) {
    if (pending) return pending
    if (!force && now() - lastStartedAt < minIntervalMs) return null
    lastStartedAt = now()
    pending = Promise.resolve()
      .then(load)
      .finally(() => {
        pending = null
      })
    return pending
  }
}

// ---------------------------------------------------------------- 대화방(채팅형 화면)

/** 새로 받은 메시지를 합친다. id 기준 중복 제거·오래된 순 정렬. 새 메시지가 없으면 같은 배열을 돌려준다(재렌더링 방지). */
export function mergeMessages(current, incoming) {
  if (!incoming?.length) return current
  const byId = new Map(current.map((message) => [message.id, message]))
  let changed = false
  for (const message of incoming) {
    if (!byId.has(message.id)) changed = true
    byId.set(message.id, message)
  }
  if (!changed) return current
  return [...byId.values()].sort((left, right) => left.id - right.id)
}

function localDateKey(value) {
  const date = new Date(value)
  return `${date.getFullYear()}-${date.getMonth() + 1}-${date.getDate()}`
}

function minuteKey(value) {
  return Math.floor(Date.parse(value) / 60_000)
}

const timeFormat = new Intl.DateTimeFormat('ko-KR', { hour: 'numeric', minute: '2-digit' })
const dateFormat = new Intl.DateTimeFormat('ko-KR', { year: 'numeric', month: 'long', day: 'numeric', weekday: 'long' })

/** 말풍선 시각: "오후 3:04" */
export function formatChatTime(value) {
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? '' : timeFormat.format(date)
}

/** 날짜 구분선: "2026년 12월 8일 화요일" */
export function formatDateSeparator(value) {
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? '' : dateFormat.format(date)
}

/** 대화 목록 시각: 오늘은 시각, 어제는 '어제', 올해는 'M월 D일', 그 전은 'YYYY. M. D.' */
export function formatConversationTime(value, now = new Date()) {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return ''
  if (localDateKey(date) === localDateKey(now)) return formatChatTime(date)
  const yesterday = new Date(now.getFullYear(), now.getMonth(), now.getDate() - 1)
  if (localDateKey(date) === localDateKey(yesterday)) return '어제'
  if (date.getFullYear() === now.getFullYear()) return `${date.getMonth() + 1}월 ${date.getDate()}일`
  return `${date.getFullYear()}. ${date.getMonth() + 1}. ${date.getDate()}.`
}

/**
 * 메시지 목록을 화면 줄 목록으로 바꾼다.
 * - 날짜가 바뀌면 날짜 구분선을 넣는다.
 * - 같은 사람이 같은 분에 연속으로 보낸 메시지는 한 묶음: 받은 묶음의 첫 줄에만 '익명' 프로필, 묶음 마지막에만 시각.
 */
export function buildChatTimeline(messages) {
  const rows = []
  messages.forEach((message, index) => {
    const previous = messages[index - 1]
    const next = messages[index + 1]
    const day = localDateKey(message.created_at)
    if (!previous || localDateKey(previous.created_at) !== day) {
      rows.push({ type: 'date', key: `date-${day}`, label: formatDateSeparator(message.created_at) })
    }
    const sameGroup = (other) => Boolean(other)
      && other.is_mine === message.is_mine
      && localDateKey(other.created_at) === day
      && minuteKey(other.created_at) === minuteKey(message.created_at)
    const groupStart = !sameGroup(previous)
    const groupEnd = !sameGroup(next)
    rows.push({
      type: 'message',
      key: `message-${message.id}`,
      message,
      groupStart,
      groupEnd,
      showProfile: !message.is_mine && groupStart,
      showTime: groupEnd,
    })
  })
  return rows
}

/** 원문이 삭제됐거나 볼 수 없으면 안전한 대체 제목을 쓴다. */
export function conversationTitle(item) {
  return item?.source_title || '삭제되었거나 볼 수 없는 글'
}

export function conversationSourceLabel(item) {
  return item?.source_type === 'COMMENT' ? '댓글에서 시작한 대화' : '게시글에서 시작한 대화'
}

/** 목록 한 줄 미리보기(줄바꿈·연속 공백을 한 칸으로, 앞부분만). */
export function previewText(body, length) {
  return String(body ?? '').replace(/\s+/g, ' ').trim().slice(0, length)
}

/** 목록의 한 대화방 값을 바꾼다. moveToTop이면 맨 위로 올린다(새 메시지). 없는 대화방이면 그대로 둔다. */
export function updateConversation(items, conversationId, patch, { moveToTop = false } = {}) {
  const index = items.findIndex((item) => item.id === conversationId)
  if (index < 0) return items
  const updated = { ...items[index], ...patch }
  if (!moveToTop) return items.map((item, position) => (position === index ? updated : item))
  return [updated, ...items.slice(0, index), ...items.slice(index + 1)]
}

/** 아래쪽 끝 근처에서 읽고 있는지. 이전 대화를 읽는 중이면 새 메시지가 와도 강제로 내리지 않는다. */
export function isNearBottom({ scrollTop, scrollHeight, clientHeight }, threshold = 120) {
  return scrollHeight - scrollTop - clientHeight <= threshold
}

/** Enter는 전송, Shift+Enter는 줄바꿈. 한글 조합 중(IME)의 Enter는 조합 확정이므로 전송하지 않는다. */
export function shouldSubmitOnEnter(event) {
  if (event?.key !== 'Enter' || event.shiftKey || event.altKey || event.ctrlKey || event.metaKey) return false
  const composing = event.nativeEvent?.isComposing ?? event.isComposing
  return !composing && event.keyCode !== 229
}

/** 실패가 이어지면 간격을 두 배씩 늘린다(최대 maxMs). */
export function nextPollDelay(baseMs, failures, maxMs) {
  if (!failures || failures < 1) return baseMs
  return Math.min(maxMs, baseMs * 2 ** failures)
}

/**
 * 열린 대화방의 새 메시지 확인(polling). WebSocket 없이 setTimeout 한 개로 동작한다.
 * - 화면이 숨겨지면 예약하지 않고 멈춘다. wake()(포커스·탭 표시)로 즉시 다시 확인한다.
 * - 한 번에 한 요청만 보낸다. 실패하면 간격을 늘리고, 성공하면 기본 간격으로 돌아온다.
 * - stop()은 예약을 지우고 이후 결과로 다시 예약하지 않는다.
 */
export function createPoller({
  run,
  intervalMs,
  maxIntervalMs,
  isVisible = () => true,
  timers = globalThis,
  now = () => Date.now(),
  minWakeGapMs = 2_000,
}) {
  let timer = null
  let stopped = true
  let running = false
  let failures = 0
  let lastRunAt = -Infinity

  const clear = () => {
    if (timer != null) timers.clearTimeout(timer)
    timer = null
  }
  const schedule = (delay) => {
    clear()
    if (!stopped) timer = timers.setTimeout(tick, delay)
  }

  async function tick() {
    timer = null
    if (stopped || running || !isVisible()) return
    running = true
    lastRunAt = now()
    try {
      await run()
      failures = 0
    } catch {
      failures += 1
    } finally {
      running = false
    }
    schedule(nextPollDelay(intervalMs, failures, maxIntervalMs))
  }

  return {
    start() {
      stopped = false
      failures = 0
      schedule(intervalMs)
    },
    stop() {
      stopped = true
      clear()
    },
    /** 화면이 다시 보이거나 포커스를 받았을 때. 방금 확인했다면 다음 예약을 기다린다. */
    wake() {
      if (stopped || running) return
      if (!isVisible()) {
        clear()
        return
      }
      if (now() - lastRunAt < minWakeGapMs) {
        if (timer == null) schedule(intervalMs)
        return
      }
      schedule(0)
    },
    get failures() {
      return failures
    },
  }
}
