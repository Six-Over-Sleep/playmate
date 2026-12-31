"""SQL aggregation against the actual migrations, with synthetic results rolled back.

Only use the disposable local test database. No XP issuance or external requests.
"""
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import psycopg2
from psycopg2.extras import Json, RealDictCursor
import pytest

from app.repositories import game_overview_repository as repo
from app.services import game_overview_service as svc
from backend.tests.local_test_db import require_local_test_db_url, skip_unless_tables


@pytest.fixture
def cur():
    url=require_local_test_db_url()
    conn=psycopg2.connect(url)
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cursor:
            skip_unless_tables(cursor,'games','game_matches','game_match_players','game_attempts',
                               'linux_quest_runs','it_battle_runs','python_block_runs','members','cohorts',
                               'member_xp_history','member_enrollments')
            cursor.execute("SELECT current_database() AS name")
            assert 'test' in cursor.fetchone()['name'].lower()
            yield cursor
    finally:
        conn.rollback(); conn.close()


def member(cur, cohort=None):
    marker='rank-'+uuid4().hex[:12]
    cur.execute("INSERT INTO public.members(nickname,discord_id,member_status) VALUES (%s,%s,'ACTIVE') RETURNING member_id",(marker,marker))
    mid=cur.fetchone()['member_id']
    if cohort is None:
        cur.execute('SELECT cohort_id FROM public.cohorts ORDER BY cohort_id LIMIT 1')
        cohort=cur.fetchone()['cohort_id']
    cur.execute("INSERT INTO public.member_enrollments(member_id,cohort_id,enrollment_status) VALUES (%s,%s,'ACTIVE')",(mid,cohort))
    return mid,cohort


def solo_match(cur, slug, owner, *, snapshot=None):
    mid,cohort=owner
    started=datetime.now(timezone.utc)-timedelta(seconds=20)
    cur.execute("""INSERT INTO public.game_matches(game_id,game_mode,host_member_id,status,max_players,started_at,rules_snapshot)
      SELECT game_id,'SOLO',%s,'RUNNING',1,%s,%s FROM public.games WHERE slug=%s RETURNING match_id""",
      (mid,started,Json(snapshot) if snapshot is not None else None,slug))
    match=cur.fetchone()['match_id']
    cur.execute("INSERT INTO public.game_match_players(match_id,member_id,cohort_id,player_status) VALUES (%s,%s,%s,'JOINED')",(match,mid,cohort))
    return match,started


def finalize(cur, match, owner, started, duration, score, valid=True, status='FINISHED'):
    ended=started+timedelta(milliseconds=duration)
    cur.execute("UPDATE public.game_matches SET status=%s,finished_at=%s WHERE match_id=%s",(status,ended,match))
    cur.execute("""UPDATE public.game_match_players SET player_status='FINISHED',score=%s,duration_ms=%s,is_valid=%s,finalized_at=%s
        WHERE match_id=%s AND member_id=%s""",(score,duration,valid,ended,match,owner[0]))


def solo_v1(cur,slug,owner,difficulty,success,duration,practice=False):
    match,started=solo_match(cur,slug,owner,snapshot={'record_schema':'solo-v1','start_request_id':str(uuid4()),'difficulty':difficulty})
    data={'record_schema':'solo-v1','outcome':'SUCCESS' if success else 'FAILURE','xp_awarded':0,
          'details':{'practice':practice,'correct_chars':100 if success else None}}
    cur.execute("""INSERT INTO public.game_attempts(match_id,member_id,attempt_no,request_id,submission,is_correct,elapsed_ms)
       VALUES (%s,%s,1,%s,%s,%s,%s)""",(match,owner[0],str(uuid4()),Json(data),success,duration))
    finalize(cur,match,owner,started,duration,int(success),False)
    return match


def linux(cur,owner,clears,score):
    match,started=solo_match(cur,'linux-quest',owner)
    end=started+timedelta(seconds=5)
    cur.execute("""INSERT INTO public.linux_quest_runs(match_id,member_id,play_mode,difficulty,run_status,deadline_at,cleared_count,score,duration_ms,result,created_at,finished_at)
        VALUES (%s,%s,'TIME_ATTACK','NORMAL','FINISHED',%s,%s,%s,5000,%s,%s,%s)""",
        (match,owner[0],started+timedelta(seconds=60),clears,score,Json({'total':10}),started,end))
    finalize(cur,match,owner,started,5000,score)


