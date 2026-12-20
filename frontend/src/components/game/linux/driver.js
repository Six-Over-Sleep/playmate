// 게임 세션 드라이버. 화면은 드라이버만 호출하며 공식/비공식 차이를 몰라도 된다.
//  - official: 서버 DB 경기(run). 모든 입력이 서버에 저장되고 서버가 재실행으로 채점한다.
//  - local   : 비공식 연습. 입력 로그를 브라우저가 들고 있다가 서버의 무상태 재실행 API 로 실행한다.
//              기록·XP·랭킹에 반영되지 않는다.
export const LOCAL_HISTORY_LIMIT = 300

export function createOfficialDriver(api, run) {
  const runId = run.run_id
  const wrap = (promise) => promise.then((res) => ({
    view: res.view ?? null, result: res.result ?? null, run: res.run ?? null, events: res.events ?? [],
  }))
  return {
    official: true,
    run,
    describe: () => ({ kind: 'official', runId }),
    command: (text) => wrap(api.command(runId, text)),
    hint: () => wrap(api.hint(runId)),
    reset: () => wrap(api.reset(runId)),
    skip: () => wrap(api.skip(runId)),
    refresh: () => wrap(api.getRun(runId)),
    finish: () => wrap(api.finish(runId)),
  }
}

export function createLocalDriver(api, { mode, difficulty = null, stageId = null }, initialHistory = []) {
  let history = Array.isArray(initialHistory) ? initialHistory.slice(0, LOCAL_HISTORY_LIMIT) : []
  const send = async (entry) => {
    if (entry && history.length >= LOCAL_HISTORY_LIMIT) {
      const error = new Error('연습 기록이 너무 깁니다. 재시작(reset)으로 환경을 초기화해주세요.')
      error.code = 'LOCAL_HISTORY_LIMIT'
      throw error
    }
    const res = await api.practice({ mode, difficulty, stage_id: stageId, history, entry })
    history = Array.isArray(res.entries) ? res.entries : history
    // 자유 실습의 reset 은 환경 자체를 초기화하므로 이전 로그를 보낼 필요가 없다.
    if (mode === 'PRACTICE' && entry?.kind === 'reset') history = []
    return { view: res.view ?? null, result: res.result ?? null, run: null, events: [] }
  }
  return {
    official: false,
    run: null,
    describe: () => ({ kind: 'local', mode, difficulty, stageId, history }),
    history: () => history,
    start: () => send(null),
    command: (text) => send({ kind: 'command', text }),
    hint: () => send({ kind: 'hint' }),
    reset: () => send({ kind: 'reset' }),
    skip: () => send({ kind: 'skip' }),
    refresh: () => send(null),
    finish: async () => ({ view: null, result: null, run: null, events: [] }),
  }
}
