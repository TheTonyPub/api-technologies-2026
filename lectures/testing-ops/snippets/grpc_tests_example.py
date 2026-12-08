"""Пример со слайда про gRPC: как тестировать gRPC-сервис без сети.

Это фрагмент, а не часть демо: в Task Tracker нет gRPC. Предполагается, что из tasks.proto
сгенерированы tasks_pb2 и tasks_pb2_grpc (python -m grpc_tools.protoc ...),
а TaskService — ваша реализация сервиса.
"""

from concurrent import futures

import grpc
import pytest

from tasks_pb2 import GetTaskRequest
from tasks_pb2_grpc import TaskServiceStub, add_TaskServiceServicer_to_server
from server import TaskService


@pytest.fixture
def stub():
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=2))
    add_TaskServiceServicer_to_server(TaskService(), server)
    port = server.add_insecure_port("127.0.0.1:0")   # ОС выдаст любой свободный порт
    server.start()
    with grpc.insecure_channel(f"127.0.0.1:{port}") as channel:
        yield TaskServiceStub(channel)
    server.stop(0)


def test_get_unknown_task(stub):
    with pytest.raises(grpc.RpcError) as e:
        stub.GetTask(GetTaskRequest(task_id=999))
    assert e.value.code() == grpc.StatusCode.NOT_FOUND   # вместо HTTP 404
