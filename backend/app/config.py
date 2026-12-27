"""统一配置：只从 .env / 环境变量读取，不硬编码任何端口或路径。"""
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(BASE_DIR / ".env"), env_file_encoding="utf-8", extra="ignore"
    )

    APP_NAME: str = "Cenkor DataHub"
    APP_ENV: str = "dev"
    APP_HOST: str = "127.0.0.1"
    APP_PORT: int = 8610
    APP_SECRET_KEY: str = "dev_only_change_me"
    JWT_ALGORITHM: str = "HS256"
    JWT_EXPIRE_MINUTES: int = 720
    PUBLIC_BASE_URL: str = "http://localhost:8610"
    CORS_ORIGINS: str = ""
    TZ: str = "Asia/Shanghai"

    DB_URL: str = "postgresql+psycopg://datahub:datahub@127.0.0.1:5432/datahub"
    DB_ECHO: bool = False
    DB_POOL_SIZE: int = 10

    CLICKHOUSE_HOST: str = "127.0.0.1"
    CLICKHOUSE_HTTP_PORT: int = 8123
    CLICKHOUSE_PORT: int = 9110
    CLICKHOUSE_USER: str = "datahub"
    CLICKHOUSE_PASSWORD: str = ""
    CLICKHOUSE_DATABASE: str = "datahub_ods"

    MINIO_ENDPOINT: str = "127.0.0.1:9020"
    MINIO_ACCESS_KEY: str = ""
    MINIO_SECRET_KEY: str = ""
    MINIO_BUCKET_LAKE: str = "datahub-lake"
    MINIO_BUCKET_BACKUP: str = "datahub-backup"
    MINIO_SECURE: bool = False

    EXTENSIONS_ENABLED: bool = True
    EXTENSIONS_DIR: str = "./extensions"
    # 扩展前端产物发布目录：前端 import('/.app-assets/<key>/plugin.js') 的实际落盘位置。
    # 留空表示 <仓库根>/frontend/dist/.app-assets；安装/启用扩展时自动把 plugin.js 拷进去。
    FRONTEND_ASSETS_DIR: str = ""

    # 应用市场（hub）出站信任锚：允许的 hub 主机名，逗号分隔，按域后缀匹配；留空或 * 表示不限制
    MARKET_HUB_ALLOWED_HOSTS: str = "admin.cenkor.cn,cenkor.cn,127.0.0.1,localhost"

    # 可观测性（C-01）：/metrics 仅内网或携带 token 可访问
    METRICS_ENABLED: bool = True
    METRICS_TOKEN: str = ""

    # 安全基线（C-03）：登录失败锁定与接口限流
    LOGIN_MAX_FAILURES: int = 5
    LOGIN_LOCK_MINUTES: int = 10
    RATE_LIMIT_ENABLED: bool = True
    RATE_LIMIT_DEFAULT_PER_MIN: int = 600
    RATE_LIMIT_LOGIN_PER_MIN: int = 30
    RATE_LIMIT_QUERY_PER_MIN: int = 300
    RATE_LIMIT_MARKET_PER_MIN: int = 30

    # 同步任务告警（C-02）
    SYNC_ALERT_ENABLED: bool = True
    SYNC_ALERT_SILENCE_MIN: int = 30
    SYNC_ALERT_WEBHOOK_URL: str = ""

    # 调度增强（C-05）：全局并发上限、补数最大天数
    SYNC_MAX_CONCURRENCY: int = 2
    SYNC_BACKFILL_MAX_DAYS: int = 366

    DAGSTER_HOME: str = "./data/dagster"
    DAGSTER_PORT: int = 8611
    DBT_PROFILES_DIR: str = "./data/dbt"
    DBT_TARGET: str = "prod"

    DATA_DIR: str = "./data"
    LOG_DIR: str = "./data/logs"
    LOG_LEVEL: str = "INFO"

    QUERY_TIMEOUT_SECONDS: int = 30
    QUERY_MAX_ROWS: int = 100000
    QUERY_MAX_SCAN_ROWS: int = 50000000
    SLOW_QUERY_MS: int = 2000
    # manufacturing-metrics 子包开关：all 或逗号分隔 production,quality,equipment,energy,delivery
    MANUFACTURING_SUBPACKS: str = "all"
    SQL_GATEWAY_ENABLED: bool = False
    CACHE_TTL_SECONDS: int = 300
    CACHE_MAX_ENTRIES: int = 5000
    REDIS_URL: str = ""
    # P1-5 共享缓存：memory（纯进程内 L1）| redis（L1 + Redis L2）
    CACHE_BACKEND: str = "memory"
    CACHE_L1_TTL_SECONDS: int = 1
    CACHE_REDIS_PREFIX: str = "datahub:mcache:v1:"
    CACHE_REDIS_TIMEOUT_MS: int = 300

    # P1-7 AI 模型模块（env 仅作 DB 未配置时的兜底；默认 rule 离线，禁止外网模型调用）
    AI_PROVIDER: str = "rule"  # rule | llm
    AI_ENABLED: bool = False
    AI_BASE_URL: str = ""
    AI_API_KEY: str = ""
    AI_CHAT_MODEL: str = ""
    AI_EMBED_MODEL: str = ""
    AI_VISION_MODEL: str = ""
    AI_IMAGE_MODEL: str = ""
    AI_DEFAULT_MODEL: str = ""
    AI_TIMEOUT_SECONDS: int = 30
    AI_MAX_RETRIES: int = 1

    # P1-3 事件订阅与 Webhook（投递由 datahub-worker 后台泵执行）
    EVENT_WORKER_POLL_SECONDS: float = 1.0
    EVENT_DISPATCH_BATCH: int = 20

    # P1-4 异步导出（CSV/Excel/Parquet，worker 后台执行写 MinIO datahub-lake/exports/）
    EXPORT_POLL_SECONDS: float = 2.0
    EXPORT_BATCH_ROWS: int = 5000
    EXPORT_MAX_ROWS: int = 1000000
    EXPORT_RETENTION_HOURS: int = 24
    EXPORT_TOKEN_TTL_SECONDS: int = 300
    EXPORT_PRESIGN_TTL_SECONDS: int = 300
    EXPORT_MAX_ACTIVE_PER_USER: int = 5
    EXPORT_STALE_MINUTES: int = 30
    EXPORT_QUERY_TIMEOUT_SECONDS: int = 300

    # P1-6 实时 CDC 链路（cdc_listener 独立进程；写入 ODS 后可去抖动刷新 dbt/ADS）
    CDC_ENABLED: bool = True
    CDC_REFRESH_JOBS_SECONDS: float = 3.0
    CDC_POLL_INTERVAL_SECONDS: float = 0.4
    CDC_RECONNECT_BACKOFF_SECONDS: float = 2.0
    CDC_RECONNECT_MAX_BACKOFF_SECONDS: float = 30.0
    CDC_STREAM_STALE_SECONDS: int = 15
    CDC_MYSQL_SERVER_ID_BASE: int = 5400
    CDC_ADS_REFRESH_ENABLED: bool = True
    CDC_ADS_DEBOUNCE_SECONDS: float = 0.3
    CDC_ADS_MIN_INTERVAL_SECONDS: float = 1.0
    CDC_DBT_TIMEOUT_SECONDS: int = 120

    AUDIT_RETENTION_DAYS: int = 180
    APIKEY_ENABLED: bool = True

    @property
    def version(self) -> str:
        """版本以仓库根 VERSION 文件为唯一来源。"""
        try:
            return (BASE_DIR.parent / "VERSION").read_text(encoding="utf-8").strip()
        except OSError:
            return "0.0.0"

    @property
    def cors_origins(self) -> list[str]:
        return [o.strip() for o in self.CORS_ORIGINS.split(",") if o.strip()]

    @property
    def extensions_path(self) -> Path:
        p = Path(self.EXTENSIONS_DIR)
        return p if p.is_absolute() else (BASE_DIR / p).resolve()

    @property
    def frontend_assets_path(self) -> Path:
        """SPA 静态插件目录：安装扩展后把 plugin.js 发布到这里，前端才 import 得到。"""
        if self.FRONTEND_ASSETS_DIR:
            p = Path(self.FRONTEND_ASSETS_DIR)
            return p if p.is_absolute() else (BASE_DIR / p).resolve()
        return (BASE_DIR.parent / "frontend" / "dist" / ".app-assets").resolve()


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()


