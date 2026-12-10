import json
import os
import unittest
from contextlib import redirect_stderr
from datetime import datetime, timedelta
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import HTTPError
from urllib.parse import urlsplit
from unittest.mock import Mock, patch

from scripts import demo


class WaitForTests(unittest.TestCase):
    def test_bad_credentials_fail_on_first_attempt(self):
        error = HTTPError('https://example.test', 401, 'Unauthorized', {}, None)
        check = Mock(side_effect=[error, AssertionError('Unexpected retry after HTTP 401')])
        with patch.object(demo.time, 'sleep') as sleep, self.assertRaises(HTTPError):
            demo.wait_for(check, 'authorized request')
        check.assert_called_once()
        sleep.assert_not_called()

    def test_temporary_http_errors_can_recover(self):
        for code in (429, 503):
            with self.subTest(code=code):
                error = HTTPError('https://example.test', code, 'Try again', {}, None)
                check = Mock(side_effect=[error, 'ready'])
                with patch.object(demo.time, 'sleep') as sleep:
                    self.assertEqual(demo.wait_for(check, 'service startup'), 'ready')
                self.assertEqual(check.call_count, 2)
                sleep.assert_called_once()


class DemoTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.report_path = Path(directory) / 'report.json'
        self.enterContext(patch.dict(os.environ, {
            'API_KEY': 'fixture-key',
            'API_LOGIN_PASSWORD': 'fixture-password',
            'DEMO_REPORT_PATH': str(self.report_path),
            'DEMO_ALERT_RECHECK_SECONDS': '0',
            'DEMO_EXPECTED_SERVERS': '2',
            'DEMO_MIN_FRESH_SERVERS': '1',
            'DEMO_EXPECTED_STALE_SERVERS': 'srv-101',
            'DEMO_HISTORY_SERVER': '',
            'DEMO_FORECAST_SERVER': '',
        }, clear=True))
        self.enterContext(patch.object(demo, 'load_environment'))
        self.enterContext(patch.object(demo, 'call', side_effect=self.reply))
        self.enterContext(patch.object(demo, 'wait_for', side_effect=self.check_immediately))
        self.enterContext(redirect_stderr(StringIO()))
        self.forecast_cpu = 10
        self.previous_threshold = 100
        self.inbox = []
        self.inbox_after_recheck = None
        self.inbox_windows = []

    def check_immediately(self, check, description):
        result = check()
        if result is None:
            raise RuntimeError(f'Timed out waiting for {description}')
        return result

    def reply(self, method, url, headers=None, *, payload=None, params=None):
        path = urlsplit(url).path
        if path == '/health':
            return {'status': 'ok'}
        if path == '/v1/auth/login':
            return {'accessToken': 'fixture-token'}
        if path == '/v1/servers':
            return [{'id': 'srv-101'}, {'id': 'srv-102'}]
        if path == '/notify/inbox':
            self.inbox_windows.append(datetime.fromisoformat(params['since']))
            if len(self.inbox_windows) > 1 and self.inbox_after_recheck is not None:
                return {'items': self.inbox_after_recheck}
            return {'items': self.inbox}
        _, _, _, server, resource = path.split('/')
        if resource == 'current-state':
            return {'serverId': server, 'stale': server == 'srv-101'}
        if resource == 'metrics':
            start = datetime.fromisoformat(params['from'])
            points = [{'timestamp': (start + timedelta(days=index)).isoformat()} for index in range(30)]
            if server == 'srv-101':
                points[-1] = points[-2]
            return {'points': points}
        if resource == 'forecasts':
            return {
                'serverId': server, 'horizon': params['horizon'],
                'status': 'ready' if server == 'srv-102' else 'pending',
                'cpuPercent': self.forecast_cpu, 'ramPercent': 10, 'diskPercent': 10,
            }
        if resource == 'thresholds':
            if method == 'PUT':
                self.assertEqual(payload, dict.fromkeys(demo.METRICS, 80))
                return payload
            return dict.fromkeys(demo.METRICS, self.previous_threshold)
        raise AssertionError(f'Unexpected HTTP fixture call {method} {path}')

    def test_selects_samples_with_complete_data_from_catalog(self):
        self.assertEqual(demo.main(), 0)
        report = json.loads(self.report_path.read_text())
        self.assertTrue(report['ok'])
        self.assertEqual(report['servers'], 2)
        self.assertEqual(report['freshServers'], 1)
        self.assertEqual(report['staleServers'], ['srv-101'])
        self.assertEqual(report['history']['serverId'], 'srv-102')
        self.assertEqual(report['history']['points'], 30)
        self.assertEqual([item['horizon'] for item in report['forecasts']], list(demo.HORIZONS))

    def test_checks_configured_catalog_size(self):
        with patch.dict(os.environ, {'DEMO_EXPECTED_SERVERS': '40'}):
            self.assertEqual(demo.main(), 1)
        report = json.loads(self.report_path.read_text())
        self.assertFalse(report['ok'])
        self.assertIn('Expected 40 monitored servers, got 2', report['error'])

    def test_missing_day_cannot_be_replaced_by_a_duplicate(self):
        with patch.dict(os.environ, {'DEMO_HISTORY_SERVER': 'srv-101'}):
            self.assertEqual(demo.main(), 1)
        report = json.loads(self.report_path.read_text())
        self.assertIn('No selected server has 30 daily points', report['error'])

    def test_reports_missing_requested_sample(self):
        with patch.dict(os.environ, {'DEMO_HISTORY_SERVER': 'srv-000'}):
            self.assertEqual(demo.main(), 1)
        report = json.loads(self.report_path.read_text())
        self.assertFalse(report['ok'])
        self.assertIn('DEMO_HISTORY_SERVER server srv-000 is absent from the catalog', report['error'])

    def prepare_deliveries(self):
        self.forecast_cpu = 90
        self.inbox = [
            {'channel': channel, 'body': f'srv-102 cpu {horizon}: 90.00% >= 80.00% [alert={event_id}]'}
            for horizon, event_id in (('1d', 'a1'), ('1m', 'a2'))
            for channel in demo.CHANNELS
        ]

    def test_confirms_both_channels_for_each_new_breach(self):
        self.prepare_deliveries()
        self.inbox.append({'channel': 'email', 'body': 'srv-other cpu 1d: 95.00% >= 80.00% [alert=a3]'})
        self.assertEqual(demo.main(), 0)
        report = json.loads(self.report_path.read_text())
        self.assertEqual(report['expectedAlertEvents'], 2)
        self.assertEqual(report['notifiedServers'], ['srv-102'])
        self.assertEqual(report['notificationsAfterRecheck'], {'email': 2, 'push': 2})
        self.assertEqual(self.inbox_windows[0], self.inbox_windows[1])

    def test_rejects_duplicate_delivery_in_later_cycle(self):
        self.prepare_deliveries()
        self.inbox_after_recheck = [*self.inbox, self.inbox[0]]
        self.assertEqual(demo.main(), 1)
        report = json.loads(self.report_path.read_text())
        self.assertFalse(report['ok'])
        self.assertIn('Duplicate alert deliveries', report['error'])

    def test_existing_breaches_are_not_counted_as_new(self):
        self.forecast_cpu = 90
        self.previous_threshold = 80
        self.assertEqual(demo.main(), 0)
        report = json.loads(self.report_path.read_text())
        self.assertEqual(report['expectedAlertEvents'], 0)
        self.assertEqual(report['notifiedServers'], [])
