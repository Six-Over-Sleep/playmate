from fastapi import HTTPException
from app.core.db_connect import db_cursor
from app.repositories import quiz_review_repository as repo


def wrong_summary(member_id):
    with db_cursor(read_only=True) as cursor:
        items = repo.wrong_summary(cursor, member_id)
        return {'items': items, **{key: sum(r[key] for r in items) for key in ('total','pending','mastered')}}


def validate_answers(payload, questions):
    answers = {a.question_id: a.selected_answer for a in payload.answers}
    if len(answers) != len(payload.answers) or set(answers) != {q['question_id'] for q in questions}:
        raise HTTPException(422, '출제된 모든 문제에 중복 없이 응답해야 합니다.')
    return answers


def _response(cursor, session, member_id):
    completed = session['submitted_at'] is not None
    questions = repo.review_questions(cursor, session['review_id'], reveal=completed,
                                      member_id=member_id if session['mode']=='wrong' else None)
    data = dict(session, status='completed' if completed else 'in_progress', questions=questions)
    if completed:
        correct = sum(q['is_correct'] is True for q in questions)
        data.update(correct_count=correct, incorrect_count=len(questions)-correct,
                    score=round(100*correct/len(questions),2), xp_earned=0)
    return data


def start_review(member_id, payload):
    with db_cursor(commit=True) as cursor:
        questions = repo.eligible_questions(cursor, member_id, payload.mode, payload.category_code, payload.question_id)
        if not questions:
            raise HTTPException(409, '복습할 수 있는 문제가 없습니다.')
        session = repo.create_review(cursor, member_id, payload.mode, payload.category_code, questions)
        return _response(cursor, session, member_id)


def get_review(member_id, review_id):
    with db_cursor(read_only=True) as cursor:
        session = repo.owned_review(cursor, member_id, review_id)
        if session is None:
            raise HTTPException(404, '복습 회차를 찾을 수 없습니다.')
        return _response(cursor, session, member_id)


def submit_review(member_id, review_id, payload):
    with db_cursor(commit=True) as cursor:
        session = repo.owned_review(cursor, member_id, review_id, lock=True)
        if session is None:
            raise HTTPException(404, '복습 회차를 찾을 수 없습니다.')
        questions = repo.review_questions(cursor, review_id)
        answers = validate_answers(payload, questions)
        if session['submitted_at'] is not None:
            if any(answers[q['question_id']] != q['selected_answer'] for q in questions):
                raise HTTPException(409, '이미 제출된 복습 답안은 변경할 수 없습니다.')
        else:
            session = repo.complete_review(cursor, review_id, answers)
        return _response(cursor, session, member_id)


def scrap_ids(member_id):
    with db_cursor(read_only=True) as cursor:
        return {'question_ids': repo.scrap_ids(cursor, member_id)}


def add_scrap(member_id, question_id):
    with db_cursor(commit=True) as cursor:
        if not repo.add_scrap(cursor, member_id, question_id):
            raise HTTPException(404, '저장 가능한 문제를 찾을 수 없습니다.')
        return {'question_id': question_id, 'saved': True}


def remove_scrap(member_id, question_id):
    with db_cursor(commit=True) as cursor:
        repo.remove_scrap(cursor, member_id, question_id)
        return {'question_id': question_id, 'saved': False}


def list_scraps(member_id, category, page):
    with db_cursor(read_only=True) as cursor:
        return repo.list_scraps(cursor, member_id, category, page)


def with_accuracy(row):
    return dict(row, incorrect=row['answered']-row['correct'],
                accuracy=round(100*row['correct']/row['answered'],2) if row['answered'] else None)


def stats(member_id, days):
    with db_cursor(read_only=True) as cursor:
        categories, daily = repo.stats(cursor, member_id, days)
        total = {k: sum(r[k] for r in categories) for k in ('session_count','answered','correct','xp')}
        return {'summary': with_accuracy(total), 'categories': [with_accuracy(r) for r in categories],
                'daily': [with_accuracy(r) for r in daily]}
