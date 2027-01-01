"""连接器表单元数据（C-11）：前端按此渲染连接配置表单，避免前后端各写一份字段表。"""
from __future__ import annotations

from typing import Any

_CRED = [
    {"key": "user", "label": "用户名", "placeholder": "readonly", "secret": True},
    {"key": "password", "label": "密码", "placeholder": "编辑时留空保持不变", "secret": True},
]


def _f(key: str, label: str, **extra: Any) -> dict[str, Any]:
    field = {"key": key, "label": label}
    field.update(extra)
    return field


CONNECTOR_FIELDS: dict[str, list[dict[str, Any]]] = {
    "mysql": [
        _f("host", "主机", placeholder="127.0.0.1"),
        _f("port", "端口", placeholder="3306", number=True),
        _f("database", "数据库", placeholder="datahub_demo"),
        _f("charset", "字符集", placeholder="utf8mb4"),
        *_CRED,
    ],
    "postgres": [
        _f("host", "主机", placeholder="127.0.0.1"),
        _f("port", "端口", placeholder="5432", number=True),
        _f("database", "数据库", placeholder="source_db"),
        _f("schema", "Schema", placeholder="public"),
        _f("sslmode", "SSL 模式", placeholder="prefer"),
        *_CRED,
    ],
    "rest_api": [
        _f("base_url", "Base URL", placeholder="https://api.example.com"),
        _f("resource", "资源路径", placeholder="api/orders"),
        _f("auth_type", "鉴权方式", options=["none", "bearer", "api_key", "basic"]),
        _f("record_path", "记录路径", placeholder="data.items"),
        _f("pagination_type", "分页方式", options=["none", "page", "offset", "cursor"], path="pagination.type"),
        _f("size_param", "分页大小参数", placeholder="size"),
        _f("incremental_param", "增量参数名", placeholder="updated_since", path="incremental.param"),
        _f("cursor_field", "增量游标字段", placeholder="updated_at（取该列本批最大值推进）", path="incremental.cursor_field"),
        _f("token", "Bearer Token", placeholder="auth_type=bearer 时填写", secret=True),
        _f("api_key", "API Key", placeholder="auth_type=api_key 时填写", secret=True),
        _f("extra_headers", "附加请求头 JSON", placeholder='{"X-App-Secret": "..."}', secret=True, secret_path="headers"),
        _f("basic_user", "Basic 用户名", placeholder="auth_type=basic 时填写", secret_path="basic.user"),
        _f("basic_password", "Basic 密码", placeholder="auth_type=basic 时填写", secret_path="basic.password"),
    ],
    "csv": [
        _f("path", "本地路径（DATA_DIR 内）", placeholder="files/orders.csv"),
        _f("object_key", "MinIO 对象 Key", placeholder="lake/orders.csv"),
        _f("bucket", "MinIO 桶", placeholder="datahub-lake"),
        _f("encoding", "编码", placeholder="utf-8-sig"),
        _f("delimiter", "分隔符", placeholder=","),
    ],
    "excel": [
        _f("path", "本地路径（DATA_DIR 内）", placeholder="files/orders.xlsx"),
        _f("object_key", "MinIO 对象 Key", placeholder="lake/orders.xlsx"),
        _f("bucket", "MinIO 桶", placeholder="datahub-lake"),
        _f("sheet_name", "工作表名", placeholder="Sheet1"),
        _f("header_row", "表头行号", placeholder="1", number=True),
    ],
    "clickhouse": [
        _f("host", "主机", placeholder="127.0.0.1"),
        _f("port", "HTTP 端口", placeholder="8123", number=True),
        _f("database", "数据库", placeholder="default"),
        _f("secure", "HTTPS", options=["false", "true"]),
        _f("user", "用户名", placeholder="default", secret=True),
        _f("password", "密码", placeholder="编辑时留空保持不变", secret=True),
    ],
    "mongodb": [
        _f("host", "主机", placeholder="127.0.0.1"),
        _f("port", "端口", placeholder="27017", number=True),
        _f("database", "数据库", placeholder="app_db"),
        _f("auth_source", "认证库（可选）", placeholder="admin"),
        _f("uri", "连接 URI（可选，填了优先）", placeholder="mongodb://127.0.0.1:27017"),
        *_CRED,
    ],
    "sql_server": [
        _f("host", "主机", placeholder="127.0.0.1"),
        _f("port", "端口", placeholder="1433", number=True),
        _f("database", "数据库", placeholder="erp"),
        _f("schema", "Schema", placeholder="dbo"),
        *_CRED,
    ],
    "oracle": [
        _f("host", "主机", placeholder="127.0.0.1"),
        _f("port", "端口", placeholder="1521", number=True),
        _f("service_name", "Service Name", placeholder="ORCLPDB1"),
        _f("schema", "Schema（默认大写用户名）", placeholder="ERP"),
        *_CRED,
    ],
    "dm": [
        _f("host", "主机", placeholder="127.0.0.1"),
        _f("port", "端口", placeholder="5236", number=True),
        _f("schema", "Schema（默认大写用户名）", placeholder="SYSDBA"),
        *_CRED,
    ],
    "kingbase": [
        _f("host", "主机", placeholder="127.0.0.1"),
        _f("port", "端口", placeholder="54321", number=True),
        _f("database", "数据库", placeholder="kingbase"),
        _f("schema", "Schema", placeholder="public"),
        _f("user", "用户名", placeholder="system", secret=True),
        _f("password", "密码", placeholder="编辑时留空保持不变", secret=True),
    ],
    "gaussdb": [
        _f("host", "主机", placeholder="127.0.0.1"),
        _f("port", "端口", placeholder="5432", number=True),
        _f("database", "数据库", placeholder="postgres"),
        _f("schema", "Schema", placeholder="public"),
        _f("user", "用户名", placeholder="gaussdb", secret=True),
        _f("password", "密码", placeholder="编辑时留空保持不变", secret=True),
    ],
    "s3": [
        _f("endpoint", "Endpoint（host:port）", placeholder="127.0.0.1:9020"),
        _f("bucket", "Bucket", placeholder="datahub-lake"),
        _f("prefix", "对象前缀（可选）", placeholder="lake/orders/"),
        _f("region", "Region（可选）", placeholder="cn-hangzhou"),
        _f("format", "格式", options=["csv", "json", "jsonl"]),
        _f("secure", "HTTPS", options=["false", "true"]),
        _f("access_key", "Access Key", placeholder="AK", secret=True),
        _f("secret_key", "Secret Key", placeholder="SK", secret=True),
    ],
    "kafka": [
        _f("bootstrap_servers", "Bootstrap Servers", placeholder="127.0.0.1:9092"),
        _f("group_id", "消费组（可选）", placeholder="datahub-orders"),
        _f("auto_offset_reset", "起始位点", options=["earliest", "latest"]),
        _f(
            "security_protocol",
            "安全协议",
            options=["PLAINTEXT", "SASL_PLAINTEXT", "SSL", "SASL_SSL"],
        ),
        _f("sasl_mechanism", "SASL 机制", options=["", "PLAIN", "SCRAM-SHA-256", "SCRAM-SHA-512"]),
        _f("api_version", "Broker 版本（可选，填了跳过探测）", placeholder="2.8.0"),
        _f("idle_timeout_sec", "无消息退出（秒）", placeholder="10", number=True),
        _f("user", "用户名", placeholder="kafka", secret=True),
        _f("password", "密码", placeholder="编辑时留空保持不变", secret=True),
    ],
}
#: OSS 与 S3 使用同一套字段
CONNECTOR_FIELDS["oss"] = CONNECTOR_FIELDS["s3"]


def fields_for(type_key: str) -> list[dict[str, Any]]:
    return CONNECTOR_FIELDS.get(type_key, [])
