"""All user-specific reads are scoped to the authenticated member."""

# Latest completed attempt determines mastery. An earlier error keeps the item in
# the note even after mastery; a later error reopens it. Saved reviews count too.
WRONG_CTE = """
WITH attempts AS (
 SELECT a.question_id, a.is_correct, s.submitted_at AS ts, 0 AS source, s.session_id AS attempt_id
 FROM public.quiz_sessions s JOIN public.quiz_answers a USING(session_id)
 WHERE s.member_id=%s AND s.status='completed' AND a.selected_answer IS NOT NULL
 UNION ALL
 SELECT a.question_id, a.is_correct, s.submitted_at, 1, s.review_id
 FROM public.quiz_review_sessions s JOIN public.quiz_review_answers a USING(review_id)
 WHERE s.member_id=%s AND s.submitted_at IS NOT NULL AND a.selected_answer IS NOT NULL
), ranked AS (
 SELECT *, row_number() OVER(PARTITION BY question_id ORDER BY ts DESC, source DESC, attempt_id DESC) AS rn,
        count(*) FILTER (WHERE is_correct IS FALSE) OVER(PARTITION BY question_id) AS wrong_count,
        max(ts) FILTER (WHERE is_correct IS FALSE) OVER(PARTITION BY question_id) AS last_wrong_at
 FROM attempts
), notes AS (
 SELECT question_id, wrong_count, last_wrong_at, ts AS last_attempt_at, is_correct AS mastered
 FROM ranked WHERE rn=1 AND wrong_count>0
)
"""


def wrong_summary(cursor, member_id):
    cursor.execute(WRONG_CTE + """
      SELECT c.category_code, c.category_name, count(n.question_id) AS total,
       count(n.question_id) FILTER(WHERE n.mastered IS FALSE) AS pending,
       count(n.question_id) FILTER(WHERE n.mastered IS TRUE) AS mastered
      FROM public.quiz_categories c LEFT JOIN public.quiz_questions q
        ON q.category_code=c.category_code AND q.is_active
      LEFT JOIN notes n ON n.question_id=q.question_id
      WHERE c.is_active GROUP BY c.category_code,c.category_name,c.display_order
      ORDER BY c.display_order,c.category_code""", (member_id, member_id))
    return cursor.fetchall()


def eligible_questions(cursor, member_id, mode, category, question_id):
    if mode == 'wrong':
        sql = WRONG_CTE + """SELECT q.question_id,q.correct_answer
          FROM notes n JOIN public.quiz_questions q USING(question_id)
          JOIN public.quiz_categories c USING(category_code)
          WHERE NOT n.mastered AND q.is_active AND c.is_active"""
        args = [member_id, member_id]
        order = ' ORDER BY n.last_attempt_at ASC,q.question_id'
    else:
        sql = """SELECT q.question_id,q.correct_answer FROM public.quiz_scraps s
          JOIN public.quiz_questions q USING(question_id) JOIN public.quiz_categories c USING(category_code)
          WHERE s.member_id=%s AND q.is_active AND c.is_active"""
        args = [member_id]
        order = ' ORDER BY s.created_at DESC,q.question_id'
    if category is not None:
        sql += ' AND q.category_code=%s'; args.append(category)
    if question_id is not None:
        sql += ' AND q.question_id=%s'; args.append(question_id)
    cursor.execute(sql + order + ' LIMIT 20', tuple(args))
    return cursor.fetchall()


def create_review(cursor, member_id, mode, category, questions):
    cursor.execute("""INSERT INTO public.quiz_review_sessions(member_id,mode,category_code,total_questions)
      VALUES(%s,%s,%s,%s) RETURNING review_id,mode,category_code,total_questions,started_at,submitted_at""",
      (member_id, mode, category, len(questions)))
    session = cursor.fetchone()
    cursor.executemany("""INSERT INTO public.quiz_review_answers(review_id,question_id,question_order,correct_answer_snapshot)
      VALUES(%s,%s,%s,%s)""", [(session['review_id'], q['question_id'], i, q['correct_answer']) for i,q in enumerate(questions, 1)])
    return session


def owned_review(cursor, member_id, review_id, lock=False):
    cursor.execute("""SELECT review_id,mode,category_code,total_questions,started_at,submitted_at
      FROM public.quiz_review_sessions WHERE review_id=%s AND member_id=%s""" + (' FOR UPDATE' if lock else ''), (review_id, member_id))
    return cursor.fetchone()


