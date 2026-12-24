# 升级与回滚手册

> 对应设计：[11-三形态部署与自检清单.md](../datahub-design/11-三形态部署与自检清单.md) 第 6 节
> 原则：**先加列/后删列**的两次发布；迁移可回滚；每次发布后必须 16/16 PASS 才算交付。
> 版本来源：仓库根 `VERSION`（API 与前端 `dist/VERSION` 必须一致，CHK-15）。

## 1. 升级决策矩阵

| 改动内容 | 必须重启 | 是否需迁移 | 命令要点 |
|---|---|---|---|
| 后端 API 代码 | `datahub-api`（宝塔：面板重启） | 视情况 | 覆盖代码 → 重启 → 自检 |
| 调度定义（Dagster asset/job） | `datahub-scheduler` | 否 | **仅重启 API 不会加载新 job** |
| worker 逻辑 | `datahub-worker` | 否 | 重启即生效 |
| dbt 模型 | 不需重启 | 否 | 下次调度生效；建议手动 `dbt build` |
| 核心表变更 | 全部 | 是（核心 head 先行） | 迁移期间停调度，防并发写 |
| 闭源扩展升级 | 不需重启（热启用） | 是（扩展迁移） | 先 `disable` → 覆盖 → `enable`（迁移随 enable 执行） |
| `.env` 变更 | 相关进程 | 否 | 改 `APP_SECRET_KEY` = 全量凭据失效，见第 5 节 |
| 前端 | 不需重启 | 否 | `npm run build && build:plugins`，`chown -R www:www dist` |
| Nginx 配置 | `nginx -s reload` | 否 | 改完必须 `nginx -t` |
| 指标口径（DSL） | 不需重启 | 否 | 走 `/metrics/{key}` 草稿 → `publish`，见第 6 节 |

## 2. 发布前检查单

```bash
cd /www/wwwroot/datahub
cat VERSION                                     # 目标版本
git log --oneline -3                            # 待发布提交
bash scripts/guard.sh                           # 双仓边界门禁
bash scripts/delivery_check.sh                  # 交付物静态校验
bash deploy/shared/post-deploy-check.sh --form baota --url http://<域名>   # 升级前基线必须 16/16
pg_dump -Fc -U datahub datahub -f /www/backup/datahub-$(date +%F-%H%M).dump   # 有表结构变更时必做
```

记录基线：`表结构 head`、`扩展 loaded 数`、`VERSION`、自检结果。基线不通过就不要升级。

## 3. 标准升级步骤

### 3.1 宝塔

```bash
export ROOT=/www/wwwroot/datahub
export PY=/www/server/pyporject_evn/datahub/bin/python3

cd "$ROOT"
sudo -u www git pull
sudo -u www "$PY" -m pip install -r backend/requirements.txt

# 有核心表变更时先停调度与 worker，避免迁移期并发写
sudo systemctl stop datahub-scheduler datahub-worker
(cd backend && sudo -u www "$PY" -m alembic -c migration/alembic.ini upgrade head)
sudo systemctl start datahub-scheduler datahub-worker

# 面板「Python 项目 → datahub → 重启」，等待自愈（约 2 分钟，禁止手动 kill）

cd "$ROOT/frontend"
sudo -u www npm ci
sudo -u www npm run build && sudo -u www npm run build:plugins
sudo -u www npm run check:assets -- --url http://<域名>
sudo chown -R www:www dist

bash "$ROOT/deploy/shared/post-deploy-check.sh" --form baota --url http://<域名>
```

### 3.2 Docker

```bash
docker compose -f deploy/docker/docker-compose.yml --env-file backend/.env build
docker compose -f deploy/docker/docker-compose.yml --env-file backend/.env up -d
docker compose -f deploy/docker/docker-compose.yml exec api alembic -c migration/alembic.ini upgrade head
bash deploy/shared/post-deploy-check.sh --form docker --url http://127.0.0.1
```

### 3.3 原生 systemd