def it(cur,owner,score,victory,practice=False):
    match,started=solo_match(cur,'it-quiz',owner)
    cur.execute("""INSERT INTO public.it_battle_runs(match_id,member_id,start_request_id,status,state,created_at,expires_at,finished_at)
       VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",(match,owner[0],str(uuid4()),'VICTORY' if victory else 'DEFEAT',
       Json({'mode':'medium','rank_scope':'practice' if practice else 'official','rank_version':svc.IT_VERSION}),
       started,started+timedelta(minutes=30),started+timedelta(seconds=5)))
    finalize(cur,match,owner,started,5000,score,False)


def block(cur,owner,problem,ranked=True):
    match,started=solo_match(cur,'python-block',owner)
    digest='a'*64
    snapshot={'snapshot_version':1,'content_hash':digest,'problem':{'id':problem,'version':1,'difficulty':'NORMAL'},'issued':[]}
    cur.execute("""INSERT INTO public.python_block_runs(match_id,member_id,difficulty,problem_id,problem_version,problem_hash,is_ranked,
      time_limit_ms,deadline_at,max_attempts,score_policy_version,snapshot,created_at)
      VALUES (%s,%s,'NORMAL',%s,1,%s,%s,60000,%s,3,%s,%s,%s)""",
      (match,owner[0],problem,digest,ranked,started+timedelta(seconds=60),svc.SCORE_POLICY_VERSION,Json(snapshot),started))
    cur.execute("""UPDATE public.python_block_runs SET run_status='CLEARED',attempts_used=1,remaining_ms_at_clear=55000,finished_at=%s
       WHERE match_id=%s""",(started+timedelta(seconds=5),match))
    finalize(cur,match,owner,started,5000,145,ranked)


def battle(cur,owner,other,win):
    cur.execute("""INSERT INTO public.game_questions(game_id,category_code,question_type,difficulty,prompt,public_payload,answer_key,judge_config,answer_updated_at,status)
      SELECT game_id,'PYTHON','CODE',3,%s,'{}','{}','{}',now(),'PUBLISHED' FROM public.games WHERE slug='code-challenge'
      RETURNING game_id,question_id""",('test-'+uuid4().hex,))
    q=cur.fetchone(); started=datetime.now(timezone.utc)-timedelta(seconds=20)
    cur.execute("""INSERT INTO public.game_matches(game_id,game_mode,host_member_id,status,max_players,started_at,deadline_at,question_id,rules_snapshot)
      SELECT game_id,'DUEL',%s,'RUNNING',2,%s,%s,question_id,jsonb_build_object('rules','{}'::jsonb,'problem',jsonb_build_object(
        'question_id',question_id,'difficulty',difficulty,'prompt',prompt,'public_payload',public_payload,'answer_key',answer_key,'judge_config',judge_config))
      FROM public.game_questions WHERE question_id=%s RETURNING match_id""",
      (owner[0],started,started+timedelta(seconds=60),q['question_id']))
    match=cur.fetchone()['match_id']
    for mid,cohort in (owner,other):
        cur.execute("INSERT INTO public.game_match_players(match_id,member_id,cohort_id,player_status) VALUES (%s,%s,%s,'FINISHED')",(match,mid,cohort))
    cur.execute("UPDATE public.game_matches SET status='FINISHED',winner_member_id=%s,finish_reason=%s,finished_at=%s WHERE match_id=%s",
                (owner[0] if win else None,'ACCEPTED' if win else 'TIMEOUT',started+timedelta(seconds=5),match))


def test_all_six_rankings_stats_and_owner_filtered_history(cur):
    # Seed six independently persisted game types; do not rely on another test's records.
    owner,other=member(cur),member(cur)
    cur.execute("UPDATE public.games SET status='PUBLISHED' WHERE slug='it-quiz'")
    solo_v1(cur,'typing-race',owner,'NORMAL',True,10000)
    solo_v1(cur,'typing-race',owner,'NORMAL',False,10000)
    solo_v1(cur,'typing-race',owner,'NORMAL',True,1000,True)  # practice must not rank
    solo_v1(cur,'typing-race',other,'NORMAL',True,20000)
    solo_v1(cur,'maze',owner,'INTERMEDIATE',True,12000)
    solo_v1(cur,'maze',other,'INTERMEDIATE',True,13000)
    linux(cur,owner,10,500); linux(cur,other,9,600)
    it(cur,owner,500,True); it(cur,other,600,False); it(cur,owner,9000,True,True)
    block(cur,owner,'pb-0001'); block(cur,owner,'pb-0002'); block(cur,other,'pb-0001')
    battle(cur,owner,other,True); battle(cur,owner,other,False)
    cur.execute("""INSERT INTO public.member_xp_history(member_id,activity_type,source_type,event_key,xp_change,activity_date)
      VALUES (%s,'TYPING_NORMAL','TYPING',%s,20,CURRENT_DATE)""",(owner[0],'test:'+uuid4().hex))
    p=svc.params(owner[0],difficulty=None,scope='all',limit=5,offset=0)
    cur.execute(repo.RANKINGS,p)
    cards={g['game']:g for g in svc.pack_rankings(cur.fetchall(),owner[0])}
    assert set(cards)==set(svc.GAMES)
    assert cards['typing']['me']['value']==600 and cards['typing']['me']['rank']==1
    assert cards['maze']['me']['value']==12000
    assert cards['linux']['me']['value']==10 and cards['linux']['me']['rank']==1
    assert cards['it-quiz']['me']['value']==500 and cards['it-quiz']['me']['rank']==2
    assert cards['python-block']['me']['value']==290
    assert cards['coding-battle']['me']['value']==1 and cards['coding-battle']['me']['win_rate']==50
    cur.execute(repo.STATS,svc.params(owner[0],personal=True)); rows=cur.fetchall()
    cur.execute(repo.XP,svc.params(owner[0],personal=True,sources=[v[3] for v in svc.GAMES.values()]))
    stats={g['game']:g for g in svc.pack_stats(rows,cur.fetchall())['games']}
    assert stats['typing']['total']==3 and stats['typing']['practice_count']==1 and stats['typing']['xp']==20
    assert stats['coding-battle']['draws']==1 and stats['coding-battle']['win_rate']==50
    assert all(stats[k]['wins']>=1 for k in svc.GAMES)
    cur.execute(repo.RECORDS,svc.params(owner[0],'typing',personal=True,limit=2,offset=0))
    page=cur.fetchone(); assert page['total']==3 and len(page['items'])==2
    assert all('member_id' not in item and 'rules_snapshot' not in item for item in page['items'])
    cur.execute(repo.RECORDS,svc.params(owner[0],'typing',personal=True,limit=2,offset=50))
    assert cur.fetchone()=={'total':3,'items':[]}



@pytest.fixture
def overall_cur():
    url = require_local_test_db_url()
    conn = psycopg2.connect(url)

    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cursor:
            skip_unless_tables(
                cursor,
                'members',
                'member_xp_history',
                'member_enrollments',
                'cohorts',
                'institutions',
                'programs',
            )

            cursor.execute("SELECT current_database() AS name")
            assert 'test' in cursor.fetchone()['name'].lower()

            yield cursor
    finally:
        conn.rollback()
        conn.close()


def test_overall_xp_rankings(overall_cur):
    cur = overall_cur
    from datetime import date

    owner = member(cur)
    rival = member(cur, owner[1])
    outsider = member(cur, owner[1])
    inactive = member(cur, owner[1])
    zero_xp = member(cur, owner[1])

    cur.execute(
        "DELETE FROM public.member_enrollments WHERE member_id=%s",
        (outsider[0],),
    )
    cur.execute(
        "UPDATE public.members SET member_status='WITHDRAWN' "
        "WHERE member_id=%s",
        (inactive[0],),
    )

    today = date(2099, 1, 15)
    yesterday = today - timedelta(days=1)

    def award(mid, source, xp, activity_date):
        cur.execute(
            '''
            INSERT INTO public.member_xp_history
                (member_id, activity_type, source_type,
                 event_key, xp_change, activity_date)
            VALUES (%s, %s, %s, %s, %s, %s)
            ''',
            (
                mid,
                'TEST_GAME_RANKING',
                source,
                'test:' + uuid4().hex,
                xp,
                activity_date,
            ),
        )

    sources = [v[3] for v in svc.GAMES.values()]

    # All six game sources must contribute.
    for source in sources:
        award(owner[0], source, 10, today)

    award(rival[0], 'CODING_BATTLE', 60, today)
    award(outsider[0], 'TYPING', 100, today)
    award(inactive[0], 'MAZE', 1000, today)

    # Non-game XP must not contribute.
    award(owner[0], 'POST', 5000, today)
    award(owner[0], 'QUIZ', 5000, today)

    # Previous and future dates.
    award(owner[0], 'MAZE', 30, yesterday)
    award(owner[0], 'TYPING', 999, today + timedelta(days=1))

    # Net-zero XP must not rank.
    award(zero_xp[0], 'TYPING', 10, today)
    award(zero_xp[0], 'TYPING', -10, today)

    def query(scope='all', since=today, limit=50, offset=0):
        params = {
            'member_id': owner[0],
            'sources': sources,
            'since_date': since,
            'as_of': today,
            'scope': scope,
            'limit': limit,
            'offset': offset,
        }

        cur.execute(repo.OVERALL_RANKINGS, params)
        rows = cur.fetchall()

        return rows, svc.pack_overall_rankings(
            rows, owner[0], 'day', scope, limit, offset
        )

    rows, result = query()
    by_member = {
        r['member_id']: r
        for r in rows
        if r['member_id'] is not None
    }

    assert result['me']['xp'] == 60

    assert by_member[owner[0]]['rank'] == by_member[rival[0]]['rank']
    assert by_member[outsider[0]]['rank'] < by_member[owner[0]]['rank']

    assert inactive[0] not in by_member
    assert zero_xp[0] not in by_member

    # Scope filters.
    for scope in ('cohort', 'institution'):
        scoped, result = query(scope=scope)
        ids = {r['member_id'] for r in scoped}

        assert owner[0] in ids
        assert rival[0] in ids
        assert outsider[0] not in ids
        assert result['me']['xp'] == 60

    # Date boundaries.
    _, result = query(since=yesterday)
    assert result['me']['xp'] == 90

    _, result = query(since=None)
    assert result['me']['xp'] == 90

    # Pagination preserves personal rank.
    _, result = query(limit=1)
    assert len(result['items']) == 1
    assert result['me']['xp'] == 60

    # Empty page preserves total participants and personal rank.
    _, result = query(limit=5, offset=100000)
    assert result['items'] == []
    assert result['total_participants'] >= 3
    assert result['me']['xp'] == 60
