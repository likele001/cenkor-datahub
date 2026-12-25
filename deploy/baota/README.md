# 宝塔形态运维手册（deploy/baota）

> 对应设计：[11-三形态部署与自检清单.md](../../datahub-design/11-三形态部署与自检清单.md) 第 2 节
> 目标机：宝塔面板已装；单机 4C8G 起；站点根 `/www/wwwroot/datahub`，venv `/www/server/pyporject_evn/datahub`，API 端口 `8610`。

## 1. 面板逐项配置

### 1.1 软件商店

| 组件 | 版本 | 关键参数 |
|---|---|---|
| PostgreSQL | 16 | 端口 5432；仅监听 `127.0.0.1` |
| Nginx | 宝塔自带 | 仅做静态站点 + 反代 |
| MinIO | 官方二进制（自建 unit） | 数据目录 `/www/wwwroot/datahub/data/minio`，API 9020 / 控制台 9021 |
| ClickHouse | 24.8（官方源安装） | `http_port=8123`、`tcp_port=9110`、`listen_host=127.0.0.1` |

ClickHouse 改端口后重启并验证：

```bash
systemctl restart clickhouse-server
clickhouse-client --port 9110 -q "SELECT version()"
curl -s "http://127.0.0.1:8123/?query=SELECT%201"
```

### 1.2 Python 项目（API）

面板「网站 → Python 项目 → 添加项目」：

| 字段 | 填写 |
|---|---|
| 项目名称 | `datahub` |
| 路径 | `/www/wwwroot/datahub/backend` |
| Python 版本 | 3.12 |
| 框架 | FastAPI |
| 启动方式 | uvicorn |
| 启动文件 | `app.main:app` |
| 端口 | `8610` |
| 运行用户 | `www` |
| 开机自启 / 进程守护 | 均开启 |

**运维铁律**：禁止 `kill` / `nohup` / `setsid` 手动起停 API。重启 = 面板「重启」；若卡住先查端口占用再等宝塔自愈（约 2 分钟）。

### 1.3 站点（前端）

| 字段 | 填写 |
|---|---|
| 域名 | `datahub.example.com`（本机验证可用 `datahub.local`） |
| 类型 | 纯静态 |
| 根目录 | `/www/wwwroot/datahub/frontend/dist` |
| SSL | Let's Encrypt 一键 |
| 伪静态 | 粘贴 `deploy/baota/rewrite.conf` |

`rewrite.conf` 必须包含四段（缺一段对应一项自检失败）：

| 段 | 缺失后果 | 相关 CHK |
|---|---|---|
| `location ^~ /api/` | 所有接口 404 | CHK-10 |
| `location /api/ws` + Upgrade 头 | WebSocket 404，大屏不刷新 | CHK-12 |
| `location ^~ /.app-assets/` + alias | 插件页白屏（被 SPA 兜底成 HTML） | CHK-11 |
| `location /` + `try_files ... /index.html` | 刷新子路由 404 | 页面可用性 |

改完执行 `nginx -t && nginx -s reload`。

### 1.4 调度与 worker

推荐 systemd（`User=www`、`Restart=always`）：

```bash
cp deploy/baota/datahub-scheduler.service deploy/baota/datahub-worker.service /etc/systemd/system/
systemctl daemon-reload && systemctl enable --now datahub-scheduler datahub-worker
systemctl is-active datahub-scheduler datahub-worker
```

备选：宝塔「计划任务 → Shell 脚本」每分钟执行 `deploy/baota/keepalive.sh`（内部 `pgrep` 后拉起）。

### 1.5 实时 CDC 监听进程（P1-6）

`sync_job.mode=cdc` 的任务**不走 cron**（worker / scheduler 会过滤掉），由常驻进程 `datahub-cdc-listener` 统一消费：

```bash
cp deploy/baota/datahub-cdc-listener.service /etc/systemd/system/
systemctl daemon-reload && systemctl enable --now datahub-cdc-listener
systemctl is-active datahub-cdc-listener
journalctl -u datahub-cdc-listener -n 100 --no-pager   # 每批 upserts/deletes/checkpoint/lag 日志
```

