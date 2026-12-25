# Cenkor DataHub 部署手册（三形态定稿）

> 权威设计：[datahub-design/11-三形态部署与自检清单.md](../datahub-design/11-三形态部署与自检清单.md)
> 三形态共用同一份源码、同一份 `.env` key、同一套 alembic 迁移、同一批 16 项自检。
> 版本：仓库根 `VERSION`（当前 `0.2.0`），API `/api/v1/health` 与前端 `dist/VERSION` 必须一致（CHK-15）。

## 0. 交付物与阅读顺序

| 文件 | 用途 |
|---|---|
| `docs/DEPLOY-GUIDE.md` | **三形态详细部署教程（逐步命令 + 前置组件安装 + 页面操作清单）** |
| `docs/DEPLOYMENT.md` | 本文：三形态速查、验收、排障入口 |
| `docs/UPGRADE-ROLLBACK.md` | 升级 / 回滚手册（含演练记录） |
| `docs/FAQ.md` | 常见故障速查（≥ 15 条真实问题） |
| `deploy/baota/README.md` | 宝塔面板逐项操作手册 |
| `deploy/shared/post-deploy-check.sh` | 16 项自检（三形态共用） |
| `deploy/shared/.env.example` | 全量环境变量模板 |
| `scripts/make_release.sh` | 生成交付包与 SHA256 校验和 |

安装顺序：**中间件 → 建库建账号 → 代码与 venv → `.env` → 迁移 → API 托管 → 调度/worker → 前端构建 → 站点反代 → 16 项自检 → 启用扩展 → 冒烟**。

---

## 1. 通用约定

| 项 | 值 |
|---|---|
| 仓库根 | `cenkor-datahub/` |
| 环境变量 | `deploy/shared/.env.example` → `backend/.env`（`chmod 600`，属主 = 运行用户） |
| 版本 | 仓库根 `VERSION`；前端构建后写入 `frontend/dist/VERSION` 与 `dist/build-info.json` |
| 自检 | `bash deploy/shared/post-deploy-check.sh --form baota|docker|native --url http://<host>` |
| 端口 | API 8610、Dagster web 8611、PG 5432、CH HTTP 8123 / native 9110、MinIO 9020/9021、前端 80/443 |
| 运行用户 | 宝塔 `www`；原生 `datahub`；Docker 容器内 `root`（CHK-09 自动跳过） |
| 时区 | 全链路 `Asia/Shanghai`（CHK-16） |

`post-deploy-check.sh` 只做两件事：调 `GET /api/v1/health/deep`、断言 CHK-01~16 逐项 `ok` 且 `all_ok=true`；任一失败返回非 0，交付不通过。

### 1.1 `.env` 全量 key

以 `deploy/shared/.env.example` 为准（与 11 篇第 1 节一一对应），分组如下：

- 应用：`APP_NAME` `APP_ENV` `APP_HOST` `APP_PORT` `APP_SECRET_KEY` `JWT_ALGORITHM` `JWT_EXPIRE_MINUTES` `PUBLIC_BASE_URL` `CORS_ORIGINS` `TZ`
- 元数据库：`DB_URL` `DB_ECHO` `DB_POOL_SIZE`
- ClickHouse：`CLICKHOUSE_HOST` `CLICKHOUSE_HTTP_PORT` `CLICKHOUSE_PORT` `CLICKHOUSE_USER` `CLICKHOUSE_PASSWORD` `CLICKHOUSE_DATABASE`
- MinIO：`MINIO_ENDPOINT` `MINIO_ACCESS_KEY` `MINIO_SECRET_KEY` `MINIO_BUCKET_LAKE` `MINIO_BUCKET_BACKUP` `MINIO_SECURE`
- 扩展：`EXTENSIONS_ENABLED` `EXTENSIONS_DIR`
- 调度：`DAGSTER_HOME` `DAGSTER_PORT`
- dbt：`DBT_PROFILES_DIR` `DBT_TARGET`
- 存储日志：`DATA_DIR` `LOG_DIR` `LOG_LEVEL`
- 查询：`QUERY_TIMEOUT_SECONDS` `QUERY_MAX_ROWS` `SQL_GATEWAY_ENABLED`
- 缓存：`CACHE_TTL_SECONDS` `CACHE_MAX_ENTRIES` `REDIS_URL`
- 审计与密钥：`AUDIT_RETENTION_DAYS` `APIKEY_ENABLED`