```bash
sudo bash deploy/native/install.sh --data-dir /opt/datahub   # 幂等：同步代码 + 依赖 + unit + 迁移
sudo systemctl restart datahub-api datahub-scheduler datahub-worker
cd /opt/datahub/app/frontend && sudo -u datahub npm ci && sudo -u datahub npm run build && sudo -u datahub npm run build:plugins
bash /opt/datahub/app/deploy/shared/post-deploy-check.sh --form native --url http://127.0.0.1
```

## 4. 回滚

### 4.1 代码回滚（最常见）

```bash
cd /www/wwwroot/datahub
git tag -l 'v*' | tail -5
sudo -u www git checkout <上个版本 tag>          # 或 git revert <commit>
sudo -u www "$PY" -m pip install -r backend/requirements.txt
# 面板重启 API；重启调度与 worker
bash deploy/shared/post-deploy-check.sh --form baota --url http://<域名>
```

### 4.2 迁移回滚

```bash
# 先确认目标 revision（只回退本次引入的迁移）
(cd backend && sudo -u www "$PY" -m alembic -c migration/alembic.ini current)
(cd backend && sudo -u www "$PY" -m alembic -c migration/alembic.ini downgrade -1)
```

- 仅当迁移脚本实现了 `downgrade()` 才可回退；破坏性变更（删列/删表）必须先备份。
- 扩展迁移的回退：`disable` 扩展 → 覆盖回旧版本目录 → 再次 `enable`（宿主按扩展 head 升级）。若需降级扩展自身表结构，需手工执行旧版本 `downgrade`，因此**扩展发布同样遵守「先加列/后删列」**。

### 4.3 扩展回滚

```bash
TOKEN=...   # admin token
curl -sS -X POST "http://127.0.0.1:8610/api/v1/extensions/<key>/disable" -H "Authorization: Bearer $TOKEN"
sudo rm -rf /www/wwwroot/datahub/backend/extensions/<key>
sudo cp -r /www/backup/extensions/<key>-<old> /www/wwwroot/datahub/backend/extensions/<key>
sudo chown -R www:www /www/wwwroot/datahub/backend/extensions
curl -sS -X POST "http://127.0.0.1:8610/api/v1/extensions/<key>/enable" -H "Authorization: Bearer $TOKEN"
```

若旧代码已无对应 revision，`enable` 会报 `Can't locate revision identified by ...`：此时不要把旧扩展直接启用，应按第 6 节处理迁移链。

### 4.4 数据回滚

```bash
# PG 元数据库（表结构或配置被写坏）
pg_restore -U datahub -d datahub -c /www/backup/datahub-<时间>.dump

# ClickHouse 分层数据：按分区重跑即可（ReplacingMergeTree 幂等）
dbt build --select <model>            # 或 dagster materialize
```

前端为静态产物，回滚 = 用旧 `dist` 覆盖后 `chown -R www:www dist`，不需要重启。

### 4.5 回滚验收

回滚后必须重跑：`post-deploy-check.sh`（16/16）、`scripts/smoke.py`（基础）、以及受影响域的冒烟（`smoke_metrics.py` / `smoke_datasets.py` / `smoke_quality.py` / `smoke_m2_authz_catalog.py` / `smoke_m3.py`）。

## 5. `.env` 与密钥

- `APP_SECRET_KEY` 是 JWT 与数据源凭据（HKDF + AES-256-GCM）的派生源。**换值会导致全部已存凭据解密失败**，数据源需要重新录入密码。
- 必须轮换时：先在旧密钥下用接口重写凭据 → 备份 `backend/.env` → 换 key → 重启 → 校验数据源连接与 `CHK-07`。
- 其余 key 可热改，改后重启对应进程即可。

## 6. 指标与看板口径变更（非代码发布）

1. 指标改口径：`PUT /api/v1/metrics/{key}`（草稿）→ `POST /preview` 校验 → `POST /publish`（旧版自动 `deprecated`，缓存失效）。
2. 看板组件钉版：`layout_json.components[].data.metric_version` 固定口径；发布时校验指标已发布且版本非 draft，否则 422。
3. 数据集钉版：`PUT /api/v1/datasets/{key}/pins`（`pinned_reason` 必填），返回受影响看板/数据集/指标清单。
4. 影响分析：`GET /api/v1/lineage/metric/{key}?direction=down&depth=4` 查看 `impacted_dashboards`。

