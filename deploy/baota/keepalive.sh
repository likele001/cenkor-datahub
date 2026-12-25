#!/usr/bin/env bash
# 宝塔「计划任务 → Shell 脚本」每分钟执行（11 篇 2.7 方案 2）。
# 若已使用 systemd 方案 1（datahub-scheduler.service / datahub-worker.service / datahub-cdc-listener.service），无需启用本脚本。
# 注意：API 进程由宝塔「Python 项目」托管，禁止在脚本中 kill/nohup/setsid 手动拉起。
set -u

for unit in datahub-scheduler datahub-worker datahub-cdc-listener; do
  if ! systemctl is-active --quiet "$unit"; then
    systemctl start "$unit" || true
  fi
done
