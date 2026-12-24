# Cenkor DataHub 前端镜像（构建上下文为仓库根目录）
FROM node:22-alpine AS build

WORKDIR /app/frontend
COPY frontend/package*.json ./
RUN npm ci
COPY frontend ./
# build-plugins.mjs 会从 backend/extensions/<key>/frontend/plugin.js 收集扩展插件，
# 镜像里必须带上（仓库内置的插件前端资源；企业版扩展按其安装方式同样落在该目录）
COPY backend/extensions /app/backend/extensions
# 构建脚本以「仓库根」定位 VERSION（frontend/scripts/*.mjs 里 repoRoot = frontend/..），
# 镜像内必须把仓库根 VERSION 放到 /app/VERSION，否则 CHK-15 的版本写入会直接退出 1。
COPY VERSION /app/VERSION
RUN npm run build && npm run build:plugins

FROM nginx:1.27-alpine

ENV TZ=Asia/Shanghai
RUN rm -f /etc/nginx/conf.d/default.conf
COPY deploy/docker/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/frontend/dist /usr/share/nginx/html

EXPOSE 80
