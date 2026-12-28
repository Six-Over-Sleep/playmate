"""EASY — Junior Developer: 파일과 디렉터리 기본기 (10 스테이지)."""
from __future__ import annotations

from . import Objective, Stage
from .kit import LEADER, SENIOR, d, f, lines, ran

TASK_TXT = lines(
    "[업무 지시서] 신입 개발자 온보딩",
    "1. 개발 서버 접속 확인",
    "2. 배포 코드 확인: DEPLOY-7731",
    "3. 오후 회의 일정은 meeting.txt 참고",
)
MEETING_TXT = lines("[회의 안내]", "시간: 14:00", "장소: 회의실 3A", "안건: 신규 게임 LINUX QUEST 킥오프")
CONFIG_YML = lines("app:", "  name: playmate-web", "  port: 3000", "  debug: false")
APP_JS = lines("import express from 'express'", "const app = express()", "app.listen(3000)")
TEMPLATE_CONF = lines("# PLAYMATE app config template", "PORT=8080", "LOG_LEVEL=info")
REPORT_DRAFT = lines("주간 보고서 초안", "- LINUX QUEST 기획 완료")


def _home_base(env):
    d(env, "~/documents", "~/projects", "~/downloads")
    f(env, "~/welcome.txt", lines("PLAYMATE 개발 서버에 오신 것을 환영합니다!", "help 를 입력하면 명령어 목록을 볼 수 있습니다."))


def setup_01(env):
    _home_base(env)


def setup_02(env):
    _home_base(env)
    f(env, "~/notes.txt", lines("오늘 할 일: 서버 구조 파악하기"))
    f(env, "~/.secret_note", lines("숨김 파일을 찾았군요! 비밀 코드: TUX-2026"))
    f(env, "~/.gitconfig", lines("[user]", "  name = player"))


def setup_03(env):
    _home_base(env)
    d(env, "~/projects/playmate-web/src/components", "~/projects/playmate-web/public", "~/projects/playmate-api")
    f(env, "~/projects/playmate-web/package.json", '{ "name": "playmate-web" }\n')
    f(env, "~/projects/playmate-web/src/App.jsx", "export default function App() {}\n")


def setup_04(env):
    _home_base(env)


def setup_05(env):
    _home_base(env)
    d(env, "~/workspace/src")


def setup_06(env):
    _home_base(env)
    f(env, "~/documents/task.txt", TASK_TXT)
    f(env, "~/documents/meeting.txt", MEETING_TXT)


def setup_07(env):
    _home_base(env)
    d(env, "~/backup")
    f(env, "~/projects/playmate-web/config.yml", CONFIG_YML)
    f(env, "~/projects/playmate-web/src/app.js", APP_JS)
    f(env, "~/projects/playmate-web/src/routes.js", "export const routes = ['/', '/gamezone']\n")


def setup_08(env):
    _home_base(env)
    d(env, "~/pictures")
    f(env, "~/downloads/report draft.txt", REPORT_DRAFT)
    f(env, "~/downloads/photo1.png", "(가상 이미지 데이터 1)\n")
    f(env, "~/downloads/photo2.png", "(가상 이미지 데이터 2)\n")
    f(env, "~/downloads/setup-guide.pdf", "(가상 PDF)\n")


def setup_09(env):
    _home_base(env)
    f(env, "~/workspace/tmp/cache1.tmp", "cache\n")
    f(env, "~/workspace/tmp/cache2.tmp", "cache\n")
    f(env, "~/workspace/tmp/cache3.tmp", "cache\n")
    f(env, "~/workspace/tmp/keep.conf", "# 지우면 안 되는 설정\n")
    d(env, "~/workspace/old_empty")
    f(env, "~/workspace/important.txt", lines("중요! 절대 삭제 금지: 고객사 연락처 목록"))


