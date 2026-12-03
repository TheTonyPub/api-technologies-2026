import os
import psycopg


def load_transactions():
    """Получает транзакции за последние 30 дней."""

    connection = psycopg.connect(
        host=os.getenv("POSTGRES_HOST", "postgres"),
        port=int(os.getenv("POSTGRES_PORT", 5432)),
        dbname=os.getenv("POSTGRES_DB", "antifraud"),
        user=os.getenv("POSTGRES_USER", "antifraud"),
        password=os.getenv("POSTGRES_PASSWORD", "antifraud")
    )

    try:
        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT transaction_id, account_id, amount, timestamp
                FROM transactions
                WHERE timestamp >= NOW() - INTERVAL '30 days'
                  AND timestamp < NOW()
                  AND transaction_id IS NOT NULL
                  AND account_id IS NOT NULL
                  AND amount IS NOT NULL
                ORDER BY account_id, timestamp
            """)

            rows = cursor.fetchall()

            return [
                {
                    "transaction_id": str(transaction_id),
                    "account_id": str(account_id),
                    "amount": float(amount),
                    "timestamp": timestamp
                }
                for transaction_id, account_id, amount, timestamp in rows
            ]

    finally:
        connection.close()
