import SkillLevels from '../mypage/SkillLevels'
import { xpActivityLabel as labelForType } from '../../utils/xpLabels'

// 이전 v4 컴포넌트의 import 경로도 유지하되 기존 마이페이지 디자인을 재사용합니다.
export function xpActivityLabel(item, fallback) {
  return item.activity_label || (item.activity_type === 'QUIZ_COMPLETE' ? labelForType(item.activity_type) : fallback || labelForType(item.activity_type))
}

export default SkillLevels
