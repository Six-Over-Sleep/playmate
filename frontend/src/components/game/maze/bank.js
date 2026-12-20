// 프론트·백엔드가 같이 읽는 문제은행(backend/scripts/build_code_runner_bank.py 로 생성).
// 게임 화면에서만 지연 로딩되므로 다른 페이지 번들에는 들어가지 않는다.
import bank from '../../../../../shared/codeRunnerBank.json'

export default bank
export const DIFFICULTIES = Object.keys(bank.levels)
