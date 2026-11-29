import logging
from concurrent import futures
import grpc, pandas as pd
from services.ml_service.model_loader import load_model
from services.ml_service.proto import ml_service_pb2, ml_service_pb2_grpc
logger=logging.getLogger("ml_service.grpc")
FEATURES=["amount","avg_amount_30d","tx_count_24h","geo_risk","merchant_risk","hour"]
class MLServiceServicer(ml_service_pb2_grpc.MLServiceServicer):
 def __init__(self): self.model,self.model_meta=load_model()
 def CheckTransaction(self,request,context):
  rid=dict(context.invocation_metadata()).get("x-request-id","-"); logger.info("request_id=%s transaction_id=%s",rid,request.transaction_id)
  f=request.features; data=pd.DataFrame([[f.amount,f.avg_amount_30d,f.tx_count_24h,f.geo_risk,f.merchant_risk,f.hour]],columns=FEATURES)
  score=float(self.model.predict_proba(data)[0][1])
  return ml_service_pb2.InferenceResponse(transaction_id=request.transaction_id,score=round(score,6),actual_result="fraud" if score>=self.model_meta["threshold"] else "normal",tool="ML Service",version=self.model_meta["version"],action="scoring",threshold=float(self.model_meta["threshold"]))
def serve():
 logging.basicConfig(level=logging.INFO); server=grpc.server(futures.ThreadPoolExecutor(max_workers=10))
 ml_service_pb2_grpc.add_MLServiceServicer_to_server(MLServiceServicer(),server); server.add_insecure_port("[::]:50051"); server.start(); logger.info("ML gRPC started"); server.wait_for_termination()
if __name__=="__main__": serve()
