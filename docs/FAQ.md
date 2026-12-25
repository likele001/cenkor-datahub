# 常见故障速查（FAQ）

> 全部为本项目实际部署/交付中遇到的问题；处置命令以宝塔形态（`/www/wwwroot/datahub`、`www:www`、API 8610）为例，Docker/原生形态按同样思路替换路径与用户。
> 自检入口：`bash deploy/shared/post-deploy-check.sh --form baota --url http://<域名>`；明细：`GET /api/v1/health/deep`。

## A. 访问与反向代理

### 1. 页面能打开，但所有接口 404（登录也 404）
**首查**：站点伪静态是否含 `location ^~ /api/`。
**处置**：粘贴 `deploy/baota/rewrite.conf` → `nginx -t && nginx -s reload`；确认 API 在 `127.0.0.1:8610` 存活（`curl -s 127.0.0.1:8610/api/v1/health`）。对应 **CHK-10**。

### 2. 侧边栏少了扩展菜单、插件页白屏，控制台 `plugin.js` 返回 HTML
**首查**：`/.app-assets/` 是否被 SPA 的 `try_files ... /index.html` 兜底。
**处置**：补 `location ^~ /.app-assets/ { alias .../frontend/dist/.app-assets/; try_files $uri =404; }`（`^~` 不能丢）→ reload → 重新 `npm run build:plugins`。对应 **CHK-11**。
**验证**：`curl -sI http://<域名>/.app-assets/dashboard-studio/plugin.js | head -3` 应为 `200` 且 `Content-Type: application/javascript`。

### 3. 插件仍报 `SyntaxError` / `missing ) after argument list`，但文件看起来正常
**首查**：浏览器缓存（插件 URL 带 `?v=<扩展版本>`，版本不变则命中旧缓存）。
**处置**：`node --check plugin.js` 本地验证语法；修复后**提升扩展版本号**（`manifest.json` + `VERSION` + 插件首行）并重新部署，URL 变化即可绕过缓存。

### 4. `CHK-12` WebSocket 升级失败，大屏数据不刷新
**首查**：`/api/ws` 是否转发 `Upgrade` / `Connection` 头。
**处置**：补 `proxy_http_version 1.1; proxy_set_header Upgrade $http_upgrade; proxy_set_header Connection "upgrade";` → reload。
**验证**：`python3 scripts/ws_probe.py ws://<域名>/api/ws`。

### 5. 刷新子路由（如 `/ext/dashboard-studio/studio`）变 404
**首查**：`location /` 是否 `try_files $uri $uri/ /index.html`。缺这行只影响前端路由，接口仍正常。

## B. 启动与依赖

### 6. 启动成功但连不上 PostgreSQL
**首查**：`backend/.env` 的属主/权限。宝塔下必须是 `www:www` 且 `600`。
**处置**：`chown www:www backend/.env && chmod 600 backend/.env` → 面板重启项目。
**注意**：`.env` 权限不对时进程不会报"读不到配置"，表现为默认值连库失败。

### 7. 宝塔「Python 项目」重启后卡住 / 端口占用
**处置**：面板「重启」→ 若仍卡住，查 `ss -lntp | grep 8610`，清理残留进程后**等宝塔自愈**（约 2 分钟）。
**禁止**：`nohup`/`setsid`/手动 `kill -9` 起停，会破坏宝塔守护导致后续无法自愈。

### 8. 前端构建报 `EACCES`（`node_modules/.vite-temp`、`dist`）
**处置**：`chown -R www:www frontend` 后**用 `sudo -u www npm run build`**，构建完再 `chown -R www:www dist`。

### 9. `sudo -u www git pull` 报 `insufficient permission` / `dubious ownership`
**处置**：`chown -R www:www .git`；必要时 `git config --global --add safe.directory /www/wwwroot/datahub`。

## C. 迁移与扩展

### 10. 启用扩展报 `Can't locate revision identified by '<其他扩展 revision>'`
**原因**：该扩展的首条迁移 `down_revision` 指向了**另一个扩展**的 revision，只装 A 不装 B 就断链（仅 v0.1.0 之前把扩展串在核心链上的老包会这样）。
**处置**：换成新包重装后 `enable`——新规范下每个扩展的首条迁移只锚定**核心 head**，扩展间先后关系写在 `manifest.json` 的 `dependencies` 里，不再进迁移链。
**禁止**：手工改 `down_revision` 或删 `alembic_version*` 记录。

