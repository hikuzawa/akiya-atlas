#!/usr/bin/env bash
set -euo pipefail

# Raspberry Pi 5 ホスト側で 24時間常駐 AI エージェント (akiya-atlas-ai-agent) を systemd 登録・起動するスクリプト
# 外部 LLM API キーは一切使わず、Antigravity CLI (agy) のみで以下を自動稼働させる:
#   1. 毎日 03:30 JST: 全国自治体の巡回・agy 物件/補助金抽出・公開前検査・GitHub push & Cloudflare Pages 反映
#   2. 毎朝 09:15/09:20/09:25 JST: GA4 アクセス解析レポート + AI改善提案 HTML メール配信
#   3. 60秒周期: Gmail 返信トリガーによる自動コード改修・検査・本番反映

SERVICE_NAME="akiya-atlas-ai-agent"
REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RUN_USER="${SUDO_USER:-$(whoami)}"
HOME_DIR="$(eval echo "~${RUN_USER}")"
UV_BIN="$(command -v uv || echo "${HOME_DIR}/.local/bin/uv")"

if [ ! -x "${UV_BIN}" ]; then
  echo "エラー: uv が見つかりません。先に curl -LsSf https://astral.sh/uv/install.sh | sh でインストールしてください。"
  exit 1
fi

UV_DIR="$(dirname "${UV_BIN}")"
AGY_DIR="${HOME_DIR}/.local/bin"
SERVICE_FILE="/etc/systemd/system/${SERVICE_NAME}.service"

echo "=== ${SERVICE_NAME} systemd セットアップ ==="
echo "作業ユーザー: ${RUN_USER}"
echo "リポジトリ  : ${REPO_DIR}"
echo "uv パス     : ${UV_BIN}"

sudo tee "${SERVICE_FILE}" >/dev/null <<EOF
[Unit]
Description=Akiya Atlas 24/7 Agy Data Sync, GA4 Report & Gmail Reply Agent
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=${RUN_USER}
WorkingDirectory=${REPO_DIR}
Environment=HOME=${HOME_DIR}
Environment=PATH=${AGY_DIR}:${UV_DIR}:/usr/local/bin:/usr/bin:/bin
ExecStart=${UV_BIN} run akiya-atlas ai-agent
Restart=always
RestartSec=15
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable "${SERVICE_NAME}"
sudo systemctl restart "${SERVICE_NAME}"
sleep 2
sudo systemctl status "${SERVICE_NAME}" --no-pager || true
echo ""
echo "ログ監視コマンド: sudo journalctl -u ${SERVICE_NAME} -f"
