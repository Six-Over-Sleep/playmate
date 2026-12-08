import test from 'node:test'
import assert from 'node:assert/strict'
import { OFFICIAL_DISCORD_INVITE_URL, resolveDiscordInviteUrl } from './discordInvite.js'

test('설정이 없으면 공식 Discord 초대 링크를 쓴다', () => {
  assert.equal(OFFICIAL_DISCORD_INVITE_URL, 'https://discord.gg/c9ahBdEvr')
  assert.equal(resolveDiscordInviteUrl(undefined), OFFICIAL_DISCORD_INVITE_URL)
  assert.equal(resolveDiscordInviteUrl(''), OFFICIAL_DISCORD_INVITE_URL)
  assert.equal(resolveDiscordInviteUrl('   '), OFFICIAL_DISCORD_INVITE_URL)
})

test('올바른 Discord 초대 주소만 설정값으로 받는다', () => {
  assert.equal(resolveDiscordInviteUrl(' https://discord.gg/abcDEF12 '), 'https://discord.gg/abcDEF12')
  assert.equal(resolveDiscordInviteUrl('https://discord.com/invite/abc-123'), 'https://discord.com/invite/abc-123')
})

test('Discord 초대 주소가 아니면 무시하고 공식 링크를 쓴다', () => {
  for (const value of [
    'http://discord.gg/abc',
    'https://evil.example/discord.gg/abc',
    'https://discord.gg.evil.example/abc',
    'https://user:pw@discord.gg/abc',
    'https://discord.gg/',
    'https://discord.com/channels/1/2',
    'javascript:alert(1)',
    'not a url',
  ]) {
    assert.equal(resolveDiscordInviteUrl(value), OFFICIAL_DISCORD_INVITE_URL, value)
  }
})

test('초대 링크는 한 곳에만 정의하고 화면은 같은 설정을 재사용한다', async () => {
  const { readFile, readdir } = await import('node:fs/promises')
  const { join, relative: relativePath, sep } = await import('node:path')
  const { fileURLToPath } = await import('node:url')
  const srcDir = fileURLToPath(new URL('..', import.meta.url))
  const files = []
  async function walk(dir) {
    for (const entry of await readdir(dir, { withFileTypes: true })) {
      const path = join(dir, entry.name)
      if (entry.isDirectory()) await walk(path)
      else if (/[.](jsx?|css|html)$/.test(entry.name) && !entry.name.endsWith('.test.js')) files.push(path)
    }
  }
  await walk(srcDir)
  const hardcoded = []
  for (const file of files) {
    if (/discord[.]gg[/]|discord[.]com[/]invite[/]/.test(await readFile(file, 'utf8'))) {
      hardcoded.push(relativePath(srcDir, file).split(sep).join('/'))
    }
  }
  assert.deepEqual(hardcoded, ['utils/discordInvite.js'])

  for (const relative of ['pages/auth/DiscordJoinGuide.jsx', 'components/mypage/MyPageDiscordLink.jsx']) {
    const source = await readFile(new URL(`../${relative}`, import.meta.url), 'utf8')
    assert.match(source, /import \{ DISCORD_INVITE_URL \} from '\.\.\/\.\.\/config\/community'/, relative)
    assert.match(source, /href=\{DISCORD_INVITE_URL\}/, relative)
    assert.match(source, /target="_blank"/, relative)
    assert.match(source, /rel="noopener noreferrer"/, relative)
  }
  const myPage = await readFile(new URL('../pages/mypage/MyPage.jsx', import.meta.url), 'utf8')
  assert.match(myPage, /<MyPageDiscordLink \/>/)
})
