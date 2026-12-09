import logging
from dataclasses import dataclass

from services.monitoring.client import get_with_retry, url_servers


log = logging.getLogger(__name__)
DEFAULT_SYSTEM = 'is-monitoring'


@dataclass(frozen=True)
class CatalogServer:
    id: str
    hostname: str
    system_id: str


def valid_text(value):
    return isinstance(value, str) and 1 <= len(value) <= 255 and '\x00' not in value and bool(value.strip())


def fetch_catalog():
    response = get_with_retry(url_servers, None)
    if response is None:
        raise RuntimeError('Could not load the server catalog from Monitoring API')
    try:
        records = response.json()
    except ValueError as error:
        raise RuntimeError('Monitoring API returned malformed server catalog JSON') from error
    if not isinstance(records, list):
        raise RuntimeError('Monitoring API server catalog must be a list')

    servers = {}
    for index, record in enumerate(records):
        if not isinstance(record, dict) or not valid_text(record.get('serverId')):
            log.warning('Ignoring invalid server at catalog index %s', index)
            continue
        server_id = record['serverId']
        hostname = record.get('hostname')
        system_id = record.get('isId')
        servers.setdefault(server_id, CatalogServer(
            server_id,
            hostname if valid_text(hostname) else server_id,
            system_id if valid_text(system_id) else DEFAULT_SYSTEM,
        ))
    if records and not servers:
        raise RuntimeError('Monitoring API server catalog contains no usable servers')
    return sorted(servers.values(), key=lambda server: server.id)


def register_servers(connection, servers):
    if not servers:
        return []
    system_ids = sorted({server.system_id for server in servers})
    with connection.cursor() as cursor:
        cursor.executemany('''
            INSERT INTO information_systems (id, name) VALUES (%s, %s)
            ON CONFLICT (id) DO NOTHING
        ''', [(system_id, 'Monitoring API' if system_id == DEFAULT_SYSTEM else system_id) for system_id in system_ids])
        cursor.executemany('''
            INSERT INTO servers (id, hostname, is_id) VALUES (%s, %s, %s)
            ON CONFLICT (id) DO NOTHING
        ''', [(server.id, server.hostname, server.system_id) for server in servers])
        rows = cursor.execute('''
            SELECT id FROM servers WHERE deleted_at IS NULL AND id = ANY(%s) ORDER BY id
        ''', ([server.id for server in servers],)).fetchall()
    return [row['id'] for row in rows]
