# Cenkor DataHub 三形态部署详细教程

> 适用版本：`VERSION` = `0.1.0`
> 配套文档：[DEPLOYMENT.md](DEPLOYMENT.md)（速查与验收记录）、[FAQ.md](FAQ.md)（故障速查）、[UPGRADE-ROLLBACK.md](UPGRADE-ROLLBACK.md)（升级回滚）、[deploy/baota/README.md](../deploy/baota/README.md)（宝塔面板逐项手册）
> 三种形态共用：同一份源码、同一份 `.env` key、同一套 alembic 迁移、同一批 16 项自检。

---

## 0. 部署前先看这里

### 0.1 三种形态怎么选

| 形态 | 适合场景 | 组件由谁安装 | 启动方式 |
|---|---|---|---|
| **宝塔面板** | 已有宝塔面板、习惯面板管理、需要站点/SSL/计划任务 | 面板装 PostgreSQL / Python / Nginx；命令行装 ClickHouse / MinIO | 面板托管 API + systemd 管调度/worker |
| **原生 systemd** | 干净 Linux 主机、不想装面板、需要 systemd 统一管理 | 全部命令行安装 | systemd 管 api / scheduler / worker |
| **Docker Compose** | 想一条命令起全套、与既有服务隔离、方便迁移 | Docker 镜像自带全部中间件 | `docker compose up -d` |

> 三形态**不要同时占用同一组端口**。同机共存时用端口变量覆盖（见 0.2 端口表）。

### 0.2 通用前置条件

| 项 | 要求 |
|---|---|
| 系统 | Ubuntu 22.04 / 24.04（或同等 Linux，x86_64） |
| 资源 | 生产建议 4C8G 起；2C2G 仅可做测试（需开 swap，且较慢） |
| 磁盘 | 至少 20G 可用 |
| 域名 | 宝塔/原生建议准备一个域名并解析到服务器（Docker 可先用 IP:端口） |
| 代码 | 开源仓 `cenkor-datahub/` + 闭源扩展仓 `cenkor-datahub-enterprise/`（4 个扩展） |
| 管理员 | 部署时自设 `admin` 密码（示例 `TempAdmin12345`，上线后请修改） |
| 时区 | 全链路 `Asia/Shanghai`（CHK-16） |

**端口总览（宿主/对外端口）**

| 服务 | 默认端口 | 同机共存示例（`.env.docker`） | 说明 |
|---|---|---|---|
| 前端 Nginx | `80` / `443` | `18080`（容器）或复用现有 Nginx 80/443 | 站点与 `/api/` 反代 |
| API | `8610` | `18610` | uvicorn |
| Dagster UI | `8611` | `18611` | 调度 Web |
| PostgreSQL | `5432` | Docker 不映射宿主 | 仅 `127.0.0.1` |
| ClickHouse HTTP | `8123` | `18123` | 仅 `127.0.0.1` |
| ClickHouse native | `9110` | `19110` | 仅 `127.0.0.1` |
| MinIO API | `9020` | `19020` | 仅 `127.0.0.1` |
| MinIO 控制台 | `9021` | `19021` | 仅 `127.0.0.1` |

### 0.3 需要先安装的组件（按形态）

| 组件 | 宝塔形态 | 原生形态 | Docker 形态 | 用途 / 端口 |
|---|---|---|---|---|
| PostgreSQL 16 | 面板「软件商店」安装 | 命令行安装 | 容器 `postgres:16` | 元数据库 5432 |
| ClickHouse 24.8 | 命令行（官方 deb 源） | 命令行（官方 deb 源） | 容器 `clickhouse/clickhouse-server:24.8` | 数仓 8123/9110 |
| MinIO | 二进制 + systemd | 二进制 + systemd | 容器 `pgsty/minio:latest` | 对象存储 9020/9021 |
| Python 3.12 | 面板「Python 项目管理器」安装 | 命令行安装 | 镜像内置 3.12 | 后端运行环境 |
| Node.js 22 | 面板「Node.js 版本管理器」安装（或本地构建后上传 dist） | 同左（或本地构建） | 构建镜像时用 `node:22-alpine` | 仅前端构建 |
| Nginx | 宝塔自带 | 命令行安装 | 容器 `nginx:1.27-alpine` | 静态站点 + 反代 |
| Docker + Compose | 不需要 | 不需要 | 需要 | 容器编排 |

> **宝塔形态最省事的分工**：面板页面装 PostgreSQL 16、Python 3.12、Node.js 22、Nginx（自带）；命令行只需装 ClickHouse 24.8 与 MinIO 二进制（下面 2.2 有完整命令）。

### 0.4 三形态共同的部署顺序

1. 准备中间件（PG / ClickHouse / MinIO）
2. 放代码与闭源扩展到目标目录，属主改为运行用户
3. 安装 Python 依赖（venv）
4. 写 `backend/.env`（权限 600，属主 = 运行用户）
5. 建 PG 库/用户、建 CH 库/用户、建 MinIO 桶
6. 跑 alembic 迁移 + 创建 admin
7. 构建前端（`dist/VERSION` + `.app-assets`）
8. 启动 API / scheduler / worker
9. 启用 4 个扩展（顺序：metric-engine → manufacturing-metrics → governance → dashboard-studio）
10. （可选，CHK-07 需要）跑演示数据链路：造数 → ODS 同步 → dbt → 重启 API 导入基线指标
11. 跑 16 项自检：`post-deploy-check.sh --form <baota|native|docker> --url <访问地址>`

---

## 1. `.env` 完整模板与关键说明

三形态的 `backend/.env` 内容一致，只有**路径类**和**访问地址类**不同。完整模板见 `deploy/shared/.env.example`，下面是一份可直接改的版本：

```dotenv
# ---------- 应用 ----------
APP_NAME=Cenkor DataHub
APP_ENV=prod
APP_HOST=127.0.0.1
APP_PORT=8610
APP_SECRET_KEY=请替换为至少48位随机字符串
JWT_ALGORITHM=HS256
JWT_EXPIRE_MINUTES=720
PUBLIC_BASE_URL=https://datahub.example.com   # 自检 CHK-10/11/12 会访问这个地址
CORS_ORIGINS=
TZ=Asia/Shanghai

# ---------- PostgreSQL ----------
DB_URL=postgresql+psycopg://datahub:你的PG密码@127.0.0.1:5432/datahub
DB_ECHO=false
DB_POOL_SIZE=10

# ---------- ClickHouse ----------
CLICKHOUSE_HOST=127.0.0.1
CLICKHOUSE_HTTP_PORT=8123
CLICKHOUSE_PORT=9110
CLICKHOUSE_USER=datahub
CLICKHOUSE_PASSWORD=你的CH密码
CLICKHOUSE_DATABASE=datahub_ods

# ---------- MinIO ----------
MINIO_ENDPOINT=127.0.0.1:9020
MINIO_ACCESS_KEY=你的MinIO账号
MINIO_SECRET_KEY=你的MinIO密码
MINIO_BUCKET_LAKE=datahub-lake
MINIO_BUCKET_BACKUP=datahub-backup
MINIO_SECURE=false

# ---------- 扩展 ----------
EXTENSIONS_ENABLED=true
EXTENSIONS_DIR=/www/wwwroot/datahub/backend/extensions   # 原生改为 /opt/datahub/app/backend/extensions

# ---------- 调度 ----------
DAGSTER_HOME=/www/wwwroot/datahub/data/dagster          # 原生改为 /opt/datahub/data/dagster
DAGSTER_PORT=8611

# ---------- dbt ----------
DBT_PROFILES_DIR=/www/wwwroot/datahub/data/dbt
DBT_TARGET=prod

# ---------- 存储与日志 ----------
DATA_DIR=/www/wwwroot/datahub/data
LOG_DIR=/www/wwwroot/datahub/data/logs
LOG_LEVEL=INFO

# ---------- 查询/缓存/审计 ----------
QUERY_TIMEOUT_SECONDS=30
QUERY_MAX_ROWS=100000
SQL_GATEWAY_ENABLED=false
CACHE_TTL_SECONDS=300
CACHE_MAX_ENTRIES=5000
REDIS_URL=
AUDIT_RETENTION_DAYS=180
APIKEY_ENABLED=true
```

