"""pytest 公共配置：隔离环境变量、把 backend 加入 sys.path。"""
from __future__ import annotations

import os
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
ROOT_DIR = BACKEND_DIR.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

# 测试优先使用独立环境变量（覆盖 backend/.env）
os.environ["APP_ENV"] = "test"
os.environ["APP_SECRET_KEY"] = "test_secret_key_for_unit_tests_only_0123456789abcdef"
os.environ["DB_URL"] = "postgresql+psycopg://datahub:datahub@127.0.0.1:1/datahub"
os.environ["RATE_LIMIT_ENABLED"] = "false"
os.environ["SYNC_ALERT_ENABLED"] = "true"
os.environ["SYNC_ALERT_SILENCE_MIN"] = "30"
os.environ["SYNC_ALERT_WEBHOOK_URL"] = ""
os.environ["METRICS_ENABLED"] = "true"
os.environ["METRICS_TOKEN"] = ""
