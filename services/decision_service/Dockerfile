FROM python:3.12-slim

WORKDIR /app

# Копируем зависимости
COPY services/decision_service/requirements.txt .

RUN pip install --no-cache-dir -r requirements.txt

# Копируем весь проект (чтобы были доступны proto-файлы и модули)
COPY services ./services

RUN python -m grpc_tools.protoc -I /app --python_out=/app --grpc_python_out=/app /app/services/decision_service/proto/decision.proto

ENV PYTHONPATH=/app
ENV PYTHONUNBUFFERED=1

EXPOSE 50052

# Запускаем сервер
CMD ["python", "-m", "services.decision_service.server"]