**关键点**

- `PUBLIC_BASE_URL`：必须是浏览器可访问的站点地址（带 `https://` 或 `http://`），API 容器/进程用它回访自己的 Nginx 做 CHK-10/11/12。
- `EXTENSIONS_DIR`：指向放 4 个扩展的目录（含 `manifest.json` 的那一级）。
- `DAGSTER_HOME`：**必须是已存在的目录**，否则 Dagster 启动直接报错退出。
- `.env` 属主与运行用户一致，权限 `600`；权限不对的表现是「进程启动成功但连不上库」。

---

## 2. 形态一：宝塔面板部署（详细步骤）

### 2.1 面板页面里先做的事

| 步骤 | 面板位置 | 填写/操作 |
|---|---|---|
| 1 | 软件商店 → 搜索 PostgreSQL | 安装 **PostgreSQL 16**；安装后确认端口 `5432`、监听 `127.0.0.1` |
| 2 | 网站 → Python 项目管理器 → 版本管理 | 安装 **Python 3.12** |
| 3 | 网站 → Node.js 版本管理器 | 安装 **Node.js 22**（不装也行：本地构建好 `frontend/dist` 再上传） |
| 4 | 网站 → 添加站点 | 域名 `datahub.example.com`；类型「纯静态」；根目录 `/www/wwwroot/datahub/frontend/dist`；可一键申请 SSL |
| 5 | 网站 → Python 项目 → 添加项目 | 见下表 |

**Python 项目（API）字段**

| 字段 | 填写 |
|---|---|
| 项目名称 | `datahub` |
| 项目路径 | `/www/wwwroot/datahub/backend` |
| Python 版本 | `3.12` |
| 框架 | `FastAPI` |
| 启动方式 | `uvicorn` |
| 启动文件 | `app.main:app` |
| 端口 | `8610` |
| 运行用户 | `www` |
| 开机自启 / 进程守护 | 开启 |

> **运维铁律**：API 启动后不要用 `kill` / `nohup` / `setsid` 手动起停；重启走面板「重启」。卡住时先看 `ss -lntp | grep 8610`，清理残留后等宝塔自愈（约 2 分钟）。

### 2.2 命令行安装 ClickHouse 24.8 与 MinIO

宝塔软件商店一般没有 ClickHouse 24.8 与 MinIO，需要在终端安装（以下命令已实测）。

#### 2.2.1 ClickHouse 24.8

```bash
sudo mkdir -p /etc/apt/keyrings
curl -fsSL 'https://packages.clickhouse.com/rpm/lts/repodata/repomd.xml.key' \
  | sudo gpg --dearmor --yes -o /etc/apt/keyrings/clickhouse-keyring.gpg
echo "deb [signed-by=/etc/apt/keyrings/clickhouse-keyring.gpg arch=amd64] https://packages.clickhouse.com/deb stable main" \
  | sudo tee /etc/apt/sources.list.d/clickhouse.list
sudo apt-get update
sudo apt-get install -y clickhouse-server=24.8.14.39 clickhouse-client=24.8.14.39 clickhouse-common-static=24.8.14.39
```

改端口/监听/时区：

```bash
sudo mkdir -p /etc/clickhouse-server/config.d
sudo tee /etc/clickhouse-server/config.d/datahub.xml >/dev/null <<'XML'
<clickhouse>
    <listen_host>127.0.0.1</listen_host>
    <http_port>8123</http_port>
    <tcp_port>9110</tcp_port>
    <timezone>Asia/Shanghai</timezone>
</clickhouse>
XML
sudo systemctl enable --now clickhouse-server
sudo systemctl restart clickhouse-server
```

允许本机 `default` 用户授权（否则建用户/授权会报 `Not enough privileges`）：

```bash
sudo tee /etc/clickhouse-server/users.d/zz-default-access.xml >/dev/null <<'XML'
<clickhouse>
    <users>
        <default>
            <access_management>1</access_management>
            <named_collection_control>1</named_collection_control>
        </default>
    </users>
</clickhouse>
XML
sudo systemctl restart clickhouse-server
```

建库、建用户并授权（密码自行替换）：

```bash
clickhouse-client --port 9110 -q "CREATE USER IF NOT EXISTS datahub IDENTIFIED WITH sha256_password BY '你的CH密码';"
clickhouse-client --port 9110 -q "GRANT CURRENT GRANTS ON *.* TO datahub WITH GRANT OPTION;"
# 若上一句报权限不足，退而求其次执行：
# clickhouse-client --port 9110 -q "GRANT SELECT, INSERT, ALTER, CREATE, DROP, TRUNCATE, OPTIMIZE, SHOW, ACCESS MANAGEMENT, SYSTEM, dictGet, INTROSPECTION, SOURCES, CLUSTER ON *.* TO datahub WITH GRANT OPTION; GRANT TABLE ENGINE ON * TO datahub WITH GRANT OPTION;"

# 建四层库与 ODS 示例表（在代码目录下执行）
cd /www/wwwroot/datahub
clickhouse-client --port 9110 --multiquery < deploy/shared/ch_init.sql
```

验证：

```bash
clickhouse-client --port 9110 -q "SELECT version(), timezone()"
curl -s -u datahub:你的CH密码 "http://127.0.0.1:8123/?query=SELECT%201"
```

#### 2.2.2 MinIO（二进制 + systemd，LightMES/bgserver 同款方式）

> **先说结论**：MinIO 官网 `https://dl.min.io/...` 现在在多数网络返回 **410 Gone**，`minio/minio` Docker Hub 镜像也已下架，**不能按官网教程直接 `wget`/`docker pull minio/minio`**。
> 参考远程服务器 **bgserver 上 LightMES 的 MinIO 安装方式**（实测可用）：**宿主机二进制 + systemd**，不是 Docker 容器。

**LightMES（bgserver）上的实际安装形态**

| 项 | bgserver 上的值 |
|---|---|
| 二进制 | `/usr/local/bin/minio`（`RELEASE.2025-09-07T16-13-09Z`） |
| 客户端 | `/usr/local/bin/mc`（`RELEASE.2025-08-13T08-35-41Z`） |
| systemd unit | `/etc/systemd/system/minio.service` |
| 运行用户 | `www:www` |
| 数据目录 | `/var/minio/data` |
| 启动命令 | `/usr/local/bin/minio server /var/minio/data --address :9000` |
| 其它 | `Restart=always`、`LimitNOFILE=65536` |

对应的 unit 内容（bgserver 原样）：

```ini
[Unit]
Description=MinIO
After=network.target

[Service]
User=www
Group=www
ExecStart=/usr/local/bin/minio server /var/minio/data --address :9000
Restart=always
LimitNOFILE=65536

[Install]
WantedBy=multi-user.target
```

**DataHub 照这个方式部署**（端口改 `9020/9021`，数据目录独立，避免与 LightMES 的 9000 冲突）：

