import { useCallback, useEffect, useRef, useState } from 'react'

import { codeShuffleApi } from './codeShuffleApi'
import { describeError } from './errors'
import { createStarter, startMessage } from './startFlow'

/**
 * 조회 API 하나의 로딩·오류·데이터 상태. key가 바뀌면 이전 요청을 취소하고 다시 읽는다.
 * 취소된 요청의 늦은 응답은 화면에 반영하지 않는다. 다시 읽는 동안에는 이전 데이터를 유지한다.
 */
export function useRequest(load, key, onSession) {
  const [state, setState] = useState({ data: null, error: null, loading: true })
  const [revision, setRevision] = useState(0)
  const loadRef = useRef(load)
  loadRef.current = load

  useEffect(() => {
    const controller = new AbortController()
    setState((old) => ({ ...old, error: null, loading: true }))
    loadRef.current(controller.signal).then(
      (data) => { if (!controller.signal.aborted) setState({ data, error: null, loading: false }) },
      (failure) => {
        if (controller.signal.aborted) return
        const error = describeError(failure)
        if (error?.session) onSession()
        setState({ data: null, error, loading: false })
      },
    )
    return () => controller.abort()
  }, [key, revision, onSession])

  const reload = useCallback(() => setRevision((value) => value + 1), [])
  return { ...state, reload }
}

/** 시작 버튼 공통 처리. 응답을 기다리는 동안 다시 눌러도 요청은 한 번만 보낸다. */
export function useStart({ go, onSession, onInProgress }) {
  const [state, setState] = useState({ starting: false, message: '' })
  const [request] = useState(() => createStarter(codeShuffleApi))
  const alive = useRef(true)
  useEffect(() => {
    alive.current = true
    return () => { alive.current = false }
  }, [])

  const start = async (difficulty, retryOf = null) => {
    const pending = request({ difficulty, retryOf })
    if (!pending) return
    setState({ starting: true, message: '' })
    const outcome = await pending
    if (!alive.current) return
    if (outcome.error?.session) {
      onSession()
      return
    }
    if (outcome.type === 'started') {
      go('play', { runId: outcome.run.run_id }, outcome.resumed ? { state: { notice: 'RESUMED' } } : undefined)
      return
    }
    setState({ starting: false, message: startMessage(outcome) })
    if (outcome.type === 'in-progress') onInProgress?.()
  }
  return { ...state, start }
}
