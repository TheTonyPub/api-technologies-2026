FROM python:3.12-slim
WORKDIR /app
COPY services/sync_service/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY services/sync_service ./services/sync_service
CMD ["python", "-m", "services.sync_service.main"]
