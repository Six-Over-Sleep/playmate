"""학습실 업무 로직."""
from app.core.db_connect import db_cursor
from app.repositories import quiz_repository
from app.services.quiz_xp_service import award_quiz_xp, category_xp_progress
from app.schemas.quiz import QuizCategory, QuizCategoryListResponse

QUIZ_SIZE = 20


def list_categories(member_id: int) -> QuizCategoryListResponse:
    with db_cursor(read_only=True) as cursor:
        rows = quiz_repository.list_categories(cursor)
        progress = {r["category_code"]: r for r in category_xp_progress(cursor, member_id)}
    return QuizCategoryListResponse(items=[
        QuizCategory(**dict(row), can_start=row["question_count"] >= QUIZ_SIZE,
                     **{k: progress[row["category_code"]][k] for k in ("today_xp", "daily_limit", "daily_remaining_xp", "xp_per_correct")})
        for row in rows
    ])


from fastapi import HTTPException
from app.schemas.quiz import QuizSession, QuizSubmitRequest, QuizResult


def _owned_session(cursor, session_id, member_id, *, lock=False):
    session = quiz_repository.get_session(cursor, session_id, member_id, lock=lock)
    if session is None:
        raise HTTPException(404, '응시 세션을 찾을 수 없습니다.')
    return session


def _session_response(cursor, session):
    return QuizSession(**dict(session), questions=quiz_repository.get_questions(cursor, session['session_id']))


def start_session(member_id: int, category_code: str):
    with db_cursor(commit=True) as cursor:
        if not quiz_repository.active_category(cursor, category_code):
            raise HTTPException(404, '활성 카테고리를 찾을 수 없습니다.')
        questions = quiz_repository.random_questions(cursor, category_code, QUIZ_SIZE)
        if len(questions) != QUIZ_SIZE:
            raise HTTPException(409, '출제 가능한 문제가 20개 미만입니다.')
        session = quiz_repository.create_session(cursor, member_id, category_code)
        quiz_repository.save_questions(cursor, session['session_id'], questions)
        return _session_response(cursor, session)


def get_session(member_id: int, session_id: int):
    with db_cursor() as cursor:
        session = _owned_session(cursor, session_id, member_id, lock=True)
        return _session_response(cursor, session)


def _result(cursor, session):
    if session['status'] != 'completed':
        raise HTTPException(409, '아직 제출되지 않은 응시입니다.')
    total = session['total_questions']
    correct = session['correct_count']
    return QuizResult(**dict(session), incorrect_count=total-correct, score=round(correct/total*100, 2),
        questions=quiz_repository.get_questions(cursor, session['session_id'], reveal=True))


def submit_session(member_id: int, session_id: int, payload: QuizSubmitRequest):
    answers = {a.question_id: a.selected_answer for a in payload.answers}
    if len(answers) != QUIZ_SIZE:
        raise HTTPException(422, '중복 답안 없이 20문항을 제출해야 합니다.')
    with db_cursor(commit=True) as cursor:
        session = _owned_session(cursor, session_id, member_id, lock=True)
        questions = quiz_repository.get_questions(cursor, session_id)
        if set(answers) != {q['question_id'] for q in questions}:
            raise HTTPException(422, '출제된 문제 ID와 제출 답안이 일치하지 않습니다.')
        if session['status'] == 'completed':
            if any(answers[q['question_id']] != q['selected_answer'] for q in questions):
                raise HTTPException(409, '이미 제출된 답안은 변경할 수 없습니다.')
            return _result(cursor, session)
        if session['status'] != 'in_progress':
            raise HTTPException(409, '제출 가능한 응시 상태가 아닙니다.')
        quiz_repository.save_answers(cursor, session_id, answers)
        # is_correct is a PostgreSQL generated column; do not write it directly.
        session = quiz_repository.complete_session(cursor, session_id)
        earned = award_quiz_xp(cursor, member_id, session_id)
        session = quiz_repository.set_earned_xp(cursor, session_id, earned)
        return _result(cursor, session)


def get_result(member_id: int, session_id: int):
    with db_cursor() as cursor:
        session = _owned_session(cursor, session_id, member_id, lock=True)
        return _result(cursor, session)