生成随机密钥：

```bash
openssl rand -base64 48 | tr -dc 'A-Za-z0-9' | cut -c1-28
```

> `APP_SECRET_KEY` 同时是 JWT 与数据源凭据加密的派生源，**换值等于全量凭据失效**（需重新录入数据源密码）。详见 `docs/UPGRADE-ROLLBACK.md` 第 5 节。

---

## 2. 形态 C · 宝塔（首选）

详细面板操作见 [`deploy/baota/README.md`](../deploy/baota/README.md)。以下是命令序列。

### 2.1 中间件

| 组件 | 方式 | 关键参数 |
|---|---|---|
| PostgreSQL 16 | 宝塔「软件商店 → PostgreSQL」 | 5432，仅 `127.0.0.1` |
| ClickHouse 24.8 | 官方 deb/rpm 源 | `http_port=8123`、`tcp_port=9110`、`listen_host=127.0.0.1` |
| MinIO | 官方二进制 + 独立 unit | 数据 `/www/wwwroot/datahub/data/minio`，端口 9020/9021 |
| Nginx | 宝塔自带 | 反代与伪静态见 2.6 |

```bash
clickhouse-client --port 9110 -q "SELECT version()"
curl -s "http://127.0.0.1:8123/?query=SELECT%201"
```

### 2.2 建库与账号

```bash
# PostgreSQL
sudo -u postgres psql -c "CREATE DATABASE datahub WITH ENCODING 'UTF8' TEMPLATE template0;"
sudo -u postgres psql -c "CREATE ROLE datahub LOGIN PASSWORD '<PG_PWD>';"
sudo -u postgres psql -c "GRANT ALL PRIVILEGES ON DATABASE datahub TO datahub;"

# ClickHouse 四层库（ODS/DWD/DWS/ADS）
clickhouse-client --port 9110 --multiquery < deploy/shared/ch_init.sql

# MinIO 桶
mc alias set local http://127.0.0.1:9020 <AK> <SK>
mc mb local/datahub-lake && mc mb local/datahub-backup
```

### 2.3 代码与 Python 环境

```bash
cd /www/wwwroot && sudo -u www git clone <repo> datahub
sudo chown -R www:www /www/wwwroot/datahub
/www/server/pyporject_evn/datahub/bin/pip install -r /www/wwwroot/datahub/backend/requirements.txt
```

> `.git` 属主必须 `www:www`，否则 `sudo -u www git pull` 报 `insufficient permission`。

### 2.4 `.env`

```bash
cd /www/wwwroot/datahub
cp deploy/shared/.env.example backend/.env
# 按第 1.1 节逐项填写；宝塔形态建议 DATA_DIR=/www/wwwroot/datahub/data
chown www:www backend/.env && chmod 600 backend/.env
```

### 2.5 迁移与管理员

```bash
PY=/www/server/pyporject_evn/datahub/bin/python3
cd /www/wwwroot/datahub/backend
sudo -u www $PY -m alembic -c migration/alembic.ini upgrade head
sudo -u www $PY ../scripts/create_admin.py --username admin    # 交互输入密码
```

> 核心迁移链只含 `migration/versions/core`。**扩展迁移由扩展宿主在启用扩展时自动执行**，不要用 CLI 手动跑扩展迁移（见 5.2）。

### 2.6 站点与反代（缺一段就有一项 CHK 失败）

宝塔建站：类型「纯静态」、根目录 `/www/wwwroot/datahub/frontend/dist`、伪静态粘贴 `deploy/baota/rewrite.conf`，必须包含：

