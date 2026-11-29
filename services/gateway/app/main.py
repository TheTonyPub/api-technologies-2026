import asyncio, logging, re
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from time import perf_counter
from uuid import uuid4
import grpc, httpx, redis.asyncio as redis
from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest
from .config import settings
from .grpc_clients import UpstreamTimeoutError, UpstreamUnavailableError
from .orchestrator import evaluate_transaction_flow
from .request_context import request_id_var
from .schemas import ErrorResponse, HealthResponse, TransactionRequest, TransactionVerdictResponse
logger=logging.getLogger("gateway")
REQUESTS=Counter("antifraud_http_requests_total","HTTP requests",("method","route","status"))
DURATION=Histogram("antifraud_http_request_duration_seconds","HTTP duration",("method","route"),buckets=(.005,.01,.025,.05,.075,.1,.25,.5,1,2.5,5))
IN_PROGRESS=Gauge("antifraud_http_requests_in_progress","Requests in progress")
@asynccontextmanager
async def lifespan(app):
 app.state.redis=redis.Redis(host=settings.redis_host,port=settings.redis_port,db=settings.redis_db,decode_responses=True,socket_timeout=settings.redis_timeout_sec,socket_connect_timeout=settings.redis_timeout_sec)
 app.state.ml_channel=grpc.aio.insecure_channel(settings.ml_grpc_addr)
 app.state.decision_channel=grpc.aio.insecure_channel(settings.decision_grpc_addr)
 app.state.bg_tasks=set()
 app.state.http_client=httpx.AsyncClient(base_url=settings.updater_url,timeout=settings.updater_timeout_sec) if settings.updater_url else None
 yield
 for task in list(app.state.bg_tasks): task.cancel()
 await app.state.redis.aclose(); await app.state.ml_channel.close(); await app.state.decision_channel.close()
 if app.state.http_client: await app.state.http_client.aclose()
app=FastAPI(title=settings.app_name,version="1.0.0",lifespan=lifespan)
@app.middleware("http")
async def observability(request,call_next):
 supplied=request.headers.get("X-Request-Id","")
 rid=supplied if re.fullmatch(r"[A-Za-z0-9._:-]{1,128}",supplied) else str(uuid4())
 token=request_id_var.set(rid); started=perf_counter(); IN_PROGRESS.inc(); response=None
 try:
  response=await call_next(request); response.headers["X-Request-Id"]=rid; return response
 finally:
  elapsed=perf_counter()-started; route=getattr(request.scope.get("route"),"path","unmatched"); code=str(response.status_code if response else 500)
  REQUESTS.labels(request.method,route,code).inc(); DURATION.labels(request.method,route).observe(elapsed); IN_PROGRESS.dec()
  logger.info("request_id=%s method=%s route=%s status=%s duration_ms=%.2f",rid,request.method,route,code,elapsed*1000); request_id_var.reset(token)
@app.get("/metrics",include_in_schema=False)
async def metrics(): return Response(generate_latest(),media_type=CONTENT_TYPE_LATEST)
@app.exception_handler(RequestValidationError)
async def validation(request,exc):
 errors=exc.errors()
 if any(e.get("type")=="json_invalid" for e in errors): return JSONResponse(status_code=400,content=ErrorResponse(code="BAD_REQUEST",message="Некорректный синтаксис JSON").model_dump())
 fields=", ".join(".".join(str(p) for p in e.get("loc",[]) if p!="body") for e in errors)
 return JSONResponse(status_code=422,content=ErrorResponse(code="VALIDATION_ERROR",message=f"Ошибка валидации: {fields or 'некорректные данные'}").model_dump())
@app.exception_handler(UpstreamTimeoutError)
async def timeout(request,exc):
 r=JSONResponse(status_code=504,content=ErrorResponse(code="UPSTREAM_TIMEOUT",message=str(exc)).model_dump()); r.headers["X-Request-Id"]=request_id_var.get(); return r
@app.exception_handler(UpstreamUnavailableError)
async def unavailable(request,exc):
 r=JSONResponse(status_code=503,content=ErrorResponse(code="UPSTREAM_UNAVAILABLE",message=str(exc)).model_dump()); r.headers["X-Request-Id"]=request_id_var.get(); return r
@app.exception_handler(Exception)
async def internal(request,exc):
 logger.exception("request_id=%s unhandled error",request_id_var.get())
 r=JSONResponse(status_code=500,content=ErrorResponse(code="INTERNAL_ERROR",message="Внутренняя ошибка сервиса").model_dump()); r.headers["X-Request-Id"]=request_id_var.get(); return r
async def notify_updater(client,tx,verdict):
 body={"transaction_id":tx.transaction_id,"account_id":tx.account_id,"amount":tx.amount,"timestamp":tx.timestamp.isoformat(),"verdict":verdict}
 try:
  response=await client.post("/v1/aggregates/update",json=body); response.raise_for_status()
 except Exception as exc: logger.warning("request_id=%s updater failed tx=%s: %s",request_id_var.get(),tx.transaction_id,exc)
@app.get("/health",response_model=HealthResponse,tags=["System"])
async def health(): return HealthResponse(status="ok")
@app.post("/v1/transactions/evaluate",response_model=TransactionVerdictResponse,status_code=200,responses={400:{"model":ErrorResponse},422:{"model":ErrorResponse},500:{"model":ErrorResponse},503:{"model":ErrorResponse},504:{"model":ErrorResponse}},tags=["Transactions"])
async def evaluate(tx:TransactionRequest,request:Request):
 score,verdict=await evaluate_transaction_flow(tx,request.app.state.redis,request.app.state.ml_channel,request.app.state.decision_channel)
 if request.app.state.http_client:
  task=asyncio.create_task(notify_updater(request.app.state.http_client,tx,int(verdict))); request.app.state.bg_tasks.add(task); task.add_done_callback(request.app.state.bg_tasks.discard)
 return TransactionVerdictResponse(transaction_id=tx.transaction_id,score=score,verdict=verdict,evaluated_at=datetime.now(timezone.utc))
