import logging
import os
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import requests
from dotenv import load_dotenv

load_dotenv()

log = logging.getLogger(__name__)
monitoring_url = os.getenv('MONITORING_URL') or 'https://api.external-services.dataprosvet.ru/monitoring'
url_servers = monitoring_url.rstrip('/') + '/v1/servers'
BACKOFF = (5, 10)
RETRYABLE_STATUSES = {429, 502, 503, 504}


def monitoring_headers():
    headers = {'X-API-Key': os.getenv('API_KEY')}
    if scenario := os.getenv('MOCK_SCENARIO'):
        headers['X-Mock-Scenario'] = scenario
    return headers


def retry_delay(value, default):
    if not value:
        return default
    try:
        seconds = int(value)
        return seconds if seconds >= 0 else default
    except ValueError:
        try:
            retry_at = parsedate_to_datetime(value)
            if retry_at.tzinfo is not None:
                return max(0, (retry_at - datetime.now(timezone.utc)).total_seconds())
        except (ValueError, TypeError, OverflowError):
            pass
        return default


def get_with_retry(URL, params):
    headers = monitoring_headers()
    for attempt, delay in enumerate((*BACKOFF, None), start=1):
        try:
            response = requests.get(URL, headers=headers, timeout=5, params=params)
        except (requests.Timeout, requests.ConnectionError) as error:
            log.warning('Monitoring request failed for %s (attempt %s): %s', URL, attempt, error)
        else:
            if response.status_code == 200:
                return response
            log.warning('Monitoring returned HTTP %s for %s (attempt %s)', response.status_code, URL, attempt)
            if response.status_code not in RETRYABLE_STATUSES:
                return None
            if delay is not None:
                delay = retry_delay(response.headers.get('Retry-After'), delay)
        if delay is None or delay > 60:
            break
        time.sleep(delay)
    return None