### 11. 扩展状态一直是 `failed`，重启也不恢复
**原因**：`failed` 状态不会自动重试（避免启动抖动）。
**处置**：修好代码/依赖后显式调用
```bash
curl -sS -X POST http://127.0.0.1:8610/api/v1/extensions/<key>/enable -H "Authorization: Bearer $TOKEN"
```
查看失败原因：`GET /api/v1/extensions` 的 `fail_reason`，或 API 日志 `[extension]` 前缀。

### 12. 磁盘上有扩展目录，但列表里是 `installed` 未启用
**说明**：磁盘发现只登记为 `installed`，必须显式 `enable`；启用时才执行扩展迁移与 `on_startup`。

### 13. 扩展已启用但菜单不出现
**首查**：① `dist/.app-assets/<key>/plugin.js` 是否存在（`npm run build:plugins`）；② 当前用户是否有该菜单权限码；③ 浏览器控制台插件加载错误。
**处置**：`npm run check:assets -- --url http://<域名>` 定位是资源缺失还是权限问题。

## D. 指标、权限与看板

### 14. 指标查询返回 403 `SCOPE_DIMENSION_MISSING`（"缺少车间维度"）
**原因**：用户被配置了行级范围（如 `workshop=1`），但该指标维度里没有 `workshop`，无法下推。
**处置**：给指标补 `workshop` 维度，或调整/清空该用户的 `user_dimension_scope`（`PUT /api/v1/permissions/scopes/{user_id}`）。
**注意**：严格模式（未配置任何范围）会编译 `1=0` 返回空结果，这是设计行为，不是故障。

### 15. 改了指标口径，历史看板/报表数据也跟着变
**原因**：看板组件或数据集未钉版，跟随"当前发布版"。
**处置**：`layout_json.components[].data.metric_version` 钉版；数据集用 `PUT /api/v1/datasets/{key}/pins`（`pinned_reason` 必填）。变更前用 `GET /api/v1/lineage/metric/{key}?direction=down` 看待受影响看板。

### 16. 指标已重新发布，但查询结果还是旧数据
**原因**：普通配置下发布即失效缓存；若走了 ADS 物化或外部缓存，需要刷新。
**处置**：看板 `POST /dashboards/{key}/render` 传 `refresh_cache=true`；数据集 `POST /api/v1/datasets/{key}/refresh`；检查 `CACHE_TTL_SECONDS`。

### 17. ADS 物化查询与即席查询结果不一致
**原因**：ADS 表按指标**完整维度**存储，查子维度需在 ADS 上聚合；`ratio/count_distinct` 类不支持聚合时回退即席。
**处置**：确认维度覆盖完整，或对比时按排序后逐行比较（inline 与 ADS 行序不同）。

### 18. 看板发布报 422 `VALIDATION_FAILED`
**首查** `errors` 明细：常见为 ① 组件引用了未发布/不存在的指标；② 钉的 `metric_version` 是 `draft`；③ 组件超出 12 栅格或 id 重复；④ `layout_json` 里出现禁止键（`sql`/`connection`）。
**处置**：先发布指标再发布看板；修正布局后重试。

### 19. 预警规则不推送
**首查**：① `app_setting.alert.channels` 是否配置对应通道 URL（未配置时创建规则会 422）；② `silence_min` 静默期内不重复推送；③ 规则 `enabled=false`；④ 评估是否在跑（Dagster `alert_eval` 或手动 `POST /api/v1/alerts/evaluate`）。
**验证**：`GET /api/v1/alerts` 看 `last_fired_at` / `silenced`；`audit_log` 里查 `action='alert.fired'`。

### 20. 调度没有执行新的 asset / job
**原因**：Dagster 在 scheduler 进程内加载 `definitions.py`，只重启 API 无效。
**处置**：`systemctl restart datahub-scheduler`（Docker：`docker compose restart scheduler`）。

### 21. 质量规则 error 级失败后 ADS 不刷新
**说明**：设计行为——`quality_check` error 失败会阻断 `ads_refresh`。
**处置**：修数据或调整规则级别；确认后重跑调度（`POST /api/v1/quality/rules/{key}/run` 单独验证）。

