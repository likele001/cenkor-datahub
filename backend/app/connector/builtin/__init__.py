"""内置连接器：import 即注册。"""
from app.connector.builtin import (  # noqa: F401
    clickhouse,
    csv_connector,
    dm,
    excel_connector,
    gaussdb,
    kafka,
    kingbase,
    mongodb,
    mysql,
    oracle,
    oss,
    postgres,
    rest_api,
    s3,
    sql_server,
)
