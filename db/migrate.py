import logging
from pathlib import Path


log = logging.getLogger(__name__)
MIGRATIONS = Path(__file__).with_name('migrations')
MIGRATION_LOCK = 46137019


def apply_migrations(connection):
    migrations = sorted(MIGRATIONS.glob('*.sql'))
    if not migrations:
        raise RuntimeError(f'No SQL migrations found in {MIGRATIONS}')

    with connection.transaction():
        connection.execute('SELECT pg_advisory_xact_lock(%s)', (MIGRATION_LOCK,))
        connection.execute('''
            CREATE TABLE IF NOT EXISTS schema_migrations (
                name text PRIMARY KEY,
                applied_at timestamptz NOT NULL DEFAULT now()
            )
        ''')
        applied = {
            row['name']
            for row in connection.execute('SELECT name FROM schema_migrations').fetchall()
        }
        for migration in migrations:
            if migration.name in applied:
                continue
            log.info('Applying migration %s', migration.name)
            connection.execute(migration.read_text(encoding='utf-8'), prepare=False)
            connection.execute('INSERT INTO schema_migrations (name) VALUES (%s)', (migration.name,))
