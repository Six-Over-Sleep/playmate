// node --test src/utils/reports.test.js
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'

import { canMessageAuthor, parseMessagesPath } from './messages.js'
import {
  REPORT_TARGET_LABELS,
  blockErrorText,
  buildReportPayload,
  canReportContent,
  reportErrorText,
  validateReport,
} from './reports.js'

const policy = JSON.parse(readFileSync(new URL('../../../shared/reportPolicy.json', import.meta.url), 'utf8'))
const MAX = policy.detailMaxLength

test('신고 사유는 요청한 6가지이며 상세 사유는 최대 500자', () => {
  assert.deepEqual(policy.reasons.map((reason) => reason.label), [
    '욕설 및 비방', '광고 및 스팸', '성희롱 및 불쾌한 콘텐츠', '개인정보 노출', '부적절한 콘텐츠', '기타',
  ])
  assert.equal(MAX, 500)
})

test('신고 사유 미선택·알 수 없는 사유·500자 초과는 막고 상세 사유는 선택이다', () => {
  assert.match(validateReport('', '', policy.reasons, MAX), /사유를 선택/)
  assert.match(validateReport('HATE', '', policy.reasons, MAX), /사유를 선택/)
  assert.equal(validateReport('SPAM', '', policy.reasons, MAX), '')
  assert.equal(validateReport('OTHER', `  ${'가'.repeat(MAX)}  `, policy.reasons, MAX), '')
  assert.match(validateReport('OTHER', '가'.repeat(MAX + 1), policy.reasons, MAX), /500자/)
})

test('신고 요청에는 대상 유형·콘텐츠 ID·사유만 담고 회원 ID는 담지 않는다', () => {
  const body = buildReportPayload({ targetType: 'COMMENT', targetId: 9, reasonCode: 'ABUSE', detail: '  욕설  ' })
  assert.deepEqual(body, { target_type: 'COMMENT', target_id: 9, reason_code: 'ABUSE', detail: '욕설' })
  assert.equal(buildReportPayload({ targetType: 'MESSAGE', targetId: 1, reasonCode: 'SPAM', detail: '   ' }).detail, null)
  assert.ok(!Object.keys(body).some((key) => key.includes('member')))
})

test('본인 글·삭제된 댓글·공지사항에는 신고 버튼, 본인·탈퇴 작성자에게는 쪽지 버튼을 표시하지 않는다', () => {
  const other = { is_owner: false, author_name: '익명' }
  assert.equal(canReportContent(other), true)
  assert.equal(canReportContent({ ...other, is_owner: true }), false)
  assert.equal(canReportContent({ ...other, is_deleted: true }), false)
  assert.equal(canReportContent(other, { isNotice: true }), false)
  assert.equal(canReportContent(null), false)
  // 탈퇴 작성자: 내용 신고는 가능, 쪽지는 불가
  const withdrawn = { is_owner: false, author_name: '탈퇴한 사용자' }
  assert.equal(canReportContent(withdrawn), true)
  assert.equal(canMessageAuthor(withdrawn), false)
  assert.equal(canMessageAuthor({ ...other, is_owner: true }), false)
})

// 073 대화방 구조로 받은/보낸 쪽지함 경로가 대화 목록으로 바뀌었다. 같은 의도(blocks를 ID로 해석하지 않음)를 새 경로로 검증한다.
test('쪽지 경로: 대화 목록·차단 관리·대화방을 구분하고 blocks를 대화방 ID로 해석하지 않는다', () => {
  assert.deepEqual(parseMessagesPath('/messages'), { view: 'list', conversationId: null })
  assert.deepEqual(parseMessagesPath('/messages/blocks/'), { view: 'blocks', conversationId: null })
  assert.deepEqual(parseMessagesPath('/messages/42'), { view: 'room', conversationId: 42 })
  assert.deepEqual(parseMessagesPath('/messages/abc'), { view: 'list', conversationId: null })
})

test('신고·차단 실패 문구: 중복 신고는 서버 안내, 그 외 상대 정보 없는 일반 문구', () => {
  assert.equal(reportErrorText({ status: 409, message: '이미 신고한 댓글입니다.' }, 'COMMENT'), '이미 신고한 댓글입니다.')
  assert.match(reportErrorText({ status: 409 }, 'MESSAGE'), /이미 신고한 쪽지/)
  assert.match(reportErrorText({ status: 404 }, 'POST'), /게시글/)
  assert.match(reportErrorText({ status: 401 }, 'POST'), /로그인/)
  assert.equal(reportErrorText({ status: 429, message: '신고는 하루에 최대 20건' }, 'POST'), '신고는 하루에 최대 20건')
  assert.match(reportErrorText(new Error(''), 'POST'), /접수하지 못했습니다/)
  assert.match(blockErrorText({ status: 404 }), /새로고침/)
  assert.match(blockErrorText({ status: 503 }), /일시적인/)
  assert.deepEqual(Object.keys(REPORT_TARGET_LABELS), ['POST', 'COMMENT', 'MESSAGE'])
})
