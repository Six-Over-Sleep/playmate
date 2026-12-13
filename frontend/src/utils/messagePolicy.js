import policy from '../../../shared/messagePolicy.json'

// 백엔드(core/message_policy.py)와 같은 파일을 읽어 글자 수 기준이 어긋나지 않게 한다.
export const MESSAGE_BODY_MAX_LENGTH = policy.bodyMaxLength
export default policy