```nginx
location ^~ /api/ { proxy_pass http://127.0.0.1:8610; proxy_read_timeout 120s; ... }
location /api/ws { proxy_http_version 1.1; proxy_set_header Upgrade $http_upgrade; proxy_set_header Connection "upgrade"; ... }
location ^~ /.app-assets/ { alias /www/wwwroot/datahub/frontend/dist/.app-assets/; try_files $uri =404; }
location / { try_files $uri $uri/ /index.html; }
```

### 2.7 API 托管（宝塔「Python 项目」）

| 字段 | 填写 |
|---|---|
| 项目名称 | `datahub` |
| 项目路径 | `/www/wwwroot/datahub/backend` |
| Python 版本 | 3.12 |
| 框架 / 启动方式 | FastAPI / uvicorn |
| 启动文件 | `app.main:app` |
| 端口 | `8610` |
| 运行用户 | `www` |
| 开机自启 / 进程守护 | 均开 |

**禁止**手动 `kill` / `nohup` / `setsid` 启动 API；重启 = 面板「重启」→ 等宝塔自愈。

### 2.8 调度与 worker

```bash
cp deploy/baota/datahub-scheduler.service deploy/baota/datahub-worker.service deploy/baota/datahub-cdc-listener.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now datahub-scheduler datahub-worker datahub-cdc-listener
systemctl is-active datahub-scheduler datahub-worker datahub-cdc-listener
```

无 systemd 时改用宝塔「计划任务」每分钟执行 `deploy/baota/keepalive.sh`（已包含 `datahub-cdc-listener` 保活）。

### 2.9 前端构建

```bash
cd /www/wwwroot/datahub/frontend
chown -R www:www dist node_modules 2>/dev/null || true
sudo -u www npm ci
sudo -u www npm run build          # 产出 dist/ + dist/VERSION + dist/build-info.json
sudo -u www npm run build:plugins  # 产出 dist/.app-assets/<key>/plugin.js
sudo -u www npm run check:assets -- --url http://<域名>
chown -R www:www dist
```

### 2.10 自检

```bash
cd /www/wwwroot/datahub
bash deploy/shared/post-deploy-check.sh --form baota --url http://<域名>
# RESULT: PASS 16/16 form=baota
```

---

## 3. 形态 A · Docker

```bash
# 0) 前置：Docker 已安装，当前用户在 docker 组（sudo usermod -aG docker "$USER" 后重新登录）
git clone https://github.com/likele001/cenkor-datahub.git && cd cenkor-datahub

# 1) 配置（.env.docker 不入库，从模板复制；生成 >=48 位 APP_SECRET_KEY）
cp deploy/docker/.env.docker.example deploy/docker/.env.docker
APP_SECRET=$(openssl rand -base64 48 | tr -dc 'A-Za-z0-9' | cut -c1-56)
sed -i "s|CHANGE_ME_APP_SECRET_KEY|${APP_SECRET}|" deploy/docker/.env.docker
vi deploy/docker/.env.docker      # 按现场改端口 / PG / CH / MinIO 密码 / DOCKER_DATA_DIR

# 2) 生成宿主机 frontend/dist（API 容器挂载读取，CHK-11/15 必需；用 node 容器构建，无需宿主机 Node）
bash deploy/docker/build-frontend.sh

# 3) 数据目录（必须 root 所有，否则 CHK-09 失败；DAGSTER_HOME 必须已存在）
sudo mkdir -p /opt/datahub-docker/data/{postgres,clickhouse,minio,app} \
              /opt/datahub-docker/data/app/{dagster,logs,dbt}
sudo chown -R root:root /opt/datahub-docker/data

# 4) 校验并启动全套（首次会拉镜像并构建 api/scheduler/worker/frontend）
DC="docker compose -f deploy/docker/docker-compose.yml --env-file deploy/docker/.env.docker"
$DC config
$DC up -d --build

# 5) 迁移 + 管理员（密码交互输入；不要使用示例密码）
$DC exec -T api alembic -c migration/alembic.ini upgrade head
$DC exec api python /app/scripts/create_admin.py --username admin

# 6) MinIO 桶（缺失时 CHK-06 失败）
$DC exec -T api python -c "import os;from minio import Minio;c=Minio(os.environ['MINIO_ENDPOINT'],access_key=os.environ['MINIO_ACCESS_KEY'],secret_key=os.environ['MINIO_SECRET_KEY'],secure=False);[c.make_bucket(b) for b in ('datahub-lake','datahub-backup') if not c.bucket_exists(b)]"

# 7) 自检（完整 16/16 需要扩展 + 演示数据，见 DEPLOY-GUIDE.md §4.8）
bash deploy/shared/post-deploy-check.sh --form docker --url http://127.0.0.1:18080
```

