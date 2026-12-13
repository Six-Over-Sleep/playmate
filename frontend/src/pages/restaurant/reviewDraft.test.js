import test from 'node:test'
import assert from 'node:assert/strict'
import { pendingReviewDraft } from './reviewDraft.js'

test('후기 초안: 새 후기에서 별점이나 내용이 있으면 초안으로 보존한다', () => {
  assert.deepEqual(pendingReviewDraft({ rating: 4, content: '맛있어요' }), { rating: 4, content: '맛있어요' })
  assert.deepEqual(pendingReviewDraft({ rating: 2, content: '' }), { rating: 2, content: '' }, '별점만 고른 경우')
  assert.deepEqual(pendingReviewDraft({ rating: 0, content: '  내용만  ' }), { rating: 0, content: '  내용만  ' }, '입력한 원문 그대로 보존')
})

test('후기 초안: 아무것도 입력하지 않았으면 초안이 아니다', () => {
  assert.equal(pendingReviewDraft({ rating: 0, content: '' }), null)
  assert.equal(pendingReviewDraft({ rating: 0, content: '   \n ' }), null)
  assert.equal(pendingReviewDraft({}), null)
})

test('후기 초안: 기존 후기 수정 화면을 열기만 했으면 초안이 아니고, 바꾸면 초안이다', () => {
  const review = { review_id: 1, rating: 3, content: '보통이에요' }
  assert.equal(pendingReviewDraft({ review, rating: 3, content: '보통이에요' }), null)
  assert.equal(pendingReviewDraft({ review, rating: 3, content: ' 보통이에요 ' }), null, '앞뒤 공백만 다르면 저장해도 같은 내용')
  assert.deepEqual(pendingReviewDraft({ review, rating: 5, content: '보통이에요' }), { rating: 5, content: '보통이에요' })
  assert.deepEqual(pendingReviewDraft({ review, rating: 3, content: '다시 가 보니 좋아요' }), { rating: 3, content: '다시 가 보니 좋아요' })
  assert.deepEqual(pendingReviewDraft({ review, rating: 0, content: '' }), null)
})

test('후기 초안: 잘못된 값이 와도 예외 없이 안전하게 처리한다', () => {
  assert.equal(pendingReviewDraft({ rating: Number.NaN, content: null }), null)
  assert.deepEqual(pendingReviewDraft({ rating: '4', content: '문자 별점' }), { rating: 0, content: '문자 별점' })
})
