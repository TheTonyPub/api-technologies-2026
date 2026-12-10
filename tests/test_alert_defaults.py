import os
import unittest
from contextlib import nullcontext
from unittest.mock import patch

import psycopg
from psycopg.rows import dict_row

from services import alerts, api


@unittest.skipUnless(os.getenv('HISTORY_TEST_DATABASE_URL'), 'Requires PostgreSQL')
class DefaultThresholdTests(unittest.TestCase):
    def test_api_summary_and_alerts_use_the_same_default(self):
        with psycopg.connect(os.environ['HISTORY_TEST_DATABASE_URL'], row_factory=dict_row) as conn:
            for table, fields in {
                'information_systems': 'id text',
                'servers': 'id text, is_id text, deleted_at timestamptz',
                'server_thresholds': 'server_id text, cpu_percent float, ram_percent float, disk_percent float',
                'server_forecasts': 'server_id text, horizon text, mode text, cpu_percent float, ram_percent float, disk_percent float',
            }.items():
                conn.execute(f'CREATE TEMP TABLE {table} ({fields})')
            conn.execute("INSERT INTO information_systems VALUES ('is-test')")
            conn.execute("INSERT INTO servers VALUES ('srv-test', 'is-test', NULL)")
            conn.execute("INSERT INTO server_forecasts VALUES ('srv-test', '1d', 'peak', 100, 99, 50)")
            with patch.object(api, 'database', return_value=nullcontext(conn)):
                self.assertEqual(api.summary('is-test')['serversOverThreshold1d'], 1)
            events = alerts.breached_thresholds(conn)
            self.assertEqual([(row['metric'], row['threshold']) for row in events], [('cpu', 100)])
