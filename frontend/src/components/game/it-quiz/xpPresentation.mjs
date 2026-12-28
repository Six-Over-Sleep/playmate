// Presentation only: the API/ledger determines whether an award exists.
export function rewardMessage(xp) {
  if(!xp)return {title:'XP 기록 없음',description:'이 경기에는 XP 지급 정보가 없습니다.',awarded:false}
  if(xp.status==='AWARDED')return {
    title:'+'+Number(xp.amount).toLocaleString('ko-KR')+' XP',
    description:xp.level==null?'회원 XP에 반영되었습니다.':'회원 XP 반영 완료 · 현재 레벨 '+xp.level,
    awarded:true,
  }
  const messages={
    ALREADY:['오늘 보상 수령 완료','같은 난이도의 XP는 한국 시간 기준 하루 한 번 지급됩니다.'],
    DAILY_LIMIT:['오늘 XP 한도 도달','게임 기록은 저장되었으며 XP 일일 한도를 초과하지 않습니다.'],
    UNAVAILABLE:['XP 지급 실패','게임 기록은 저장되었지만 XP 정책 또는 저장소 오류로 보상이 지급되지 않았습니다.'],
    NOT_RECORDED:['XP 기록 없음','XP 연동 전 종료된 경기에는 소급 지급되지 않습니다.'],
    PENDING:['XP 확인 중','경기 종료 시 서버에서 지급 여부를 확인합니다.'],
  }
  const reasons={
    PRACTICE:'연습 경기는 회원 XP에 반영되지 않습니다.',
    NOT_VICTORY:'최종 보스 클리어 시 XP 보상을 받을 수 있습니다.',
    NOT_OFFICIAL_XP_RUN:'개발 환경 또는 XP 연동 이전에 시작한 경기는 지급되지 않습니다.',
  }
  const [title,description]=messages[xp.status]||['XP 미지급',reasons[xp.reason]||'XP 지급 조건을 충족하지 않았습니다.']
  return {title,description,awarded:false}
}
export function rewardHelp(config){
  if(!config?.xp_policy)return '플레이 기록은 서버에 저장됩니다. XP 정책을 확인할 수 없습니다.'
  const cap=config.xp_policy.daily_limit
  return config.xp_enabled
    ? '난이도별 하루 최초 클리어 XP 지급 · IT Battle 일일 최대 '+cap+' XP (한국 시간 자정 초기화)'
    : '개발/연습 환경의 플레이는 XP가 지급되지 않습니다. 공식 경기 하루 최초 클리어 보상만 반영됩니다.'
}
