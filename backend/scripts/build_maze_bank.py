"""미로찾기 문제은행 빌드 (이슈 #292).

각 문제를 실제 Python으로 실행해 '빈칸 입력값 -> steps 결과' 결과표(outcomes)를 만들고,
미로 맵·구간과 함께 shared/mazeBank.json 한 파일로 저장한다.
프론트(이동 연출)와 백엔드(서버 채점)가 같은 결과표를 쓰므로 런타임에는 Python을 실행하지 않는다.

실행: python -I backend/scripts/build_maze_bank.py
"""
import json
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parents[2] / "shared" / "mazeBank.json"
# 클리어 XP를 더할 학습 스킬(quiz_categories.category_code). 마이페이지 Python 스킬 XP에 합산된다.
SKILL_CATEGORY = "python"
# XP 원장 구분자: member_xp_history.source_type, 정책 키 '<SOURCE_TYPE>_<난이도>', event_key '<SOURCE_TYPE>:<난이도>'
SOURCE_TYPE = "MAZE"
# 화면·XP 내역에 보이는 게임 이름. 게임 목록 카드(GamePage.jsx) 제목과 같게 둔다.
TITLE = "미로찾기"
HEARTS = 3  # 한 판의 하트 수. 모두 잃으면 같은 난이도를 처음부터 다시 한다.

# 빈칸 종류별 후보 입력. 결과표에는 후보 전부의 실행 결과가 들어간다.
CANDIDATES = {
    "op": ["+", "-", "*", "/", "//", "%", "**"],
    "cmp": ["==", "!=", "<", "<=", ">", ">="],
    "int": [str(i) for i in range(-10, 41)],
}
BUILTINS = {"len": len, "int": int, "range": range, "sum": sum, "max": max, "min": min}
MAX_TRACE_LINES = 20_000  # 오답 입력이 무한 루프를 만들면 빌드를 멈춘다.

# 맵: S 시작, E 출구, # 벽. 구간: (방향, 칸 수). 한 판 = 구간 5개 = 5문제.
LEVELS = {
    "BEGINNER": {
        "name": "하수", "tag": "입문", "topic": "변수·연산자",
        "map": ["S....", "####.", ".....", ".####", "....E"],
        "segments": [["right", 4], ["down", 2], ["left", 4], ["down", 2], ["right", 4]],
    },
    "INTERMEDIATE": {
        "name": "중수", "tag": "초급", "topic": "조건문·반복문",
        "map": ["#.....", ".#.##.", "...#..", ".####.", ".#..#.", "S#..#E"],
        "segments": [["up", 3], ["right", 2], ["up", 2], ["right", 3], ["down", 5]],
    },
    "ADVANCED": {
        "name": "고수", "tag": "중급", "topic": "리스트·2차원 배열",
        "map": ["......E", ".#####.", "....#..", "###.#.#", ".#..#..", ".##.##.", "S...#.."],
        "segments": [["right", 3], ["up", 4], ["left", 3], ["up", 2], ["right", 6]],
    },
}