**第 1 步：拿到 minio 二进制（三选一）**

```bash
# 方式 A（推荐，和 bgserver 一致）：从已有机器直接复制二进制
scp bgserver:/usr/local/bin/minio /tmp/minio
scp bgserver:/usr/local/bin/mc /tmp/mc
sudo install -m 0755 /tmp/minio /usr/local/bin/minio
sudo install -m 0755 /tmp/mc /usr/local/bin/mc
/usr/local/bin/minio --version

# 方式 B：从 pgsty/minio 镜像提取（目标机有 Docker 时；实测可用）
docker pull pgsty/minio:latest
docker rm -f tmp-minio-extract >/dev/null 2>&1 || true
docker create --name tmp-minio-extract pgsty/minio:latest >/dev/null
sudo docker cp tmp-minio-extract:/usr/bin/minio /usr/local/bin/minio
sudo docker cp tmp-minio-extract:/usr/bin/mcli /usr/local/bin/mc   # 镜像里 mc -> mcli
docker rm tmp-minio-extract >/dev/null
sudo chmod +x /usr/local/bin/minio /usr/local/bin/mc
/usr/local/bin/minio --version

# 方式 C：官网可访问时（当前多数网络 410，不保证可用）
# curl -fsSL -o /usr/local/bin/minio https://dl.min.io/server/minio/release/linux-amd64/minio
# curl -fsSL -o /usr/local/bin/mc https://dl.min.io/client/mc/release/linux-amd64/mc
# chmod +x /usr/local/bin/minio /usr/local/bin/mc
```

**第 2 步：数据目录 + systemd 服务（DataHub 版）**

```bash
sudo mkdir -p /www/wwwroot/datahub/data/minio
sudo chown -R www:www /www/wwwroot/datahub/data
sudo tee /etc/systemd/system/datahub-minio.service >/dev/null <<'UNIT'
[Unit]
Description=Cenkor DataHub MinIO
After=network.target

[Service]
Type=simple
User=www
Group=www
Environment=MINIO_ROOT_USER=你的MinIO账号
Environment=MINIO_ROOT_PASSWORD=你的MinIO密码
Environment=TZ=Asia/Shanghai
ExecStart=/usr/local/bin/minio server /www/wwwroot/datahub/data/minio --address 127.0.0.1:9020 --console-address 127.0.0.1:9021
Restart=always
RestartSec=5
LimitNOFILE=65536

[Install]
WantedBy=multi-user.target
UNIT
sudo systemctl daemon-reload
sudo systemctl enable --now datahub-minio
sudo systemctl is-active datahub-minio
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:9020/minio/health/live
```

**验证**

```bash
systemctl status datahub-minio --no-pager | head -8
ss -lntp | grep -E ':(9020|9021)\b'
/usr/local/bin/mc alias set datahub http://127.0.0.1:9020 你的MinIO账号 你的MinIO密码
/usr/local/bin/mc ls datahub
```

> 说明：原生形态（第 3 节）用同一份二进制，只需把 `User/Group` 改为 `datahub:datahub`、数据目录改为 `/opt/datahub/data/minio`、unit 名改为 `datahub-minio.service` 即可；端口仍建议 `9020/9021`，不要占用 bgserver 上 LightMES 已用的 `9000`。

#### 2.2.3 PostgreSQL 16（若不用面板安装，命令行方式）

```bash
sudo install -d /usr/share/postgresql-common/pgdg
sudo curl -fsSL -o /usr/share/postgresql-common/pgdg/apt.postgresql.org.asc https://www.postgresql.org/media/keys/ACCC4CF8.asc
echo "deb [signed-by=/usr/share/postgresql-common/pgdg/apt.postgresql.org.asc] https://apt.postgresql.org/pub/repos/apt $(lsb_release -cs)-pgdg main" \
  | sudo tee /etc/apt/sources.list.d/pgdg.list
sudo apt-get update && sudo apt-get install -y postgresql-16
```

面板安装的 PostgreSQL 可在面板里看端口；无论哪种方式，都要保证：
- 监听 `127.0.0.1:5432`
- 时区 `Asia/Shanghai`

```bash
sudo -u postgres psql -c "ALTER SYSTEM SET timezone='Asia/Shanghai';"
sudo -u postgres psql -c "ALTER SYSTEM SET listen_addresses='127.0.0.1';"
sudo systemctl reload postgresql    # 或面板里重载
sudo -u postgres psql -Atc "SHOW timezone"   # 期望 Asia/Shanghai
```

### 2.3 代码与目录

```bash
export ROOT=/www/wwwroot/datahub
export PY=/www/server/pyporject_evn/datahub/bin/python

# 方式 A：git clone（仓库地址替换为实际地址）
cd /www/wwwroot && git clone <repo-url> datahub
# 方式 B：从已有机器 rsync
# rsync -az --delete --exclude node_modules --exclude data --exclude backend/.env <源>/ $ROOT/

# 闭源扩展 4 个目录放进 backend/extensions/（必须带 manifest.json/backend/frontend）
# 例：把 cenkor-datahub-enterprise/{metric-engine,manufacturing-metrics,governance,dashboard-studio}
# 拷到 $ROOT/backend/extensions/
sudo chown -R www:www "$ROOT"
```

检查扩展目录：

```bash
ls $ROOT/backend/extensions
# 期望：metric-engine  manufacturing-metrics  governance  dashboard-studio
# 每个目录下应有 manifest.json、VERSION、backend/、frontend/plugin.js
```

### 2.4 Python 依赖

面板创建 Python 项目时会生成 venv `/www/server/pyporject_evn/datahub`。也可以命令行创建（用 uv 安装 Python 3.12，速度快）：

```bash
# 若面板已装好 Python 3.12 并生成 venv，可跳过本段创建命令
curl -LsSf https://astral.sh/uv/install.sh | sudo env UV_INSTALL_DIR=/usr/local/bin sh
sudo env UV_PYTHON_INSTALL_DIR=/opt/uv-python /usr/local/bin/uv python install 3.12
sudo /usr/local/bin/uv venv --python 3.12 --seed /www/server/pyporject_evn/datahub
sudo chmod -R a+rX /opt/uv-python

sudo /usr/local/bin/uv pip install \
  --python /www/server/pyporject_evn/datahub/bin/python \
  -r /www/wwwroot/datahub/backend/requirements.txt
sudo chown -R www:www /www/server/pyporject_evn/datahub
```

验证：

```bash
$PY -V          # Python 3.12.x
$PY -m dbt --version 2>/dev/null || /www/server/pyporject_evn/datahub/bin/dbt --version
```

### 2.5 写 `backend/.env`

```bash
cd /www/wwwroot/datahub
cp deploy/shared/.env.example backend/.env
vi backend/.env     # 按第 1 节模板填写（路径用 /www/wwwroot/datahub/...）
chown www:www backend/.env
chmod 600 backend/.env
```

### 2.6 初始化 PG / CH / MinIO

**PostgreSQL 建用户与库**

```bash
sudo -u postgres psql -c "CREATE USER datahub WITH PASSWORD '你的PG密码';"
sudo -u postgres psql -c "CREATE DATABASE datahub OWNER datahub;"
PGPASSWORD='你的PG密码' psql -h 127.0.0.1 -U datahub -d datahub -Atc 'select current_user'
```

**ClickHouse**：见 2.2.1（建用户、授权、`ch_init.sql`）。

**MinIO 建桶**

