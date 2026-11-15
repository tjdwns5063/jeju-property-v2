"""V2 전용 데이터베이스 연결. Legacy DB credential은 사용하지 않는다."""

import os
from contextlib import contextmanager


@contextmanager
def connection():
    import psycopg

    with psycopg.connect(
        host=os.environ.get("PGHOST", "127.0.0.1"),
        port=int(os.environ.get("PGPORT", "5433")),
        dbname=os.environ.get("PGDATABASE", "jeju_property_v2"),
        user=os.environ.get("PGUSER", "jeju_v2"),
        password=os.environ.get("PGPASSWORD", ""),
        options="-c timezone=UTC",
        connect_timeout=5,
        row_factory=psycopg.rows.dict_row,
    ) as conn:
        # 조회 API에서 데이터 쓰기를 금지. 별도 저장 adapter는 이 함수를 재사용하지 않는다.
        conn.execute("SET TRANSACTION READ ONLY")
        yield conn
