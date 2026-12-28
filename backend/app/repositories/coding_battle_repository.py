"""코딩 배틀 문제 조회 및 경기 스냅샷 생성."""

DIFFICULTIES = {
    "easy": 1,
    "normal": 3,
    "hard": 5,
}


def select_random_problem(cursor, difficulty: str) -> dict | None:
    """매칭 완료 시 서버에서 문제 하나를 선택한다."""

    if (
        not isinstance(difficulty, str)
        or difficulty not in DIFFICULTIES
    ):
        raise ValueError("Invalid battle difficulty")

    cursor.execute(
        """
        SELECT
            g.game_id,
            jsonb_build_object(
                'rules', g.rules->'coding_battle',
                'problem', jsonb_build_object(
                    'question_id', q.question_id,
                    'difficulty', q.difficulty,
                    'prompt', q.prompt,
                    'public_payload', q.public_payload,
                    'answer_key', q.answer_key,
                    'judge_config', q.judge_config
                )
            ) AS rules_snapshot

        FROM public.game_questions AS q

        JOIN public.games AS g
            ON g.game_id = q.game_id

        WHERE g.slug = 'code-challenge'
          AND g.game_type = 'CODE'
          AND g.status = 'PUBLISHED'
          AND 'DUEL' = ANY(g.supported_modes)
          AND jsonb_typeof(g.rules->'coding_battle') = 'object'
          AND q.question_type = 'CODE'
          AND q.category_code = 'PYTHON'
          AND q.status = 'PUBLISHED'
          AND q.difficulty = %s
          AND q.answer_key IS NOT NULL
          AND q.judge_config IS NOT NULL

        ORDER BY RANDOM()
        LIMIT 1
        FOR SHARE OF g, q
        """,
        (DIFFICULTIES[difficulty],),
    )

    row = cursor.fetchone()

    return dict(row) if row is not None else None