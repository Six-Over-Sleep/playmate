export const typingLevels = [
  {
    difficulty: '하',
    description: '여러 줄 코드와 파이썬 문법',
    problems: [
      {
        title: '합격 점수의 평균 구하기',
        code: `scores = [72, 88, 65, 94, 81]
passed = [score for score in scores if score >= 80]
average = sum(passed) / len(passed)
print(f"{len(passed)} passed, average={average:.1f}")`,
      },
      {
        title: '태그 정리하고 중복 제거하기',
        code: `raw = " Python, API, python, Git, api "
parts = [part.strip().lower() for part in raw.split(",")]
tags = list(dict.fromkeys(parts))
print(" | ".join(tags))`,
      },
      {
        title: '이름과 점수를 표로 출력하기',
        code: `users = ["Mina", "Jin", "Sora"]
scores = [90, 83, 95]
ranking = dict(zip(users, scores))
for user, score in ranking.items():
    print(f"{user:<5} {score:>3}")`,
      },
      {
        title: '최근 기록을 역순으로 꺼내기',
        code: `events = ["start", "read", "write", "save", "stop"]
latest = events[-3:][::-1]
labels = [event.upper() for event in latest]
print(" -> ".join(labels))`,
      },
      {
        title: '재고가 부족한 품목 추리기',
        code: `stock = {"pen": 12, "paper": 3, "ink": 0}
needed = {}
for name, count in stock.items():
    if count < 5:
        needed[name] = 5 - count
print(needed)`,
      },
      {
        title: '예약 목록에 번호 붙이기',
        code: `names = ["  JIN", "mina ", " SORA "]
clean = [name.strip().title() for name in names]
for number, name in enumerate(clean, start=1):
    print(f"{number:02d}. {name}")`,
      },
      {
        title: '필수 설정이 있는지 확인하기',
        code: `config = {"host": "local", "port": 8080, "debug": False}
required = ("host", "port", "timeout")
missing = [key for key in required if key not in config]
status = "ready" if not missing else ", ".join(missing)
print(status)`,
      },
      {
        title: '새로 들어온 항목 비교하기',
        code: `before = {"api", "web", "docs"}
after = {"api", "docs", "worker", "tests"}
added = sorted(after - before)
removed = sorted(before - after)
print({"added": added, "removed": removed})`,
      },
      {
        title: '점수와 이름을 기준으로 정렬하기',
        code: `items = [("Jin", 82), ("Mina", 95), ("Ara", 95)]
ordered = sorted(items, key=lambda item: (-item[1], item[0]))
for name, score in ordered:
    print(f"{score}: {name}")`,
      },
      {
        title: '정수가 아닌 입력 처리하기',
        code: `raw = "8, 13, none, 21"
numbers = []
for part in raw.split(","):
    try:
        numbers.append(int(part.strip()))
    except ValueError:
        continue
print(sum(numbers), len(numbers))`,
      },
    ],
  },
  {
    difficulty: '중',
    description: '함수·자료구조·예외 처리',
    problems: [
      {
        title: '로그 수준별 건수 세기',
        code: `def count_levels(lines):
    counts = {}
    for line in lines:
        level, _, message = line.partition(":")
        if not message.strip():
            continue
        key = level.strip().upper()
        counts[key] = counts.get(key, 0) + 1
    return counts

logs = ["info: ok", "warn: slow", "info: done"]
print(count_levels(logs))`,
      },
      {
        title: '확장자별로 파일 묶기',
        code: `from collections import defaultdict

def group_files(names):
    groups = defaultdict(list)
    for name in names:
        stem, dot, ext = name.rpartition(".")
        key = ext.lower() if dot and stem else "(none)"
        groups[key].append(name)
    return dict(groups)

files = ["main.py", "notes.MD", "README", "test.py"]
print(group_files(files))`,
      },
      {
        title: 'CSV 행에서 유효한 레코드만 읽기',
        code: `def parse_rows(rows):
    records = []
    for row in rows:
        name, sep, raw_score = row.partition(",")
        if not sep or not name.strip():
            continue
        try:
            score = int(raw_score.strip())
        except ValueError:
            continue
        records.append((name.strip(), score))
    return records

print(parse_rows(["Jin, 82", "bad", "Mina, 91"]))`,
      },
      {
        title: '목록을 일정한 크기로 나누기',
        code: `def chunked(items, size):
    if size <= 0:
        raise ValueError("size must be positive")
    for start in range(0, len(items), size):
        yield items[start:start + size]

values = list(range(1, 9))
for index, group in enumerate(chunked(values, 3), 1):
    print(f"batch {index}: {group}")`,
      },
      {
        title: '공동 순위가 있는 점수표 만들기',
        code: `def rank_scores(scores):
    ordered = sorted(scores.items(), key=lambda row: -row[1])
    rank, previous = 0, None
    for index, (name, score) in enumerate(ordered, 1):
        if score != previous:
            rank = index
        yield rank, name, score
        previous = score

scores = {"Mina": 95, "Ara": 95, "Jin": 82}
print(list(rank_scores(scores)))`,
      },
      {
        title: '인접한 값의 변화량 계산하기',
        code: `def describe_changes(values):
    changes = []
    pairs = zip(values, values[1:])
    for index, (left, right) in enumerate(pairs, 1):
        delta = right - left
        sign = "up" if delta > 0 else "down" if delta < 0 else "flat"
        changes.append((index, sign, abs(delta)))
    return changes

print(describe_changes([12, 15, 15, 9, 11]))`,
      },
      {
        title: '최근 요청의 평균 응답 시간 구하기',
        code: `from collections import deque

def rolling_mean(values, size):
    window = deque()
    total = 0
    for value in values:
        window.append(value)
        total += value
        if len(window) > size:
            total -= window.popleft()
        yield round(total / len(window), 1)

print(list(rolling_mean([120, 80, 95, 105, 140], 3)))`,
      },
      {
        title: '팀별 작업 시간 합산하기',
        code: `def summarize(entries):
    summary = {}
    for team, minutes in entries:
        if minutes < 0:
            continue
        initial = {"count": 0, "minutes": 0}
        row = summary.setdefault(team, initial)
        row["count"] += 1
        row["minutes"] += minutes
    return summary

print(summarize([("api", 30), ("web", 15), ("api", 20)]))`,
      },
      {
        title: '공통 태그로 검색 결과 거르기',
        code: `def find_matches(records, query):
    required = set(query.lower().split())
    results = []
    for title, tags in records:
        available = {tag.lower() for tag in tags}
        if required <= available:
            results.append(title)
    return results

items = [("Guide", ["Python", "API"]), ("Notes", ["Git"])]
print(find_matches(items, "python api"))`,
      },
      {
        title: '연속된 문자를 길이와 함께 저장하기',
        code: `from itertools import groupby

def encode_runs(text):
    encoded = []
    for character, run in groupby(text):
        count = sum(1 for _ in run)
        encoded.append(f"{character}:{count}")
    return "|".join(encoded)

print(encode_runs("aaabbccccaa"))`,
      },
    ],
  },
  {
    difficulty: '상',
    description: '중첩 로직과 알고리즘',
    problems: [
      {
        title: '그래프의 최단 이동 횟수 구하기',
        code: `from collections import deque

def shortest_hops(graph, start, goal):
    queue = deque([(start, 0)])
    seen = {start}
    while queue:
        node, distance = queue.popleft()
        if node == goal:
            return distance
        for neighbor in graph.get(node, ()):
            if neighbor not in seen:
                seen.add(neighbor)
                queue.append((neighbor, distance + 1))
    return -1

edges = {"a": ["b", "c"], "b": ["d"], "c": ["e"]}
print(shortest_hops(edges, "a", "d"))`,
      },
      {
        title: '목표 금액을 만드는 최소 동전 수 구하기',
        code: `def min_coins(coins, amount):
    unreachable = amount + 1
    best = [0] + [unreachable] * amount
    for total in range(1, amount + 1):
        for coin in coins:
            if coin <= total:
                candidate = best[total - coin] + 1
                best[total] = min(best[total], candidate)
    if best[amount] == unreachable:
        return -1
    return best[amount]

print(min_coins([1, 3, 4], 6))`,
      },
      {
        title: '정렬된 배열에서 값의 범위 찾기',
        code: `def boundary(values, target, right=False):
    left, stop = 0, len(values)
    while left < stop:
        middle = (left + stop) // 2
        value = values[middle]
        if value < target or (right and value == target):
            left = middle + 1
        else:
            stop = middle
    return left

values = [1, 3, 3, 3, 5, 8]
first = boundary(values, 3)
last = boundary(values, 3, right=True)
print(values[first:last])`,
      },
      {
        title: '겹치는 시간 구간 합치기',
        code: `def merge_intervals(intervals):
    merged = []
    for start, stop in sorted(intervals):
        if not merged or start > merged[-1][1]:
            merged.append((start, stop))
        else:
            previous_start, previous_stop = merged[-1]
            new_stop = max(previous_stop, stop)
            merged[-1] = (previous_start, new_stop)
    return merged

slots = [(8, 10), (2, 5), (4, 7), (10, 12), (1, 2)]
print(merge_intervals(slots))`,
      },
      {
        title: '스택으로 괄호 균형 검사하기',
        code: `def balanced(text):
    pairs = {")": "(", "]": "[", "}": "{"}
    openings = set(pairs.values())
    stack = []
    for character in text:
        if character in openings:
            stack.append(character)
        elif character in pairs:
            if not stack or stack.pop() != pairs[character]:
                return False
    return not stack

print(balanced("func([1, {2: 3}])"))`,
      },
      {
        title: '격자에서 연결된 칸의 크기 구하기',
        code: `def area(grid, start):
    pending, seen = [start], set()
    steps = ((1, 0), (-1, 0), (0, 1), (0, -1))
    while pending:
        row, col = pending.pop()
        if not (0 <= row < len(grid) and 0 <= col < len(grid[0])):
            continue
        if (row, col) in seen or grid[row][col] == 0:
            continue
        seen.add((row, col))
        for dr, dc in steps:
            pending.append((row + dr, col + dc))
    return len(seen)

grid = [[1, 1, 0], [0, 1, 1], [1, 0, 0]]
print(area(grid, (0, 0)))`,
      },
      {
        title: '선행 작업 순서 계산하기',
        code: `from collections import deque

def order_tasks(graph):
    indegree = dict.fromkeys(graph, 0)
    for children in graph.values():
        for child in children:
            indegree[child] = indegree.get(child, 0) + 1
    ready = deque(node for node, count in indegree.items() if not count)
    ordered = []
    while ready:
        node = ready.popleft()
        ordered.append(node)
        for child in graph.get(node, ()):
            indegree[child] -= 1
            if not indegree[child]:
                ready.append(child)
    return ordered if len(ordered) == len(indegree) else []

graph = {"design": ["build"], "build": ["test"]}
print(order_tasks(graph))`,
      },
      {
        title: '최근 사용한 값만 캐시에 남기기',
        code: `from collections import OrderedDict

def access_cache(history, capacity):
    cache = OrderedDict()
    hits = 0
    for key in history:
        if key in cache:
            hits += 1
            cache.move_to_end(key)
        else:
            cache[key] = None
            if len(cache) > capacity:
                cache.popitem(last=False)
    return hits, list(cache)

print(access_cache(["a", "b", "a", "c", "d", "a"], 3))`,
      },
      {
        title: '재귀로 중첩 목록 펼치기',
        code: `def flatten(items, max_depth=None):
    for item in items:
        if isinstance(item, list) and max_depth != 0:
            limit = None if max_depth is None else max_depth - 1
            yield from flatten(item, max_depth=limit)
        else:
            yield item

nested = [1, [2, [3, 4]], [], [5, [6]]]
for depth in (0, 1, None):
    result = list(flatten(nested, max_depth=depth))
    print(f"{depth=}: {result}")`,
      },
      {
        title: '목표 합과 같은 연속 구간 개수 세기',
        code: `from collections import defaultdict

def count_ranges(values, target):
    seen = defaultdict(int)
    seen[0] = 1
    prefix = matches = 0
    for value in values:
        prefix += value
        matches += seen[prefix - target]
        seen[prefix] += 1
    return matches

dataset = [3, -1, -2, 4, 2, -4, 2]
for target in (0, 2, 4):
    print(f"{target}: {count_ranges(dataset, target)}")`,
      },
    ],
  },
]

export function shuffleTypingProblems(problems, previousProblem) {
  const shuffled = [...problems]
  for (let index = shuffled.length - 1; index > 0; index -= 1) {
    const otherIndex = Math.floor(Math.random() * (index + 1))
    const problem = shuffled[index]
    shuffled[index] = shuffled[otherIndex]
    shuffled[otherIndex] = problem
  }

  if (shuffled.length > 1 && shuffled[0] === previousProblem) {
    const otherIndex = 1 + Math.floor(Math.random() * (shuffled.length - 1))
    shuffled[0] = shuffled[otherIndex]
    shuffled[otherIndex] = previousProblem
  }

  return shuffled
}
