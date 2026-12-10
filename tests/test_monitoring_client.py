import unittest
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from unittest.mock import Mock, call, patch

import requests

from services.monitoring import client


class MonitoringRetryTests(unittest.TestCase):
    def test_retries_timeout_and_rate_limit_then_returns_response(self):
        ok = Mock(status_code=200)
        limited = Mock(status_code=429, headers={'Retry-After': '8'})
        with patch.object(client.requests, 'get', side_effect=[requests.Timeout(), limited, ok]) as get:
            with patch.object(client.time, 'sleep') as sleep, self.assertLogs(client.log, level='WARNING'):
                self.assertIs(client.get_with_retry(client.url_servers, {'limit': 1}), ok)
        self.assertEqual(get.call_count, 3)
        self.assertEqual(get.call_args.kwargs['params'], {'limit': 1})
        self.assertEqual(sleep.call_args_list, [call(5), call(8)])

    def test_permanent_failure_and_long_retry_delay_return_control(self):
        for status, headers in ((404, {}), (503, {'Retry-After': '120'})):
            with self.subTest(status=status):
                with patch.object(client.requests, 'get', return_value=Mock(status_code=status, headers=headers)) as get:
                    with patch.object(client.time, 'sleep') as sleep, self.assertLogs(client.log, level='WARNING'):
                        self.assertIsNone(client.get_with_retry(client.url_servers, None))
                get.assert_called_once()
                sleep.assert_not_called()

    def test_retry_after_accepts_http_date_and_uses_fallback_for_bad_value(self):
        retry_at = datetime.now(timezone.utc) + timedelta(seconds=20)
        delay = client.retry_delay(format_datetime(retry_at, usegmt=True), 5)
        self.assertLessEqual(delay, 20)
        self.assertGreater(delay, 10)
        self.assertEqual(client.retry_delay('bad date', 5), 5)
