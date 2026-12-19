export const typingProblems = [
  {
    difficulty: '하',
    title: '인사 출력하기',
    description: '한 줄 코드',
    code: 'print("Hello, Python!")',
  },
  {
    difficulty: '중',
    title: '반복문으로 숫자 출력하기',
    description: '줄바꿈과 한 단계 들여쓰기',
    code: 'for number in range(3):\n    print(number)',
  },
  {
    difficulty: '상',
    title: '함수로 짝수 출력하기',
    description: '함수와 중첩 들여쓰기',
    code: [
      'def print_even_numbers(limit):',
      '    for number in range(limit):',
      '        if number % 2 == 0:',
      '            print(number)',
      '',
      'print_even_numbers(6)',
    ].join('\n'),
  },
]
