"""Validate and insert PLAYMATE quiz CSV into PostgreSQL (psycopg 3)."""
import argparse
import csv
import getpass
import os
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit


def env_first(*names):
    return next((os.environ[n] for n in names if os.environ.get(n)), None)

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CSV = ROOT / 'database/data/quiz/PLAYMATE_quiz_questions_6000.csv'
COLUMNS = ('question_id', 'category_code', 'difficulty', 'topic', 'question_text',
           'option_1', 'option_2', 'option_3', 'option_4', 'correct_answer', 'explanation')


def load_questions(path):
    rows, ids = [], set()
    with path.open(encoding='utf-8-sig', newline='') as f:
        reader = csv.DictReader(f)
        if reader.fieldnames != list(COLUMNS):
            raise ValueError(f'Unexpected CSV columns: {reader.fieldnames}')
        for n, row in enumerate(reader, 2):
            if None in row or any(not row[k] or not row[k].strip() or '\x00' in row[k] for k in COLUMNS):
                raise ValueError(f'Record {n}: missing or invalid field')
            qid = row['question_id']
            if qid in ids:
                raise ValueError(f'Duplicate question ID: {qid}')
            ids.add(qid)
            for k, limit in [('question_id', 30), ('category_code', 30), ('difficulty', 10), ('topic', 200)]:
                if len(row[k]) > limit:
                    raise ValueError(f'{qid}: {k} exceeds {limit} characters')
            if row['difficulty'] not in ('상', '중', '하'):
                raise ValueError(f'{qid}: invalid difficulty')
            if row['correct_answer'] not in ('1', '2', '3', '4'):
                raise ValueError(f'{qid}: invalid answer')
            row['correct_answer'] = int(row['correct_answer'])
            rows.append(tuple(row[k] for k in COLUMNS))
    if not rows:
        raise ValueError('CSV is empty')
    return rows


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--csv', type=Path, default=DEFAULT_CSV)
    p.add_argument('--validate-only', action='store_true')
    p.add_argument('--env-file', type=Path, help='Explicit dotenv file')
    p.add_argument('--host')
    p.add_argument('--port')
    p.add_argument('--dbname')
    p.add_argument('--user')
    args = p.parse_args()
    rows = load_questions(args.csv)
    counts = Counter(r[1] for r in rows)
    print(f'Validated {len(rows)} questions: {dict(counts)}')
    if args.validate_only:
        return
    import psycopg
    from dotenv import load_dotenv
    from psycopg.conninfo import conninfo_to_dict

    if args.env_file:
        env_path = args.env_file
        if not env_path.is_file():
            raise ValueError('Specified .env file does not exist')
    else:
        env_path = next((p for p in (ROOT / 'backend/.env', ROOT / '.env') if p.is_file()), None)
    if env_path:
        load_dotenv(env_path, override=False)
        print(f'Loaded environment: {env_path}')

    dsn = env_first('DATABASE_URL', 'POSTGRES_URL', 'DB_URL')
    config = {}
    if dsn:
        # SQLAlchemy URL schemes are not accepted directly by libpq.
        scheme = urlsplit(dsn).scheme
        if scheme.startswith(('postgresql+', 'postgres+')):
            dsn = 'postgresql' + dsn[len(scheme):]
        try:
            config = conninfo_to_dict(dsn)
        except Exception:
            raise ValueError('Invalid database URL format in environment') from None
    else:
        for key, names in {
            'host': ('PGHOST', 'DB_HOST', 'POSTGRES_HOST'),
            'port': ('PGPORT', 'DB_PORT', 'POSTGRES_PORT'),
            'dbname': ('PGDATABASE', 'DB_NAME', 'DB_DATABASE', 'DB_DBNAME', 'POSTGRES_DB'),
            'user': ('PGUSER', 'DB_USER', 'DB_USERNAME', 'POSTGRES_USER'),
            'password': ('PGPASSWORD', 'DB_PASSWORD', 'DB_PASS', 'POSTGRES_PASSWORD'),
            'sslmode': ('PGSSLMODE', 'DB_SSLMODE'),
        }.items():
            value = env_first(*names)
            if value is not None:
                config[key] = value
    for key in ('host', 'port', 'dbname', 'user'):
        value = getattr(args, key)
        if value is not None:
            config[key] = value
    config.setdefault('host', 'localhost')
    config.setdefault('port', '5432')
    config.setdefault('connect_timeout', 10)
    missing = [key for key in ('dbname', 'user') if not config.get(key)]
    if missing:
        raise ValueError('Missing database settings: ' + ', '.join(missing) + '. Check .env variable names.')
    if not config.get('password') and not config.get('passfile') and not os.getenv('PGPASSFILE'):
        config['password'] = getpass.getpass('Database password (not configured in .env): ')
    print(f"Target: {config['host']}:{config['port']} / {config['dbname']} / {config['user']}")
    with psycopg.connect(**config) as conn:
        with conn.cursor() as cur:
            cur.execute('SELECT current_database(), current_user')
            print('Connected:', cur.fetchone())
            if input('Insert into this database? [y/N]: ').strip().lower() != 'y':
                print('Cancelled. No data changed.')
                return
            cur.execute('SELECT category_code FROM public.quiz_categories')
            missing = set(counts) - {r[0] for r in cur.fetchall()}
            if missing:
                raise ValueError(f'Missing categories: {sorted(missing)}')
            sql = 'INSERT INTO public.quiz_questions (' + ', '.join(COLUMNS) + ') VALUES (' + ', '.join(['%s'] * len(COLUMNS)) + ') ON CONFLICT (question_id) DO NOTHING'
            cur.executemany(sql, rows)
            inserted = cur.rowcount
            cur.execute('SELECT category_code, COUNT(*) FROM public.quiz_questions GROUP BY category_code ORDER BY category_code')
            totals = cur.fetchall()
    print(f'Committed: inserted={inserted}, skipped={len(rows)-inserted}')
    for category, total in totals:
        print(f'{category}: {total}')


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        raise SystemExit(f'Import failed: {exc}') from exc
