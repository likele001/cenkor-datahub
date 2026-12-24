# Cenkor DataHub

面向制造业的私有化数据中台：把 ERP / MES / QMS / WMS / 设备的数据，变成统一口径、可追溯、可复用的指标与服务。

- 详细设计文档集：[`datahub-design/`](datahub-design/)（13 份，v1.1）
- 当前阶段：**M0 三形态底座**
- 技术栈：FastAPI · PostgreSQL 16 · ClickHouse 24.8 · MinIO · Dagster · dbt · Vue3 + ECharts

## 目录

```
backend/     FastAPI 服务（app/）
frontend/    Vue3 管理台（登录 / 首页自检 / 数据源 / 扩展管理 / 用户与角色）
dbt/         dbt 项目（DWD/DWS/ADS 示范模型）
deploy/      docker / native / baota / shared
scripts/     运维与自检脚本
docs/        DEPLOY-GUIDE / DEPLOYMENT / UPGRADE-ROLLBACK / FAQ 等
datahub-design/  详细设计文档集（13 份，v1.1）
```

## 前端开发（frontend）

```bash
cd frontend
npm install
npm run dev            # http://localhost:5173，/api 与 /api/ws 代理到 127.0.0.1:8610
npm run build          # 产物 dist/，并写入 dist/VERSION
npm run build:plugins  # 生成 dist/.app-assets/<key>/plugin.js
npm run check:assets   # 校验插件资源；可加 --url=http://host 做线上断言
```

## 本地开发（vm43）

```bash
docker compose -f deploy/docker/docker-compose.dev.yml up -d   # PG + ClickHouse 最小栈
python3.12 -m venv .venv && . .venv/bin/activate
pip install -r backend/requirements.txt
cp backend/.env.example backend/.env
uvicorn app.main:app --app-dir backend --reload --port 8610
curl 127.0.0.1:8610/api/v1/health
```

端口约定（已按现场实测避让）：API **8610**、ClickHouse HTTP **8123** / native **9110**、MinIO **9020/9021**。

## 许可

待定（开源仓 License 在 M0-01 收口前确定，不阻塞开发）。