```bash
sudo -u www $PY - <<'PY'
from minio import Minio
c = Minio("127.0.0.1:9020", access_key="你的MinIO账号", secret_key="你的MinIO密码", secure=False)
for b in ("datahub-lake", "datahub-backup"):
    if not c.bucket_exists(b):
        c.make_bucket(b)
    print(b, c.bucket_exists(b))
PY
```

**目录准备**

```bash
mkdir -p /www/wwwroot/datahub/data/{logs,dagster,dbt,lake,minio}
cp -f /www/wwwroot/datahub/dbt/profiles.yml.example /www/wwwroot/datahub/data/dbt/profiles.yml
chown -R www:www /www/wwwroot/datahub/data
```

### 2.7 迁移与管理员

```bash
cd /www/wwwroot/datahub/backend
sudo -u www $PY -m alembic -c migration/alembic.ini upgrade head
sudo -u www $PY /www/wwwroot/datahub/scripts/create_admin.py --username admin --password 'TempAdmin12345'
```

### 2.8 前端构建

```bash
cd /www/wwwroot/datahub/frontend
sudo -u www npm ci
sudo -u www npm run build && sudo -u www npm run build:plugins
sudo chown -R www:www dist
```

> 如果服务器不方便装 Node：可在开发机执行 `npm ci && npm run build && npm run build:plugins`，把整个 `frontend/dist`（必须含 `dist/VERSION`、`dist/build-info.json`、`dist/.app-assets/`）上传到 `/www/wwwroot/datahub/frontend/dist`，再 `chown -R www:www dist`。

验证：

```bash
cat /www/wwwroot/datahub/frontend/dist/VERSION        # 应为 0.1.0
ls /www/wwwroot/datahub/frontend/dist/.app-assets     # 应含 core + 4 个扩展 key
```

### 2.9 站点与伪静态

把 `deploy/baota/rewrite.conf` 内容粘到宝塔站点「伪静态」，或者直接写入 `/www/server/panel/vhost/rewrite/<域名>.conf`。**必须包含四段**：

- `location ^~ /api/` → 反代 `127.0.0.1:8610`（缺了所有接口 404，CHK-10 失败）
- `location /api/ws` → WebSocket 升级头（缺了 CHK-12 失败）
- `location ^~ /.app-assets/` → alias 到 `frontend/dist/.app-assets/`（`^~` 不能丢，否则插件资源被 SPA 兜底成 HTML，CHK-11 失败）
- `location /` → `try_files $uri $uri/ /index.html`（刷新子路由 404）

一个完整可用的站点配置示例（复用泛域名证书，按现场域名/证书路径修改）：

```nginx
server
{
    listen 80;
    server_name datahub.example.com;
    return 301 https://$host$request_uri;
}
server
{
    listen 443 ssl;
    http2 on;
    server_name datahub.example.com;
    root /www/wwwroot/datahub/frontend/dist;
    index index.html;

    ssl_certificate     /www/server/panel/vhost/cert/datahub.example.com/fullchain.pem;
    ssl_certificate_key /www/server/panel/vhost/cert/datahub.example.com/privkey.pem;
    ssl_protocols TLSv1.2 TLSv1.3;
    ssl_prefer_server_ciphers on;

    include /www/server/panel/vhost/rewrite/datahub.example.com.conf;

    access_log  /www/wwwlogs/datahub.example.com.log;
    error_log   /www/wwwlogs/datahub.example.com.error.log;
}
```

改完执行：

```bash
/www/server/nginx/sbin/nginx -t
/www/server/nginx/sbin/nginx -s reload
```

### 2.10 调度与 worker

```bash
cp /www/wwwroot/datahub/deploy/baota/datahub-scheduler.service /etc/systemd/system/
cp /www/wwwroot/datahub/deploy/baota/datahub-worker.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now datahub-scheduler datahub-worker
systemctl is-active datahub-scheduler datahub-worker
```

> 备选：宝塔「计划任务 → Shell 脚本」每分钟执行 `deploy/baota/keepalive.sh`。

### 2.11 启动 API 并验证

在面板「Python 项目」里启动 `datahub` 项目，然后：

```bash
curl -s http://127.0.0.1:8610/api/v1/health
# 期望 {"code":0,"message":"ok","data":{"status":"ok",...}}
curl -sk https://datahub.example.com/api/v1/health
```

### 2.12 启用 4 个扩展

顺序很重要：`metric-engine` 要先于 `manufacturing-metrics` 启用。

```bash
BASE=https://datahub.example.com
TOKEN=$(curl -sS -X POST "$BASE/api/v1/auth/login" -H 'Content-Type: application/json' \
  -d '{"username":"admin","password":"TempAdmin12345"}' \
  | python3 -c 'import sys,json;print(json.load(sys.stdin)["data"]["access_token"])')

for k in metric-engine manufacturing-metrics governance dashboard-studio; do
  echo "--- $k ---"
  curl -sS -X POST "$BASE/api/v1/extensions/$k/enable" \
    -H "Authorization: Bearer $TOKEN" | head -c 300; echo
done
```

> 注意：
> - `manufacturing-metrics` 依赖 dbt 产出的 `datahub_dws` 表；空库直接启用会报 422（`口径校验失败：source.table 不存在`），属于正常现象，跑完 2.13 再启用。
> - 扩展 `failed` 状态**不会自动重试**，修好后要再调一次 `enable`。

### 2.13 演示数据链路（CHK-07 必需）

CHK-07 会查 `output_qty` 指标，它依赖 `datahub_dws` 表与 `metric-engine` 的基线指标种子。**生产环境**应接真实数据源同步 + dbt；**验收/测试环境**可用演示源：

```bash
# 1) 临时 MySQL（若已有 MySQL/MariaDB 可跳过，直接用已有连接参数）
docker run -d --name datahub-demo-mysql -p 127.0.0.1:13306:3306 \
  -e MYSQL_ALLOW_EMPTY_PASSWORD=1 -e MYSQL_ROOT_HOST=% -e TZ=Asia/Shanghai \
  mysql:8.0 --character-set-server=utf8mb4 --collation-server=utf8mb4_unicode_ci
# 等 10~20 秒，确认可连：
mysql -h127.0.0.1 -P13306 -uroot -N -e 'select 1'

# 2) 造数（18 表 / 90 天 / 约 24 万行）
sudo -u www $PY /www/wwwroot/datahub/scripts/seed_demo_source.py \
  --host 127.0.0.1 --port 13306 --user root --password '' --reset

# 3) 同步 ODS（18 个 sync_job 全部 success）
sudo -u www $PY /www/wwwroot/datahub/scripts/sync_demo_ods.py \
  --host 127.0.0.1 --port 13306 --user root --password ''

# 4) dbt 分层建模（10 个模型，产出 datahub_dwd/dws/ads）
sudo -u www bash -c "set -a; . /www/wwwroot/datahub/backend/.env; set +a; \
  cd /www/wwwroot/datahub/dbt && \
  /www/server/pyporject_evn/datahub/bin/dbt run --profiles-dir /www/wwwroot/datahub/data/dbt"

# 5) 重启 API（面板点「重启」；或等待守护拉起），让 metric-engine 的 on_startup 幂等导入 output_qty
#    日志出现：[metric-engine] 已导入基线指标 output_qty
```

然后启用 `manufacturing-metrics`（见 2.12）。

### 2.14 16 项自检

```bash
cd /www/wwwroot/datahub
bash deploy/shared/post-deploy-check.sh --form baota --url https://datahub.example.com
```

期望最后一行：`RESULT: PASS 16/16 form=baota`。逐项判读见 [DEPLOYMENT.md](DEPLOYMENT.md) 第 6 节。

### 2.15 宝塔形态高频坑