- 服务：`postgres` `clickhouse` `minio` `api` `scheduler` `worker` `frontend`；容器内端口固定，**宿主机端口全部可覆盖**，`down` 不删卷。
- 模板 `deploy/docker/.env.docker.example` 中仅 `HTTP_PORT` 对外暴露；API/ClickHouse/Dagster/MinIO 宿主端口仅绑定 `127.0.0.1`。
- 镜像来源：`minio/minio` 已在 Docker Hub 全线下架，compose 默认用同源重建镜像 `pgsty/minio:latest`（`MINIO_IMAGE` 可覆盖为内网或 quay 官方源）；受限网络先跑 `bash deploy/docker/preload-images.sh`（`MIRROR=https://docker.m.daocloud.io`）预拉并打回官方标签。
- 端口变量（模板默认即避让后的常用值；同机共存时改右侧值）：

| 变量 | 模板默认 | 说明 |
|---|---|---|
| `HTTP_PORT` | `18080` | 前端 Nginx（唯一对外暴露；80 空闲可改 `80`） |
| `API_PORT` | `18610` | API（仅 `127.0.0.1`） |
| `DAGSTER_HOST_PORT` | `18611` | Dagster UI（仅 `127.0.0.1`） |
| `CH_HTTP_PORT` | `18123` | ClickHouse HTTP（仅 `127.0.0.1`） |
| `CH_TCP_PORT` | `19110` | ClickHouse native（仅 `127.0.0.1`） |
| `MINIO_PORT` / `MINIO_CONSOLE_PORT` | `19020` / `19021` | 对象存储（仅 `127.0.0.1`） |
| `DOCKER_DATA_DIR` | `/opt/datahub-docker/data` | 数据落盘目录；**必须 root 所有**（CHK-09），不要放 `/mnt/c`（9p） |
| `PUBLIC_BASE_URL` | `http://frontend` | CHK-10/11/12 由 API 容器回访**前端 Nginx**，走 compose 网络服务名最稳；若容器可访问宿主发布端口，可改 `http://host.docker.internal:<HTTP_PORT>` |
| `EXTENSIONS_HOST_DIR` | `../../backend/extensions` | 挂进容器的扩展目录（相对 `deploy/docker/`）；企业版独立仓可填 `../../../cenkor-datahub-enterprise`，缺失 manifest 时 CHK-07 会因指标包未启用而失败 |
| `COMPOSE_PROJECT_NAME` | `datahub-docker` | 多套实例/同机共存时改名；也决定网络名 `<name>_default` |

- 容器内连接由 compose `environment` 覆盖为 `postgres` / `clickhouse` / `minio:9000`，与宿主机端口无关。
- 前端镜像构建：`deploy/docker/nginx.Dockerfile` 会带上仓库根 `VERSION` 与 `backend/extensions/*/frontend/plugin.js`，否则 `npm run build`（写 `dist/VERSION`）与 `build:plugins`（收集插件）会失败或漏资源 → CHK-11/15 失败。企业版扩展需先把扩展目录放进 `backend/extensions/`（或构建前同步插件），再 `docker compose build frontend`。
- CHK-07 需要 `datahub_dws` 表与已发布的 `output_qty`：先按 `docs/DEPLOY-GUIDE.md §4.8` 跑演示数据链路（造数 → ODS 同步 → dbt），再重启 `api` 让 `metric-engine` 的 `on_startup` 幂等导入基线指标。
- dbt 默认只跑 demo 模型（`include_mes=false`）；接入真实 cenkor_mes ODS 后用 `dbt run --vars '{include_mes: true}'` 一并产出 MES 口径模型。

