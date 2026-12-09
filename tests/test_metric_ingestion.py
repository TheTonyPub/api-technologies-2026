import json
import os
import unittest
from unittest.mock import Mock, call, patch

from pydantic import ValidationError

from services.metrics import consumer
from services.metrics.schema import MetricSample


SAMPLE = {
    'serverId': 'srv-042',
    'timestamp': '2026-09-24T10:14:00Z',
    'cpuPercent': 75,
    'ramPercent': 61.5,
    'diskPercent': 42,
}


class MetricSchemaTests(unittest.TestCase):
    def test_requires_date_time_with_offset(self):
        for timestamp in ('2026-09-24T12:14:00.123+02:00', '2026-09-24t10:14:00z'):
            with self.subTest(timestamp=timestamp):
                MetricSample.model_validate({**SAMPLE, 'timestamp': timestamp})
        for timestamp in ('1700000000', 1700000000, '2026-09-24T10:14:00'):
            with self.subTest(timestamp=timestamp), self.assertRaises(ValidationError):
                MetricSample.model_validate({**SAMPLE, 'timestamp': timestamp})

    def test_requires_a_storable_server_id(self):
        for server_id in ('', ' ', 'srv\x00042', 'x' * 256):
            with self.subTest(server_id=server_id), self.assertRaises(ValidationError):
                MetricSample.model_validate({**SAMPLE, 'serverId': server_id})


class ConsumerTests(unittest.TestCase):
    def test_skips_bad_message_and_processes_next_sample(self):
        broker = Mock()
        cache = Mock()
        malformed = Mock()
        malformed.value.return_value = b'not JSON'
        valid = Mock()
        valid.value.return_value = json.dumps(SAMPLE).encode()
        with patch.object(consumer, 'save_sample') as save:
            with self.assertLogs(consumer.log, 'WARNING'):
                consumer.process_message(broker, cache, malformed)
            consumer.process_message(broker, cache, valid)
        save.assert_called_once_with(cache, MetricSample.model_validate(SAMPLE))
        self.assertEqual(broker.commit.call_args_list, [
            call(message=malformed, asynchronous=False), call(message=valid, asynchronous=False),
        ])

    def test_storage_failure_leaves_message_for_retry(self):
        broker = Mock()
        message = Mock()
        message.value.return_value = json.dumps(SAMPLE).encode()
        with patch.object(consumer, 'save_sample', side_effect=ConnectionError('database unavailable')):
            with self.assertRaises(ConnectionError):
                consumer.process_message(broker, Mock(), message)
        broker.commit.assert_not_called()


class CollectorTests(unittest.TestCase):
    def setUp(self):
        with patch('confluent_kafka.Producer'):
            from services.metrics import collector
        self.collector = collector
        self.producer = self.enterContext(patch.object(collector, 'producer'))
        self.enterContext(patch.dict(os.environ, {'AGENT_API_KEY': 'local-test'}))
        self.sample = MetricSample.model_validate(SAMPLE)

    def test_returns_ack_after_kafka_confirms_delivery(self):
        def acknowledge(*args, **kwargs):
            kwargs['on_delivery'](None, None)

        self.producer.produce.side_effect = acknowledge
        result = self.collector.ingest(self.sample, 'local-test')
        self.assertTrue(result['accepted'])
        self.assertIsNotNone(result['receivedAt'].tzinfo)
        self.assertEqual(json.loads(self.producer.produce.call_args.kwargs['value'])['serverId'], 'srv-042')

    def test_missing_ack_returns_service_unavailable(self):
        result = self.collector.ingest(self.sample, 'local-test')
        self.assertEqual(result.status_code, 503)

    def test_invalid_key_does_not_publish(self):
        result = self.collector.ingest(self.sample, 'incorrect')
        self.assertEqual(result.status_code, 401)
        self.producer.produce.assert_not_called()