> 原则：对外看板一律钉版；改口径走新版本 + 影响范围确认，避免历史报表被"追溯修改"。

## 7. 演练记录

演练脚本：[`scripts/rehearse_upgrade_rollback.sh`](../scripts/rehearse_upgrade_rollback.sh)

```bash
bash scripts/rehearse_upgrade_rollback.sh \
  --root /www/wwwroot/datahub \
  --url http://127.0.0.1:8610 \
  --restart-cmd "<重启 API 的命令>"
```

脚本动作（全部可逆，退出时自动恢复基线）：

| 步骤 | 内容 | 断言 |
|---|---|---|
| 0 | 采集基线 | 16/16 PASS，否则拒绝演练 |
| 1-2 | 前端插件产物版本热升级 | 首行版本变更；升级后 16/16 |
| 3 | 回滚插件产物 | 还原原文件；自检 16/16 |
| 4 | `VERSION` 升级（patch +1） | CHK-15 三方一致；16/16 |
| 5 | `VERSION` 回滚 | 恢复基线版本；16/16 |
| 6 | 功能抽检 | 扩展 enabled/loaded、指标查询、看板列表可用 |

演练结果（宝塔形态 / WSL bgserver，2026-12-22）：

| 步骤 | 结果 | 备注 |
|---|---|---|
| 基线自检 | PASS 16/16 | head=20261222_1600_dashboard_studio，loaded=4，VERSION=0.1.0 |
| 插件热升级 | PASS 16/16 | `plugin.js` 首行切到 `0.1.0-hot1`；纯静态资源，无需重启即生效 |
| 插件回滚 | PASS 16/16 | 恢复原产物（首行 `// plugin:dashboard-studio@1.0.1`） |
| `VERSION` 升级 → 0.1.1 | PASS 16/16 | CHK-15 通过（仓库 / API / dist 三者同源同值） |
| `VERSION` 回滚 → 0.1.0 | PASS 16/16 | 自检 16/16 |
| 回滚后功能抽检 | PASS | 4 个扩展 enabled+loaded；`output_qty` 查询返回数据（metric_version=1）；看板列表 2 条 |

实测命令：

```bash
bash scripts/rehearse_upgrade_rollback.sh \
  --root /www/wwwroot/datahub \
  --url http://datahub.local \
  --restart-cmd '/www/server/panel/pyenv/bin/python3 /path/to/restart_api.py' \
  --sleep 20
# [演练结果] RESULT: PASS  基线版本=0.1.0  形态=baota
```

> 说明：本次未演练「核心表结构 downgrade」，因其需要独立备份窗口；执行方式见 4.2，发布纪律见第 2 节（先备份再迁移）。

演练结果（宝塔形态 / vm43，2026-12-24，发布 0.2.0）：

| 步骤 | 结果 | 备注 |
|---|---|---|
| 基线自检 | PASS 16/16 | head=`20261223_1300_notify_channel`，loaded=4，VERSION=0.2.0 |
| 插件热升级 | PASS 16/16 | `plugin.js` 首行切到 `0.2.0-hot1`；纯静态资源 |
| 插件回滚 | PASS 16/16 | 恢复原产物（首行 `// plugin:dashboard-studio@1.0.2`） |
| `VERSION` 升级 → 0.2.1 | PASS 16/16 | 重启 API 后 CHK-15 通过（仓库 / API / dist 三者同源同值） |
| `VERSION` 回滚 → 0.2.0 | PASS 16/16 | 自检 16/16 |
| 回滚后功能抽检 | PASS | 4 个扩展 enabled+loaded（dashboard-studio 1.0.2 / governance 1.0.1 / manufacturing-metrics 1.0.1 / metric-engine 1.0.1）；`output_qty` 行数 3（metric_version=1）；看板列表可用 |

实测命令：

```bash
bash scripts/rehearse_upgrade_rollback.sh \
  --root /www/wwwroot/datahub \
  --url https://datahub.023ent.net \
  --restart-cmd 'bash /tmp/restart_only.sh' \
  --sleep 6
# [演练结果] RESULT: PASS  基线版本=0.2.0  形态=baota
```
