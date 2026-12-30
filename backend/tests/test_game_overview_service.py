"""Pure shaping, filter and HTTP contract tests; no production DB connections."""
from datetime import datetime, timezone
from decimal import Decimal
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from app.services import game_overview_service as svc
from app.repositories import game_overview_repository as repo


def row(slug, member_id=1, pos=1, value=100, **extra):
    return {'slug':slug,'member_id':member_id,'position':pos,'rank':pos,'nickname':'테스트',
            'key1':Decimal(value),'key2':Decimal(0),'key3':Decimal(0),'total_participants':12,**extra}


def test_empty_overview_still_returns_six_cards():
    cards=svc.pack_rankings([],1)
    assert [c['game'] for c in cards]==list(svc.GAMES)
    assert all(c['items']==[] and c['me'] is None for c in cards)
    assert cards[0]['scope_type']=='provisional' and cards[2]['scope_type']=='official'


def test_top5_and_my_rank_outside_top5():
    rows=[row('typing-race',member_id=i+10,pos=i,value=100-i) for i in range(1,6)]
    rows.append(row('typing-race',member_id=1,pos=12,value=60))
    card=svc.pack_rankings(rows,1)[0]
    assert len(card['items'])==5 and card['me']['rank']==12
    assert all('member_id' not in item for item in card['items'])


def test_pagination_counts_even_if_no_items():
    card=svc.pack_rankings([row('maze',member_id=None,pos=None)],1,'maze',offset=50)[0]
    assert card['total_participants']==12 and card['items']==[]


@pytest.mark.parametrize('game,db_value', [('typing','NORMAL'),('maze','INTERMEDIATE'),('linux','NORMAL'),('it-quiz','medium'),('python-block',None),('coding-battle',None)])
def test_default_difficulty(game,db_value):
    assert svc.db_difficulty(game,None)==db_value


def test_invalid_combined_difficulty():
    with pytest.raises(HTTPException) as exc:
        svc.db_difficulty('maze','ALL')
    assert exc.value.status_code==422


def test_scope_period_kst():
    now=datetime(2026,12,27,16,tzinfo=timezone.utc) # Monday 01:00 KST
    assert svc.cutoff('week',now).isoformat()=='2026-12-28T00:00:00+09:00'
    assert svc.cutoff('month',now).isoformat()=='2026-12-01T00:00:00+09:00'
    assert svc.cutoff('all',now) is None
    assert svc.cutoff('day',now).isoformat() == '2026-12-28T00:00:00+09:00'


@pytest.mark.parametrize('hour, minute, expected', [
    (14, 59, '2026-12-31T00:00:00+09:00'),
    (15, 0, '2027-01-01T00:00:00+09:00'),
])
def test_daily_cutoff_kst_midnight(hour, minute, expected):
    now = datetime(2026, 12, 31, hour, minute, tzinfo=timezone.utc)
    assert svc.cutoff('day', now).isoformat() == expected


def test_linux_and_maze_metrics_and_coding_draw_rate():
    assert svc.rank_item('maze',row('maze',value=-3400),1)['value']==3400
    linux=svc.rank_item('linux',row('linux-quest',value=5,key2=Decimal(500),key3=Decimal(-3456)),1)
    assert (linux['value'],linux['score'],linux['duration_ms'])==(5,500,3456)
    battle=svc.rank_item('coding-battle',row('code-challenge',value=2,key2=Decimal('0.4')),1)
    assert battle['win_rate']==40 and battle['value']==2


def test_stats_include_practice_separately_and_no_fake_history():
    result=svc.pack_stats([{'slug':'typing-race','total':4,'wins':3,'losses':1,'draws':0,'practice_count':1,'practice_wins':1,'duration_ms':500}],
                          [{'source_type':'MAZE','xp':10}])
    typing,maze=result['games'][:2]
    assert typing['win_rate']==75 and typing['practice_wins']==1
    assert maze['total']==0 and maze['win_rate'] is None and maze['xp']==10
    assert result['summary']['total']==4 and result['summary']['xp']==10


def test_query_binds_member_and_game_and_does_not_execute_writes(monkeypatch):
    cursor=Mock(); cursor.fetchall.return_value=[]
    monkeypatch.setattr(svc,'_read',lambda fn: fn(cursor))
    svc.rankings(14,'maze','EASY',scope='cohort',limit=20,offset=20)
    query,params=cursor.execute.call_args.args
    assert query==repo.RANKINGS and params['difficulty']=='BEGINNER' and params['game']=='maze'
    assert params['member_id']==14 and params['owner'] is None and params['offset']==20
    assert params['scope']=='cohort'
    cursor.reset_mock(); cursor.fetchall.return_value=[]
    svc.stats(14)
    assert all(c.args[1]['owner']==14 for c in cursor.execute.call_args_list)


def test_private_record_query_filters_owner_and_does_not_expose_ids(monkeypatch):
    cursor=Mock(); cursor.fetchone.return_value={'total':1,'items':[{'slug':'typing-race','match_id':'100','outcome':'WIN'}]}
    monkeypatch.setattr(svc,'_read',lambda fn: fn(cursor))
    result=svc.records(14,'typing',10,0)
    assert cursor.execute.call_args.args[1]['owner']==14
    assert result['items']==[{'game':'typing','match_id':'100','outcome':'WIN'}]
