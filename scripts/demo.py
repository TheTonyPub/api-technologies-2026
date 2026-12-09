import json
import os
import re
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


HORIZONS = ('1d', '1m', '6m', '1y')
CHANNELS = ('email', 'push')
METRICS = ('cpuPercent', 'ramPercent', 'diskPercent')
ALERT = re.compile(r'^(\S+) (cpu|ram|disk) (1d|1m):.*\[alert=([0-9a-f-]+)\]$')


def load_environment():
    path = Path('.env')
    if not path.is_file():
        return
    for line in path.read_text().splitlines():
        key, separator, value = line.partition('=')
        key = key.strip()
        if not separator or not key or key.startswith('#'):
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
            value = value[1:-1]
        os.environ.setdefault(key, value)


def redact(value):
    if isinstance(value, dict):
        return {
            key: '<redacted>' if key in {'accessToken', 'password', 'token'} else redact(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [redact(item) for item in value]
    return value


def call(method, url, headers=None, *, payload=None, params=None, quiet=False):
    if params:
        url += '?' + urlencode(params)
    request_headers = dict(headers or {})
    body = None
    if payload is not None:
        request_headers['Content-Type'] = 'application/json'
        body = json.dumps(payload).encode()
    request = Request(url, method=method, headers=request_headers, data=body)
    if not quiet:
        print(f'{method} {url}', flush=True)
    try:
        with urlopen(request, timeout=6) as response:
            data = json.loads(response.read())
            if not quiet:
                print(json.dumps(redact(data), ensure_ascii=False), flush=True)
            return data
    except HTTPError as error:
        print(f'HTTP {error.code} {error.read().decode(errors="replace")}', file=sys.stderr)
        raise


def wait_for(check, description, timeout=180, interval=3):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            result = check()
            if result is not None:
                return result
        except HTTPError as error:
            if error.code not in (408, 429) and not 500 <= error.code < 600:
                raise
        except (URLError, TimeoutError, ConnectionError):
            pass
        time.sleep(interval)
    raise RuntimeError(f'Timed out waiting for {description}')


def inbox_snapshot(notify, headers, since, server_ids):
    data = call('GET', f'{notify}/inbox', headers, params={'since': since, 'limit': 1000}, quiet=True)
    messages = defaultdict(Counter)
    for item in data['items']:
        match = ALERT.fullmatch(item.get('body') or '')
        channel = item.get('channel')
        if match and channel in CHANNELS and match[1] in server_ids:
            server, metric, horizon, event_id = match.groups()
            messages[(server, metric, horizon)][(event_id, channel)] += 1
    return messages


def complete_alerts(messages, allowed):
    completed = set()
    for event, deliveries in messages.items():
        if event not in allowed:
            raise RuntimeError(f'Unexpected alert for {event}')
        if len({event_id for event_id, _ in deliveries}) != 1 or any(count > 1 for count in deliveries.values()):
            raise RuntimeError(f'Duplicate alert deliveries for {event}')
        if {channel for _, channel in deliveries} == set(CHANNELS):
            completed.add(event)
    return completed


def delivery_totals(messages):
    totals = dict.fromkeys(CHANNELS, 0)
    for deliveries in messages.values():
        for (_, channel), count in deliveries.items():
            totals[channel] += count
    return totals


def sample_candidates(server_ids, setting, preferred):
    if selected := os.getenv(setting):
        if selected not in server_ids:
            raise RuntimeError(f'{setting} server {selected} is absent from the catalog')
        return [selected]
    return sorted(server_ids, key=lambda server_id: (server_id != preferred, server_id))


def has_daily_history(points, start, end):
    if not isinstance(points, list) or len(points) != (end - start).days:
        return False
    for index, point in enumerate(points):
        try:
            timestamp = datetime.fromisoformat(point['timestamp'])
        except (KeyError, TypeError, ValueError):
            return False
        if timestamp != start + timedelta(days=index):
            return False
    return True


def main():
    load_environment()
    api = os.getenv('DEMO_API_URL', f"http://127.0.0.1:{os.getenv('API_PORT', '8080')}").rstrip('/')
    notify = os.getenv('NOTIFY_URL', 'https://api.external-services.dataprosvet.ru/notify').rstrip('/')
    result = {'startedAt': datetime.now(timezone.utc).isoformat(), 'apiUrl': api, 'notificationUrl': notify}
    try:
        notify_headers = {'Authorization': f"Bearer {os.environ['API_KEY']}"}
        if scenario := os.getenv('MOCK_SCENARIO'):
            notify_headers['X-Mock-Scenario'] = scenario
        wait_for(lambda: call('GET', f'{api}/health', quiet=True), 'API health')
        credentials = {
            'email': os.getenv('API_LOGIN_EMAIL', 'engineer@example.com'),
            'password': os.environ['API_LOGIN_PASSWORD'],
        }
        token = call('POST', f'{api}/v1/auth/login', payload=credentials)['accessToken']
        headers = {'Authorization': f'Bearer {token}'}

        def read(path, params=None, quiet=False):
            return call('GET', f'{api}/v1{path}', headers, params=params, quiet=quiet)

        servers = read('/servers')
        server_ids = sorted(server['id'] for server in servers)
        if not server_ids:
            raise RuntimeError('The server catalog is empty')
        if inventory_size := os.getenv('DEMO_EXPECTED_SERVERS'):
            if len(server_ids) != int(inventory_size):
                raise RuntimeError(f'Expected {inventory_size} monitored servers, got {len(server_ids)}')
        result['servers'] = len(server_ids)

        minimum_fresh = int(os.getenv('DEMO_MIN_FRESH_SERVERS', '1'))
        if not 1 <= minimum_fresh <= len(server_ids):
            raise ValueError('DEMO_MIN_FRESH_SERVERS must be between 1 and the number of servers')
        expected_stale = os.getenv('DEMO_EXPECTED_STALE_SERVERS')
        if expected_stale is not None:
            expected_stale = {value.strip() for value in expected_stale.split(',') if value.strip()}
            if expected_stale.difference(server_ids):
                raise ValueError('DEMO_EXPECTED_STALE_SERVERS contains IDs absent from the catalog')

        def fresh_states():
            states = [read(f'/servers/{sid}/current-state', quiet=True) for sid in server_ids]
            stale_ids = {state['serverId'] for state in states if state['stale']}
            if len(states) - len(stale_ids) < minimum_fresh:
                return None
            if expected_stale is not None and stale_ids != expected_stale:
                return None
            return states

        states = wait_for(fresh_states, 'current metrics')
        result['freshServers'] = sum(not state['stale'] for state in states)
        result['staleServers'] = sorted(state['serverId'] for state in states if state['stale'])

        end = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
        start = end - timedelta(days=30)
        window = {'from': start.isoformat(), 'to': end.isoformat(), 'resolution': 'daily'}
        for sid in sample_candidates(server_ids, 'DEMO_HISTORY_SERVER', 'srv-001'):
            points = read(f'/servers/{sid}/metrics', window, quiet=True)['points']
            if has_daily_history(points, start, end):
                result['history'] = {'serverId': sid, 'points': 30, 'first': points[0], 'last': points[-1]}
                break
        else:
            raise RuntimeError('No selected server has 30 daily points')

        forecast_candidates = sample_candidates(server_ids, 'DEMO_FORECAST_SERVER', 'srv-023')

        def forecasts_ready():
            for sid in forecast_candidates:
                forecasts = []
                for horizon in HORIZONS:
                    prediction = read(f'/servers/{sid}/forecasts', {'horizon': horizon}, quiet=True)
                    if prediction['status'] != 'ready':
                        break
                    forecasts.append(prediction)
                if len(forecasts) == len(HORIZONS):
                    return forecasts
            return None

        result['forecasts'] = wait_for(forecasts_ready, 'four forecasting horizons')

        thresholds = dict.fromkeys(METRICS, 80)
        expected = set()
        allowed = set()
        since = datetime.now(timezone.utc).isoformat()
        for sid in server_ids:
            previous_thresholds = read(f'/servers/{sid}/thresholds', quiet=True)
            for horizon in ('1d', '1m'):
                prediction = read(f'/servers/{sid}/forecasts', {'horizon': horizon}, quiet=True)
                if prediction['status'] != 'ready':
                    continue
                for metric in METRICS:
                    if prediction[metric] >= thresholds[metric]:
                        breach = (sid, metric.removesuffix('Percent'), horizon)
                        allowed.add(breach)
                        if prediction[metric] < previous_thresholds[metric]:
                            expected.add(breach)
            call('PUT', f'{api}/v1/servers/{sid}/thresholds', headers, payload=thresholds)
        result['expectedAlertEvents'] = len(expected)
        result['expectedAlertServers'] = sorted({server for server, _, _ in expected})

        def all_alerts():
            messages = inbox_snapshot(notify, notify_headers, since, server_ids)
            if expected <= complete_alerts(messages, allowed):
                return messages
            return None

        messages = wait_for(all_alerts, 'email and push alerts')
        result['notifiedServers'] = sorted({server for server, _, _ in complete_alerts(messages, allowed)})
        result['notifications'] = delivery_totals(messages)
        worker_interval = float(os.getenv('ALERT_INTERVAL_SECONDS', '15'))
        recheck_seconds = float(os.getenv('DEMO_ALERT_RECHECK_SECONDS', worker_interval + 3))
        time.sleep(recheck_seconds)
        next_messages = inbox_snapshot(notify, notify_headers, since, server_ids)
        if not expected <= complete_alerts(next_messages, allowed):
            raise RuntimeError('Previously confirmed alert deliveries disappeared from the inbox')
        result['notificationsAfterRecheck'] = delivery_totals(next_messages)
        result['ok'] = True
        return 0
    except (KeyError, RuntimeError, ValueError, OSError) as error:
        result['ok'] = False
        result['error'] = str(error)
        print(str(error), file=sys.stderr)
        return 1
    finally:
        result['finishedAt'] = datetime.now(timezone.utc).isoformat()
        report_path = Path(os.getenv('DEMO_REPORT_PATH', 'demo-result.local.json'))
        report_path.write_text(json.dumps(result, indent=2, ensure_ascii=False) + '\n')


if __name__ == '__main__':
    raise SystemExit(main())