## 4. 形态 B · 原生 systemd

```bash
sudo bash deploy/native/install.sh --data-dir /opt/datahub
sudo vi /opt/datahub/app/backend/.env          # 首次会生成模板
sudo bash deploy/native/install.sh --data-dir /opt/datahub   # 幂等重跑：装依赖、装 unit、跑迁移
cd /opt/datahub/app/frontend && npm ci && npm run build && npm run build:plugins
bash /opt/datahub/app/deploy/shared/post-deploy-check.sh --form native --url http://127.0.0.1
```

- units：`datahub-api.service` `datahub-scheduler.service` `datahub-worker.service`，`User=datahub`。
- Nginx 配置写入 `/etc/nginx/conf.d/datahub.conf`（见 `deploy/native/nginx.conf`）。
- 卸载：`sudo bash deploy/native/uninstall.sh --data-dir /opt/datahub [--purge]`。

---

## 5. 扩展与迁移语义（三形态一致）

### 5.1 扩展目录与状态

- 扩展放在 `backend/extensions/<key>/`，含 `manifest.json`（`manifest_version: 2`）、`VERSION`、`backend/`、`frontend/plugin.js`。
- 状态机：`installed`（磁盘发现，未启用）→ `enabled`（已加载）→ `disabled`；失败为 `failed` 且**不会自动重试**，需调 enable 重新启用。
- 启用顺序：依赖拓扑排序 → `register_models` → 扩展迁移 → `register_routes` → `on_startup`。
- **failed 状态不会自动重试**；修复后用 `POST /api/v1/extensions/<key>/enable` 重新启用。

### 5.2 迁移链（核心与扩展各一条，互不串链）

- 核心：`backend/migration/versions/core/`，CLI `alembic -c migration/alembic.ini upgrade head`，版本表 `alembic_version`。
- 扩展：各扩展自带 `backend/migrations/versions/`；宿主只把**本扩展 + 核心**的 versions 目录放进该扩展的 `version_locations`，各写自己的版本表 `alembic_version_<key>`（`-`→`_`）。
- 扩展之间的先后关系只来自 `manifest.json` 的 `dependencies`；迁移链里**不允许**跨扩展引用 `down_revision`。
- 结论：**扩展迁移不要手动 CLI 执行**；启用扩展即完成迁移。`/api/v1/health/deep` 的 CHK-03 逐条判定「核心 1 头 + 每个扩展各 1 头」。
- 历史库升级（共用 `alembic_version` 的老库）：`sudo -u www $PY scripts/stamp_migration_split.py --dry-run` 看计划，去掉 `--dry-run` 执行一次（幂等，只动 `alembic_version*` 四张表）。

### 5.3 扩展包安装

```bash
# 方式一：面板/接口上传 zip
curl -sS -X POST http://<host>/api/v1/extensions/install \
  -H "Authorization: Bearer <token>" -F "file=@dashboard-studio-1.0.1.zip"

# 方式二：直接放目录后重启 API（磁盘发现为 installed），再启用
curl -sS -X POST http://<host>/api/v1/extensions/<key>/enable -H "Authorization: Bearer <token>"
```

---

## 6. 16 项自检判读

| 编号 | 检查项 | 失败首查 |
|---|---|---|
| CHK-01 | api/scheduler/worker 进程 | `systemctl is-active` / 宝塔进程 / `docker compose ps` |
| CHK-02 | `/api/v1/health` 200 | uvicorn 日志 |
| CHK-03 | PG 可连 + 每条链各 1 个 head | `psql -c "\dt alembic_version*"`、各链 `alembic heads` |
| CHK-04 | `loaded == registry_enabled` | loader 日志、manifest、failed 扩展 |
| CHK-05 | ClickHouse 可写 | CH 日志、磁盘、权限 |
| CHK-06 | MinIO 桶存在 | `mc ls local/` |
| CHK-07 | `output_qty` 查询冒烟 | DWS 表、指标是否发布 |
| CHK-08 | 磁盘 < 85% | 清日志/扩盘 |
| CHK-09 | `DATA_DIR` 属主 | `chown -R www:www` |
| CHK-10 | 经 Nginx 200 | 伪静态 `/api/` |
| CHK-11 | 插件 `plugin.js` 200 | `^~ /.app-assets/`、`build:plugins` |
| CHK-12 | WebSocket 升级 | `/api/ws` Upgrade 转发 |
| CHK-13 | 调度心跳 < 120s | scheduler 进程 |
| CHK-14 | worker 心跳 < 60s | worker 进程、队列 |
| CHK-15 | 三方版本一致 | 重建前端、`dist/VERSION` |
| CHK-16 | 时区一致 | `TZ`、PG `timezone`、CH `timezone()` |

