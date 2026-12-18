export const MAX_PLAYERS = 2
export const MAX_SUBMISSIONS = 3
export const COUNTDOWN_SECONDS = 3

export const DIFFICULTIES = Object.freeze([
  Object.freeze({
    id: 'easy',
    label: '하',
    name: 'EASY',
    emoji: '🌱',
    durationSeconds: 180,
    publicTests: 2,
    hiddenTests: 5,
    description: '변수, 조건문, 반복문 등 Python 기초',
  }),
  Object.freeze({
    id: 'normal',
    label: '중',
    name: 'NORMAL',
    emoji: '🔥',
    durationSeconds: 300,
    publicTests: 3,
    hiddenTests: 7,
    description: '문자열, 자료구조, 정렬 및 탐색',
  }),
  Object.freeze({
    id: 'hard',
    label: '상',
    name: 'HARD',
    emoji: '👑',
    durationSeconds: 600,
    publicTests: 3,
    hiddenTests: 10,
    description: 'DFS, BFS, DP 및 심화 알고리즘',
  }),
])

export function getDifficulty(id) {
  return DIFFICULTIES.find(item => item.id === id) ?? null
}