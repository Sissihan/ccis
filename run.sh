#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
export CCIS_PORT="${CCIS_PORT:-8000}"
echo "置信铃盾 / CCIS"
echo "技术名：置信协同拦截系统"
echo "启动本地原型：http://127.0.0.1:${CCIS_PORT}"
exec python -u serve.py