1. API 禁止 `kill/nohup/setsid`，重启走面板；卡住等宝塔自愈。
2. `.env` 属主/权限不对 → 启动成功但连库失败：`chown www:www backend/.env && chmod 600 backend/.env`。
3. 前端构建报 `EACCES` → `chown -R www:www frontend` 后用 `sudo -u www npm run build`。
4. 伪静态漏 `^~` → `/.app-assets/` 返回 HTML，CHK-11 失败。
5. 扩展迁移不要手工 CLI 跑：启用扩展时宿主只用「本扩展 + 核心」的迁移目录、各写自己的版本表 `alembic_version_<key>` 再升级。
6. 详细故障见 [FAQ.md](FAQ.md)。

---

## 3. 形态二：原生 systemd 部署（详细步骤）

> 原生形态要求主机端口干净：`80/5432/8123/9110/8610/8611/9020/9021` 未被占用。适合干净服务器；与宝塔同机时改用宝塔或 Docker 形态。

### 3.1 安装系统依赖（Ubuntu 22.04/24.04 示例）

```bash
# 基础
sudo apt-get update
sudo apt-get install -y curl gnupg ca-certificates lsb-release rsync nginx python3.12 python3.12-venv python3-pip

# Node.js 22（仅构建前端用；也可本地构建后上传 dist）
curl -fsSL https://deb.nodesource.com/setup_22.x | sudo -E bash -
sudo apt-get install -y nodejs

# PostgreSQL 16（PGDG 源）
sudo install -d /usr/share/postgresql-common/pgdg
sudo curl -fsSL -o /usr/share/postgresql-common/pgdg/apt.postgresql.org.asc https://www.postgresql.org/media/keys/ACCC4CF8.asc
echo "deb [signed-by=/usr/share/postgresql-common/pgdg/apt.postgresql.org.asc] https://apt.postgresql.org/pub/repos/apt $(lsb_release -cs)-pgdg main" \
  | sudo tee /etc/apt/sources.list.d/pgdg.list
sudo apt-get update && sudo apt-get install -y postgresql-16

# ClickHouse 24.8（官方 deb 源）
sudo mkdir -p /etc/apt/keyrings
curl -fsSL 'https://packages.clickhouse.com/rpm/lts/repodata/repomd.xml.key' \
  | sudo gpg --dearmor --yes -o /etc/apt/keyrings/clickhouse-keyring.gpg
echo "deb [signed-by=/etc/apt/keyrings/clickhouse-keyring.gpg arch=amd64] https://packages.clickhouse.com/deb stable main" \
  | sudo tee /etc/apt/sources.list.d/clickhouse.list
sudo apt-get update
sudo apt-get install -y clickhouse-server=24.8.14.39 clickhouse-client=24.8.14.39 clickhouse-common-static=24.8.14.39
```

**ClickHouse 配置**同 2.2.1（`config.d/datahub.xml`、`users.d/zz-default-access.xml`、建用户授权、`ch_init.sql`）。

**PostgreSQL 配置**：

```bash
sudo sed -i "s/^#\?timezone = .*/timezone = 'Asia\/Shanghai'/" /etc/postgresql/16/main/postgresql.conf
sudo sed -i "s/^#\?listen_addresses = .*/listen_addresses = '127.0.0.1'/" /etc/postgresql/16/main/postgresql.conf
sudo systemctl restart postgresql
sudo -u postgres psql -c "CREATE USER datahub WITH PASSWORD '你的PG密码';"
sudo -u postgres psql -c "CREATE DATABASE datahub OWNER datahub;"
```

**MinIO** 同 2.2.2，但用户改为 `datahub`、数据目录改为 `/opt/datahub/data/minio`（见下节创建）。

### 3.2 创建运行用户、放代码

```bash
sudo useradd -r -m -s /sbin/nologin datahub
sudo mkdir -p /opt/datahub/app /opt/datahub/data/{dagster,dbt,logs,lake,minio}
# 把开源仓放到 /opt/datahub/app（git clone 或 rsync）
sudo git clone <repo-url> /opt/datahub/app
# 把闭源扩展 4 个目录放到 /opt/datahub/app/backend/extensions/
sudo chown -R datahub:datahub /opt/datahub
```

### 3.3 写 `backend/.env`

```bash
cd /opt/datahub/app
cp deploy/shared/.env.example backend/.env
vi backend/.env
# 注意路径：
#   EXTENSIONS_DIR=/opt/datahub/app/backend/extensions
#   DATA_DIR=/opt/datahub/data
#   LOG_DIR=/opt/datahub/data/logs
#   DAGSTER_HOME=/opt/datahub/data/dagster
#   DBT_PROFILES_DIR=/opt/datahub/data/dbt
#   PUBLIC_BASE_URL=https://datahub.example.com（或 http://<服务器IP>）
chmod 600 backend/.env
chown datahub:datahub backend/.env
cp -f dbt/profiles.yml.example /opt/datahub/data/dbt/profiles.yml
chown -R datahub:datahub /opt/datahub/data
```

### 3.4 执行安装脚本（幂等）

`deploy/native/install.sh` 会完成：创建用户/目录 → 同步代码到 `/opt/datahub/app` → 建 venv 并装依赖 → 写 3 个 systemd unit → 写 `/etc/nginx/conf.d/datahub.conf` 并 reload → 跑 alembic 迁移。

```bash
# 确保 /opt/datahub/app 下已是完整代码（含 .env），然后：
sudo bash /opt/datahub/app/deploy/native/install.sh --data-dir /opt/datahub
```

> 脚本首次运行若生成模板 `.env`，请填好后再执行一次（幂等）。
> 脚本假定 `/etc/nginx/conf.d` 存在；若没有该目录，请手动把 `deploy/native/nginx.conf` 放到 Nginx 配置目录并 reload。

### 3.5 初始化数据与扩展

```bash
export PY=/opt/datahub/venv/bin/python3
export ROOT=/opt/datahub/app

# 建 MinIO 桶（用 venv python）
sudo -u datahub $PY - <<'PY'
from minio import Minio
c = Minio("127.0.0.1:9020", access_key="你的MinIO账号", secret_key="你的MinIO密码", secure=False)
for b in ("datahub-lake", "datahub-backup"):
    if not c.bucket_exists(b):
        c.make_bucket(b)
    print(b, c.bucket_exists(b))
PY

# 管理员
sudo -u datahub $PY $ROOT/scripts/create_admin.py --username admin --password 'TempAdmin12345'

# 前端
cd $ROOT/frontend
sudo -u datahub npm ci
sudo -u datahub npm run build && sudo -u datahub npm run build:plugins
sudo chown -R datahub:datahub dist
```

**启用扩展**（API 已在 systemd 启动，先确认 `curl -s http://127.0.0.1:8610/api/v1/health` 为 ok）：

```bash
BASE=http://127.0.0.1:8610
TOKEN=$(curl -sS -X POST "$BASE/api/v1/auth/login" -H 'Content-Type: application/json' \
  -d '{"username":"admin","password":"TempAdmin12345"}' \
  | python3 -c 'import sys,json;print(json.load(sys.stdin)["data"]["access_token"])')
for k in metric-engine manufacturing-metrics governance dashboard-studio; do
  curl -sS -X POST "$BASE/api/v1/extensions/$k/enable" -H "Authorization: Bearer $TOKEN" | head -c 200; echo
done
```

**演示数据链路**（与 2.13 相同，把路径换成 `/opt/datahub/app`、`/opt/datahub/venv/bin/python3`）：