前端「关于」页（`/about`）可视化 CHK-15：前端构建版本、API 版本、构建时间与扩展清单。

---

## 7. 升级与回滚

见 [`docs/UPGRADE-ROLLBACK.md`](UPGRADE-ROLLBACK.md)（含按改动类型的最小操作矩阵与演练记录）。

## 8. 交付包

```bash
bash scripts/make_release.sh            # 产出 dist-release/ 与 SHA256SUMS
bash scripts/make_release.sh --check    # 仅做交付物静态校验，不打包
```

产物：`cenkor-datahub-<ver>-src.tar.gz`、`-baota.tar.gz`、`-docker.tar.gz`、`-native.tar.gz`、`SHA256SUMS`、`RELEASE.md`。

## 9. 交付验收记录（本版本）

| 验收项 | 结果 | 证据 |
|---|---|---|
| 交付物静态校验 | PASS 47/47 | `bash scripts/delivery_check.sh` |
| 交付包与校验和 | PASS | `make_release.sh` 产出 4 包 + `SHA256SUMS`；`sha256sum -c SHA256SUMS` 全 OK |
| 宝塔形态 16 项自检 | **PASS 16/16** | `post-deploy-check.sh --form baota --url http://datahub.local`；head=`20261222_1600_dashboard_studio`、loaded=4 |
| 升级/回滚演练 | PASS | `scripts/rehearse_upgrade_rollback.sh`：插件热升级与回滚、`VERSION` 0.1.0→0.1.1→0.1.0 各步 16/16；回滚后扩展/指标/看板抽检正常 |
| 版本一致性（M4-06） | PASS | 前端「关于」页显示「CHK-15 版本一致」；`VERSION`=`/health.version`=`dist/VERSION`=0.1.0 |
| Docker 形态 16 项自检 | **PASS 16/16** | `post-deploy-check.sh --form docker --url http://127.0.0.1:18080`（与宝塔形态同机共存：`18080/18610/18123/19110/19020/19021`）；head=`20261222_1600_dashboard_studio`、loaded=4、`output_qty rows=7`、插件 4 个 key 全 200、ws 101 |
| 原生形态 | 静态校验 PASS | `install.sh`/`uninstall.sh`/3 个 unit/nginx.conf 齐全，`systemd-analyze verify` 语法通过；实例化 16 项需在干净主机执行（端口冲突原因） |
| CI 门禁 | PASS | `scripts/guard.sh` GUARD PASS；`check-migration-graph.py --core` 单 head、全链视图各扩展各 1 头 |
| 回归冒烟 | PASS | `smoke.py`、`smoke_metrics.py`、`smoke_datasets.py`、`smoke_quality.py`、`smoke_m2_authz_catalog.py`、`smoke_m3.py` |

> 三形态共用同一份 16 项自检脚本（`--form` 只影响属主/进程探测的判读口径）。宝塔、Docker 两形态均已在同机实测 16/16；原生形态受本机端口占用限制只做静态校验，不做未经验证的通过声明。


## AI 模型模块配置（P1-7）

