# 版本与发布流程（C-14）

> 版本唯一来源：仓库根 `VERSION`（语义化版本 `MAJOR.MINOR.PATCH`）。
> API、前端 `dist/VERSION`、`frontend/package.json` 必须与根 `VERSION` 一致（CHK-15）。

## 1. 语义化版本规则

| 版本位 | 何时递增 | 示例 |
|---|---|---|
| MAJOR | 不兼容的 API / 迁移链 / 扩展契约变更 | 0.x → 1.0.0 |
| MINOR | 向后兼容的新功能、新迁移、新连接器、新页面 | 0.1.0 → 0.2.0 |
| PATCH | 向后兼容的缺陷修复、文档与配置修正 | 0.2.0 → 0.2.1 |

预发布版本使用 `X.Y.Z-rc.N`（仅用于演练，不进入正式交付包命名）。

## 2. 分支与标签策略

| 引用 | 用途 | 规则 |
|---|---|---|
| `main` | 稳定可发布分支 | 仅通过 PR 合入；合入前必须 `guard.sh` + `pytest` + 迁移图校验通过 |
| `feature/*` | 功能/修复开发 | 从 `main` 切出；完成后 PR 回 `main` |
| `release/x.y` | 发布稳定化（可选） | 从 `main` 切出；只接收缺陷修复与 CHANGELOG/版本号更新，修复需同步回 `main` |
| `hotfix/x.y.z` | 线上紧急修复 | 从对应 tag 切出，修复后打新 PATCH tag |
| `vX.Y.Z`（tag） | 正式发布 | 轻量 tag（与 cenkor-admin 一致），指向提交信息为 `release: vX.Y.Z` 的提交，且 CHANGELOG 已含 `## [X.Y.Z]`、`make_release.sh` 产物已生成并校验 |

发布顺序：`bash scripts/release.sh <版本> --notes "..."`（同步 `VERSION`、`frontend/package.json`、`CHANGELOG.md`）→ 构建前端 → 运行校验 → `make_release.sh` → 提交 `release: vX.Y.Z` 并打轻量 tag → 推送 tag 触发 `.github/workflows/release.yml`，自动创建 GitHub Release 并上传交付包附件。

## 3. 发布前检查单

```bash
cd /www/wwwroot/datahub
# 1) 版本与 CHANGELOG（release.sh 会自动同步 VERSION / frontend/package.json / CHANGELOG）
bash scripts/release.sh check
cat VERSION
grep -n "^## \[$(tr -d '\r\n' < VERSION)\]" CHANGELOG.md

# 2) 构建前端并保证 dist/VERSION 一致
cd frontend && npm ci && npm run build && npm run build:plugins && cd ..

# 3) 门禁与测试
bash scripts/guard.sh
python3 scripts/check-migration-graph.py --core
pytest backend/tests -q
bash deploy/shared/post-deploy-check.sh --form baota --url https://<域名>   # 16/16

# 4) 生成交付包与校验和
bash scripts/make_release.sh
# 输出：dist-release/v<version>/
#   cenkor-datahub-<version>-{src,baota,docker,native}.tar.gz
#   SHA256SUMS  RELEASE.json  RELEASE-TAG  CHANGELOG.md  RELEASE.md  RELEASE-NOTES.md

# 5) 提交并打发布 tag（轻量 tag；与 cenkor-admin 一致）
git add -A && git commit -m "release: v$(tr -d '\r\n' < VERSION)"
bash scripts/release_tag.sh
# 推送：git push --follow-tags（或 git push origin v<version>）
```

## 4. 交付包内容与校验

| 文件 | 说明 |
|---|---|
| `cenkor-datahub-<ver>-src.tar.gz` | 完整源码（不含 node_modules / dist / data / dist-release） |
| `cenkor-datahub-<ver>-baota.tar.gz` | 宝塔形态：deploy/baota + shared + ha + scripts + docs + 已构建 dist |
| `cenkor-datahub-<ver>-docker.tar.gz` | Docker 形态：compose/Dockerfile/nginx + shared + ha + helm + docs |
| `cenkor-datahub-<ver>-native.tar.gz` | 原生形态：install.sh + units + nginx + shared + ha + scripts |
| `SHA256SUMS` | 所有 tar.gz 的 sha256（`sha256sum -c SHA256SUMS`） |
| `RELEASE.json` | 版本、tag、构建时间、源码 commit、CHANGELOG sha256、各产物 sha256/大小 |
| `RELEASE-TAG` | 发布标签 `v<version>`（离线交付目录；git 仓库以轻量 tag 为准） |
| `CHANGELOG.md` | 本版本及历史变更 |

校验命令：

```bash
cd dist-release/v0.2.0
sha256sum -c SHA256SUMS
python3 -c "import json;d=json.load(open('RELEASE.json'));print(d['tag'], [a['name'] for a in d['artifacts']])"
```

## 5. CI 发布工作流

`.github/workflows/release.yml` 在推送 `v*` tag 时触发，也支持在 Actions 里选择 tag 手动 `workflow_dispatch` 重发（与 cenkor-admin 一致）：

1. 校验在 tag 上运行、tag 与 `VERSION` 一致、CHANGELOG 含对应版本条目；
2. 安装测试依赖并运行迁移图校验、`guard.sh`、`pytest`；
3. 构建前端（`npm ci && npm run build && npm run build:plugins`）；
4. 执行 `make_release.sh` 并 `sha256sum -c SHA256SUMS`；
5. 上传 `dist-release/v<version>/` 作为 workflow artifact；
6. 用 `softprops/action-gh-release` 创建 GitHub Release（名称 `vX.Y.Z`，正文取自 CHANGELOG 对应版本条目 + 交付说明），并把 `dist-release/v<version>/` 全部产物作为附件上传。

## 6. 升级与回滚

发布后部署与回滚步骤见 [`UPGRADE-ROLLBACK.md`](UPGRADE-ROLLBACK.md)；每次发布必须执行升级/回滚演练并记录在
`UPGRADE-ROLLBACK.md` 第 7 节，确保 `scripts/rehearse_upgrade_rollback.sh` 结果为 `RESULT: PASS`。
