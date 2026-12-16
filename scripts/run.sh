#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VENV_DIR="$ROOT_DIR/.venv"
STAMP="$VENV_DIR/requirements.installed"
PYTHON_BIN="${PYTHON_BIN:-python3}"

if [ ! -x "$VENV_DIR/bin/python" ]; then
  if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
    echo "[ERROR] python3를 찾을 수 없습니다. Python 3.10+ 설치 후 다시 시도하세요."
    exit 1
  fi
  echo "[INFO] 가상환경 생성: $VENV_DIR"
  "$PYTHON_BIN" -m venv "$VENV_DIR"
fi

# requirements.txt가 바뀌었을 때만 설치(빠른 시작, 오프라인에서도 실행 가능)
if ! cmp -s "$ROOT_DIR/requirements.txt" "$STAMP"; then
  echo "[INFO] 패키지 설치 중..."
  "$VENV_DIR/bin/python" -m pip install --disable-pip-version-check -q -r "$ROOT_DIR/requirements.txt"
  cp "$ROOT_DIR/requirements.txt" "$STAMP"
fi

cd "$ROOT_DIR"
exec "$VENV_DIR/bin/python" app.py