# (id, 개념, 빈칸 종류, 코드 줄(▢ = 빈칸), 대표 정답, 힌트)
# 모든 문제는 steps 를 계산하고, 게임이 구간 방향으로 go(방향, steps) 를 붙인다.
BEGINNER = [
    ("B01", "산술 연산자", "op", ["a = 3", "b = 1", "steps = a ▢ b"], "+", "3과 1로 목표 칸 수를 만드는 연산자는?"),
    ("B02", "산술 연산자", "op", ["a = 6", "b = 2", "steps = a ▢ b"], "-", "6과 2로 4를 만들어 보세요."),
    ("B03", "산술 연산자", "op", ["a = 8", "b = 2", "steps = a ▢ b"], "//", "/ 는 4.0처럼 실수가 나와요. 몫만 남기는 연산자는?"),
    ("B04", "산술 연산자", "op", ["a = 5", "b = 3", "steps = a ▢ b"], "-", "5와 3으로 2를 만들어 보세요."),
    ("B05", "산술 연산자", "op", ["a = 10", "b = 5", "steps = a ▢ b"], "//", "10을 5로 나눈 몫은?"),
    ("B06", "산술 연산자", "op", ["a = 1", "b = 1", "steps = a ▢ b"], "+", "1과 1로 2를 만들어 보세요."),
    ("B07", "숫자 계산", "int", ["steps = 1 + ▢"], "3", "1에 무엇을 더해야 4일까요?"),
    ("B08", "숫자 계산", "int", ["steps = ▢ * 2"], "2", "무엇에 2를 곱해야 4일까요?"),
    ("B09", "숫자 계산", "int", ["steps = 10 - ▢"], "8", "10에서 무엇을 빼야 2일까요?"),
    ("B10", "숫자 계산", "int", ["steps = (1 + ▢) * 2"], "1", "괄호 안이 먼저 계산돼요. 괄호 안이 2가 되려면?"),
    ("B11", "몫 //", "int", ["steps = 9 // ▢"], "2", "// 는 나눗셈의 몫이에요. 9를 무엇으로 나눠야 몫이 4일까요?"),
    ("B12", "몫 //", "int", ["total = 17", "steps = total // ▢"], "4", "17을 무엇으로 나눠야 몫이 4일까요?"),
    ("B13", "몫 //", "int", ["steps = 11 // ▢"], "5", "11을 나눈 몫이 2가 되는 수는?"),
    ("B14", "몫 //", "int", ["n = 25", "steps = n // 10 + ▢"], "2", "25 // 10 은 2예요."),
    ("B15", "나머지 %", "int", ["steps = 14 % ▢"], "5", "% 는 나머지예요. 14를 나눴을 때 4가 남는 수는?"),
    ("B16", "나머지 %", "int", ["steps = 17 % ▢"], "3", "17을 나눴을 때 2가 남는 수는?"),
    ("B17", "나머지 %", "int", ["x = 13", "steps = x % 3 + ▢"], "1", "13 % 3 은 1이에요."),
    ("B18", "복합 대입", "int", ["steps = 1", "steps += ▢"], "3", "steps += 3 은 steps = steps + 3 과 같아요."),
    ("B19", "복합 대입", "int", ["steps = 10", "steps -= ▢"], "8", "steps -= n 은 steps = steps - n 과 같아요."),
    ("B20", "복합 대입", "int", ["steps = 2", "steps *= ▢"], "2", "steps *= n 은 steps = steps * n 과 같아요."),
    ("B21", "복합 대입", "int", ["steps = 9", "steps //= ▢"], "2", "steps //= n 은 steps = steps // n 과 같아요."),
    ("B22", "복합 대입", "int", ["steps = 7", "steps %= ▢"], "5", "steps %= n 은 steps = steps % n 과 같아요."),
    ("B23", "변수 추적", "int", ["x = ▢", "y = x * 2", "steps = y - x"], "4", "y는 x의 두 배예요. y - x 는 결국 x와 같아요."),
    ("B24", "변수 추적", "int", ["a = 5", "b = a", "a = 1", "steps = b - ▢"], "3", "b = a 를 실행한 순간 b는 5가 돼요. a가 바뀌어도 b는 그대로예요."),
    ("B25", "변수 추적", "int", ["a = ▢", "b = a + 1", "steps = b * 2"], "1", "b * 2 가 4가 되려면 b는 2예요."),
    ("B26", "변수 추적", "int", ["count = 0", "count = count + 1", "count = count + ▢", "steps = count"], "3", "두 번째 줄까지 count는 1이에요."),
    ("B27", "변수 추적", "int", ["price = 10", "sale = ▢", "steps = price - sale * 2"], "4", "sale * 2 가 8이 되어야 해요."),
    ("B28", "내장 함수", "int", ['steps = len("python") - ▢'], "4", 'len("python") 은 글자 수 6이에요.'),
    ("B29", "내장 함수", "int", ['steps = len("hi") * ▢'], "2", 'len("hi") 는 2예요.'),
    ("B30", "내장 함수", "int", ['steps = int("7") - ▢'], "3", 'int("7") 은 문자열 "7"을 숫자 7로 바꿔요.'),
]

