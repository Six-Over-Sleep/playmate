"""Unified six-game dashboard; no writes and no new database tables."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from typing import Literal

from fastapi import HTTPException

from app.repositories import game_overview_repository as repo
from app.it_battle.ranking import VERSION as IT_VERSION
from app.python_block.scoring import SCORE_POLICY_VERSION

Game = Literal['typing', 'maze', 'linux', 'it-quiz', 'python-block', 'coding-battle']
Period = Literal['all', 'month', 'week', 'day']
Scope = Literal['all', 'institution', 'cohort']
Difficulty = Literal['EASY', 'NORMAL', 'HARD', 'ALL']
# UI key, database slug, label, ranking metric, XP ledger source.
GAMES = {
    'typing': ('typing-race', '파이썬 타자 게임', 'cpm', 'TYPING'),
    'maze': ('maze', '미로찾기', 'duration_ms', 'MAZE'),
    'linux': ('linux-quest', '리눅스 게임', 'cleared_count', 'LINUX_QUEST'),
    'it-quiz': ('it-quiz', 'IT 상식 퀴즈', 'score', 'IT_BATTLE'),
    'python-block': ('python-block', 'Code Shuffle', 'total_score', 'PYTHON_BLOCK'),
    'coding-battle': ('code-challenge', '실시간 코딩 배틀', 'wins', 'CODING_BATTLE'),
}
SLUG_KEYS = {v[0]: k for k, v in GAMES.items()}
DEFAULTS = {k: ('ALL' if k in ('python-block','coding-battle') else 'NORMAL') for k in GAMES}
KST = ZoneInfo('Asia/Seoul')


def cutoff(period: Period, now: datetime | None = None):
    if period == 'all':
        return None
    today = (now or datetime.now(KST)).astimezone(KST).replace(hour=0, minute=0, second=0, microsecond=0)
    if period == 'day':
        return today
    if period == 'month':
        return today.replace(day=1)
    return today - timedelta(days=today.weekday())


def db_difficulty(game: Game, difficulty: Difficulty | None):
    value = difficulty or DEFAULTS[game]
    if value == 'ALL':
        if game not in ('python-block','coding-battle'):
            raise HTTPException(422, '난이도를 선택해주세요.')
        return None
    if game == 'maze':
        return {'EASY':'BEGINNER','NORMAL':'INTERMEDIATE','HARD':'ADVANCED'}[value]
    if game == 'it-quiz':
        return {'EASY':'easy','NORMAL':'medium','HARD':'hard'}[value]
    return value


def params(member_id, game=None, *, personal=False, **extra):
    return {'member_id': member_id, 'owner': member_id if personal else None,
            'slugs': list(SLUG_KEYS), 'game': GAMES[game][0] if game else None,
            'since': None, 'it_version': IT_VERSION, 'block_version': SCORE_POLICY_VERSION, **extra}


def rank_item(game, row, member_id):
    value = row['key1']
    extra = {}
    if game == 'typing':
        value = float(value)
    elif game == 'maze':
        value = -int(value)
    elif game == 'linux':
        extra = {'score': int(row['key2']), 'duration_ms': -int(row['key3'])}
        value = int(value)
    elif game == 'coding-battle':
        extra = {'win_rate': round(float(row['key2']) * 100, 1)}
        value = int(value)
    else:
        value = int(value)
    return {'rank': int(row['rank']), 'nickname': row['nickname'], 'value': value,
            'is_me': row['member_id'] == member_id, **extra}


def pack_rankings(rows, member_id, game=None, difficulty=None, limit=5, offset=0):
    keys = [game] if game else GAMES
    groups = {k: {'game': k, 'title': GAMES[k][1], 'metric': GAMES[k][2],
                  'difficulty': difficulty or DEFAULTS[k],
                  'scope_type': 'provisional' if k in ('typing','maze') else 'official',
                  'total_participants': 0, 'items': [], 'me': None} for k in keys}
    for row in rows:
        k = SLUG_KEYS[row['slug']]
        group = groups[k]
        group['total_participants'] = int(row['total_participants'])
        if row['member_id'] is None:
            continue
        item = rank_item(k, row, member_id)
        if row['member_id'] == member_id:
            group['me'] = item
        if offset < row['position'] <= offset + limit:
            group['items'].append(item)
    return list(groups.values())


def _read(fn):
    # Delay DB import; use the existing pool, explicit read-only snapshot and bounded query time.
    from app.core.db_connect import db_cursor
    from psycopg2.errors import UndefinedTable, UndefinedColumn
    try:
        with db_cursor() as cur:
            cur.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY')
            cur.execute("SET LOCAL statement_timeout = '8s'")
            return fn(cur)
    except (UndefinedTable, UndefinedColumn) as exc:
        raise HTTPException(503, '게임 기록 저장소 준비 중입니다.') from exc


def rankings(member_id: int, game: Game | None = None, difficulty: Difficulty | None = None,
             period: Period = 'all', scope: Scope = 'all', limit: int = 5, offset: int = 0):
    selection = db_difficulty(game, difficulty) if game else None
    def run(cur):
        cur.execute(repo.RANKINGS, params(member_id, game, difficulty=selection, since=cutoff(period),
                                          scope=scope, limit=limit, offset=offset))
        groups = pack_rankings(cur.fetchall(), member_id, game, difficulty, limit, offset)
        return {'period': period, 'scope': scope, 'limit': limit, 'offset': offset,
                **({'ranking':groups[0]} if game else {'games':groups})}
    return _read(run)


def pack_overall_rankings(
    rows, member_id, period, scope, limit, offset
):
    result = {
        "period": period,
        "scope": scope,
        "metric": "xp",
        "limit": limit,
        "offset": offset,
        "total_participants": 0,
        "items": [],
        "me": None,
    }

    for row in rows:
        result["total_participants"] = int(
            row["total_participants"]
        )

        if row["member_id"] is None:
            continue

        item = {
            "rank": int(row["rank"]),
            "nickname": row["nickname"],
            "xp": int(row["xp"]),
            "is_me": row["member_id"] == member_id,
        }

        if item["is_me"]:
            result["me"] = item

        if offset < row["position"] <= offset + limit:
            result["items"].append(item)

    return result


def overall_rankings(
    member_id: int,
    period: Period = "week",
    scope: Scope = "all",
    limit: int = 20,
    offset: int = 0,
):
    now = datetime.now(KST)
    start = cutoff(period, now)

    query_params = {
        "member_id": member_id,
        "sources": [v[3] for v in GAMES.values()],
        "since_date": start.date() if start else None,
        "as_of": now.date(),
        "scope": scope,
        "limit": limit,
        "offset": offset,
    }

    def run(cur):
        cur.execute(repo.OVERALL_RANKINGS, query_params)

        return pack_overall_rankings(
            cur.fetchall(),
            member_id,
            period,
            scope,
            limit,
            offset,
        )

    return _read(run)


def rate(part, total):
    return round(part / total * 100, 1) if total else None


def pack_stats(rows, xp_rows):
    by_slug = {r['slug']: r for r in rows}
    by_source = {r['source_type']: int(r['xp']) for r in xp_rows}
    games = []
    for k, (slug, title, _, source) in GAMES.items():
        r = by_slug.get(slug, {})
        counts = {name: int(r.get(name,0)) for name in ('total','wins','losses','draws','practice_count','practice_wins','duration_ms')}
        games.append({'game':k,'title':title,**counts,'win_rate':rate(counts['wins'],counts['total']),
                      'xp':by_source.get(source,0),'record_type':'versus' if k=='coding-battle' else 'solo'})
    summary = {key:sum(r[key] for r in games) for key in ('total','wins','losses','draws','practice_count','duration_ms','xp')}
    summary['win_rate'] = rate(summary['wins'],summary['total'])
    return {'summary':summary,'games':games}


def stats(member_id: int):
    def run(cur):
        p = params(member_id, personal=True)
        cur.execute(repo.STATS,p)
        rows = cur.fetchall()
        cur.execute(repo.XP,p | {'sources':[v[3] for v in GAMES.values()]})
        return pack_stats(rows,cur.fetchall())
    return _read(run)


def records(member_id: int, game: Game | None, limit: int, offset: int):
    def run(cur):
        cur.execute(repo.RECORDS, params(member_id,game,personal=True,limit=limit,offset=offset))
        row = cur.fetchone()
        items = []
        for item in row['items']:
            entry = dict(item)
            entry['game'] = SLUG_KEYS[entry.pop('slug')]
            items.append(entry)
        return {'items':items,'total':int(row['total']),'limit':limit,'offset':offset}
    return _read(run)