1. 升级执行核心迁移至 `20261224_2100_ai` 后，表 `ai_*` 与权限点 `datahub:ai:model:read/write` 自动创建；默认 `AI_PROVIDER=rule`，不会向外部模型发起任何网络请求。
2. 生产密钥推荐写入数据库（Fernet 加密落库）：在「AI 模型与用量」页配置网关 API Key 或执行 `scripts/seed_ai_models.py --api-key ...`。`.env` 中 `AI_API_KEY` 等仅作 DB 未配置时的兜底；启用真实 LLM 调用需显式改 `AI_PROVIDER=llm`。
3. 进程重启归属：API（8610）由**宝塔面板**托管，只能 kill 进程等自愈（健康判据 `/api/v1/health/deep` 与 `deploy/shared/post-deploy-check.sh --form baota`）；`datahub-worker`、`datahub-scheduler` 归 systemd，修改 AI/缓存配置后执行 `systemctl restart datahub-worker datahub-scheduler`。
4. 验收脚本：`scripts/smoke_ai_models.py`（24 项，内置本机 mock，不产生外网调用）与 `scripts/seed_ai_models.py`（幂等）。

### 事件订阅投递泵（P1-3）

- Webhook 投递由 `datahub-worker` 进程内的守护线程 `event-delivery-pump` 执行（DB outbox 认领，无独立新 systemd 单元）；`datahub-api` 只负责写 `event_delivery` outbox 与查询接口。
- 配置项（`backend/.env` 或 `deploy/shared/.env`）：`EVENT_WORKER_POLL_SECONDS`（默认 `1.0`，最小 0.3）、`EVENT_DISPATCH_BATCH`（默认 `20`）。
- **重启纪律**：修改 `app/services/event_delivery.py`、`event_bus.py` 或 `worker/main.py` 后必须 `sudo systemctl restart datahub-worker datahub-scheduler`；API（宝塔托管）改动只能 `kill` 8610 端口进程等宝塔自愈（健康判据 `/api/v1/health/deep` 200，等待窗口 ≥180s），严禁手工 `nohup`/`setsid` 拉起或改交 systemd。
- 排查：投递卡在 `delivering` 超过 120s 会被自动回收重投；全部重试失败进入 `failed`，可在「事件订阅 → 投递日志」或调用 `/api/v1/events/deliveries/{id}/replay` 重放。

### 异步导出泵（P1-4）

- 导出执行由 `datahub-worker` 进程内守护线程 `export-job-pump` 完成（DB 行认领，无独立新 systemd 单元）；每分钟执行一次 `recover_stale_exports()` 与 `cleanup_expired_exports()`。
- 依赖：Parquet 导出需 `pyarrow`（已列入 `backend/requirements.txt`：`pyarrow>=15,<30`），XLSX 需 `openpyxl`。
- 落盘：MinIO `datahub-lake/exports/`，桶由 `ensure_lake_bucket()` 自动确保；下载优先核销一次性令牌后 302 跳转 MinIO 预签名 URL，避免大文件穿透 API 进程。
- 配置项（`backend/.env` 或 `deploy/shared/.env`）：`EXPORT_POLL_SECONDS`（默认 2.0）、`EXPORT_BATCH_ROWS`（5000）、`EXPORT_MAX_ROWS`（1000000）、`EXPORT_RETENTION_HOURS`（24）、`EXPORT_TOKEN_TTL_SECONDS`（300）、`EXPORT_PRESIGN_TTL_SECONDS`（300）、`EXPORT_MAX_ACTIVE_PER_USER`（5）、`EXPORT_STALE_MINUTES`（30）、`EXPORT_QUERY_TIMEOUT_SECONDS`（300）。
- 迁移：`20261225_1000_exports`（依赖 `20261225_0900_events`），创建 `export_job` 与权限点 `datahub:export:read/write` 并授权 `admin` 角色。
- **重启纪律**：修改 `app/services/export_runner.py`、`export_service.py` 或 `worker/main.py` 后须 `sudo systemctl restart datahub-worker datahub-scheduler`；API（宝塔托管）改动只能 `kill` 8610 端口进程等宝塔自愈（`/api/v1/health/deep` 200，等待窗口 ≥180s），严禁手工 `nohup`/`setsid` 拉起或改交 systemd。
- 排查：导出任务 `error_message` 记录失败原因；`/api/v1/exports/{id}` 查看 `attempts`/`started_at`/`finished_at`；`journalctl -u datahub-worker | grep '\[export\]'` 查看泵日志。