def review_questions(cursor, review_id, reveal=False, member_id=None):
    sql = """SELECT a.question_id,a.question_order,q.category_code,q.difficulty,q.question_text,
      q.option_1,q.option_2,q.option_3,q.option_4,a.selected_answer"""
    if reveal:
        sql += ', a.correct_answer_snapshot AS correct_answer,a.is_correct,q.explanation'
    prefix, args, join = "", [review_id], ""
    if member_id is not None:
        prefix, args = WRONG_CTE, [member_id, member_id, review_id]
        sql += ", COALESCE(n.wrong_count,0) AS wrong_count,n.last_wrong_at"
        join = " LEFT JOIN notes n ON n.question_id=a.question_id"
    cursor.execute(prefix + sql + " FROM public.quiz_review_answers a JOIN public.quiz_questions q USING(question_id)" + join +
                   " WHERE a.review_id=%s ORDER BY a.question_order", tuple(args))
    return cursor.fetchall()


def complete_review(cursor, review_id, answers):
    cursor.executemany('UPDATE public.quiz_review_answers SET selected_answer=%s WHERE review_id=%s AND question_id=%s',
                      [(v,review_id,k) for k,v in answers.items()])
    cursor.execute("""UPDATE public.quiz_review_sessions SET submitted_at=clock_timestamp() WHERE review_id=%s
      RETURNING review_id,mode,category_code,total_questions,started_at,submitted_at""", (review_id,))
    return cursor.fetchone()


def scrap_ids(cursor, member_id):
    cursor.execute('SELECT question_id FROM public.quiz_scraps WHERE member_id=%s ORDER BY question_id', (member_id,))
    return [r['question_id'] for r in cursor.fetchall()]


def add_scrap(cursor, member_id, question_id):
    cursor.execute("""SELECT 1 FROM public.quiz_questions q JOIN public.quiz_categories c USING(category_code)
      WHERE q.question_id=%s AND q.is_active AND c.is_active""", (question_id,))
    if cursor.fetchone() is None:
        return False
    cursor.execute('INSERT INTO public.quiz_scraps(member_id,question_id) VALUES(%s,%s) ON CONFLICT DO NOTHING', (member_id, question_id))
    return True


def remove_scrap(cursor, member_id, question_id):
    cursor.execute('DELETE FROM public.quiz_scraps WHERE member_id=%s AND question_id=%s', (member_id, question_id))


def list_scraps(cursor, member_id, category, page, size=20):
    base = """ FROM public.quiz_scraps s JOIN public.quiz_questions q USING(question_id)
      JOIN public.quiz_categories c USING(category_code) WHERE s.member_id=%s AND q.is_active AND c.is_active"""
    args = [member_id]
    if category is not None:
        base += ' AND q.category_code=%s'; args.append(category)
    cursor.execute('SELECT count(*) AS total' + base, tuple(args))
    total = cursor.fetchone()['total']
    cursor.execute('SELECT q.question_id,q.category_code,c.category_name,q.difficulty,q.question_text,s.created_at' + base +
                   ' ORDER BY s.created_at DESC,q.question_id LIMIT %s OFFSET %s', (*args,size,(page-1)*size))
    return {'items': cursor.fetchall(), 'total': total, 'page': page, 'page_size': size}


def stats(cursor, member_id, days):
    # Only completed regular quizzes count; review does not inflate stats or XP.
    cursor.execute("""SELECT c.category_code,c.category_name,
      count(s.session_id) AS session_count,COALESCE(sum(s.total_questions),0) AS answered,
      COALESCE(sum(s.correct_count),0) AS correct,COALESCE(sum(s.xp_earned),0) AS xp
      FROM public.quiz_categories c LEFT JOIN public.quiz_sessions s ON s.category_code=c.category_code
        AND s.member_id=%s AND s.status='completed'
        AND (%s=0 OR s.submitted_at >= (((CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Seoul')::date - (%s-1))::timestamp AT TIME ZONE 'Asia/Seoul'))
      GROUP BY c.category_code,c.category_name,c.display_order ORDER BY c.display_order,c.category_code""", (member_id,days,days))
    categories = cursor.fetchall()
    cursor.execute("""WITH calendar AS (SELECT (CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Seoul')::date - i AS day
      FROM generate_series(0,6) AS i), daily AS (
      SELECT (submitted_at AT TIME ZONE 'Asia/Seoul')::date AS day, sum(total_questions) AS answered,sum(correct_count) AS correct
      FROM public.quiz_sessions WHERE member_id=%s AND status='completed'
        AND submitted_at >= (((CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Seoul')::date - 6)::timestamp AT TIME ZONE 'Asia/Seoul')
      GROUP BY 1) SELECT calendar.day,coalesce(daily.answered,0) AS answered,coalesce(daily.correct,0) AS correct
      FROM calendar LEFT JOIN daily USING(day) ORDER BY day""", (member_id,))
    return categories, cursor.fetchall()
