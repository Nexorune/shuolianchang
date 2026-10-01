#!/bin/zsh
PROJECT_DIR="${0:A:h}"
if ! "$PROJECT_DIR/.venv/bin/python" "$PROJECT_DIR/scripts/start_local.py"; then
  read -r "?按回车关闭此窗口。"
  exit 1
fi