### 22. 资产目录搜中文没结果
**首查**：`tsvector` 命中不足会回退 `ILIKE`；若仍无结果，检查是否配置了别名。
**处置**：`PUT /api/v1/catalog/metric/{key}` 补 `business_desc`/`tags`；或在 `app_setting.catalog.aliases` 配中文别名后重建目录。

## E. 版本与自检

### 23. `CHK-15` 版本不一致
**原因**：前端 `dist/VERSION` 与仓库 `VERSION` 不同（升级后忘重建前端）。
**处置**：`sudo -u www npm run build`（会同时写 `dist/VERSION` 与 `dist/build-info.json`）→ `chown -R www:www dist`。
**验证**：前端「关于」页（`/about`）应显示「CHK-15 版本一致」。

### 24. `CHK-13/14` 心跳缺失
**处置**：`systemctl status datahub-scheduler datahub-worker`；宝塔无 systemd 时检查计划任务 `keepalive.sh` 是否每分钟执行。
**验证**：`psql -c "select key, value_json->>'ts' from app_setting where key like 'heartbeat:%'"`。

### 25. `CHK-16` 时区不一致
**处置**：`TZ=Asia/Shanghai` 写入 `.env` 并重启进程；PG `ALTER SYSTEM SET timezone='Asia/Shanghai'` 后 `reload`；CH 确认 `timezone()` 返回 `Asia/Shanghai`。

### 26. `CHK-08` 磁盘水位告警
**处置**：清理 `data/logs` 旧日志、ClickHouse 过期分区（TTL 已配 12 个月）、`dbt/target` 与 `dist-release` 旧包。

### 27. `CHK-03` 报 multiple heads，或某扩展版本表不存在
**原因**：核心与每个带迁移的扩展各自一条链、各写一张版本表（`alembic_version`、`alembic_version_<key>`），每条链内部只允许一个 head。报 multiple heads = **某一条链自己分叉**；报表不存在 = 该扩展的版本表还没建（从"共用 `alembic_version`"的历史库升级上来会遇到）。
**处置**：
```bash
cd backend && sudo -u www $PY -m alembic -c migration/alembic.ini heads   # 核心链分叉来源
sudo -u www $PY ../scripts/check-migration-graph.py --list                # 逐条链看 revision 与 head
sudo -u www $PY ../scripts/stamp_migration_split.py --dry-run             # 扩展版本表缺失：先演练
sudo -u www $PY ../scripts/stamp_migration_split.py                       # 再执行（幂等，只动 alembic_version*）
```
**禁止**：把扩展迁移挂回核心链，或让两个扩展共用一张版本表——核心下次新增迁移时会立刻炸成双 head。

## F. 本地验证环境（WSL / 开发机）

### 28. WSL 重启后 `CHK-10/11/12` 全部失败，报 `Name or service not known`
**原因**：`PUBLIC_BASE_URL` 指向 `http://datahub.local`，而 WSL 的 `/etc/hosts` 在重启后被重新生成，域名解析丢失。
**处置**：
```bash
grep -q 'datahub.local' /etc/hosts || echo '127.0.0.1 datahub.local' >> /etc/hosts
```
长期方案：`/etc/wsl.conf` 写 `[network] generateHosts=false` 并自行维护 hosts；或临时用 `--url http://localhost` 跑自检（`PUBLIC_BASE_URL` 仍会影响 CHK-10/11/12 的目标地址）。

### 29. 宿主机 PowerShell 报 `OutOfMemoryException` / `paging file is too small`
**原因**：WSL 内 PG + ClickHouse + MinIO + Dagster + API 常驻，Windows 提交内存不足（不是 DataHub 故障）。
**处置**：`wsl.exe --terminate Ubuntu` 释放后重新拉起；或调大 Windows 虚拟内存；生产环境按 11 篇第 2 节给足内存（单机建议 ≥ 8G）。

## G. Docker 形态

