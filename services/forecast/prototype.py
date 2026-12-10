import datetime as dt
from urllib.parse import quote

import dill
import pandas as pd

from services.monitoring.client import get_with_retry, url_servers


HISTORY_DAYS = 30
ONE_DAY = dt.timedelta(days=1)


def history_window():
    end = dt.datetime.now(dt.timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    start = end - dt.timedelta(days=HISTORY_DAYS)
    return {'step': '1d', 'agg': 'mean', 'from': start.isoformat(), 'to': end.isoformat()}


def get_art():
    with open('capacity-forecast-v1.dill', 'rb') as model_file:
        return dill.load(model_file)


def check_metrics(metrics_response, server, params=None):
    if params is None:
        params = history_window()
    expected = dt.datetime.fromisoformat(params['from'])
    try:
        metrics = metrics_response.json()
        points = metrics['points']
        if not isinstance(points, list) or len(points) != HISTORY_DAYS:
            return None
        for point in points:
            if dt.datetime.fromisoformat(point['ts']) != expected:
                return None
            expected += ONE_DAY
    except (ValueError, KeyError, TypeError):
        return None
    if expected == dt.datetime.fromisoformat(params['to']):
        return metrics
    return None


def get_metrics_all(metrics, server, name):
    """Модель ожидает название метрики и значения d1…d30 от старых к новым."""
    points = metrics['points']
    if len(points) != HISTORY_DAYS:
        return None
    features = {'metric': name}
    for day, point in enumerate(points, start=1):
        value = point.get(f'{name}Percent')
        if type(value) not in (int, float) or not 0 <= value <= 100:
            return None
        features[f'd{day}'] = value
    return features


def predict(data, art, horizon, mode):
    features = pd.DataFrame([data], columns=art['meta']['features'])
    model = art['models'][horizon][mode]
    return float(model.predict(features)[0])


def predict_server_metrics(metrics, server, horizon, mode, art):
    forecasts = {}
    for name in ('cpu', 'ram', 'disk'):
        features = get_metrics_all(metrics, server, name)
        if features is not None:
            forecasts[name] = predict(features, art, horizon, mode)
    return forecasts


def get_server_history(server):
    params = history_window()
    server_id = quote(server['serverId'], safe='')
    response = get_with_retry(f'{url_servers}/{server_id}/metrics', params)
    if response is None:
        return None
    return check_metrics(response, server, params)


def main():
    model = get_art()
    response = get_with_retry(url_servers, None)
    if response is None:
        return
    for server in response.json():
        metrics = get_server_history(server)
        if metrics is not None:
            forecast = predict_server_metrics(metrics, server, '1m', 'peak', model)
            print(server['serverId'], forecast)


if __name__ == '__main__':
    main()
