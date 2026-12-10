import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock, patch

import requests

from services.monitoring import agent


CURRENT_METRICS = {
    'measuredAt': '2026-09-24T10:14:00Z',
    'cpuPercent': 78.4,
    'ramPercent': 65.1,
    'diskPercent': 41.0,
}


class MonitoringAgentTests(unittest.TestCase):
    def test_bad_inventory_rows_and_samples_do_not_prevent_valid_delivery(self):
        servers = [
            None, {}, {'serverId': ''}, {'serverId': 4}, {'serverId': 'x' * 256},
            {'serverId': 'bad'}, {'serverId': 'valid'}, {'serverId': 'valid'},
        ]
        urls = {
            agent.url_servers: servers,
            f'{agent.url_servers}/bad/metrics/current': {'measuredAt': 'not a timestamp'},
            f'{agent.url_servers}/valid/metrics/current': CURRENT_METRICS,
        }
        with (
            patch.object(agent, 'get_with_retry', side_effect=lambda url, _: Mock(json=lambda: urls[url])) as get,
            patch.object(agent.requests, 'post', return_value=Mock(status_code=202)) as post,
            patch.dict(os.environ, {'AGENT_API_KEY': 'test-only', 'COLLECTOR_URL': 'http://example.test/metrics'}),
            ThreadPoolExecutor(max_workers=2) as pool,
            self.assertLogs(agent.log, level='INFO') as logs,
        ):
            agent.poll_once(pool)

        self.assertEqual(get.call_count, 3)
        post.assert_called_once_with(
            'http://example.test/metrics',
            headers={'X-Agent-Api-Key': 'test-only'},
            json={
                'serverId': 'valid', 'timestamp': CURRENT_METRICS['measuredAt'],
                'cpuPercent': 78.4, 'ramPercent': 65.1, 'diskPercent': 41.0,
            },
            timeout=7,
        )
        self.assertIn('Collector accepted 1/2 current samples', logs.output[-1])

    def test_invalid_sample_is_never_posted(self):
        malformed = (
            [],
            {**CURRENT_METRICS, 'measuredAt': '2026-09-24T10:14:00'},
            {**CURRENT_METRICS, 'cpuPercent': float('nan')},
            {**CURRENT_METRICS, 'diskPercent': '41.0'},
        )
        for value in malformed:
            with self.subTest(value=value):
                with (
                    patch.object(agent, 'get_with_retry', return_value=Mock(json=lambda: value)),
                    patch.object(agent.requests, 'post') as post,
                    self.assertLogs(agent.log, level='WARNING'),
                ):
                    self.assertFalse(agent.send_sample('srv-042'))
                post.assert_not_called()

    def test_bad_inventory_shape_or_json_does_not_schedule_work(self):
        for response in (Mock(json=Mock(return_value={})), Mock(json=Mock(side_effect=ValueError))):
            pool = Mock()
            with patch.object(agent, 'get_with_retry', return_value=response):
                with self.assertLogs(agent.log, level='WARNING'):
                    agent.poll_once(pool)
            pool.submit.assert_not_called()

    def test_missing_agent_key_does_not_schedule_post(self):
        with (
            patch.object(agent, 'get_with_retry', return_value=Mock(json=lambda: CURRENT_METRICS)),
            patch.object(agent.requests, 'post') as post,
            patch.dict(os.environ, {'AGENT_API_KEY': ''}),
            self.assertLogs(agent.log, level='WARNING'),
        ):
            self.assertFalse(agent.send_sample('srv-042'))
        post.assert_not_called()


class CollectorDeliveryTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {'AGENT_API_KEY': 'test-only'}))
        self.sample = {
            'serverId': 'srv-042', 'timestamp': CURRENT_METRICS['measuredAt'],
            'cpuPercent': 78.4, 'ramPercent': 65.1, 'diskPercent': 41.0,
        }

    def test_temporary_failures_retry_the_same_sample(self):
        for failure, delay in (
            (requests.Timeout(), 1),
            (Mock(status_code=503, headers={'Retry-After': '2'}), 2),
        ):
            with self.subTest(failure=failure):
                with (
                    patch.object(agent.requests, 'post', side_effect=[failure, Mock(status_code=202)]) as post,
                    patch.object(agent.time, 'sleep') as sleep,
                    self.assertLogs(agent.log, level='WARNING'),
                ):
                    self.assertTrue(agent.post_sample(self.sample))
                self.assertEqual(post.call_count, 2)
                self.assertEqual(post.call_args_list[0], post.call_args_list[1])
                sleep.assert_called_once_with(delay)

    def test_permanent_failure_or_long_retry_delay_does_not_hold_worker(self):
        for status, headers in ((400, {}), (401, {}), (503, {'Retry-After': '90'})):
            with self.subTest(status=status):
                with (
                    patch.object(agent.requests, 'post', return_value=Mock(status_code=status, headers=headers)) as post,
                    patch.object(agent.time, 'sleep') as sleep,
                    self.assertLogs(agent.log, level='WARNING'),
                ):
                    self.assertFalse(agent.post_sample(self.sample))
                post.assert_called_once()
                sleep.assert_not_called()

    def test_retry_exhaustion_returns_false(self):
        with (
            patch.object(agent.requests, 'post', side_effect=requests.ConnectionError()) as post,
            patch.object(agent.time, 'sleep') as sleep,
            self.assertLogs(agent.log, level='WARNING'),
        ):
            self.assertFalse(agent.post_sample(self.sample))
        self.assertEqual(post.call_count, 2)
        sleep.assert_called_once_with(1)
