#!/bin/bash
# start.sh —— 一键启动人生工作台（自动检查编译并启动宿主，宿主会自动拉起 Python 后端并在退出时关闭）。

set -u
cd "$(dirname "$0")" || exit 1

if [ ! -x ./LifeWorkbench ]; then
    echo "[start] 未找到可执行文件，先执行 build_app.sh..."
    bash ./build_app.sh || exit 1
fi

echo "[start] 正在启动人生工作台（LifeWorkbench）..."
exec ./LifeWorkbench