| 项 | 说明 |
|---|---|
| 源端前置 | MySQL：`log_bin=ON`、`binlog_format=ROW`、`binlog_row_image=FULL`；PG：`wal_level=logical`（`test_decoding` 插件随发行版自带） |
| 断点 | `sync_cursor.meta_json`（MySQL `file/pos`、PG `lsn`、Kafka `offsets`），写 CH 成功后才推进，重放幂等不丢不重 |
| 状态 | `cdc_stream_state` + `/api/v1/cdc/streams`；断线指数退避重连（`CDC_RECONNECT_BACKOFF_SECONDS`→`CDC_RECONNECT_MAX_BACKOFF_SECONDS`） |
| 看板刷新 | 每批写入后去抖动触发 `dbt build` + ADS 物化刷新（`CDC_ADS_REFRESH_ENABLED=false` 可关闭，仅保 ODS 实时） |
| 重置断点 | 先停用任务，再 `POST /api/v1/cdc/streams/{job_key}/reset-checkpoint`；运行中返回 409 `CDC_RUNNING` |
| 运维铁律 | 归 systemd（`systemctl restart datahub-cdc-listener`），不要 `kill -9`；同日志可查 `cdc_listener` 心跳 |

MySQL 账号需有 `REPLICATION SLAVE, REPLICATION CLIENT, SELECT` 权限；PG 账号需 `REPLICATION` 属性（或 superuser）。

---

## 2. 首次安装顺序（照抄即可）

```bash
# 0) 变量
export ROOT=/www/wwwroot/datahub
export PY=/www/server/pyporject_evn/datahub/bin/python3

# 1) 代码与属主
cd /www/wwwroot && sudo -u www git clone <repo> datahub
sudo chown -R www:www "$ROOT"

# 2) 依赖
"$PY" -m pip install -U pip
"$PY" -m pip install -r "$ROOT/backend/requirements.txt"

# 3) 环境变量
cd "$ROOT"
cp deploy/shared/.env.example backend/.env
# 编辑 backend/.env（DATA_DIR=/www/wwwroot/datahub/data 等）
# 生成强随机密钥并写入（APP_ENV=prod 下弱密钥会拒绝启动）
SECRET=$(python3 -c 'import secrets; print(secrets.token_urlsafe(48))')
sed -i "s#^APP_SECRET_KEY=.*#APP_SECRET_KEY=${SECRET}#" backend/.env
chown www:www backend/.env && chmod 600 backend/.env

# 4) 目录与权限
mkdir -p "$ROOT/data"/{logs,dagster,dbt,lake}
chown -R www:www "$ROOT/data"

# 5) 迁移 + 管理员
cd "$ROOT/backend"
sudo -u www "$PY" -m alembic -c migration/alembic.ini upgrade head
sudo -u www "$PY" ../scripts/create_admin.py --username admin

# 6) 面板创建 Python 项目并启动（见 1.2），再装调度/worker（见 1.4）

# 7) 前端
cd "$ROOT/frontend"
sudo -u www npm ci
sudo -u www npm run build && sudo -u www npm run build:plugins
sudo -u www npm run check:assets -- --url http://<域名>
chown -R www:www dist

# 8) 自检
cd "$ROOT"
bash deploy/shared/post-deploy-check.sh --form baota --url http://<域名>
```

---

## 3. 启用扩展（闭源模块）

```bash
TOKEN=$(curl -sS -X POST http://127.0.0.1:8610/api/v1/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"username":"admin","password":"<密码>"}' | python3 -c 'import sys,json;print(json.load(sys.stdin)["data"]["access_token"])')

# 放入扩展目录（或走 /extensions/install 上传 zip）
sudo cp -r /path/to/metric-engine "$ROOT/backend/extensions/"
sudo chown -R www:www "$ROOT/backend/extensions"

# 按依赖顺序启用；扩展迁移在启用时自动执行
for k in metric-engine manufacturing-metrics governance dashboard-studio; do
  curl -sS -X POST "http://127.0.0.1:8610/api/v1/extensions/$k/enable" -H "Authorization: Bearer $TOKEN"; echo
done

curl -sS http://127.0.0.1:8610/api/v1/extensions -H "Authorization: Bearer $TOKEN" | python3 -m json.tool | head -40
```

启用后前端插件资源需已构建到位：`frontend/dist/.app-assets/<key>/plugin.js`（`npm run build:plugins` 生成）。

---

## 4. 宝塔形态必踩的坑（实测）