# ---- 生产密钥加固（C-03 补充）：APP_ENV=prod 下弱 APP_SECRET_KEY 拒绝启动 ----
SECRET_MIN_LEN = 48
# 只拦“明显是示例/占位”的取值，避免误伤客户自选的强口令
WEAK_SECRET_MARKERS = (
    "dev_only_change_me",
    "change_me_to_a_random_string",
    "change_me",
    "changeme",
    "your_secret",
    "please_change",
    "test_only",
)


def secret_key_problem(value: str) -> str:
    """返回弱密钥的具体原因；密钥合格时返回空串。"""
    v = (value or "").strip()
    if not v:
        return "为空"
    low = v.lower()
    for marker in WEAK_SECRET_MARKERS:
        if marker in low:
            return f"仍是示例/默认值（含「{marker}」）"
    if len(v) < SECRET_MIN_LEN:
        return f"长度仅 {len(v)} 位，要求 ≥ {SECRET_MIN_LEN} 位"
    return ""


def enforce_prod_secret() -> None:
    """生产环境校验 APP_SECRET_KEY；不安全则直接拒绝启动（dev/test 不受影响）。"""
    if (settings.APP_ENV or "").strip().lower() not in {"prod", "production"}:
        return
    problem = secret_key_problem(settings.APP_SECRET_KEY)
    if not problem:
        return
    raise RuntimeError(
        "APP_SECRET_KEY 不安全：" + problem + "；APP_ENV=prod 下拒绝启动。\n"
        "修复：生成新密钥并写入 backend/.env 的 APP_SECRET_KEY，然后重启 api/worker/cdc-listener：\n"
        '  python3 -c "import secrets; print(secrets.token_urlsafe(48))"\n'
        "注意：更换后所有已签发 JWT 立即失效，所有用户需重新登录。"
    )