def setup_10(env):
    _home_base(env)
    f(env, "~/templates/app.conf", TEMPLATE_CONF)
    f(env, "~/notes/todo.txt", lines("TODO", "- 프로젝트 구조 만들기", "- 설정 파일 배치"))


STAGES = [
    Stage(
        id="easy-01", difficulty="EASY", order=1, setup=setup_01, title="서버 첫 접속",
        sender=LEADER[0], sender_role=LEADER[1],
        story="입사를 환영해요! 방금 PLAYMATE 개발 서버에 처음 접속했어요. 먼저 지금 내가 서버의 어디에 있는지, "
              "그리고 어떤 계정으로 로그인했는지 확인해서 알려주세요.",
        objectives=(
            Objective("pwd", "현재 작업 디렉터리의 위치를 확인한다", (ran("pwd", output_contains="/home/player"),)),
            Objective("whoami", "로그인한 사용자 이름을 확인한다", (ran("whoami", output_contains="player"),)),
        ),
        hints=("pwd(print working directory)는 현재 위치를 절대 경로로 보여줘요.",
               "whoami는 지금 로그인한 계정 이름을 알려줘요.",
               "터미널에 pwd 를 입력하고 Enter, 이어서 whoami 를 입력해 보세요."),
        commands=("pwd", "whoami"),
        concept="리눅스의 모든 작업은 '어디에서(현재 디렉터리)', '누가(사용자)' 실행하는지가 중요합니다. "
                "pwd는 현재 위치, whoami는 현재 사용자를 확인합니다. 홈 디렉터리(/home/player)는 ~ 로 줄여 씁니다.",
        solution=("pwd", "whoami"), tags=("file",),
    ),
    Stage(
        id="easy-02", difficulty="EASY", order=2, setup=setup_02, title="파일 목록 확인",
        sender=SENIOR[0], sender_role=SENIOR[1],
        story="홈 디렉터리에 어떤 파일이 있는지 살펴볼래요? 참고로 이 서버에는 이름이 점(.)으로 시작하는 "
              "숨김 파일이 하나 있어요. 그 안에 비밀 코드가 있다는 소문이...",
        objectives=(
            Objective("ls", "홈 디렉터리의 파일 목록을 확인한다", (ran("ls", output_contains="notes.txt"),)),
            Objective("hidden", "숨김 파일까지 모두 표시해 .secret_note 를 찾는다",
                      (ran("ls", flags_any=["a", "A"], output_contains=".secret_note"),)),
        ),
        hints=("ls 는 현재 디렉터리의 파일 목록을 보여줘요.",
               "숨김 파일은 기본 목록에 나오지 않아요. 모든(all) 파일을 보는 옵션이 있어요.",
               "ls -a 또는 자세한 정보와 함께 ls -la 를 입력해 보세요."),
        commands=("ls", "ls -a", "ls -l"),
        concept="ls는 목록, -a는 숨김 파일 포함, -l은 권한·소유자·크기·수정 시간까지 보여주는 긴 형식입니다. "
                "옵션은 -la처럼 묶어 쓸 수 있습니다.",
        solution=("ls", "ls -a"), alternatives=(("ls", "ls -la"), ("ls -l", "ls -A")), tags=("file",),
    ),
    Stage(
        id="easy-03", difficulty="EASY", order=3, setup=setup_03, title="프로젝트 폴더 이동",
        sender=SENIOR[0], sender_role=SENIOR[1],
        story="프론트엔드 코드는 ~/projects/playmate-web/src 에 있어요. 그 폴더로 들어가서 구조를 본 다음, "
              "상위 폴더로 한 단계씩 올라오는 연습을 해보고 마지막엔 홈으로 돌아와 주세요.",
        objectives=(
            Objective("enter", "~/projects/playmate-web/src 디렉터리로 이동한다",
                      ({"type": "visited", "path": "~/projects/playmate-web/src"},)),
            Objective("up", "cd .. 으로 상위 디렉터리로 이동한다", (ran("cd", args_any=[".."]),)),
            Objective("home", "마지막에 홈 디렉터리(~)로 돌아온다",
                      ({"type": "cwd", "path": "~"}, {"type": "visited", "path": "~/projects/playmate-web/src"})),
        ),
        hints=("cd 디렉터리이름 으로 이동해요. 경로는 / 로 이어서 한 번에 쓸 수도 있어요.",
               "cd .. 은 한 단계 위(상위 디렉터리)로, cd 또는 cd ~ 는 홈으로 이동해요.",
               "cd projects/playmate-web/src → pwd → cd .. → cd ~ 순서로 해보세요."),
        commands=("cd", "cd ..", "cd ~"),
        concept="상대 경로(projects/app)는 현재 위치 기준, 절대 경로(/home/player/projects)는 루트(/) 기준입니다. "
                ". 은 현재, .. 은 상위, ~ 는 홈 디렉터리를 뜻합니다.",
        solution=("cd projects/playmate-web/src", "cd ..", "cd ~"),
        alternatives=(("cd /home/player/projects/playmate-web/src", "cd ../..", "cd"),), tags=("file",),
    ),
    Stage(
        id="easy-04", difficulty="EASY", order=4, setup=setup_04, title="나만의 작업 공간",
        sender=LEADER[0], sender_role=LEADER[1],
        story="이제 본인만의 작업 공간을 만들어 볼까요? 홈에 workspace 폴더를 만들고, 그 안에 "
              "소스 코드를 둘 src 와 로그를 둘 logs 폴더도 준비해 주세요.",
        objectives=(
            Objective("workspace", "홈에 workspace 디렉터리를 만든다",
                      ({"type": "exists", "path": "~/workspace", "kind": "dir"},)),
            Objective("children", "workspace 안에 src 와 logs 디렉터리를 만든다",
                      ({"type": "exists", "path": "~/workspace/src", "kind": "dir"},
                       {"type": "exists", "path": "~/workspace/logs", "kind": "dir"})),
        ),
        hints=("mkdir 이름 으로 디렉터리를 만들어요.",
               "한 번에 여러 개를 만들 수 있고(mkdir a b), -p 를 쓰면 중간 경로까지 만들어 줘요.",
               "mkdir workspace 후 mkdir workspace/src workspace/logs 또는 mkdir -p workspace/src workspace/logs"),
        commands=("mkdir", "mkdir -p"),
        concept="mkdir은 디렉터리를 만듭니다. 부모 디렉터리가 없으면 실패하지만 -p 옵션은 필요한 상위 경로를 함께 만들고 "
                "이미 있어도 오류를 내지 않습니다.",
        solution=("mkdir -p workspace/src workspace/logs",),
        alternatives=(("mkdir workspace", "cd workspace", "mkdir src logs"),
                      ("mkdir /home/player/workspace", "mkdir ./workspace/src ~/workspace/logs")),
        tags=("file",),
    ),
    Stage(
        id="easy-05", difficulty="EASY", order=5, setup=setup_05, title="첫 번째 개발 파일",
        sender=SENIOR[0], sender_role=SENIOR[1],
        story="workspace 폴더를 만들어 뒀어요. 프로젝트 설명 파일 README.md 를 workspace 에, "
              "파이썬 파일 main.py 와 utils.py 를 workspace/src 에 빈 파일로 만들어 주세요.",
        objectives=(
            Objective("readme", "~/workspace/README.md 파일을 만든다",
                      ({"type": "exists", "path": "~/workspace/README.md", "kind": "file"},)),
            Objective("src", "~/workspace/src 에 main.py 와 utils.py 를 만든다",
                      ({"type": "exists", "path": "~/workspace/src/main.py", "kind": "file"},
                       {"type": "exists", "path": "~/workspace/src/utils.py", "kind": "file"})),
        ),
        hints=("touch 파일이름 은 빈 파일을 만들어요.", "touch 도 여러 파일을 한 번에 받을 수 있어요.",
               "touch workspace/README.md 그리고 touch workspace/src/main.py workspace/src/utils.py"),
        commands=("touch",),
        concept="touch는 파일이 없으면 빈 파일을 만들고, 있으면 수정 시간만 갱신합니다. 파일 탐색기(Files)에서 "
                "새 파일이 바로 나타나는지 확인해 보세요.",
        solution=("touch workspace/README.md", "touch workspace/src/main.py workspace/src/utils.py"),
        alternatives=(("cd workspace", "touch README.md src/main.py src/utils.py"),), tags=("file",),
    ),
    Stage(
        id="easy-06", difficulty="EASY", order=6, setup=setup_06, title="팀장님의 업무 지시서",
        sender=LEADER[0], sender_role=LEADER[1],
        story="~/documents 에 업무 지시서(task.txt)를 올려 뒀어요. 내용을 꼼꼼히 읽고, "
              "지시서에 적힌 회의 안내 파일까지 확인해 주세요.",
        objectives=(
            Objective("task", "task.txt 의 내용을 출력해 배포 코드를 확인한다",
                      ({"type": "read_file", "path": "~/documents/task.txt", "contains": "DEPLOY-7731"},)),
            Objective("meeting", "회의 안내 파일을 출력해 회의 장소를 확인한다",
                      ({"type": "read_file", "path": "~/documents/meeting.txt", "contains": "회의실 3A"},)),
        ),
        hints=("cat 파일이름 은 파일 내용을 터미널에 출력해요.",
               "파일은 documents 폴더 안에 있어요. 경로를 붙이거나 먼저 cd 로 이동하세요.",
               "cat documents/task.txt 다음 cat documents/meeting.txt (또는 cat 두 파일을 한 번에)"),
        commands=("cat", "cat -n"),
        concept="cat(concatenate)은 파일 내용을 출력하고, 여러 파일을 이어서 출력할 수도 있습니다. "
                "긴 파일은 head/tail로 일부만 보는 것이 좋습니다.",
        solution=("cat documents/task.txt", "cat documents/meeting.txt"),
        alternatives=(("cd documents", "cat task.txt meeting.txt"),), tags=("file",),
    ),
    Stage(
        id="easy-07", difficulty="EASY", order=7, setup=setup_07, title="파일 백업하기",
        sender=SENIOR[0], sender_role=SENIOR[1],
        story="설정을 바꾸기 전에는 항상 백업! ~/projects/playmate-web/config.yml 을 같은 폴더에 config.yml.bak 으로 "
              "복사하고, src 폴더 전체를 ~/backup 폴더 안으로 복사해 주세요.",
        objectives=(
            Objective("bak", "config.yml 을 같은 폴더의 config.yml.bak 으로 복사한다",
                      ({"type": "content", "path": "~/projects/playmate-web/config.yml.bak", "equals": CONFIG_YML},
                       {"type": "exists", "path": "~/projects/playmate-web/config.yml"})),
            Objective("dir", "src 디렉터리 전체를 ~/backup/src 로 복사한다",
                      ({"type": "content", "path": "~/backup/src/app.js", "equals": APP_JS},
                       {"type": "exists", "path": "~/backup/src/routes.js"},
                       {"type": "exists", "path": "~/projects/playmate-web/src/app.js"})),
        ),
        hints=("cp 원본 대상 으로 파일을 복사해요.", "디렉터리는 -r(recursive) 옵션이 있어야 복사돼요.",
               "cd projects/playmate-web → cp config.yml config.yml.bak → cp -r src ~/backup/"),
        commands=("cp", "cp -r"),
        concept="cp는 원본을 남긴 채 복사합니다. 디렉터리는 -r 이 필요하며, 대상이 기존 디렉터리면 그 안으로 복사됩니다.",
        solution=("cd projects/playmate-web", "cp config.yml config.yml.bak", "cp -r src ~/backup/"),
        alternatives=(("cp ~/projects/playmate-web/config.yml ~/projects/playmate-web/config.yml.bak",
                       "cp -R projects/playmate-web/src backup/src"),),
        tags=("file",),
    ),
    Stage(
        id="easy-08", difficulty="EASY", order=8, setup=setup_08, title="파일 이름 정리하기",
        sender=LEADER[0], sender_role=LEADER[1],
        story="~/downloads 가 엉망이네요. 띄어쓰기가 들어간 'report draft.txt' 는 report.txt 로 이름을 바꾸고, "
              "사진 파일(.png)은 전부 ~/pictures 로 옮겨 주세요.",
        objectives=(
            Objective("rename", "'report draft.txt' 를 report.txt 로 이름을 바꾼다",
                      ({"type": "content", "path": "~/downloads/report.txt", "equals": REPORT_DRAFT},
                       {"type": "absent", "path": "~/downloads/report draft.txt"})),
            Objective("move", "photo1.png, photo2.png 를 ~/pictures 로 옮긴다",
                      ({"type": "exists", "path": "~/pictures/photo1.png"},
                       {"type": "exists", "path": "~/pictures/photo2.png"},
                       {"type": "absent", "path": "~/downloads/photo1.png"},
                       {"type": "absent", "path": "~/downloads/photo2.png"})),
        ),
        hints=("mv 원본 새이름 은 이름 변경, mv 파일 디렉터리/ 는 이동이에요.",
               "공백이 있는 이름은 따옴표로 감싸야 해요: \"report draft.txt\". 와일드카드 *.png 로 여러 파일을 고를 수 있어요.",
               "cd downloads → mv \"report draft.txt\" report.txt → mv *.png ~/pictures/"),
        commands=("mv", "*.png"),
        concept="mv는 이동과 이름 변경을 모두 합니다. 셸은 공백으로 인자를 나누므로 공백이 있는 파일명은 따옴표나 \\ 로 "
                "묶어야 합니다. *는 0개 이상 아무 문자와 일치하는 와일드카드입니다.",
        solution=("cd downloads", 'mv "report draft.txt" report.txt', "mv *.png ~/pictures/"),
        alternatives=(("mv ~/downloads/report\\ draft.txt ~/downloads/report.txt",
                       "mv downloads/photo1.png downloads/photo2.png pictures"),),
        tags=("file",),
    ),
    Stage(
        id="easy-09", difficulty="EASY", order=9, setup=setup_09, title="임시 파일 삭제하기",
        sender=SENIOR[0], sender_role=SENIOR[1],
        story="~/workspace/tmp 에 캐시(.tmp)가 쌓였어요. .tmp 파일만 지우고, 쓰지 않는 빈 폴더 old_empty 도 정리해 주세요. "
              "단, important.txt 와 tmp/keep.conf 는 절대 지우면 안 돼요!",
        objectives=(
            Objective("tmp", "tmp 폴더의 .tmp 파일을 모두 삭제한다",
                      ({"type": "none_match", "dir": "~/workspace", "pattern": "*.tmp"},
                       {"type": "exists", "path": "~/workspace/tmp/keep.conf"})),
            Objective("empty", "빈 디렉터리 old_empty 를 삭제한다", ({"type": "absent", "path": "~/workspace/old_empty"},)),
            Objective("keep", "important.txt 는 그대로 보존한다",
                      ({"type": "exists", "path": "~/workspace/important.txt"},
                       {"type": "any", "of": [ran("rm"), ran("rmdir")]})),
        ),
        hints=("rm 파일 은 파일 삭제, rmdir 디렉터리 는 '빈' 디렉터리 삭제예요.",
               "rm *.tmp 처럼 와일드카드로 지울 파일만 골라요. rm 은 휴지통이 없어 되돌릴 수 없어요!",
               "cd workspace → rm tmp/*.tmp → rmdir old_empty"),
        commands=("rm", "rmdir", "*.tmp"),
        concept="rm은 즉시 삭제되어 복구가 어렵습니다. 와일드카드를 쓸 때는 먼저 ls tmp/*.tmp 로 대상을 확인하는 습관을 들이세요. "
                "rmdir은 빈 디렉터리만 지우므로 실수를 막아 줍니다.",
        solution=("cd workspace", "rm tmp/*.tmp", "rmdir old_empty"),
        alternatives=(("rm ~/workspace/tmp/cache1.tmp ~/workspace/tmp/cache2.tmp ~/workspace/tmp/cache3.tmp",
                       "rm -r ~/workspace/old_empty"),),
        tags=("file",),
    ),
    Stage(
        id="easy-10", difficulty="EASY", order=10, setup=setup_10, title="신입 개발자 종합 실습",
        sender=LEADER[0], sender_role=LEADER[1],
        story="이번 주 마지막 과제예요. 새 프로젝트 ~/playmate-app 을 아래 구조로 만들어 주세요.\n"
              "playmate-app/{src,docs,config}, README.md 첫 줄은 '# PLAYMATE App', src/index.js 생성, "
              "~/templates/app.conf 를 config 로 복사, ~/notes/todo.txt 는 docs 로 이동.",
        objectives=(
            Objective("dirs", "playmate-app 안에 src, docs, config 디렉터리를 만든다",
                      tuple({"type": "exists", "path": f"~/playmate-app/{name}", "kind": "dir"}
                            for name in ("src", "docs", "config"))),
            Objective("readme", "README.md 의 내용을 '# PLAYMATE App' 으로 작성한다",
                      ({"type": "content", "path": "~/playmate-app/README.md", "equals": "# PLAYMATE App"},)),
            Objective("index", "src/index.js 파일을 만든다",
                      ({"type": "exists", "path": "~/playmate-app/src/index.js", "kind": "file"},)),
            Objective("conf", "템플릿 app.conf 를 config/app.conf 로 복사한다",
                      ({"type": "content", "path": "~/playmate-app/config/app.conf", "equals": TEMPLATE_CONF},
                       {"type": "exists", "path": "~/templates/app.conf"})),
            Objective("todo", "todo.txt 를 docs 로 이동한다",
                      ({"type": "exists", "path": "~/playmate-app/docs/todo.txt"},
                       {"type": "absent", "path": "~/notes/todo.txt"})),
        ),
        hints=("mkdir -p 로 구조를 한 번에, echo \"내용\" > 파일 로 파일 내용을 쓸 수 있어요.",
               "> 는 파일을 새로 쓰고(덮어쓰기), >> 는 끝에 덧붙여요. 공백·# 가 있는 문자열은 따옴표로 감싸세요.",
               "mkdir -p playmate-app/src playmate-app/docs playmate-app/config → echo \"# PLAYMATE App\" > playmate-app/README.md "
               "→ touch playmate-app/src/index.js → cp templates/app.conf playmate-app/config/ → mv notes/todo.txt playmate-app/docs/"),
        commands=("mkdir -p", "echo >", "touch", "cp", "mv"),
        concept="여러 명령을 조합하면 프로젝트 구조를 빠르게 만들 수 있습니다. echo와 리다이렉션(>)은 편집기 없이 파일을 작성하는 "
                "가장 기본적인 방법입니다.",
        solution=("mkdir -p playmate-app/src playmate-app/docs playmate-app/config",
                  'echo "# PLAYMATE App" > playmate-app/README.md', "touch playmate-app/src/index.js",
                  "cp templates/app.conf playmate-app/config/", "mv notes/todo.txt playmate-app/docs/"),
        alternatives=(("mkdir playmate-app", "cd playmate-app", "mkdir src docs config", "echo '# PLAYMATE App' > README.md",
                       "touch src/index.js", "cp ~/templates/app.conf config/app.conf", "mv ~/notes/todo.txt docs"),),
        tags=("file",),
    ),
]
