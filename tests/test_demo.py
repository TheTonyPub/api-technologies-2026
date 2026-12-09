import json
import os
import unittest
from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from unittest.mock import patch

from scripts import demo


class DemoTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.report_path = Path(directory) / 'report.json'
        self.enterContext(patch.dict(os.environ, {
            'API_KEY': 'fixture-key',
            'API_LOGIN_PASSWORD': 'fixture-password',
            'DEMO_REPORT_PATH': str(self.report_path),
            'DEMO_ALERT_RECHECK_SECONDS': '0',
        }, clear=True))
        self.enterContext(patch.object(demo, 'load_environment'))
        self.enterContext(patch.object(demo, 'call', side_effect=self.reply))
        self.enterContext(patch.object(demo, 'inbox_snapshot', return_value=({}, {'email': 0, 'push': 0})))
        self.enterContext(patch.object(demo, 'wait_for', side_effect=self.check_immediately))
        self.enterContext(redirect_stderr(StringIO()))

    def check_immediately(self, check, description):
        result = check()
        if not result:
            raise RuntimeError(f'Timed out waiting for {description}')
        return result

    def reply(self, method, url, headers=None, *, payload=None, params=None, quiet=False):
        path = urlsplit(url).path
        if path == '/health':
            return {'status': 'ok'}
        if path == '/v1/auth/login':
            return {'accessToken': 'fixture-token'}
        if path == '/v1/servers':
            return [{'id': 'srv-101'}, {'id': 'srv-102'}]
        _, _, _, server, resource = path.split('/')
        if resource == 'current-state':
            return {'serverId': server, 'stale': server == 'srv-101'}
        if resource == 'metrics':
            return {'points': ([{'timestamp': f'2026-11-{day:02d}T00:00:00Z'} for day in range(1, 31)]
                               if server == 'srv-102' else [])}
        if resource == 'forecasts':
            return {
                'serverId': server, 'horizon': params['horizon'],
                'status': 'ready' if server == 'srv-102' else 'pending',
                **dict.fromkeys(demo.METRICS, 10),
            }
        if resource == 'thresholds' and method == 'PUT':
            self.assertEqual(payload, dict.fromkeys(demo.METRICS, 80))
            return payload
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

    def test_reports_missing_requested_sample(self):
        with patch.dict(os.environ, {'DEMO_HISTORY_SERVER': 'srv-000'}):
            self.assertEqual(demo.main(), 1)
        report = json.loads(self.report_path.read_text())
        self.assertFalse(report['ok'])
        self.assertIn('DEMO_HISTORY_SERVER server srv-000 is absent from the catalog', report['error'])
