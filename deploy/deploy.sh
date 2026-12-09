#!/usr/bin/env bash
# 一键部署脚本：在 Ubuntu 服务器上把项目跑起来
#
# 用法（在项目根目录执行）：
#   sudo bash deploy/deploy.sh
#
# 做的事：
#   1. 装系统依赖（python3-venv、mysql-client）
#   2. 建虚拟环境并装 Python 依赖（用清华源）
#   3. 建运行用户与目录权限
#   4. 安装并启用 systemd 定时任务和看板服务
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RUN_USER="${SUDO_USER:-$(whoami)}"
PY_BIN="$PROJECT_DIR/.venv/bin/python"

echo "==> 项目目录: $PROJECT_DIR"
echo "==> 运行用户: $RUN_USER"

if [[ $EUID -ne 0 ]]; then
  echo "请用 sudo 执行：sudo bash deploy/deploy.sh"
  exit 1
fi

echo "==> [1/5] 安装系统依赖"
apt-get update -qq
apt-get install -y -qq python3-venv python3-pip mysql-client curl

echo "==> [2/5] 创建虚拟环境并安装依赖"
if [[ ! -d "$PROJECT_DIR/.venv" ]]; then
  sudo -u "$RUN_USER" python3 -m venv "$PROJECT_DIR/.venv"
fi
sudo -u "$RUN_USER" "$PY_BIN" -m pip install --upgrade pip -q
sudo -u "$RUN_USER" "$PY_BIN" -m pip install -r "$PROJECT_DIR/requirements.txt" -q

echo "==> [3/5] 检查配置文件"
if [[ ! -f "$PROJECT_DIR/.env" ]]; then
  echo "!! 缺少 .env，请先执行："
  echo "     cd $PROJECT_DIR && $PY_BIN scripts/setup_env.py"
  echo "   或手动复制 .env.example 并填写"
  exit 1
fi

echo "==> [4/5] 安装 systemd 服务"
sed -e "s|__PROJECT_DIR__|$PROJECT_DIR|g" \
    -e "s|__RUN_USER__|$RUN_USER|g" \
    "$PROJECT_DIR/deploy/ecom-pipeline.service" > /etc/systemd/system/ecom-pipeline.service
sed -e "s|__PROJECT_DIR__|$PROJECT_DIR|g" \
    -e "s|__RUN_USER__|$RUN_USER|g" \
    "$PROJECT_DIR/deploy/ecom-dashboard.service" > /etc/systemd/system/ecom-dashboard.service
cp "$PROJECT_DIR/deploy/ecom-pipeline.timer" /etc/systemd/system/ecom-pipeline.timer

systemctl daemon-reload
systemctl enable --now ecom-pipeline.timer
systemctl enable --now ecom-dashboard.service

echo "==> [5/5] 状态检查"
systemctl --no-pager status ecom-pipeline.timer | head -5
systemctl --no-pager status ecom-dashboard.service | head -5

echo
echo "部署完成。"
echo "  看板:      http://$(hostname -I | awk '{print $1}'):8501"
echo "  手动跑流水线: sudo systemctl start ecom-pipeline.service"
echo "  查看日志:    journalctl -u ecom-pipeline.service -n 50 --no-pager"
