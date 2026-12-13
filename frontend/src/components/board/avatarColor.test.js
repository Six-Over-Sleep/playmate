import assert from 'node:assert/strict'
import test from 'node:test'
import { AVATAR_PALETTE, avatarColor } from './avatarColor.js'

test('같은 이름은 항상 같은 색이다', () => {
  assert.equal(avatarColor('익명1'), avatarColor('익명1'))
  assert.equal(avatarColor('글쓴이'), avatarColor('글쓴이'))
})

test('색은 항상 팔레트 안에서 고른다', () => {
  for (const name of ['익명1', '익명2', '익명3', '글쓴이', '댓글러A', '', undefined, null]) {
    assert.ok(AVATAR_PALETTE.includes(avatarColor(name)), String(name))
  }
})

test('여러 익명이 서로 다른 색을 쓴다', () => {
  const colors = new Set(Array.from({ length: 10 }, (_, i) => avatarColor(`익명${i + 1}`)))
  assert.ok(colors.size >= 5)
})
