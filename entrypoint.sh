#!/bin/sh
# 一个镜像，两个入口。生产部署是两个容器（见 docker-compose.yml）。
set -eu

case "${1:-api}" in
  api)
    shift
    exec uvicorn evalkit.api:create_app --factory --host 0.0.0.0 --port "${PORT:-8000}" "$@"
    ;;
  opencode-serve)
    shift
    exec opencode serve --hostname 127.0.0.1 --port "${OPENCODE_PORT:-4096}" "$@"
    ;;
  *)
    exec "$@"
    ;;
esac
