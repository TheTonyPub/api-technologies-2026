import logging
import re
from uuid import uuid4
import pandas as pd
from fastapi import FastAPI, HTTPException
from fastapi.responses import Response
from prometheus_client import CONTENT_TYPE_LATEST, Gauge, generate_latest
from pydantic import BaseModel, Field
from services.ml_service.model_loader import load_model
logger=logging.getLogger("ml_service")
MODEL_LOADED=Gauge("antifraud_ml_model_loaded","Whether ML model is loaded")
app=FastAPI(title="Anti-Fraud ML Service",version="1.0.0")
model=None; model_meta=None

@app.middleware("http")
async def request_logging(request, call_next):
 supplied=request.headers.get("X-Request-Id","")
 rid=supplied if re.fullmatch(r"[A-Za-z0-9._:-]{1,128}",supplied) else str(uuid4())
 response=await call_next(request)
 response.headers["X-Request-Id"]=rid
 logger.info("request_id=%s method=%s path=%s status=%s",rid,request.method,request.url.path,response.status_code)
 return response
FEATURES=["amount","avg_amount_30d","tx_count_24h","geo_risk","merchant_risk","hour"]
class InferenceFeatures(BaseModel):
 amount:float=Field(ge=0); avg_amount_30d:float=Field(ge=0); tx_count_24h:int=Field(ge=0)
 geo_risk:float=Field(ge=0,le=1); merchant_risk:float=Field(ge=0,le=1); hour:int=Field(ge=0,le=23)
class InferenceRequest(BaseModel):
 transaction_id:str; client_id:str; features:InferenceFeatures
@app.on_event("startup")
def startup():
 global model,model_meta
 model,model_meta=load_model(); MODEL_LOADED.set(1)
 logger.info("ML model loaded: %s %s",model_meta["name"],model_meta["version"])
@app.get("/metrics",include_in_schema=False)
def metrics(): return Response(generate_latest(),media_type=CONTENT_TYPE_LATEST)
@app.get("/health")
def health(): return {"status":"ok","model_loaded":model is not None}
@app.get("/v1/models")
def get_models():
 if model is None: raise HTTPException(status_code=500,detail="ML model not loaded")
 return {"models":[{"name":model_meta["name"],"version":model_meta["version"],"status":"active"}]}
@app.post("/v1/inference/check")
def check_transaction(request:InferenceRequest):
 if model is None: raise HTTPException(status_code=500,detail="ML model not loaded")
 features=request.features.model_dump(); data=pd.DataFrame([[features[n] for n in FEATURES]],columns=FEATURES)
 score=float(model.predict_proba(data)[0][1]); logger.info("transaction_id=%s score=%.6f",request.transaction_id,score)
 return {"transaction_id":request.transaction_id,"score":round(score,6),"check_details":{"tool":"ML Service","version":model_meta["version"],"action":"scoring","actual_result":"fraud" if score>=model_meta["threshold"] else "normal"}}
