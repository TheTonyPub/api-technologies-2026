import logging
from dataclasses import dataclass

from services.monitoring.client import get_with_retry, monitoring_url, url_servers


log = logging.getLogger(__name__)
DEFAULT_SYSTEM = 'is-monitoring'


@dataclass(frozen=True)
class CatalogServer:
    id: str
    hostname: str
    system_id: str


def valid_text(value):
    return isinstance(value, str) and 1 <= len(value) <= 255 and '\x00' not in value and bool(value.strip())


def fetch_records(url, label):
    response = get_with_retry(url, None)
    if response is None:
        raise RuntimeError(f'Could not load {label} from Monitoring API')
    try:
        records = response.json()
    except ValueError as error:
        raise RuntimeError(f'Monitoring API returned malformed JSON for {label}') from error
    if not isinstance(records, list):
        raise RuntimeError(f'Monitoring API must return a list for {label}')
    return records


def fetch_systems():
    records = fetch_records(f'{monitoring_url.rstrip("/")}/v1/information-systems', 'information systems')
    systems = {}
    for record in records:
        if not isinstance(record, dict) or not valid_text(record.get('isId')) or not valid_text(record.get('name')):
            log.warning('Ignoring invalid information system')
            continue
        systems[record['isId']] = record['name']
    if records and not systems:
        raise RuntimeError('Monitoring API catalog contains no usable information systems')
    return systems


def fetch_catalog():
    records = fetch_records(url_servers, 'server catalog')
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


def register_servers(connection, servers, systems=None):
    if not servers and not systems:
        return []
    names = dict(systems or {})
    for server in servers:
        names.setdefault(server.system_id, 'Monitoring API' if server.system_id == DEFAULT_SYSTEM else server.system_id)
    with connection.cursor() as cursor:
        cursor.executemany('''
            INSERT INTO information_systems (id, name) VALUES (%s, %s)
            ON CONFLICT (id) DO NOTHING
        ''', sorted(names.items()))
        if not servers:
            return []
        cursor.executemany('''
            INSERT INTO servers (id, hostname, is_id) VALUES (%s, %s, %s)
            ON CONFLICT (id) DO NOTHING
        ''', [(server.id, server.hostname, server.system_id) for server in servers])
        rows = cursor.execute('''
            SELECT id FROM servers WHERE deleted_at IS NULL AND id = ANY(%s) ORDER BY id
        ''', ([server.id for server in servers],)).fetchall()
    return [row['id'] for row in rows]
