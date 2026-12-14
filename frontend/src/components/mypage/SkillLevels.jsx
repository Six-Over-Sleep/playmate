
import { useEffect, useState } from 'react'
import { getMySkills } from '../../services/mypageApi'

// 스킬별 표시 이름 및 색상
const SKILL_INFO = {
  PYTHON: { name: 'Python', color: '#3676ab' },
  SQL: { name: 'SQL', color: '#d28a3c' },
  GIT: { name: 'Git / GitHub', color: '#df7352' },
  REACT: { name: 'React', color: '#409ec5' },
  LANGCHAIN: { name: 'LangChain', color: '#659a69' },
  SQLITE3: { name: 'SQLite3', color: '#d28a3c' },
  FRONTEND: { name: 'Frontend', color: '#409ec5' },
  LINUX: { name: 'Linux', color: '#3676ab' },
  AI: { name: 'AI', color: '#659a69' },
  CS_DEVOPS: { name: 'CS & DevOps', color: '#7958ce' },
}

export default function SkillLevels() {
  const [skills, setSkills] = useState([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  useEffect(() => {
    getMySkills()
      .then((data) => {
        setSkills(Array.isArray(data) ? data : data.skills ?? [])
      })
      .catch((err) => setError(err.message))
      .finally(() => setLoading(false))
  }, [])

  if (loading) {
    return <p>스킬 정보를 불러오는 중...</p>
  }

  if (error) {
    return <p>스킬 레벨 조회 실패: {error}</p>
  }

  return (
    <div className="mypage-skills">
      <div className="mypage-skills-heading">
        <h2>스킬 레벨</h2>
        <span>{skills.length}개 스킬</span>
      </div>

      {skills.length === 0 ? (
        <p>스킬 정보가 없습니다.</p>
      ) : (
        <div className="mypage-skills-grid">
          {skills.map((skill) => {
            const code = skill.skill_code?.toUpperCase()
            const info = SKILL_INFO[code] || {
              name: code || '기타 스킬',
              color: '#7958ce',
            }

            const progress = Math.min(
              100,
              Math.max(0, skill.progress_percent ?? 0)
            )

            const isMaxLevel = skill.next_level_xp == null
            const name = skill.skill_name || info.name
            const hasDaily = Number.isFinite(skill.daily_limit) && skill.daily_limit > 0
            const dailyProgress = hasDaily ? Math.min(100, Math.max(0, 100 * skill.today_xp / skill.daily_limit)) : 0

            return (
              <div className="mypage-skill-card" key={code}>
                <div className="mypage-skill-top">
                  <strong>{name}</strong>
                  <span>LV. {skill.level}</span>
                </div>

                <div className="mypage-skill-xp">
                  <span>스킬 경험치</span>
                  <span>
                    {skill.total_xp} XP
                    {!isMaxLevel && ` / ${skill.next_level_xp} XP`}
                  </span>
                </div>

                <div
                  className="mypage-skill-progress"
                  role="progressbar"
                  aria-label={`${name} 레벨 진행률`}
                  aria-valuemin={0}
                  aria-valuemax={100}
                  aria-valuenow={progress}
                >
                  <div
                    className="mypage-skill-progress-fill"
                    style={{
                      width: `${progress}%`,
                      backgroundColor: info.color,
                    }}
                  />
                </div>

                <p className="mypage-skill-remaining">
                  {isMaxLevel
                    ? '최고 레벨 달성'
                    : `다음 레벨까지 ${skill.remaining_xp} XP`}
                </p>
                {hasDaily && (
                  <div className="mypage-skill-daily">
                    <div className="mypage-skill-xp"><span>오늘 획득 XP</span><span>{skill.today_xp} / {skill.daily_limit} XP</span></div>
                    <div className="mypage-skill-progress" role="progressbar" aria-label={`${name} 일일 XP`} aria-valuemin={0} aria-valuemax={100} aria-valuenow={dailyProgress}>
                      <div className="mypage-skill-progress-fill" style={{ width: `${dailyProgress}%` }} />
                    </div>
                    <p className="mypage-skill-remaining">{skill.daily_remaining_xp === 0 ? '오늘 XP 한도 도달' : `오늘 ${skill.daily_remaining_xp} XP 추가 획득 가능`}</p>
                  </div>
                )}
              </div>
            )
          })}
        </div>
      )}
    </div>
  )
}