INTERMEDIATE = [
    # 2칸 12문제
    ("M01", "if 비교", "cmp", ["score = 75", "if score ▢ 60:", "    steps = 2", "else:", "    steps = 5"], ">", "score는 75예요. 조건이 참이어야 steps가 2가 돼요."),
    ("M02", "if 비교", "cmp", ["age = 12", "if age ▢ 20:", "    steps = 2", "else:", "    steps = 3"], "<", "12와 20을 비교해 참이 되는 연산자는?"),
    ("M03", "if 비교", "cmp", ["a = 7", "b = 7", "if a ▢ b:", "    steps = 2", "else:", "    steps = 3"], "==", "a와 b는 같은 값이에요."),
    ("M04", "for range", "int", ["steps = 0", "for i in range(▢):", "    steps += 1"], "2", "range(n)은 n번 반복해요."),
    ("M05", "for range", "int", ["steps = 0", "for i in range(▢, 5):", "    steps += 1"], "3", "range(a, 5)는 a부터 4까지 반복해요."),
    ("M06", "while", "int", ["n = 0", "steps = 0", "while n < ▢:", "    n += 1", "    steps += 1"], "2", "n은 0부터 1씩 늘어나요. 몇 번 반복해야 할까요?"),
    ("M07", "for + if", "int", ["count = 0", "for i in range(1, 5):", "    if i % ▢ == 0:", "        count += 1", "steps = count"], "2", "1부터 4까지 중 나누어떨어지는 수가 2개가 되려면?"),
    ("M08", "if / elif / else", "cmp", ["hp = 30", "if hp >= 80:", "    steps = 5", "elif hp ▢ 50:", "    steps = 2", "else:", "    steps = 3"], "<", "첫 조건은 거짓이에요. elif 조건이 참이 되어야 해요."),
    ("M09", "break", "int", ["steps = 0", "for i in range(10):", "    if i == ▢:", "        break", "    steps += 1"], "2", "break를 만나면 반복이 바로 끝나요. i는 0부터 시작해요."),
    ("M10", "while", "int", ["n = 10", "steps = 0", "while n > ▢:", "    n -= 4", "    steps += 1"], "2", "n은 10, 6, 2 순서로 줄어들어요."),
    ("M11", "range 간격", "int", ["steps = 0", "for i in range(0, 10, ▢):", "    steps += 1"], "5", "range(0, 10, k)는 0부터 k씩 건너뛰어요."),
    ("M12", "and 조건", "cmp", ["x = 4", "if x > 0 and x ▢ 3:", "    steps = 2", "else:", "    steps = 5"], ">", "and는 두 조건이 모두 참이어야 해요."),
    # 3칸 12문제
    ("M13", "if 비교", "cmp", ["temp = 30", "if temp ▢ 25:", "    steps = 3", "else:", "    steps = 2"], ">", "temp는 30이에요. 조건이 참이어야 steps가 3이 돼요."),
    ("M14", "for range", "int", ["steps = 0", "for _ in range(▢):", "    steps += 1"], "3", "range(n)은 n번 반복해요."),
    ("M15", "for range", "int", ["steps = 0", "for i in range(1, ▢):", "    steps += 1"], "4", "range(1, n)은 1부터 n-1까지예요."),
    ("M16", "while", "int", ["n = ▢", "steps = 0", "while n > 0:", "    n -= 2", "    steps += 1"], "6", "n이 2씩 줄어들어 0 이하가 될 때까지 반복해요."),
    ("M17", "for + if", "int", ["count = 0", "for i in range(1, 7):", "    if i % ▢ == 0:", "        count += 1", "steps = count"], "2", "1부터 6까지 중 나누어떨어지는 수가 3개가 되려면?"),
    ("M18", "if / elif / else", "cmp", ["score = 85", "if score >= 90:", "    steps = 5", "elif score ▢ 80:", "    steps = 3", "else:", "    steps = 2"], ">=", "85는 90보다 작아요. elif 조건이 참이 되어야 해요."),
    ("M19", "continue", "int", ["steps = 0", "for i in range(4):", "    if i == ▢:", "        continue", "    steps += 1"], "0", "continue는 이번 반복만 건너뛰어요. 4번 중 1번을 건너뛰려면?"),
    ("M20", "break", "int", ["steps = 0", "for i in range(1, 10):", "    steps += 1", "    if i == ▢:", "        break"], "3", "steps를 먼저 더한 뒤 break 조건을 검사해요."),
    ("M21", "누적 합", "int", ["total = 0", "for i in range(▢):", "    total += i", "steps = total"], "3", "range(n)은 0부터 n-1까지예요. 0 + 1 + 2 = ?"),
    ("M22", "or 조건", "cmp", ["a = 2", "if a ▢ 5 or a == 10:", "    steps = 3", "else:", "    steps = 5"], "<", "or는 둘 중 하나만 참이어도 돼요. a == 10은 거짓이에요."),
    ("M23", "중첩 if", "cmp", ["x = 6", "if x > 0:", "    if x % 2 ▢ 0:", "        steps = 3", "    else:", "        steps = 2", "else:", "    steps = 5"], "==", "6 % 2는 0이에요."),
    ("M24", "range 간격", "int", ["steps = 0", "for i in range(1, 10, ▢):", "    steps += 1"], "3", "1부터 k씩 건너뛰며 10보다 작은 수만 세요."),
    # 5칸 6문제
    ("M25", "if / elif / else", "cmp", ["hp = 40", "if hp ▢ 80:", "    steps = 1", "elif hp >= 30:", "    steps = 5", "else:", "    steps = 3"], ">=", "첫 조건이 거짓이어야 elif로 넘어가요."),
    ("M26", "while 두 배", "int", ["n = 1", "steps = 0", "while n < ▢:", "    n *= 2", "    steps += 1"], "32", "n은 1, 2, 4, 8, 16처럼 두 배씩 커져요. 5번 반복하고 멈추려면?"),
    ("M27", "range 거꾸로", "int", ["steps = 0", "for i in range(10, 0, -▢):", "    steps += 1"], "2", "10부터 k씩 줄어들며 0보다 큰 수만 세요."),
    ("M28", "for + if", "int", ["count = 0", "for i in range(1, 11):", "    if i % ▢ == 0:", "        count += 1", "steps = count"], "2", "1부터 10까지 중 나누어떨어지는 수가 5개가 되려면?"),
    ("M29", "누적 합", "int", ["total = 0", "for i in range(1, ▢):", "    total += i", "steps = total - 5"], "5", "1 + 2 + 3 + 4 = 10이에요."),
    ("M30", "break", "cmp", ["steps = 0", "for i in range(10):", "    if i ▢ 5:", "        break", "    steps += 1"], "==", "i가 5가 되는 순간 반복을 끝내야 해요."),
]