1. Python 项目必须走宝塔托管，禁止手动 `kill`/`setsid`/`nohup`；重启后**等自愈**。
2. `.git` 属主必须 `www:www`，否则 `sudo -u www git pull` 报 `insufficient permission`。
3. `node_modules/.vite-temp`、`dist` 属主必须 `www:www`，否则构建报 `EACCES`。
4. 前端构建前 `chown -R www:www dist`。
5. `.env` 属主/权限不对表现为「启动成功但连不上库」：`chown www:www backend/.env && chmod 600`。
6. 伪静态漏 `^~` → `/.app-assets/` 返回 `index.html`，CHK-11 失败、插件菜单消失。
7. 扩展 `failed` 状态不会自动重试：修好后必须再调一次 `enable`。
8. 扩展迁移不要用 CLI 手动跑：宿主会把所有已安装扩展的 `versions` 合并后升级。
9. 升级后忘记重启 `datahub-scheduler`：Dagster 仍用旧 `definitions.py`（新 asset 不生效）。
10. 前端 `dist/VERSION` 与 `VERSION` 不一致 → CHK-15 失败：重新 `npm run build`。
11. 宝塔 Python 项目「重启失败且项目日志止于 shutdown」：若 venv 基于 uv 安装的 Python（`/opt/uv-python/...`），需确保 `/www/server/panel/data/python_project_env.json` 里同时有该 system Python 条目，否则面板 `all_env` 会把 venv 过滤掉，启动时 `pyenv.to_dict()` 抛 `AttributeError`。补齐条目后 `EnvironmentManager().get_env_py_path(venv/bin/python)` 能返回即可恢复。

---

## 5. 日常运维

```bash
# 自检
bash /www/wwwroot/datahub/deploy/shared/post-deploy-check.sh --form baota --url http://<域名>

# 日志
tail -f /www/wwwlogs/python/datahub/error.log        # API（宝塔 Python 项目日志）
journalctl -u datahub-scheduler -n 100 --no-pager    # 调度
journalctl -u datahub-worker -n 100 --no-pager       # worker
journalctl -u datahub-cdc-listener -n 100 --no-pager # 实时 CDC

# 健康
curl -s http://127.0.0.1:8610/api/v1/health | python3 -m json.tool
curl -s http://127.0.0.1:8610/api/v1/health/deep | python3 -m json.tool | head -40
```

升级与回滚：见 [`../../docs/UPGRADE-ROLLBACK.md`](../../docs/UPGRADE-ROLLBACK.md)。

---

## 6. 备份与恢复

备份脚本位于 `deploy/baota/backup/`，由 systemd timer 每天 03:30 自动执行（默认保留 7 天）：

| 脚本 | 内容 | 产物（`data/backups/` 下） |
| --- | --- | --- |
| `backup_pg.sh` | `pg_dump -Fc` 全库并 `pg_restore --list` 校验 | `pg/datahub_<ts>.dump` |
| `backup_clickhouse.sh` | `BACKUP DATABASE ... TO File(zip)`，覆盖 `datahub_ods/dwd/dws/ads` | `clickhouse/datahub_<db>_<ts>.zip` |
| `backup_minio.sh` | 优先 `mc mirror`；未装 mc 时用 venv 的 minio SDK 做等价增量镜像 | `minio/<bucket>/<object>` |
| `backup_offsite.sh` | 打包备份为 tar.gz + sha256 + manifest，上传 S3 兼容存储并清理远端过期对象；未启用时跳过 | 远端 `OFFSITE_S3_PREFIX` 下对象 |
| `backup_all.sh` | 串联以上四个 + 清理过期文件 + `chown www:www` | — |

安装与手动触发：

```bash
sudo cp deploy/baota/backup/datahub-backup.{service,timer} /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now datahub-backup.timer
systemctl list-timers datahub-backup.timer --no-pager

# 立即跑一次并查看日志
sudo systemctl start datahub-backup.service
sudo journalctl -u datahub-backup.service -n 30 --no-pager
```

恢复示例：

```bash
# PostgreSQL（建议先停 API；库已存在时加 --clean --if-exists）
pg_restore --clean --if-exists --no-owner \
  -d "postgresql://datahub:<密码>@127.0.0.1:5432/datahub" \
  /www/wwwroot/datahub/data/backups/pg/datahub_<ts>.dump

# ClickHouse：先拷回 allowed_path（/var/lib/clickhouse/backups/）再 RESTORE
sudo cp /www/wwwroot/datahub/data/backups/clickhouse/datahub_datahub_ods_<ts>.zip /var/lib/clickhouse/backups/
clickhouse-client --port 9110 --user datahub --password '<密码>' \
  -q "RESTORE DATABASE datahub_ods FROM File('/var/lib/clickhouse/backups/datahub_datahub_ods_<ts>.zip')"
# 库已存在时先改名恢复：RESTORE DATABASE datahub_ods AS datahub_ods_restore FROM File(...)

# MinIO：把 data/backups/minio/<bucket>/ 下对象重新上传到对应桶
# （有 mc 时：mc mirror --overwrite data/backups/minio/datahub-lake alias/datahub-lake）
```

