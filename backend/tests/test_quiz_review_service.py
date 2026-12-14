"""Unit tests: existing regular quiz XP service is intentionally untouched."""
from contextlib import contextmanager
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock
import pytest
from fastapi import HTTPException
from app.schemas.quiz_review import ReviewSubmitRequest, ReviewStartRequest
from app.services import quiz_review_service as service


def payload(*pairs):
    return ReviewSubmitRequest(answers=[{'question_id':q,'selected_answer':a} for q,a in pairs])


def test_review_partial_batch_and_validation():
    qs=[{'question_id':'q1'},{'question_id':'q2'}]
    assert service.validate_answers(payload(('q1',1),('q2',4)),qs)=={'q1':1,'q2':4}
    for bad in [payload(('q1',1)),payload(('q1',1),('q1',2)),payload(('q1',1),('other',2))]:
        with pytest.raises(HTTPException) as exc:
            service.validate_answers(bad,qs)
        assert exc.value.status_code==422


def test_accuracy_counts_attempts_not_average():
    assert service.with_accuracy({'answered':0,'correct':0})['accuracy'] is None
    assert service.with_accuracy({'answered':60,'correct':35})['accuracy']==58.33
    assert service.with_accuracy({'answered':20,'correct':15})['incorrect']==5


@pytest.fixture
def cursor(monkeypatch):
    cur=object()
    @contextmanager
    def db(**kwargs):
        yield cur
    monkeypatch.setattr(service,'db_cursor',db)
    return cur


def test_start_does_not_reveal_answers(monkeypatch,cursor):
    session={'review_id':2,'mode':'wrong','total_questions':1,'submitted_at':None}
    q={'question_id':'q1','selected_answer':None}
    monkeypatch.setattr(service.repo,'eligible_questions',Mock(return_value=[{'question_id':'q1','correct_answer':3}]))
    monkeypatch.setattr(service.repo,'create_review',Mock(return_value=session))
    questions=Mock(return_value=[q]);monkeypatch.setattr(service.repo,'review_questions',questions)
    out=service.start_review(8,ReviewStartRequest())
    assert out['status']=='in_progress' and 'correct_answer' not in out['questions'][0]
    questions.assert_called_once_with(cursor,2,reveal=False,member_id=8)


def test_submit_and_replay_no_xp(monkeypatch,cursor):
    s={'review_id':2,'mode':'wrong','total_questions':1,'submitted_at':None}
    completed=dict(s,submitted_at=datetime.now(timezone.utc))
    own=Mock(side_effect=[s,completed,completed]);monkeypatch.setattr(service.repo,'owned_review',own)
    def questions(cur,rid,reveal=False,member_id=None):
        return [{'question_id':'q1','selected_answer':3,**({'is_correct':True,'correct_answer':3} if reveal else {})}]
    monkeypatch.setattr(service.repo,'review_questions',questions)
    complete=Mock(return_value=completed);monkeypatch.setattr(service.repo,'complete_review',complete)
    for _ in range(2):
        out=service.submit_review(8,2,payload(('q1',3)))
        assert out['xp_earned']==0 and out['score']==100
    complete.assert_called_once_with(cursor,2,{'q1':3})
    with pytest.raises(HTTPException) as e:
        service.submit_review(8,2,payload(('q1',4)))
    assert e.value.status_code==409
    assert all(call.kwargs=={'lock':True} and call.args==(cursor,8,2) for call in own.call_args_list)


def test_other_member_review_not_found(monkeypatch,cursor):
    monkeypatch.setattr(service.repo,'owned_review',Mock(return_value=None))
    with pytest.raises(HTTPException) as e:
        service.submit_review(99,2,payload(('q1',1)))
    assert e.value.status_code==404


def test_empty_review(monkeypatch,cursor):
    monkeypatch.setattr(service.repo,'eligible_questions',Mock(return_value=[]))
    with pytest.raises(HTTPException) as e:
        service.start_review(8,ReviewStartRequest())
    assert e.value.status_code==409