ADVANCED = [
    # 2칸 6문제
    ("A01", "리스트 인덱스", "int", ["nums = [5, 2, 7]", "steps = nums[▢]"], "1", "인덱스는 0부터 시작해요."),
    ("A02", "슬라이싱", "int", ["a = [1, 2, 3, 4, 5]", "steps = len(a[▢:])"], "3", "a[k:]는 인덱스 k부터 끝까지예요."),
    ("A03", "2차원 인덱스", "int", ["grid = [[1, 4],", "        [2, 3]]", "steps = grid[▢][0]"], "1", "grid[행][열] 순서예요. 열 0에서 2가 있는 행은?"),
    ("A04", "count", "int", ["nums = [3, ▢, 3]", "steps = nums.count(3) - 1"], "3", "count(3)은 3이 몇 개인지 세요."),
    ("A05", "append", "int", ["a = []", "for i in range(▢):", "    a.append(i)", "steps = len(a)"], "2", "반복할 때마다 원소가 1개씩 늘어나요."),
    ("A06", "min", "int", ["nums = [8, ▢, 5]", "steps = min(nums)"], "2", "min()은 가장 작은 값이에요."),
    # 3칸 12문제
    ("A07", "리스트 인덱스", "int", ["moves = [1, 3, 5]", "steps = moves[▢]"], "1", "인덱스는 0부터 시작해요."),
    ("A08", "음수 인덱스", "int", ["a = [4, 9, 3]", "steps = a[▢]"], "-1", "음수 인덱스 -1은 맨 끝 원소예요."),
    ("A09", "2차원 len", "int", ["board = [[1],", "         [1, 1],", "         [1, 1, 1]]", "steps = len(board[▢])"], "2", "len()은 원소 개수예요. 원소가 3개인 행은?"),
    ("A10", "2차원 sum", "int", ["grid = [[1, 2],", "        [2, 4],", "        [4, 1]]", "steps = sum(grid[▢])"], "0", "sum()은 원소를 모두 더해요. 합이 3인 행은?"),
    ("A11", "리스트 곱셈", "int", ["route = [1] * ▢", "steps = len(route)"], "3", "[1] * 2 는 [1, 1]이에요."),
    ("A12", "max", "int", ["nums = [1, ▢, 2]", "steps = max(nums)"], "3", "max()는 가장 큰 값이에요."),
    ("A13", "for 리스트 순회", "int", ["total = 0", "for x in [1, ▢, 1]:", "    total += x", "steps = total"], "1", "리스트 원소를 차례로 더해요."),
    ("A14", "슬라이싱", "int", ["a = [0, 1, 2, 3, 4, 5]", "steps = len(a[1:▢])"], "4", "a[1:k]는 인덱스 1부터 k-1까지예요."),
    ("A15", "2차원 인덱스", "int", ["grid = [[3, 1],", "        [2, 5]]", "steps = grid[0][▢]"], "0", "grid[0]은 [3, 1]이에요."),
    ("A16", "중첩 for", "int", ["cnt = 0", "for r in range(▢):", "    for c in range(3):", "        cnt += 1", "steps = cnt"], "1", "안쪽 반복이 바깥 반복마다 3번씩 돌아요."),
    ("A17", "append", "int", ["a = [1, 2]", "a.append(▢)", "steps = sum(a) // 2"], "3", "1 + 2 + ? 를 2로 나눈 몫이 3이 되려면?"),
    ("A18", "index", "int", ["a = [7, 8, 9]", "steps = a.index(▢) + 1"], "9", "index(x)는 x가 있는 위치예요. 리스트에 없는 값이면 오류가 나요."),
    # 4칸 6문제
    ("A19", "리스트 인덱스", "int", ["steps = [2, 4, 6][▢]"], "1", "인덱스는 0부터 시작해요."),
    ("A20", "리스트 곱셈", "int", ["a = [0] * ▢", "a.append(9)", "steps = len(a)"], "3", "append()는 원소를 1개 추가해요."),
    ("A21", "2차원 인덱스", "int", ["grid = [[1, 2],", "        [3, 4]]", "steps = grid[▢][1]"], "1", "열 1에서 4가 있는 행은?"),
    ("A22", "리스트 컴프리헨션", "int", ["grid = [[0] * ▢ for _ in range(3)]", "steps = len(grid[2])"], "4", "행 3개가 모두 같은 길이로 만들어져요."),
    ("A23", "2차원 max", "int", ["grid = [[1, 4],", "        [3, 2]]", "steps = max(grid[▢])"], "0", "가장 큰 값이 4인 행은?"),
    ("A24", "for + if 세기", "int", ["cnt = 0", "for x in [1, 5, 2, 8, 3, 9]:", "    if x > ▢:", "        cnt += 1", "steps = cnt"], "2", "기준보다 큰 수가 4개가 되려면?"),
    # 6칸 6문제
    ("A25", "sum", "int", ["steps = sum([1, 2, ▢])"], "3", "1 + 2 + ? = 6"),
    ("A26", "2차원 len", "int", ["grid = [[1, 2, 3],", "        [4, 5, 6]]", "steps = len(grid) * len(grid[▢])"], "0", "행 2개, 각 행의 원소 3개예요."),
    ("A27", "리스트 인덱스", "int", ["path = [2, 6, 4]", "steps = path[▢]"], "1", "인덱스는 0부터 시작해요."),
    ("A28", "리스트 곱셈", "int", ["steps = len([0, 0] * ▢)"], "3", "[0, 0] * 2 는 원소 4개예요."),
    ("A29", "2차원 순회", "int", ["grid = [[1, 1],", "        [2, ▢]]", "total = 0", "for row in grid:", "    total += sum(row)", "steps = total"], "2", "모든 원소의 합이 6이 되려면?"),
    ("A30", "슬라이싱", "int", ["a = [1, 2, 3, 4, 5]", "steps = sum(a[:▢])"], "3", "a[:k]는 처음부터 k-1번 인덱스까지예요."),
]

