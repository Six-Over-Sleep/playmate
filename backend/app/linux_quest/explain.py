"""명령어 엔진의 오류 유형별 기본 해설(외부 LLM 없이 제공)."""
from __future__ import annotations

EXPLANATIONS = {
    "command_not_found": "입력한 이름의 명령어가 없어요. 철자를 확인하거나 help 로 지원 명령 목록을 확인하세요.",
    "no_such_file": "해당 경로에 파일·디렉터리가 없어요. pwd 로 현재 위치를, ls 로 정확한 이름(대소문자 포함)을 확인하세요. "
                    "상대 경로는 현재 위치 기준이에요.",
    "permission_denied": "권한이 없어요. ls -l 로 rwx 권한과 소유자를 확인하세요. 읽기는 r, 쓰기는 w, 실행·디렉터리 진입은 x 가 필요해요.",
    "not_executable": "실행 권한(x)이 없는 파일이에요. chmod +x 파일 로 실행 권한을 준 뒤 다시 실행하세요.",
    "is_a_directory": "디렉터리에는 쓸 수 없는 명령이에요. 디렉터리 삭제는 rmdir(빈 폴더) 또는 rm -r, 복사는 cp -r 을 쓰세요.",
    "not_a_directory": "경로 중간에 디렉터리가 아닌 파일이 있어요. 경로를 다시 확인하세요.",
    "not_empty": "rmdir 은 비어 있는 디렉터리만 지워요. 안의 파일을 먼저 지우거나 rm -r 을 쓰세요(복구 불가 주의).",
    "file_exists": "같은 이름이 이미 있어요. mkdir -p 는 이미 있어도 오류 없이 넘어가요.",
    "missing_operand": "명령에 필요한 인자(파일·경로 등)가 빠졌어요. man 명령어 로 사용법을 확인하세요.",
    "invalid_option": "지원하지 않거나 잘못된 옵션이에요. man 명령어 로 이 가상 환경이 지원하는 옵션을 확인하세요.",
    "syntax": "셸 문법 오류예요. 따옴표 짝이 맞는지, 파이프(|)·&& 뒤에 명령이 있는지 확인하세요.",
    "blocked": "보안을 위해 차단된 문법·동작이에요. 이 환경은 실제 셸이 아닌 학습용 가상 셸이에요.",
    "unsupported": "가상 환경에서 지원하지 않는 기능이에요. help 로 지원 명령을 확인하세요.",
    "limit": "가상 환경의 크기·개수 제한을 넘었어요.",
    "needs_recursive": "디렉터리를 복사하려면 -r(recursive) 옵션이 필요해요: cp -r 원본 대상",
    "no_such_process": "해당 PID 의 프로세스가 없어요. ps aux 로 현재 PID 를 다시 확인하세요.",
    "service_failed": "서비스 기동에 실패했어요. systemctl status 서비스 와 journalctl -u 서비스 로 마지막 오류 로그를 확인하세요.",
    "no_such_service": "서비스 이름을 확인하세요. systemctl list-units 로 목록을 볼 수 있어요.",
    "compile_error": "컴파일 오류예요. 오류 메시지의 파일:줄:칸 위치를 확인하세요. (가상 빌드 엔진)",
    "link_error": "링크 오류예요. undefined reference 는 함수 정의가 들어 있는 .c 나 .o 파일을 함께 넘기지 않았다는 뜻이에요.",
    "make_error": "make 실패예요. Makefile 의 대상·의존성 이름과 실패한 레시피 줄을 확인하세요.",
    "no_rule": "make 가 해당 대상을 만드는 규칙을 찾지 못했어요. 이름과 Makefile 위치를 확인하세요.",
    "no_makefile": "현재 디렉터리에 Makefile 이 없어요. cd 로 프로젝트 폴더로 이동하거나 -C 경로 를 쓰세요.",
    "invalid_mode": "권한 표기가 잘못됐어요. 755 같은 8진수나 u+x, go-w 같은 기호 표기를 쓰세요.",
    "same_file": "원본과 대상이 같은 파일이에요.",
    "busy": "현재 사용 중인 디렉터리라 처리할 수 없어요. 다른 위치로 cd 한 뒤 다시 시도하세요.",
    "too_many_arguments": "인자가 너무 많아요. 공백이 들어간 이름은 따옴표로 감싸세요.",
    "invalid_argument": "인자 값이 올바르지 않아요.",
    "exec_format": "실행할 수 없는 형식이에요(.o 오브젝트 파일은 링크해야 실행 파일이 돼요).",
    "no_manual": "해당 명령의 설명서가 없어요. help 로 지원 명령을 확인하세요.",
}


def explain(kinds: list[str]) -> str | None:
    for kind in kinds:
        if kind in EXPLANATIONS:
            return EXPLANATIONS[kind]
    return None
