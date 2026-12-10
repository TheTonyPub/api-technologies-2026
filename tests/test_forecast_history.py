import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

from services.forecast.prototype import check_metrics, get_metrics_all


class ForecastHistoryTests(unittest.TestCase):
    def test_requires_one_sample_per_day_in_the_requested_window(self):
        start = datetime(2026, 11, 1, tzinfo=timezone.utc)
        window = {'from': start.isoformat(), 'to': (start + timedelta(days=30)).isoformat()}
        points = [{'ts': (start + timedelta(days=i)).isoformat(), 'cpuPercent': i} for i in range(30)]
        response = Mock()
        response.json.return_value = {'points': points}
        server = {'serverId': 'srv-001'}
        metrics = check_metrics(response, server, window)
        features = get_metrics_all(metrics, server, 'cpu')
        self.assertEqual((features['d1'], features['d30']), (0, 29))
        points[1] = points[0]
        self.assertIsNone(check_metrics(response, server, window))