BANKS = {"BEGINNER": BEGINNER, "INTERMEDIATE": INTERMEDIATE, "ADVANCED": ADVANCED}


class TooLong(Exception):
    pass


def run(lines, answer):
    """빈칸에 answer를 넣고 실제로 실행한 steps 결과. 문제 데이터는 이 파일에 직접 쓴 고정 코드뿐이다."""
    src = "\n".join(lines).replace("▢", answer)
    env = {"__builtins__": dict(BUILTINS)}
    count = 0

    def tracer(frame, event, arg):
        nonlocal count
        if event == "line":
            count += 1
            if count > MAX_TRACE_LINES:
                raise TooLong
        return tracer

    sys.settrace(tracer)
    try:
        exec(compile(src, "<maze>", "exec"), env)
    except TooLong:
        return {"err": "TooLong"}
    except Exception as exc:  # noqa: BLE001 - 오답이 낸 런타임 오류도 결과표에 그대로 담는다.
        return {"err": type(exc).__name__}
    finally:
        sys.settrace(None)
    v = env.get("steps")
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return {"err": "TypeError"}
    if isinstance(v, float):
        return {"float": v}
    return {"int": v}


def walk(level):
    """구간대로 걸었을 때 벽에 부딪히지 않고 출구에 도착하는지 확인한다."""
    grid = level["map"]
    n = len(grid)
    pos = next((r, c) for r in range(n) for c in range(n) if grid[r][c] == "S")
    delta = {"up": (-1, 0), "down": (1, 0), "left": (0, -1), "right": (0, 1)}
    for direction, steps in level["segments"]:
        dr, dc = delta[direction]
        for _ in range(steps):
            r, c = pos[0] + dr, pos[1] + dc
            if not (0 <= r < n and 0 <= c < n) or grid[r][c] == "#":
                sys.exit(f"{level['name']}: {direction} {steps} 구간에서 벽에 부딪힘")
            pos = (r, c)
    if grid[pos[0]][pos[1]] != "E":
        sys.exit(f"{level['name']}: 마지막 구간이 출구에 도착하지 않음")


