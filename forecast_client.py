import grpc

from contracts.forecast.forecast_pb2 import RequestPredict
from contracts.forecast.forecast_pb2_grpc import ForecastServiceStub


def main():
    request = RequestPredict(serverID='srv-001', horizon='1m', mode='peak')
    with grpc.insecure_channel('localhost:50051') as channel:
        service = ForecastServiceStub(channel)
        print(service.Request(request, timeout=10))


if __name__ == '__main__':
    main()
