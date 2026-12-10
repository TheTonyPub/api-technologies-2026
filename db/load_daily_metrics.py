import datetime as dt
import logging
import os
from urllib.parse import quote

from db.catalog import fetch_catalog, fetch_systems, register_servers
from db.migrate import apply_migrations
from services.common import database
from services.monitoring.client import get_with_retry, url_servers


log = logging.getLogger(__name__)
METRIC_FIELDS = ('cpuPercent', 'ramPercent', 'diskPercent')


def point_date(value):
    if not isinstance(value, str):
        raise ValueError('ts must be a date or datetime string')
    if len(value) == 10:
        return dt.date.fromisoformat(value)
    timestamp = dt.datetime.fromisoformat(value)
    if timestamp.tzinfo is None:
        raise ValueError('ts must use a timezone')
    return timestamp.astimezone(dt.timezone.utc).date()


def valid_history(points, start_day, end_day):
    history = {}
    for point in points:
        if not isinstance(point, dict):
            continue
        try:
            day = point_date(point.get('ts'))
        except (ValueError, OverflowError):
            continue
        if not start_day <= day < end_day:
            continue
        metrics = tuple(point.get(field) for field in METRIC_FIELDS)
        if all(type(value) in (int, float) and 0 <= value <= 100 for value in metrics):
            history.setdefault(day, metrics)
    return history


def get_year_history(server_id, start, end):
    response = get_with_retry(f'{url_servers}/{quote(server_id, safe="")}/metrics', {
        'step': '1d', 'agg': 'mean', 'from': start.isoformat(), 'to': end.isoformat(),
    })
    if response is None:
        log.warning('Daily history is unavailable for %s', server_id)
        return None
    try:
        payload = response.json()
    except ValueError:
        log.warning('Daily history for %s contains malformed JSON', server_id)
        return None
    if not isinstance(payload, dict) or not isinstance(payload.get('points'), list):
        log.warning('Daily history for %s must include a list of points', server_id)
        return None
    points = payload['points']
    history = valid_history(points, start.date(), end.date())
    if ignored := len(points) - len(history):
        log.warning('Ignored %s duplicate or invalid history points for %s', ignored, server_id)
    return history


def save_server_history(connection, server_id, history):
    with connection.cursor() as cursor:
        active = cursor.execute('''
            SELECT 1 FROM servers WHERE id = %s AND deleted_at IS NULL FOR SHARE
        ''', (server_id,)).fetchone()
        if active is None:
            return 0
        cursor.executemany('''
            INSERT INTO server_daily_metrics (server_id, day, cpu_percent, ram_percent, disk_percent)
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (server_id, day) DO NOTHING
        ''', [(server_id, day, *metrics) for day, metrics in sorted(history.items())])
        return cursor.rowcount


def main():
    logging.basicConfig(level=logging.INFO)
    if not os.getenv('DATABASE_URL'):
        raise RuntimeError('DATABASE_URL is required')
    with database() as conn:
        apply_migrations(conn)
    catalog = fetch_catalog()
    systems = fetch_systems()
    with database() as conn:
        server_ids = register_servers(conn, catalog, systems)
    end = dt.datetime.now(dt.timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    start = end - dt.timedelta(days=365)
    received = 0
    inserted = 0
    for server_id in server_ids:
        history = get_year_history(server_id, start, end)
        if history is None:
            continue
        received += 1
        if history:
            with database() as conn:
                inserted += save_server_history(conn, server_id, history)
    if server_ids and not received:
        raise RuntimeError('No daily history responses received from Monitoring API')
    log.info('Daily history received for %s/%s active servers. Inserted %s points.', received, len(server_ids), inserted)


if __name__ == "__main__":
    main()
