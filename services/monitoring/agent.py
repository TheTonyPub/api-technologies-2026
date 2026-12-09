import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote

import requests

from services.common import heartbeat
from services.metrics.schema import MetricSample
from services.monitoring.client import get_with_retry, url_servers


log = logging.getLogger(__name__)


def send_sample(server_id):
    server_path = quote(server_id, safe='')
    response = get_with_retry(f'{url_servers}/{server_path}/metrics/current', None)
    if response is None:
        return False

    try:
        current = response.json()
        if not isinstance(current, dict):
            raise ValueError('Expected a metrics object')
        sample = {
            'serverId': server_id,
            'timestamp': current['measuredAt'],
            'cpuPercent': current['cpuPercent'],
            'ramPercent': current['ramPercent'],
            'diskPercent': current['diskPercent'],
        }
        MetricSample.model_validate(sample)
    except (ValueError, KeyError):
        log.warning('Invalid monitoring response for %s', server_id)
        return False

    agent_key = os.getenv('AGENT_API_KEY')
    if not agent_key:
        log.warning('AGENT_API_KEY is missing, unable to send the sample for %s', server_id)
        return False
    try:
        reply = requests.post(
            os.getenv('COLLECTOR_URL', 'http://collector:8081/v1/metrics'),
            headers={'X-Agent-Api-Key': agent_key},
            json=sample,
            timeout=7,
        )
        if reply.status_code == 202:
            return True
        log.warning('Collector returned %s for %s', reply.status_code, server_id)
    except requests.RequestException as error:
        log.warning('Collector request failed for %s: %s', server_id, error)
    return False


def poll_once(pool):
    response = get_with_retry(url_servers, None)
    if response is None:
        return

    try:
        servers = response.json()
    except ValueError:
        log.warning('Could not decode the server inventory')
        return
    if not isinstance(servers, list):
        log.warning('Expected the server inventory to be a list')
        return

    pending = {}
    for index, server in enumerate(servers):
        server_id = server.get('serverId') if isinstance(server, dict) else None
        if not isinstance(server_id, str) or not server_id.strip() or len(server_id) > 255:
            log.warning('Invalid server ID at inventory index %s', index)
            continue
        if server_id not in pending:
            pending[server_id] = pool.submit(send_sample, server_id)

    accepted = sum(future.result() for future in pending.values())
    log.info('Collector accepted %s/%s current samples', accepted, len(pending))


def main():
    logging.basicConfig(level=logging.INFO)
    interval = float(os.getenv('MONITORING_INTERVAL_SECONDS', '60'))
    with ThreadPoolExecutor(max_workers=40) as pool:
        while True:
            started = time.monotonic()
            heartbeat()
            poll_once(pool)
            time.sleep(max(0, interval - (time.monotonic() - started)))


if __name__ == '__main__':
    main()
