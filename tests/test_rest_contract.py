import os
import unittest
from datetime import datetime, timezone

import psycopg
from pydantic import ValidationError

from services import api


class RestContractTests(unittest.TestCase):
    def test_thresholds_require_json_numbers(self):
        body = {'cpuPercent': 1, 'ramPercent': 55.5, 'diskPercent': 100}
        self.assertEqual(api.Thresholds.model_validate(body).ramPercent, 55.5)
        for value in (True, '55', 0, 101):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                api.Thresholds.model_validate({**body, 'ramPercent': value})

    def test_swagger_declares_bearer_auth_for_protected_routes(self):
        schema = api.app.openapi()
        self.assertEqual(schema['components']['securitySchemes']['bearerAuth']['scheme'], 'bearer')
        self.assertEqual(schema['paths']['/v1/servers']['get']['security'], [{'bearerAuth': []}])
        self.assertNotIn('security', schema['paths']['/v1/auth/login']['post'])


@unittest.skipUnless(os.getenv('HISTORY_TEST_DATABASE_URL'), 'Set HISTORY_TEST_DATABASE_URL for PostgreSQL history tests')
class HistoryWindowTests(unittest.TestCase):
    def setUp(self):
        self.conn = psycopg.connect(os.environ['HISTORY_TEST_DATABASE_URL'])
        self.addCleanup(self.conn.close)
        self.conn.execute('''CREATE TEMP TABLE server_live_metrics (
            server_id text, measured_at timestamptz, cpu_percent float, ram_percent float, disk_percent float
        )''')
        self.conn.execute('''CREATE TEMP TABLE server_daily_metrics (
            server_id text, day date, cpu_percent float, ram_percent float, disk_percent float
        )''')
        self.conn.execute('''INSERT INTO server_live_metrics VALUES
            ('srv-1', '2026-03-01 10:10:00Z', 20, 20, 20),
            ('srv-1', '2026-03-01 10:30:00Z', 40, 40, 40),
            ('srv-1', '2026-03-01 10:45:00Z', 80, 80, 80)
        ''')
        self.conn.execute("INSERT INTO server_daily_metrics VALUES ('srv-1', '2026-03-01', 99, 99, 99)")

    def test_partial_hour_and_day_include_only_in_range_samples(self):
        start = datetime(2026, 3, 1, 10, 15, tzinfo=timezone.utc)
        end = datetime(2026, 3, 1, 10, 45, tzinfo=timezone.utc)
        for resolution in ('hourly', 'daily'):
            with self.subTest(resolution=resolution):
                sql, values = api.history_query(resolution, 'srv-1', start, end)
                self.assertEqual(self.conn.execute(sql, values).fetchall(), [(start, 40, 40, 40)])

    def test_full_day_uses_one_archived_aggregate(self):
        start = datetime(2026, 3, 1, tzinfo=timezone.utc)
        end = datetime(2026, 3, 2, tzinfo=timezone.utc)
        sql, values = api.history_query('daily', 'srv-1', start, end)
        self.assertEqual(self.conn.execute(sql, values).fetchall(), [(start, 99, 99, 99)])