```bash
sudo -u datahub /opt/datahub/venv/bin/python3 /opt/datahub/app/scripts/seed_demo_source.py --host 127.0.0.1 --port 13306 --user root --password '' --reset
sudo -u datahub /opt/datahub/venv/bin/python3 /opt/datahub/app/scripts/sync_demo_ods.py --host 127.0.0.1 --port 13306 --user root --password ''
sudo -u datahub bash -c "set -a; . /opt/datahub/app/backend/.env; set +a; cd /opt/datahub/app/dbt && /opt/datahub/venv/bin/dbt run --profiles-dir /opt/datahub/data/dbt"
sudo systemctl restart datahub-api
# 然后重新启用 manufacturing-metrics
```

### 3.6 自检与卸载

```bash
cd /opt/datahub/app
bash deploy/shared/post-deploy-check.sh --form native --url https://datahub.example.com
# 期望 RESULT: PASS 16/16 form=native

# 卸载（保留数据） / 连数据一起清掉
sudo bash deploy/native/uninstall.sh --data-dir /opt/datahub
sudo bash deploy/native/uninstall.sh --data-dir /opt/datahub --purge
```

---

## 4. 形态三：Docker Compose 部署（详细步骤）

> 适用：Ubuntu 22.04 / 24.04 新机器，用容器一键起全套（PostgreSQL + ClickHouse + MinIO + API + Dagster scheduler + worker + Nginx 前端）。
> 建议配置：2 核 4G 内存 / 40GB 磁盘起步；宿主已有 Nginx、PostgreSQL 时只需改端口即可共存。

### 4.1 前置：Docker 与镜像准备

```bash
# Ubuntu 安装 Docker（若已装可跳过）
curl -fsSL https://get.docker.com | sudo sh
sudo systemctl enable --now docker
docker --version && docker compose version

# 当前用户加入 docker 组（之后执行 docker 不用 sudo；加入后需重新登录/新开 SSH 会话）
sudo usermod -aG docker "$USER"
# 重新登录后验证（应输出表头，不再报 permission denied）
docker ps
```

镜像清单（compose 用到的）：
`postgres:16`、`clickhouse/clickhouse-server:24.8`、`pgsty/minio:latest`、`python:3.12-slim`、`node:22-alpine`、`nginx:1.27-alpine`，以及本地构建的 `datahub-*-api/scheduler/worker/frontend`。

受限网络（Docker Hub 被 DNS 污染 / 镜像站限速）先用预拉脚本：

```bash
cd cenkor-datahub
bash deploy/docker/preload-images.sh
# 可覆盖：
# MIRROR=https://docker.m.daocloud.io  MINIO_SRC=pgsty/minio:latest  bash deploy/docker/preload-images.sh
```

有稳定网络 / 离线机器：

```bash
# 有网机器导出
docker save -o datahub-images.tar postgres:16 clickhouse/clickhouse-server:24.8 pgsty/minio:latest \
  python:3.12-slim node:22-alpine nginx:1.27-alpine
# 目标机导入
docker load -i datahub-images.tar
```

> `minio/minio` 在 Docker Hub 已下架；compose 默认 `MINIO_IMAGE=pgsty/minio:latest`（命令与端口兼容）。详见 [FAQ.md](FAQ.md) 第 30 条。
> 演示数据链路（4.8）可选 `mysql:8.0`，需要时再单独 `docker pull mysql:8.0`。

### 4.2 获取代码

```bash
cd ~
git clone https://github.com/likele001/cenkor-datahub.git
cd cenkor-datahub
```

- 开源核心可直接启动；闭源商业扩展不在本仓库。
- 需要扩展时，把扩展目录放到 `backend/extensions/<key>/`（每个扩展含 `manifest.json`、`VERSION`、`backend/`、`frontend/plugin.js`），或通过 Hub 安装扩展包；详见 `datahub-design/10-扩展宿主与双仓边界.md`。

### 4.3 配置 `.env.docker`

`deploy/docker/.env.docker` 含密钥，已被 `.gitignore` 忽略、**不在仓库里**；首次部署从模板复制并生成随机密钥：

```bash
cd ~/cenkor-datahub
cp deploy/docker/.env.docker.example deploy/docker/.env.docker

# 生成 56 位随机 APP_SECRET_KEY 并替换模板占位值（APP_ENV=production 下占位值会拒绝启动）
APP_SECRET=$(openssl rand -base64 48 | tr -dc 'A-Za-z0-9' | cut -c1-56)
sed -i "s|CHANGE_ME_APP_SECRET_KEY|${APP_SECRET}|" deploy/docker/.env.docker

# 同时修改中间件密码（PG_PASSWORD / CLICKHOUSE_PASSWORD / MINIO_SECRET_KEY），不要保留 CHANGE_ME_*
vi deploy/docker/.env.docker
```

关键变量：

| 变量 | 示例值 | 说明 |
|---|---|---|
| `COMPOSE_PROJECT_NAME` | `datahub-docker` | 多实例/同机共存时改名；也决定容器网络名 `${COMPOSE_PROJECT_NAME}_default` |
| `HTTP_PORT` | `18080` | 前端 Nginx 宿主端口（模板默认 `18080`；80 空闲可改 `80`）；**唯一对外暴露端口** |
| `API_PORT` | `18610` | API 宿主端口（仅绑定 `127.0.0.1`） |
| `DAGSTER_HOST_PORT` | `18611` | Dagster UI（仅绑定 `127.0.0.1`） |
| `CH_HTTP_PORT` / `CH_TCP_PORT` | `18123` / `19110` | ClickHouse（仅绑定 `127.0.0.1`） |
| `MINIO_PORT` / `MINIO_CONSOLE_PORT` | `19020` / `19021` | MinIO（仅绑定 `127.0.0.1`） |
| `DOCKER_DATA_DIR` | `/opt/datahub-docker/data` | 数据落盘目录；**必须 root 所有**（容器内以 root 运行，CHK-09 校验属主）；**不要放 `/mnt/c` 等 9p 挂载** |
| `PUBLIC_BASE_URL` | `http://frontend` | 容器内回访前端 Nginx 做 CHK-10/11/12；走 compose 服务名最稳 |
| `EXTENSIONS_HOST_DIR` | `../../backend/extensions` | 挂进容器的扩展目录（相对 `deploy/docker/`）；独立企业扩展仓可填 `../../../cenkor-datahub-enterprise` |
| `PG_PASSWORD` / `CLICKHOUSE_PASSWORD` / `MINIO_ACCESS_KEY` / `MINIO_SECRET_KEY` | 自定 | 中间件账号密码（不要用示例值） |
| `APP_SECRET_KEY` | 至少 48 位随机 | JWT 签名与凭据加密派生源；**换值等于全量凭据失效** |
| `CORS_ORIGINS` | `["http://127.0.0.1:18080"]` | 改 `HTTP_PORT` 时同步调整（同源经 Nginx 反代时主要用于直连调试） |

> 端口冲突时改 `.env.docker` 里的宿主端口即可（例如宿主已有 PostgreSQL 占 5432，容器 PG 默认不映射宿主端口；宿主已有 Nginx 占 80，保持 `HTTP_PORT=18080` 即可共存）。

### 4.4 构建宿主机 `frontend/dist`（必需）

API 容器通过 bind mount 读取 `frontend/dist` 做版本一致（CHK-15）与插件资源（CHK-11）自检，而 `frontend/dist` 不入库。首次部署及每次前端改动后执行（用容器构建，**无需宿主机安装 Node**）：

```bash
cd ~/cenkor-datahub
bash deploy/docker/build-frontend.sh
cat frontend/dist/VERSION    # 应等于仓库 VERSION（当前 0.3.0）
```

