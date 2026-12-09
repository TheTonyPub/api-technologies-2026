import os
import time

import requests
from dotenv import load_dotenv

load_dotenv()

headers = {
    'X-API-Key': os.getenv('API_KEY'),
}

mock_scenario = os.getenv('MOCK_SCENARIO')
if mock_scenario is not None:
     headers['X-MOCK-SCENARIO'] = mock_scenario

monitoring_url = os.getenv('MONITORING_URL') or 'https://api.external-services.dataprosvet.ru/monitoring'
url_servers = monitoring_url.rstrip('/') + '/v1/servers'

backoff = {'1': 5, '2' : 10, '3': 0}

# ---Работа с сетью---
def get_with_retry(URL,params):
    for attempt in range(1,len(backoff)+1):
        try:
            response=requests.get(URL, headers=headers, timeout=5, params=params)
        except requests.exceptions.Timeout as err:
            print(f'URL: {URL} Error: {err} attempt: {attempt}')
            if attempt == len(backoff):
                break
            time.sleep(backoff[str(attempt)])
            continue

        except requests.exceptions.ConnectionError as err:
            print(f'URL {URL} Error: {err} attempt: {attempt}')
            if attempt == (len(backoff)):
                break
            time.sleep(backoff[str(attempt)])
            continue

        if response.status_code == 200:
            return response

        elif response.status_code == 429 or response.status_code == 503:
            print(f'URL: {URL} Error: {response.status_code} attempt: {attempt}')
            if attempt == len(backoff):
                return None
            else:
                try:
                    timeout = int(response.headers.get('Retry-After'))
                    if timeout < 0:
                         timeout = backoff[str(attempt)]
                except (ValueError, TypeError):
                    timeout = backoff[str(attempt)]
                time.sleep(int(timeout))
        else:
            print(f'URL: {URL} Error: {response.status_code} attempt: {attempt}')
            return None