### 30. `minio/minio` 拉取报 `not found`（含 RELEASE 标签）；官网二进制 `dl.min.io` 返回 410
**原因**：Docker Hub 上的 `minio/minio` 已全线下架（`latest` 与历史 `RELEASE.*` 标签都不存在），不是标签写错。`quay.io/minio/minio` 是官方新源，但受限网络下常因 token 服务不可达返回 `401 Unauthorized`；官网二进制下载 `https://dl.min.io/server/minio/release/linux-amd64/minio` 在多数网络也已返回 `410 Gone`。
**处置**：
- Docker 形态：compose 默认已改用社区同源重建镜像 `pgsty/minio:latest`（命令 `server /data --console-address :9021` 与端口完全兼容）；有内网镜像站/官方源时用 `MINIO_IMAGE=minio/minio:RELEASE.xxx` 或 `MINIO_IMAGE=quay.io/minio/minio:RELEASE.xxx` 覆盖。
- 宝塔/原生形态（**LightMES/bgserver 同款**）：用宿主机二进制 `/usr/local/bin/minio` + systemd `minio.service`（User=www、数据目录、`Restart=always`、`LimitNOFILE=65536`），二进制从已有机器 `scp bgserver:/usr/local/bin/minio` 或从 `pgsty/minio` 镜像 `docker cp` 提取，详见 `docs/DEPLOY-GUIDE.md` 2.2.2。

### 31. 镜像拉取 `connection refused` / 层下载停止在 0 字节/秒
**原因**：`registry-1.docker.io` 域名被 DNS 污染时解析结果会落在无关网段（实测出现 `108.160.x.x`、`2a03:2880:...:face:b00c`），表现是网页能开、`docker pull` 连接被拒；换镜像站后大镜像可能被限速到 0 字节/秒（`Pull complete` 后长时间无进展）。
**处置**：
1. 先确认污染：`getent hosts registry-1.docker.io` 与 `curl -sI https://registry-1.docker.io/v2/`；
2. 换镜像站：`/etc/docker/daemon.json` 的 `registry-mirrors`（实测 `https://docker.m.daocloud.io`、`https://docker.1ms.run` 对中小镜像可用）；
3. 大镜像卡住时用 `deploy/docker/preload-images.sh` 逐个小镜像拉取，或在有网机器 `docker save` 后离线 `docker load`；
4. 企业代理环境可在 `/etc/systemd/system/docker.service.d/http-proxy.conf` 给 dockerd 配代理。

### 32. Docker 形态与宝塔/原生形态同机部署端口冲突**原因**：默认映射 `80/8610/8611/8123/9110/9020/9021`，与宝塔形态一致。
**处置**：用 `deploy/docker/.env.docker` 覆盖（`HTTP_PORT=18080`、`API_PORT=18610`、`CH_HTTP_PORT=18123`、`MINIO_PORT=19020` 等），并同步 `PUBLIC_BASE_URL=http://host.docker.internal:18080`；自检 `--url http://127.0.0.1:18080`。
**注意**：`DOCKER_DATA_DIR` 不要指向 `/mnt/c` 等 9p 挂载，PG 会因权限/锁语义失败，建议 `/opt/datahub-docker/data`。

### 33. `docker build` 卡在 `dbt-core-experimental-parser ... read operation timed out`
**现象**：
```
RuntimeError: failed to download https://github.com/dbt-labs/dbt/releases/download/v2.0.15/
dbt_core_experimental_parser-2.0.15-py3-none-manylinux_2_28_x86_64.whl: The read operation timed out
error: metadata-generation-failed
```
**原因**：`dbt-core 1.12+` 强依赖 `dbt-core-experimental-parser`，该包在 PyPI 只发布 sdist，其 `build_wheel` 会去 **GitHub Releases** 下载预编译 wheel；GitHub 不可达的环境必然失败（与 pip 镜像源无关）。
**处置**：`backend/requirements.txt` 已把上限锁到 `dbt-core>=1.9,<1.12`；确需 1.12+ 时，先在内网把该 wheel 下好并用 `PIP_FIND_LINKS=/opt/wheels` 指向本地目录。

### 34. 容器内 `apt-get` 报 `Temporary failure resolving 'deb.debian.org'`
**原因**：容器沿用 WSL/host 的 `resolv.conf`（如 `10.255.255.254`），该 DNS 解析 Debian 源失败，导致 `apt-get install curl tzdata` 报 `Unable to locate package curl`。
**处置**：给 dockerd 配 DNS 后重启：`/etc/docker/daemon.json` 增加 `"dns": ["223.5.5.5","119.29.29.29"]` → `systemctl restart docker`；验证 `docker run --rm python:3.12-slim getent hosts deb.debian.org`。

