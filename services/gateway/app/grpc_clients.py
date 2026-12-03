import logging, grpc
from .config import settings
from .generated import ml_service_pb2, ml_service_pb2_grpc
from .request_context import request_id_var
from .schemas import VerdictEnum
logger=logging.getLogger("gateway.grpc")
class UpstreamTimeoutError(Exception): pass
class UpstreamUnavailableError(Exception): pass
async def call_ml_service(channel,transaction_id,client_id,features):
 stub=ml_service_pb2_grpc.MLServiceStub(channel)
 request=ml_service_pb2.InferenceRequest(transaction_id=transaction_id,client_id=client_id,features=ml_service_pb2.InferenceFeatures(amount=float(features["amount"]),avg_amount_30d=float(features["avg_amount_30d"]),tx_count_24h=int(features["tx_count_24h"]),geo_risk=float(features["geo_risk"]),merchant_risk=float(features["merchant_risk"]),hour=int(features["hour"])))
 try:
  response=await stub.CheckTransaction(request,timeout=settings.ml_timeout_sec,metadata=(("x-request-id",request_id_var.get()),)); return float(response.score)
 except grpc.aio.AioRpcError as exc:
  if exc.code()==grpc.StatusCode.DEADLINE_EXCEEDED: raise UpstreamTimeoutError("Превышен таймаут ожидания ML-сервиса") from exc
  logger.error("request_id=%s ML gRPC error tx=%s code=%s",request_id_var.get(),transaction_id,exc.code().name)
  raise UpstreamUnavailableError(f"ML-сервис недоступен ({exc.code().name})") from exc
async def call_decision_service(channel,transaction_id,score):
 _=(channel,transaction_id)
 return VerdictEnum.FRAUD if score>=0.5 else VerdictEnum.APPROVED
