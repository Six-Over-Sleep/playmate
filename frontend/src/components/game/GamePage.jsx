import { useNavigate } from 'react-router-dom'
import { getGrowthUrl } from '../quiz/growthNavigation'

const GAME_ITEMS = [
  {
    id: 'typing',
    emoji: '⌨️',
    title: '타자치기',
    description: '정해진 문장을 빠르고 정확하게 입력하는 타자 연습 게임입니다.',
    tags: ['속도', '정확도', '기록 경쟁'],
    status: '준비 중',
  },
  {
    id: 'maze',
    emoji: '🧩',
    title: 'CODE RUNNER',
    description: 'Python 코드 빈칸을 채워 캐릭터를 움직이고 미로를 탈출하는 게임입니다.',
    tags: ['Python', '미로 탈출', '코드 빈칸'],
    status: '준비 중',
  },
  {
    id: 'linux',
    emoji: '🐧',
    title: '리눅스 게임',
    description: '리눅스 명령어와 터미널 조작을 익히는 실습형 학습 게임입니다.',
    tags: ['Linux', '터미널', '실습형'],
    status: '준비 중',
  },
  {
    id: 'it-quiz',
    emoji: '💡',
    title: 'IT 상식 퀴즈',
    description: '개발, 컴퓨터, 네트워크, AI 등 다양한 IT 상식을 퀴즈로 학습합니다.',
    tags: ['퀴즈', 'IT 상식', '가볍게 학습'],
    status: '준비 중',
  },
  {
    id: 'python-block',
    emoji: '🐍',
    title: '파이썬 코드 블록 맞추기',
    description:
      '뒤섞인 파이썬 코드 블록을 올바른 순서로 배열해 완성하는 문제 해결형 게임입니다.',
    tags: ['Python', '순서 배열', '문제 해결'],
    status: '준비 중',
  },
  {
    id: 'coding-battle',
    emoji: '⚔️',
    title: '실시간 코딩 배틀',
    description:
      '같은 문제를 동시에 받고 누가 먼저 정확하게 코드를 작성하는지 겨루는 1:1 대결 게임입니다.',
    tags: ['1 VS 1', '실시간', '속도 경쟁'],
    status: '준비 중',
  },
]

export default function GamePage({ tab = 'list' }) {
  const navigate = useNavigate()
    if (tab === 'rankings' || tab === 'history') {
        const title = tab === 'rankings' ? '랭킹' : '게임 기록'

        return (
        <section className="pq-panel" aria-label={title}>
            <header className="pq-heading">
            <h1>{title}</h1>
            </header>

            <div className="pq-card pq-game-empty">
            <h2>서비스 준비 중</h2>
            <p>게임 서비스 오픈 후 이용할 수 있습니다.</p>
            </div>
        </section>
        )
    }

  return (
    <section className="pq-panel" aria-label="게임 목록">
      <header className="pq-heading">
        <h1>게임 목록</h1>
        <p>게임을 통해 개발 실력을 키워보세요.</p>
      </header>

      <div className="pq-grid pq-game-grid">
        {GAME_ITEMS.map(game => (
          <article key={game.id} className="pq-card pq-game-card">
            <div className="pq-game-card-top">
            <span className="pq-game-emoji" aria-hidden="true">
                {game.emoji}
            </span>
            </div>

            <div className="pq-game-title-wrap">
              <h2>{game.title}</h2>
            </div>

            <p>{game.description}</p>

            <div className="pq-game-info">
              {game.tags.map(tag => (
                <span key={tag}>{tag}</span>
              ))}
            </div>

            {game.extra && (
              <small className="pq-game-extra">
                {game.extra || '\u00A0'}
            </small>
            )}

            <button
            type="button"
            className="pq-primary"
            onClick={() => navigate(getGrowthUrl('game', game.id))}
            >
            게임하기
            </button>
          </article>
        ))}
      </div>
    </section>
  )
}