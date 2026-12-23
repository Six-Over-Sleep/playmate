import { codeShuffleApi } from './codeShuffleApi'
import { useRequest } from './hooks'
import { DIFFICULTY_LABELS, formatScore } from './labels'
import { ErrorBox, Filter, Heading, Loading } from './ui'
import { DIFFICULTY_FILTERS } from './views'
import styles from './codeShuffle.module.css'

/** 화면 진입·필터 변경·새로고침 버튼에서만 다시 읽는다. 자동 갱신은 하지 않는다. */
export default function RankingsScreen({ go, onSession, difficulty }) {
  const rankings = useRequest((signal) => codeShuffleApi.rankings(difficulty, signal), difficulty, onSession)
  return (
    <RankingsView
      rankings={rankings}
      difficulty={difficulty}
      go={go}
      onChange={(value) => go('rankings', { difficulty: value }, { replace: true })}
    />
  )
}

/** 순위(공동 순위 포함)는 서버 값을 그대로 보여주고 다시 계산하지 않는다. */
export function RankingsView({ rankings, difficulty, go, onChange }) {
  const { data, error, loading, reload } = rankings
  return (
    <>
      <Heading title="랭킹" onBack={() => go('start')}>공식 도전에 성공한 점수만 합산해요. 연습 점수는 포함되지 않아요.</Heading>
      <div className="pq-between">
        <Filter
          label="난이도"
          options={DIFFICULTY_FILTERS}
          labels={DIFFICULTY_LABELS}
          value={difficulty}
          onChange={onChange}
        />
        <button type="button" disabled={loading} onClick={reload}>새로고침</button>
      </div>
      {error && <ErrorBox message={error.message} onRetry={reload} />}
      {loading && !data && <Loading />}
      {data && (
        <>
          <MyRank me={data.me} total={data.total_participants} />
          <section className="pq-card" aria-label="상위 50명" aria-busy={loading}>
            <h2>상위 50명</h2>
            {data.items.length === 0 ? (
              <p className={styles.empty}>아직 랭킹에 오른 회원이 없어요. 첫 번째 주인공이 되어보세요.</p>
            ) : (
              <div className={styles.tableScroll}>
                <table className={styles.table}>
                  <thead>
                    <tr>
                      <th scope="col">순위</th>
                      <th scope="col">닉네임</th>
                      <th scope="col">누적 점수</th>
                      <th scope="col">성공</th>
                      <th scope="col">최고 점수</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.items.map((item, index) => (
                      // 닉네임·순위는 겹칠 수 있고 목록은 통째로 교체되므로 서버가 준 순번을 key로 쓴다
                      <tr key={index} data-me={item.is_me || undefined}>
                        <td>{item.rank}</td>
                        <th scope="row">{item.nickname}{item.is_me && <span className={styles.badgeRanked}>나</span>}</th>
                        <td>{formatScore(item.total_score)}</td>
                        <td>{item.cleared_count}번</td>
                        <td>{formatScore(item.best_score)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        </>
      )}
    </>
  )
}

function MyRank({ me, total }) {
  return (
    <section className={styles.notice} aria-label="내 순위">
      {me ? (
        <>
          <strong>내 순위 {me.rank}위 <small>/ {total.toLocaleString('ko-KR')}명</small></strong>
          <span>누적 {formatScore(me.total_score)} · 성공 {me.cleared_count}번 · 최고 {formatScore(me.best_score)}</span>
        </>
      ) : (
        <>
          <strong>미참여</strong>
          <span>공식 도전에 성공하면 순위가 표시돼요.</span>
        </>
      )}
    </section>
  )
}
