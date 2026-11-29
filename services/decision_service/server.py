import grpc
from concurrent import futures
import os
import sys

sys.path.append(os.path.dirname(__file__))
from services.decision_service.proto import decision_pb2, decision_pb2_grpc

class DecisionServicer(decision_pb2_grpc.DecisionServiceServicer):
    def MakeDecision(self, request, context):
        # Сравниваем score с порогом, который пришел от Gateway
        verdict = 1 if request.score >= request.threshold else 0
        
        print(f"[Decision] tx={request.transaction_id}, score={request.score:.4f}, threshold={request.threshold}, verdict={verdict}")
        
        return decision_pb2.DecisionResponse(
            transaction_id=request.transaction_id,
            verdict=verdict
        )

def serve():
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=10))
    decision_pb2_grpc.add_DecisionServiceServicer_to_server(DecisionServicer(), server)
    port = os.getenv("DECISION_GRPC_PORT", "50052")
    server.add_insecure_port(f'[::]:{port}')
    server.start()
    print(f"Decision Service started on port {port}")
    server.wait_for_termination()

if __name__ == '__main__':
    serve()
