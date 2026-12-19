export const typingLevels = [
  {
    difficulty: '하',
    description: '한 줄 코드',
    problems: [
      { title: '인사 출력하기', code: 'print("Hello, Python!")' },
      { title: '점수 저장하기', code: 'score = 10 + 5' },
      { title: '좋아하는 색 목록', code: 'colors = ["red", "blue", "green"]' },
      { title: '문자열을 대문자로 바꾸기', code: 'print("python".upper())' },
      { title: '리스트 길이 구하기', code: 'count = len([2, 4, 6, 8])' },
      { title: '나머지 구하기', code: 'remainder = 17 % 5' },
      { title: '라운드 번호 넣기', code: 'print(f"Round {1}")' },
      { title: '두 값 비교하기', code: 'is_equal = (5 == 8)' },
      { title: '문자열 앞뒤 공백 지우기', code: 'print("  hello  ".strip())' },
      { title: '마지막 글자 찾기', code: 'last = "Python"[-1]' },
    ],
  },
  {
    difficulty: '중',
    description: '줄바꿈과 한 단계 들여쓰기',
    problems: [
      {
        title: '반복문으로 숫자 출력하기',
        code: `for number in range(3):
    print(number)`,
      },
      {
        title: '합격 여부 확인하기',
        code: `score = 82
if score >= 70:
    print("Pass")
else:
    print("Try again")`,
      },
      {
        title: '리스트의 합 구하기',
        code: `total = 0
for value in [3, 5, 7]:
    total += value

print(total)`,
      },
      {
        title: '이름과 점수 출력하기',
        code: `scores = {"Mina": 90, "Jin": 85}
for name, score in scores.items():
    print(f"{name}: {score}")`,
      },
      {
        title: '남은 횟수 세기',
        code: `remaining = 3
while remaining > 0:
    print(remaining)
    remaining -= 1

print("Go!")`,
      },
      {
        title: '단어마다 글자 수 출력하기',
        code: `words = "learn code repeat".split()
for word in words:
    print(word, len(word))`,
      },
      {
        title: '할 일에 순번 붙이기',
        code: `tasks = ["Read", "Write", "Review"]
for index, task in enumerate(tasks, 1):
    print(f"{index}. {task}")`,
      },
      {
        title: '제곱수 목록 만들기',
        code: `squares = []
for number in range(1, 5):
    squares.append(number ** 2)

print(squares)`,
      },
      {
        title: '할인 금액 적용하기',
        code: `price = 12000
if price >= 10000:
    price -= 1000

print(price)`,
      },
      {
        title: '두 배로 만드는 함수',
        code: `def double(number):
    return number * 2

print(double(7))`,
      },
    ],
  },
  {
    difficulty: '상',
    description: '함수와 중첩 들여쓰기',
    problems: [
      {
        title: '함수로 짝수 출력하기',
        code: `def print_even_numbers(limit):
    for number in range(limit):
        if number % 2 == 0:
            print(number)

print_even_numbers(6)`,
      },
      {
        title: '모음 개수 세기',
        code: `def count_vowels(text):
    count = 0
    for letter in text.lower():
        if letter in "aeiou":
            count += 1
    return count

print(count_vowels("Hello"))`,
      },
      {
        title: '표에서 목표 값 찾기',
        code: `def find_cell(grid, target):
    for row, values in enumerate(grid):
        for column, value in enumerate(values):
            if value == target:
                return row, column
    return None

print(find_cell([[1, 2], [3, 4]], 3))`,
      },
      {
        title: '중복 값 걸러내기',
        code: `def unique_values(values):
    seen = set()
    result = []
    for value in values:
        if value not in seen:
            seen.add(value)
            result.append(value)
    return result

print(unique_values([3, 1, 3, 2]))`,
      },
      {
        title: '두 수의 나눗셈 결과 구하기',
        code: `def safe_divide(pairs):
    results = []
    for left, right in pairs:
        try:
            results.append(left / right)
        except ZeroDivisionError:
            results.append(None)
    return results

print(safe_divide([(6, 3), (4, 0)]))`,
      },
      {
        title: '단어를 첫 글자로 묶기',
        code: `def group_words(words):
    groups = {}
    for word in words:
        if word:
            initial = word[0].lower()
            groups.setdefault(initial, []).append(word)
    return groups

print(group_words(["Ant", "bee", "ape"]))`,
      },
      {
        title: '구구단의 일부 출력하기',
        code: `def print_table(start, stop):
    for left in range(start, stop):
        for right in range(1, 4):
            product = left * right
            print(f"{left} x {right} = {product}")

print_table(2, 5)`,
      },
      {
        title: '잔액을 넘는 지출 건너뛰기',
        code: `def remaining_balance(balance, costs):
    for cost in costs:
        if cost > balance:
            continue
        balance -= cost
    return balance

print(remaining_balance(50, [20, 40, 5]))`,
      },
      {
        title: '표 안의 모든 숫자 더하기',
        code: `def sum_grid(rows):
    total = 0
    for row in rows:
        for value in row:
            total += value
    return total

print(sum_grid([[1, 2], [3, 4]]))`,
      },
      {
        title: '가장 많이 나온 단어 찾기',
        code: `def most_common(words):
    counts = {}
    for word in words:
        counts[word] = counts.get(word, 0) + 1
    if counts:
        return max(counts, key=counts.get)
    return None

print(most_common(["sun", "rain", "sun"]))`,
      },
    ],
  },
]