> 若宿主机已有 Node 20/22，也可手动：`cd frontend && npm ci && npm run build && npm run build:plugins`。

### 4.5 创建数据目录并启动

```bash
cd ~/cenkor-datahub
# 1) 数据目录（DAGSTER_HOME 必须是已存在目录；必须 root 所有，否则 CHK-09 失败）
sudo mkdir -p /opt/datahub-docker/data/{postgres,clickhouse,minio,app} \
              /opt/datahub-docker/data/app/{dagster,logs,dbt}
sudo chown -R root:root /opt/datahub-docker/data

# 2) 先校验编排
DC="docker compose -f deploy/docker/docker-compose.yml --env-file deploy/docker/.env.docker"
$DC config

# 3) 起全套（首次会拉基础镜像并构建 api/scheduler/worker/frontend 镜像）
$DC up -d --build
$DC ps
# 等 postgres / clickhouse / minio 健康后继续；首次可看 API 日志确认启动
$DC logs --tail=50 api
```

> 若自定义了 `DOCKER_DATA_DIR`，把上面 `mkdir`/`chown` 的路径换成实际目录。
> 端口检查：`curl -s http://127.0.0.1:18080/api/v1/health` 应返回 `{"code":0,...}`。

### 4.6 初始化：迁移、管理员、MinIO 桶

```bash
cd ~/cenkor-datahub
DC="docker compose -f deploy/docker/docker-compose.yml --env-file deploy/docker/.env.docker"

# 1) 核心迁移（扩展迁移由扩展宿主启用扩展时自动执行，不要手动跑扩展迁移）
$DC exec -T api alembic -c migration/alembic.ini upgrade head

# 2) 管理员（交互输入强密码，至少 10 位含字母和数字；不要使用文档里的示例密码）
$DC exec api python /app/scripts/create_admin.py --username admin
# 或非交互：
# $DC exec -T api python /app/scripts/create_admin.py --username admin --password '<强密码>'

# 3) MinIO 桶（缺失时 CHK-06 失败）
$DC exec -T api python -c "import os;from minio import Minio;c=Minio(os.environ['MINIO_ENDPOINT'],access_key=os.environ['MINIO_ACCESS_KEY'],secret_key=os.environ['MINIO_SECRET_KEY'],secure=False);[c.make_bucket(b) for b in ('datahub-lake','datahub-backup') if not c.bucket_exists(b)]"

# 4) 确认
$DC ps
```

访问 `http://<服务器IP>:${HTTP_PORT}`（模板默认 `http://<IP>:18080`），用刚设置的 `admin` 密码登录。若云厂商有安全组/防火墙，需放行 `HTTP_PORT`（如 18080）或后续的 80/443。

### 4.7 启用扩展（可选）

有扩展时（4.2 已放入 `backend/extensions/<key>/` 并重启过 API，或通过扩展管理页上传 zip）：

```bash
BASE="http://127.0.0.1:${HTTP_PORT:-18080}"
# 登录拿 token（密码替换为 4.6 设置的密码）
TOKEN=$(curl -sS -X POST "$BASE/api/v1/auth/login" -H 'Content-Type: application/json' \
  -d '{"username":"admin","password":"<管理员密码>"}' \
  | python3 -c 'import sys,json;print(json.load(sys.stdin)["data"]["access_token"])')
for k in metric-engine manufacturing-metrics governance dashboard-studio; do
  curl -sS -X POST "$BASE/api/v1/extensions/$k/enable" -H "Authorization: Bearer $TOKEN" | head -c 200; echo
done
```

> 零扩展也能启动开源核心；但 CHK-07（指标 `output_qty` 冒烟）等扩展相关自检项会失败。
> 若 `EXTENSIONS_HOST_DIR` 没指到含 `manifest.json` 的扩展目录，启用会 404 或 CHK-07 失败。

### 4.8 演示数据链路（完整 16/16 自检需要）

```bash
cd ~/cenkor-datahub
DC="docker compose -f deploy/docker/docker-compose.yml --env-file deploy/docker/.env.docker"
# 取 compose 项目名拼出网络名（默认 datahub-docker_default；改过 COMPOSE_PROJECT_NAME 时自动适配）
NET="$(grep -E '^COMPOSE_PROJECT_NAME=' deploy/docker/.env.docker | cut -d= -f2)_default"
docker network inspect "$NET" >/dev/null

# 1) 临时 MySQL 容器（与 compose 同网络；生产可换真实源）
docker rm -f datahub-demo-mysql >/dev/null 2>&1 || true
docker run -d --name datahub-demo-mysql --network "$NET" \
  -e MYSQL_ALLOW_EMPTY_PASSWORD=1 -e MYSQL_ROOT_HOST=% -e TZ=Asia/Shanghai \
  mysql:8.0 --character-set-server=utf8mb4 --collation-server=utf8mb4_unicode_ci
sleep 15

# 2) 造数 + 同步 ODS
$DC exec -T api python /app/scripts/seed_demo_source.py --host datahub-demo-mysql --user root --password '' --reset
$DC exec -T api python /app/scripts/sync_demo_ods.py --host datahub-demo-mysql --user root --password ''

# 3) dbt 建模（默认只跑 demo 模型；接入真实 cenkor_mes ODS 后追加 --vars '{include_mes: true}'）
$DC exec -T api sh -c "cp -f /app/dbt/profiles.yml.example /app/data/dbt/profiles.yml && cd /app/dbt && DBT_PROFILES_DIR=/app/data/dbt dbt run"

# 4) 重启 api，导入 output_qty 基线指标
$DC restart api
$DC logs --tail=30 api | grep -E 'metric-engine|output_qty' || true

# 5) 重新启用 manufacturing-metrics（同 4.7 的命令）
```

### 4.9 自检与验收

```bash
cd ~/cenkor-datahub
bash deploy/shared/post-deploy-check.sh --form docker --url "http://127.0.0.1:${HTTP_PORT:-18080}"
# 完整交付（扩展 + 演示数据）期望：RESULT: PASS 16/16 form=docker
```

- 仅开源核心（未装扩展 / 未跑演示数据）时，CHK-07 等会显示未通过；其余基础设施项应通过，按输出逐项补齐。
- 详细判读见 `docs/DEPLOYMENT.md` 第 6 节「16 项自检判读」。

### 4.10 接入已有 Nginx / HTTPS

如果宿主机已有 Nginx 占着 80/443（例如本机已有站点），保持 `HTTP_PORT=18080`，加一个反代即可（注意 WebSocket 头）：

```nginx
server {
    listen 443 ssl;
    http2 on;
    server_name datahub.example.com;

    ssl_certificate     /path/fullchain.pem;
    ssl_certificate_key /path/privkey.pem;

    location / {
        proxy_pass http://127.0.0.1:18080;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_read_timeout 3600s;
    }
}
```

同时把 `.env.docker` 的 `PUBLIC_BASE_URL` 保持 `http://frontend`（容器内部回访），自检 URL 用 `https://datahub.example.com` 或 `http://127.0.0.1:18080` 均可。若想让 frontend 只监听本机，把 compose 里 `"${HTTP_PORT:-80}:80"` 改为 `"127.0.0.1:${HTTP_PORT:-80}:80"`。

### 4.11 常用运维与升级

```bash
DC="docker compose -f deploy/docker/docker-compose.yml --env-file deploy/docker/.env.docker"
$DC ps                 # 状态
$DC logs -f api        # 日志
$DC restart api        # 重启单个服务
$DC down               # 停止（不删数据卷/宿主目录）
$DC up -d              # 再起
```

