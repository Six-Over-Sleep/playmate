// 각 단계의 원본 블록은 완성 순서다. 화면에는 initial 순서로만 제시한다.
function lesson(id, lines, initial, content) {
  const blocks = lines.map((line, index) => ({
    id: `t${id}-${index}`,
    indent: line.startsWith('    ') ? 1 : 0,
    code: line.trimStart(),
  }))
  return { ...content, blocks, initial: initial.map((i) => blocks[i].id) }
}

export const lessons = [
  lesson(1, ['tag = "북"', 'tag += "쪽"', 'print("↗", tag)'], [2, 0, 1], {
    title: '방향 이름표 완성',
    concept: 'Python은 위에서 아래로 실행돼요. =로 변수에 글자를 저장하고 +=로 뒤에 더 붙일 수 있어요.',
    task: '방향 이름을 완성한 뒤 화살표와 함께 출력하세요.',
    output: '↗ 북쪽',
    summary: 'tag에 저장한 “북”에 “쪽”을 붙여 완성한 값을 출력했어요.',
    feedback: [
      '아직 tag에 값이 없어요. 글자를 붙이기 전에 무엇을 저장해야 할까요?',
      'print는 그 순간의 값을 보여줘요. 방향 이름이 완성된 뒤에 출력해 보세요.',
      '아직 tag가 만들어지지 않았어요. 출력할 글자를 먼저 저장해 보세요.',
    ],
  }),
  lesson(2, ['pin = "◇"', 'if pin == "◇":', '    pin = "◆"', 'print("표식", pin)'], [3, 1, 0, 2], {
    title: '마름모 표식 바꾸기',
    concept: 'if는 조건이 맞을 때만 바로 아래 들여쓴 줄을 실행해요. 들여쓰기가 끝나면 조건문 밖으로 나와요.',
    task: '빈 마름모일 때만 채운 마름모로 바꾸고, 조건문 밖에서 표식을 출력하세요.',
    output: '표식 ◆',
    summary: '조건이 맞아서 들여쓴 줄에서 표식이 바뀌었고, 조건문 밖에서 출력했어요.',
    feedback: [
      '들여쓴 줄이 if와 떨어져 있어요. 조건이 맞을 때 실행할 줄을 if 바로 아래에 놓아 보세요.',
      '조건을 비교하려면 pin에 먼저 값이 있어야 해요. 처음 표식을 어디서 정하나요?',
      '표식을 확인하기 전에 출력하고 있어요. 바뀐 값을 보려면 언제 출력해야 할까요?',
    ],
  }),
  lesson(3, ['span = 1', 'for tile in ("..", "..."):', '    span += len(tile)', 'print("길이", span)'], [3, 1, 0, 2], {
    title: '타일 길이 누적',
    concept: 'for는 타일마다 들여쓴 줄을 반복해요. len은 글자 수를 세고, +=는 그 수를 기존 값에 더해요.',
    task: '시작 길이 1에 두 타일의 글자 수를 더한 뒤 전체 길이를 한 번 출력하세요.',
    output: '길이 6',
    summary: '처음 길이 1에 2와 3을 차례로 더하고 반복이 끝난 뒤 6을 출력했어요.',
    feedback: [
      '타일마다 길이를 더해야 해요. 반복할 줄이 for 바로 아래에 들여써져 있나요?',
      '길이를 더하려면 시작값이 필요해요. 반복하기 전에 span을 준비해 보세요.',
      '모든 타일을 세기 전에 출력하고 있어요. 반복이 끝난 뒤 전체 길이를 확인해 보세요.',
    ],
  }),
]