### 35. 前端镜像 `docker build` 退出 1，日志只有 `[version] 缺少 VERSION 文件：/app/VERSION`
**原因**：`frontend/scripts/write-version.mjs` 与 `build-plugins.mjs` 都以「前端目录的上一级」为仓库根，而 `nginx.Dockerfile` 构建阶段只把 `frontend/` 拷进 `/app/frontend`，容器里没有 `/app/VERSION`；同理没有 `backend/extensions/*/frontend/plugin.js` 时 `build:plugins` 只会产出 `core`，启用扩展后 **CHK-11** 报 `plugin.js 404`。
**处置**：`deploy/docker/nginx.Dockerfile` 已在 `npm run build` 前补 `COPY VERSION /app/VERSION` 与 `COPY backend/extensions /app/backend/extensions`；企业版扩展需先把扩展目录放进 `backend/extensions/` 再 `docker compose build frontend`。
**验证**：`docker exec datahub-frontend head -1 /usr/share/nginx/html/.app-assets/<key>/plugin.js` 应为 `// plugin:<key>@<version>`。

### 36. Docker 形态 `CHK-10/11/12` 报 `URLError: <urlopen error timed out>`
**原因**：`PUBLIC_BASE_URL` 配成 `http://host.docker.internal:<HTTP_PORT>`，但 WSL2 下容器访问宿主机**已发布端口**会被拦（容器内 `curl` 同样超时），而宿主与容器都以为是网络问题。
**处置**：Docker 形态改成走 compose 网络里的前端服务名 `PUBLIC_BASE_URL=http://frontend`（`.env.docker` 默认值），`docker compose up -d api` 生效；若宿主端口确可被容器访问，再改回 `host.docker.internal`。
**判据**：`docker exec datahub-api curl -s -o /dev/null -w '%{http_code}' http://frontend/api/v1/health` 返回 `200`。

### 37. Docker 形态 `CHK-07` 报 `指标不存在：output_qty`
**现象**：`docker logs datahub-api` 里有 `[metric-engine] 基线指标导入跳过：口径校验失败：source.table 不存在：dws_production_output_daily`；`metric` 表为空。
**原因**：`metric-engine` 的基线指标口径指向 dbt 产出的 `datahub_dws` 表，空库直接启用扩展会跳过导入（扩展状态仍是 `enabled`，不报错）。
**处置**：先跑演示数据链路（造数 → ODS 同步 → `dbt run`，命令见 `docs/DEPLOYMENT.md` 第 3 节），再 `docker compose restart api`；启动日志出现 `已导入基线指标 output_qty` 即恢复。
**说明**：生产环境应跑真实同步 + dbt，而不是演示数据；只要 `datahub_dws` 表存在且口径校验通过，指标种子会幂等导入。

### 38. 生产环境 API 起不来，日志报 `APP_SECRET_KEY 不安全：…；APP_ENV=prod 下拒绝启动`
**原因**：`APP_ENV=prod` 时启动自检拒绝弱 `APP_SECRET_KEY`——为空、仍是 `.env.example` 的占位值、或短于 48 位都会拦。目的是防止带着示例密钥签发 JWT，导致任何人都能伪造管理员 token。
**处置**：
```bash
SECRET=$(python3 -c 'import secrets; print(secrets.token_urlsafe(48))')
cd /www/wwwroot/datahub
sudo -u www sed -i "s#^APP_SECRET_KEY=.*#APP_SECRET_KEY=${SECRET}#" backend/.env
# 宝塔面板重启 Python 项目 datahub；systemd 形态另需 systemctl restart datahub-worker datahub-cdc-listener
```
**注意**：换密钥后所有已签发 JWT 立即失效，全部用户需重新登录。`deploy/native/install.sh` 与宝塔安装步骤已改为首次部署自动生成，新装无需手工处理。
**判据**：`curl -s 127.0.0.1:8610/api/v1/health` 返回 200，`CHK-02` 为 True。