### 实时 CDC 监听进程（P1-6）

- 独立 systemd 单元 `datahub-cdc-listener`（模板 `deploy/baota/datahub-cdc-listener.service`，用户 `www`，`WorkingDirectory=/www/wwwroot/datahub/backend`，`ExecStart=/www/server/pyporject_evn/datahub/bin/python3 -m app.cdc.listener`，`Restart=always`，`TimeoutStopSec=20`）。原生形态模板为 `deploy/native/datahub-cdc-listener.service`（用户 `datahub`，`/opt/datahub`）。
- 监听进程每 `CDC_REFRESH_JOBS_SECONDS`（默认 3s）扫描 `sync_job.mode=cdc AND enabled=true` 的任务并维护监听线程；每 5s 写心跳到 `cdc_stream_state`（`/api/v1/cdc/streams` 中 `healthy` 要求心跳滞后 ≤ `CDC_STREAM_STALE_SECONDS`，默认 15s）。
- 迁移：`20261225_1100_cdc`（依赖 `20261225_1000_exports`）创建 `cdc_stream_state`。**该迁移为 head，执行 `alembic -c migration/alembic.ini upgrade head`。**
- 配置项（`backend/.env` 或 `deploy/shared/.env`）：`CDC_ENABLED`（默认 true）、`CDC_REFRESH_JOBS_SECONDS`（3.0）、`CDC_POLL_INTERVAL_SECONDS`（0.4）、`CDC_RECONNECT_BACKOFF_SECONDS`（2.0）、`CDC_RECONNECT_MAX_BACKOFF_SECONDS`（30.0）、`CDC_STREAM_STALE_SECONDS`（15）、`CDC_MYSQL_SERVER_ID_BASE`（5400，实际 server_id = base + job_id % 400）、`CDC_ADS_REFRESH_ENABLED`（true）、`CDC_ADS_DEBOUNCE_SECONDS`（0.3）、`CDC_ADS_MIN_INTERVAL_SECONDS`（1.0）、`CDC_DBT_TIMEOUT_SECONDS`（120）。
- 源库前置条件：MySQL 开启 `log_bin=ON`、`binlog_format=ROW`，账号需 `SELECT/REPLICATION SLAVE/REPLICATION CLIENT`；PostgreSQL 需 `wal_level=logical` 且账号具备 `REPLICATION`（或 superuser），首次连接会在源库创建逻辑复制 slot（`datahub_cdc_<hash>`）。ClickHouse ODS 表由监听线程按源表结构自动 `ensure_table`，源端 DELETE 走 `ALTER TABLE ... DELETE` 同步 mutation。
- ADS：每批写入后去抖动触发 `dbt run --threads 4` 刷新 DWD/ADS，状态里可查 `last_ads_refresh_ok/at/ms/error`；`metric-engine` 未启用时跳过刷新并记录 `error`。
- **重启纪律**：修改 `backend/app/cdc/*` 或 `backend/app/connector/builtin/*` 后执行 `sudo systemctl restart datahub-cdc-listener`；API（宝塔托管）改动只能 `kill` 8610 端口进程等宝塔自愈（`/api/v1/health/deep` 200，等待窗口 ≥180s），严禁手工 `nohup`/`setsid` 或改交 systemd。
- 排查：`journalctl -u datahub-cdc-listener -f | grep '\[cdc\]'`；`GET /api/v1/cdc/streams/{job_key}` 看 `status/healthy/checkpoint/events_total/events_applied/deletes_applied/last_error/reconnects`；任务停用或卡死时可用 `POST /api/v1/cdc/streams/{job_key}/reset-checkpoint` 清空断点（要求任务未启用且非活跃状态，否则 409 `CDC_RUNNING`；非 cdc 任务 422 `CDC_JOB_INVALID`）。
- 验收：`scripts/smoke_cdc.py --user smoke_admin --password ...` 与 `scripts/smoke_cdc_e2e.py --user smoke_admin --password ...`。
