"""학습실 데이터 조회 SQL."""


def list_categories(cursor):
    """활성 카테고리와 출제 가능한 문제 수를 조회한다."""
    cursor.execute(
        """
        SELECT c.category_code, c.category_name, c.description,
               c.display_order, COUNT(q.question_id) AS question_count
        FROM public.quiz_categories AS c
        LEFT JOIN public.quiz_questions AS q
          ON q.category_code = c.category_code AND q.is_active = TRUE
        WHERE c.is_active = TRUE
        GROUP BY c.category_code, c.category_name, c.description, c.display_order
        ORDER BY c.display_order, c.category_code
        """
    )
    return cursor.fetchall()


def active_category(cursor, category_code):
    cursor.execute('SELECT 1 FROM public.quiz_categories WHERE category_code = %s AND is_active = TRUE', (category_code,))
    return cursor.fetchone() is not None


def random_questions(cursor, category_code, size):
    cursor.execute('''SELECT question_id, correct_answer FROM public.quiz_questions
        WHERE category_code = %s AND is_active = TRUE ORDER BY RANDOM() LIMIT %s''', (category_code, size))
    return cursor.fetchall()


def create_session(cursor, member_id, category_code):
    cursor.execute('''INSERT INTO public.quiz_sessions (member_id, category_code)
        VALUES (%s, %s) RETURNING session_id, category_code, status, total_questions, started_at''', (member_id, category_code))
    return cursor.fetchone()


def save_questions(cursor, session_id, questions):
    cursor.executemany('''INSERT INTO public.quiz_answers
        (session_id, question_id, question_order, correct_answer_snapshot)
        VALUES (%s, %s, %s, %s)''', [(session_id, q['question_id'], i, q['correct_answer']) for i,q in enumerate(questions, 1)])


def get_session(cursor, session_id, member_id, *, lock=False):
    sql = '''SELECT session_id, category_code, status, total_questions, correct_count,
        xp_earned, started_at, submitted_at FROM public.quiz_sessions
        WHERE session_id = %s AND member_id = %s'''
    if lock:
        sql += ' FOR UPDATE'
    cursor.execute(sql, (session_id, member_id))
    return cursor.fetchone()


def get_questions(cursor, session_id, *, reveal=False):
    sql = '''SELECT a.question_id, a.question_order, q.difficulty, q.question_text,
        q.option_1, q.option_2, q.option_3, q.option_4, a.selected_answer'''
    if reveal:
        sql += ', a.correct_answer_snapshot AS correct_answer, a.is_correct, q.explanation'
    sql += ''' FROM public.quiz_answers a JOIN public.quiz_questions q ON q.question_id = a.question_id
        WHERE a.session_id = %s ORDER BY a.question_order'''
    cursor.execute(sql, (session_id,))
    return cursor.fetchall()


def save_answers(cursor, session_id, answers):
    cursor.executemany('''UPDATE public.quiz_answers SET selected_answer = %s, answered_at = NOW()
        WHERE session_id = %s AND question_id = %s''', [(value, session_id, key) for key,value in answers.items()])


def complete_session(cursor, session_id):
    cursor.execute('''UPDATE public.quiz_sessions SET status = 'completed', submitted_at = NOW(),
        correct_count = (SELECT COUNT(*) FROM public.quiz_answers WHERE session_id = %s AND is_correct IS TRUE)
        WHERE session_id = %s RETURNING session_id, category_code, status, total_questions,
        correct_count, xp_earned, started_at, submitted_at''', (session_id, session_id))
    return cursor.fetchone()


def set_earned_xp(cursor, session_id, earned):
    cursor.execute("""UPDATE public.quiz_sessions SET xp_earned = %s
        WHERE session_id = %s RETURNING session_id, category_code, status, total_questions,
        correct_count, xp_earned, started_at, submitted_at""", (earned, session_id))
    return cursor.fetchone()