def build_problems(key, bank, level):
    need = {}
    for _, steps in level["segments"]:
        need[steps] = need.get(steps, 0) + 1
    out, seen = [], set()
    for pid, concept, kind, lines, ans, hint in bank:
        if pid in seen:
            sys.exit(f"{pid}: 문제 ID 중복")
        seen.add(pid)
        res = run(lines, ans)
        if res.get("int") not in need:
            sys.exit(f"{pid}: 대표 정답 {ans!r} 의 결과 {res} 가 구간 칸 수 {sorted(need)} 에 없음")
        target = res["int"]
        outcomes = {c: run(lines, c) for c in CANDIDATES[kind]}
        loops = [c for c, r in outcomes.items() if r.get("err") == "TooLong"]
        if loops:
            sys.exit(f"{pid}: 입력 {loops} 가 무한 루프를 만듦")
        accepted = [c for c, r in outcomes.items() if r.get("int") == target]
        out.append({"id": pid, "concept": concept, "kind": kind, "lines": lines, "ans": ans,
                    "accepted": accepted, "steps": target, "hint": hint, "outcomes": outcomes})
    have = {}
    for p in out:
        have[p["steps"]] = have.get(p["steps"], 0) + 1
    for steps, count in need.items():
        if have.get(steps, 0) < count:
            sys.exit(f"{key}: {steps}칸 문제가 {have.get(steps, 0)}개라 한 판({count}개)을 채울 수 없음")
    return out, have


def main():
    data = {
        "version": 1, "title": TITLE, "sourceType": SOURCE_TYPE, "skillCategory": SKILL_CATEGORY, "hearts": HEARTS,
        # 마이페이지 XP 내역 라벨용 작은 표. 프론트가 이 키만 import해 문제은행 전체를 번들에 넣지 않는다.
        "difficultyNames": {key: level["name"] for key, level in LEVELS.items()},
        "candidates": CANDIDATES, "levels": {},
    }
    for key, level in LEVELS.items():
        walk(level)
        problems, have = build_problems(key, BANKS[key], level)
        data["levels"][key] = {**level, "problems": problems}
        print(f"{key} {level['name']}: {len(problems)}문제, 칸 수별 {dict(sorted(have.items()))}")
        for p in problems:
            print(f"  {p['id']} {p['steps']}칸 {p['concept']} 정답: {', '.join(p['accepted'])}")
    OUT.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"저장: {OUT} ({OUT.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
