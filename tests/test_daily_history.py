import os
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest.mock import MagicMock, Mock, patch

from db import load_daily_metrics as loader


class DailyHistoryTests(unittest.TestCase):
    def test_normalizes_dates_and_skips_duplicate_invalid_and_out_of_range_points(self):
        point = {'ts': '2026-03-02T01:00:00+03:00', 'cpuPercent': 42, 'ramPercent': 50, 'diskPercent': 70.5}
        history = loader.valid_history([
            point,
            {**point, 'ts': '2026-03-01T22:00:00Z', 'cpuPercent': 99},
            {**point, 'ts': '2026-03-02', 'cpuPercent': float('nan')},
            {**point, 'ts': '2026-03-02', 'ramPercent': True},
            {**point, 'ts': '2026-03-02T00:00:00'},
            {**point, 'ts': '2026-02-28'},
            {**point, 'ts': '2026-03-03'},
            None,
        ], date(2026, 3, 1), date(2026, 3, 3))
        self.assertEqual(history, {date(2026, 3, 1): (42, 50, 70.5)})

    def test_request_encodes_server_id_and_distinguishes_empty_from_bad_response(self):
        end = datetime(2026, 3, 3, tzinfo=timezone.utc)
        start = end - timedelta(days=365)
        response = Mock(**{'json.return_value': {'points': []}})
        with patch.object(loader, 'get_with_retry', return_value=response) as get:
            self.assertEqual(loader.get_year_history('srv/1', start, end), {})
        self.assertTrue(get.call_args.args[0].endswith('/srv%2F1/metrics'))
        self.assertEqual(get.call_args.args[1], {
            'step': '1d', 'agg': 'mean', 'from': start.isoformat(), 'to': end.isoformat(),
        })
        response.json.side_effect = ValueError('truncated JSON')
        with patch.object(loader, 'get_with_retry', return_value=response), self.assertLogs(loader.log, 'WARNING'):
            self.assertIsNone(loader.get_year_history('srv-1', start, end))

    def test_batch_is_duplicate_safe_and_deleted_servers_are_skipped(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.rowcount = 1
        history = {date(2026, 3, 1): (25, 30, 60)}

        self.assertEqual(loader.save_server_history(connection, 'srv-1', history), 1)
        self.assertIn('deleted_at IS NULL FOR SHARE', cursor.execute.call_args.args[0])
        self.assertIn('ON CONFLICT (server_id, day) DO NOTHING', cursor.executemany.call_args.args[0])
        self.assertEqual(cursor.executemany.call_args.args[1], [('srv-1', date(2026, 3, 1), 25, 30, 60)])
        cursor.executemany.reset_mock()
        cursor.execute.return_value.fetchone.return_value = None
        self.assertEqual(loader.save_server_history(connection, 'srv-1', history), 0)
        cursor.executemany.assert_not_called()

    def test_loader_finishes_when_history_is_unavailable_for_only_one_server(self):
        history = {date(2026, 3, 1): (25, 30, 60)}
        with (
            patch.dict(os.environ, {'DATABASE_URL': 'test'}),
            patch.object(loader, 'database'),
            patch.object(loader, 'apply_migrations'),
            patch.object(loader, 'fetch_catalog'),
            patch.object(loader, 'fetch_systems'),
            patch.object(loader, 'register_servers', return_value=['srv-1', 'srv-2']),
            patch.object(loader, 'get_year_history', side_effect=[None, history]) as fetch,
            patch.object(loader, 'save_server_history', return_value=1) as save,
        ):
            loader.main()
        self.assertEqual(fetch.call_args_list[0].args[1:], fetch.call_args_list[1].args[1:])
        self.assertEqual(save.call_args.args[1:], ('srv-2', history))