注意：
- `.env` 含未加引号的空格值（`APP_NAME=Cenkor DataHub`），脚本按 `KEY=VALUE` 逐行解析，不能直接 `source`。
- ClickHouse `BACKUP` 受 `backups.allowed_path` 限制：先写到 `/var/lib/clickhouse/backups/`，再由脚本移入 `data/backups/clickhouse/`，因此 service 以 root 运行。
- 本机备份不防磁盘故障：启用异地备份后，`backup_all.sh` 会把 `pg/`、`clickhouse/`（可选 `minio/`）打包为
  `data/backups/offsite/datahub_offsite_<ts>.tar.gz`（含 `.sha256` 与 `.manifest.json`），上传到 S3 兼容对象存储。
  在 `backend/.env` 配置 `OFFSITE_ENABLED=true` 及 `OFFSITE_S3_ENDPOINT/ACCESS_KEY/SECRET_KEY/BUCKET/PREFIX/KEEP_DAYS/SECURE` 即可；
  配置项见 `deploy/shared/.env.example`，远端保留天数默认 14 天（`OFFSITE_KEEP_DAYS`）。
- 高可用与容量（PG 主从切换演练、ClickHouse 副本、MinIO 分布式、Compose 生产档、压测报告）见
  [`../ha/README.md`](../ha/README.md) 与 `docs/reports/capacity-*.md`。

---

## 7. 可观测性、任务告警与安全基线（阶段 A）

### 7.1 Prometheus 指标（C-01）

- 本机抓取：`curl -s http://127.0.0.1:8610/metrics`（`/metrics` 与 `/api/v1/system/metrics` 同内容）。
- 经 Nginx 抓取：`https://<域名>/metrics`（伪静态已含 `location = /metrics`，宝塔面板需更新伪静态）。
- 访问控制：内网/回环 IP 直接放行；外部 IP 必须带 `METRICS_TOKEN`：
  `curl -H "Authorization: Bearer <token>" https://<域名>/metrics` 或 `?token=<token>`。
- 指标覆盖：HTTP 请求数/延迟直方图、同步任务数与运行状态、开放告警数、队列、PG/CH/MinIO 探活、进程内存/CPU/句柄、系统内存可用率、磁盘使用率、心跳年龄。
- 配置项：`METRICS_ENABLED=true`、`METRICS_TOKEN=`（留空则仅内网可访问）。

### 7.2 同步任务告警（C-02）

- 任务 `failed/partial` 触发通知并写入 `sync_alert`；恢复 `success` 后自动置 `resolved` 并发送恢复通知；同一故障在 `silence_min` 静默窗内只累计 `occurrences`，不重复推送。
- 通道优先级：`sync.alert.webhook_url`（接口配置）→ 环境变量 `SYNC_ALERT_WEBHOOK_URL` → 复用 `alert.channels`（按 `sync.alert.channels` 过滤，为空取全部）。
- 接口（需 `datahub:source:read/write`）：
  - `GET /api/v1/sync-alerts?job_key=&status=firing|resolved`
  - `GET/PUT /api/v1/sync-alerts/config`（`enabled`/`silence_min`/`webhook_url`/`channels`/`clear_webhook`）
  - `POST /api/v1/sync-alerts/test`（发送测试消息）
- 配置项：`SYNC_ALERT_ENABLED=true`、`SYNC_ALERT_SILENCE_MIN=30`、`SYNC_ALERT_WEBHOOK_URL=`。

### 7.3 安全基线（C-03）

- 登录失败锁定：同一账号 `LOGIN_MAX_FAILURES`（默认 5）次失败后锁定 `LOGIN_LOCK_MINUTES`（默认 10）分钟，返回 HTTP 423 `ACCOUNT_LOCKED`，记录表 `login_attempt`。
- 接口限流（按来源 IP 滑动窗口）：登录 30/min、市场 30/min、查询类 300/min、其余 600/min，超限返回 429 + `Retry-After`；健康检查与 `/metrics` 豁免。
- 密码策略：≥10 位且同时包含字母与数字（新建用户、改密、管理员重置均校验）。
- 配置项：`LOGIN_MAX_FAILURES`、`LOGIN_LOCK_MINUTES`、`RATE_LIMIT_ENABLED`、`RATE_LIMIT_*_PER_MIN`。

### 7.4 单元测试与 CI（C-04）

```bash
# 本机/CI 最小依赖（不含 dagster/dbt 重依赖）
pip install -r backend/requirements-test.txt
bash scripts/guard.sh
python scripts/check-migration-graph.py --core
pytest backend/tests -q
```

CI（`.github/workflows/guard.yml`）依次执行迁移图校验、guard G1~G7、pytest。