- 数据都在 `DOCKER_DATA_DIR` 指向的宿主目录（`postgres/clickhouse/minio/app`），`down` 不会删除；备份直接备份该目录（或按 `deploy/baota/backup/` 思路做定时 dump/上传）。
- 升级：`git pull` → 若前端有改动先 `bash deploy/docker/build-frontend.sh` → `$DC up -d --build` → `$DC exec -T api alembic -c migration/alembic.ini upgrade head`；扩展升级走 `enable`/上传新包（见 `docs/UPGRADE-ROLLBACK.md`）。
- 同机多实例：改 `COMPOSE_PROJECT_NAME`、全部端口、`DOCKER_DATA_DIR`、`PUBLIC_BASE_URL`（若要外部访问）。

### 4.12 Docker 形态常见坑

1. `docker: permission denied while trying to connect to the Docker daemon socket`：当前用户不在 docker 组。执行 `sudo usermod -aG docker "$USER"`，然后**重新登录 SSH**（或 `newgrp docker`）再试。
2. `cp: cannot stat 'deploy/docker/.env.docker'`：`.env.docker` 不入库，从 `deploy/docker/.env.docker.example` 复制（见 4.3）。
3. `APP_ENV=production` 启动直接退出 / 报弱密钥：`APP_SECRET_KEY` 必须是 >= 48 位随机字符，按 4.3 用 `openssl rand` 生成，不能保留占位值。
4. `CHK-15` 报 `frontend=missing`：没生成宿主机 `frontend/dist`，执行 `bash deploy/docker/build-frontend.sh`（见 4.4）。
5. `CHK-09` 报 `owner=administrator:administrator` 或非 root：`DOCKER_DATA_DIR` 下的目录必须 root 所有，按 4.5 用 `sudo mkdir -p` + `sudo chown -R root:root`。
6. 端口占用（80 / 5432 / 8123 / 9020 等）：改 `.env.docker` 中对应宿主端口；容器间仍走内部默认端口。
7. `minio/minio:latest not found`：已下架，用默认 `pgsty/minio:latest` 或 `MINIO_IMAGE` 覆盖。
8. `registry-1.docker.io` 连接被拒 / 层下载 0 字节：DNS 污染或镜像站限速，用 `preload-images.sh`、换镜像源或离线 `docker load`。
9. 容器内 `apt-get` 报 `Temporary failure resolving 'deb.debian.org'`：`/etc/docker/daemon.json` 加 `"dns": ["223.5.5.5","119.29.29.29"]` 后重启 dockerd。
10. `dbt-core-experimental-parser ... read operation timed out`：`requirements.txt` 已锁 `dbt-core<1.12`；不要随意放开。
11. 前端镜像构建失败 / 启用扩展后 CHK-11 404：`nginx.Dockerfile` 必须 `COPY VERSION` 与 `COPY backend/extensions`（仓库已修）。
12. `CHK-10/11/12` 超时：`PUBLIC_BASE_URL` 用 `http://frontend`（WSL2 下容器访问宿主已发布端口常超时）。
13. `CHK-07` 报 `指标不存在：output_qty`：先按 4.8 跑 dbt 产出 DWS 表并重启 api 导入指标种子，且确认扩展已启用。

更多见 [FAQ.md](FAQ.md)。

---

## 5. 三形态对照表

| 项 | 宝塔形态 | 原生形态 | Docker 形态 |
|---|---|---|---|
| 运行用户 | `www` | `datahub` | 容器内 `root` |
| 代码目录 | `/www/wwwroot/datahub` | `/opt/datahub/app` | 镜像内 `/app` |
| 数据目录 | `/www/wwwroot/datahub/data` | `/opt/datahub/data` | `DOCKER_DATA_DIR`（默认 `../../data/docker`） |
| Python venv | `/www/server/pyporject_evn/datahub` | `/opt/datahub/venv` | 镜像内置 |
| API 启动 | 宝塔 Python 项目托管 | `systemd datahub-api` | compose `api` 服务 |
| 调度/worker | `systemd datahub-scheduler/worker` | 同左 | compose `scheduler`/`worker` |
| Nginx | 宝塔站点 + 伪静态 | `/etc/nginx/conf.d/datahub.conf` | 容器 `frontend`（宿主 `HTTP_PORT`） |
| 中间件 | 面板 PG + 命令行 CH/MinIO | 命令行 PG/CH/MinIO | compose 自带 |
| 日志 | 面板项目日志 / `/www/wwwlogs` | `journalctl -u datahub-*` | `docker compose logs` |
| 自检 | `--form baota` | `--form native` | `--form docker` |

---

## 6. 16 项自检与排障入口

```bash
# 任选其一
bash deploy/shared/post-deploy-check.sh --form baota  --url https://datahub.example.com
bash deploy/shared/post-deploy-check.sh --form native --url http://127.0.0.1
bash deploy/shared/post-deploy-check.sh --form docker --url http://127.0.0.1:18080

# 查看原始明细
curl -s https://datahub.example.com/api/v1/health/deep | python3 -m json.tool | head -80
```

| 编号 | 检查项 | 失败首查 |
|---|---|---|
| CHK-01 | api/scheduler/worker 进程 | `systemctl is-active` / 面板进程 / `docker compose ps` |
| CHK-02 | `/api/v1/health` 200 | API 日志 |
| CHK-03 | PG 可连 + 每条链各 1 个 head | `psql -c "\dt alembic_version*"`、各链 `alembic heads` |
| CHK-04 | `loaded == registry_enabled` | loader 日志、manifest、failed 扩展 |
| CHK-05 | ClickHouse 可写 | CH 日志、端口 8123/9110、用户授权 |
| CHK-06 | MinIO 桶存在 | 2.6/3.5/4.3 的建桶步骤 |
| CHK-07 | `output_qty` 查询冒烟 | 先跑 dbt（DWS 表）→ 重启 API 导入指标 → 启用 manufacturing-metrics |
| CHK-08 | 磁盘 < 85% | 清日志/扩盘 |
| CHK-09 | `DATA_DIR` 属主 | `chown -R www:www` / `datahub:datahub` |
| CHK-10 | 经 Nginx 200 | 伪静态 `/api/`、`PUBLIC_BASE_URL` |
| CHK-11 | 插件 `plugin.js` 200 | `^~ /.app-assets/`、`build:plugins`、扩展已加载 |
| CHK-12 | WebSocket 升级 101 | `/api/ws` Upgrade 头 |
| CHK-13 | 调度心跳 < 120s | scheduler 进程 |
| CHK-14 | worker 心跳 < 60s | worker 进程 |
| CHK-15 | 三方版本一致 | 重建前端、`dist/VERSION` |
| CHK-16 | 时区一致 | `.env TZ`、PG `timezone`、CH `timezone()` |

- 逐项判读与更多说明：[DEPLOYMENT.md](DEPLOYMENT.md) 第 6 节
- 真实故障处置：[FAQ.md](FAQ.md)（37 条）
- 升级/回滚：[UPGRADE-ROLLBACK.md](UPGRADE-ROLLBACK.md)

---

## 7. 交付包与部署包

```bash
bash scripts/make_release.sh            # 产出 dist-release/ 4 个包 + SHA256SUMS + RELEASE.md
bash scripts/make_release.sh --check    # 仅静态校验
bash scripts/delivery_check.sh          # 交付物 47 项检查
```

产物：`cenkor-datahub-0.1.0-src.tar.gz`、`-baota.tar.gz`、`-docker.tar.gz`、`-native.tar.gz`。
