#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCRIPT_PATH="$ROOT_DIR/$(basename "${BASH_SOURCE[0]}")"
BACKEND_DIR="$ROOT_DIR/Backend"
FRONTEND_DIR="$ROOT_DIR/Frontend"
VENV_PYTHON="$BACKEND_DIR/.venv/bin/python"

BACKEND_HOST="${BACKEND_HOST:-127.0.0.1}"
BACKEND_PORT="${BACKEND_PORT:-8000}"
FRONTEND_HOST="${FRONTEND_HOST:-127.0.0.1}"
FRONTEND_PORT="${FRONTEND_PORT:-5173}"
MODE="dev"
USE_RELOAD=1
INLINE=0
SERVICE=""

usage() {
  cat <<EOF
Cách dùng: ./run.sh [TÙY CHỌN]

Khởi chạy Backend (FastAPI) và Frontend (Vite/React) của Termwise.
Mặc định (--dev) script mở 2 cửa sổ terminal riêng: 1 cho Backend, 1 cho Frontend.

Tùy chọn:
  --dev         Chế độ phát triển (mặc định): Uvicorn (:${BACKEND_PORT}) + Vite dev server (:${FRONTEND_PORT})
  --prod        Build Frontend (Frontend/dist) và phục vụ trọn gói qua FastAPI tại http://${BACKEND_HOST}:${BACKEND_PORT}
  --no-reload   Tắt tự động tải lại (--reload) của Uvicorn ở chế độ --dev
  --inline      Chạy cả hai dịch vụ trong CHÍNH terminal hiện tại (không mở cửa sổ mới)
  -h, --help    Hiển thị hướng dẫn sử dụng

Biến môi trường tùy chỉnh:
  BACKEND_HOST, BACKEND_PORT    (mặc định: 127.0.0.1:8000)
  FRONTEND_HOST, FRONTEND_PORT  (mặc định: 127.0.0.1:5173)
  TERMINAL                      Terminal ưu tiên khi mở cửa sổ mới (ví dụ: kitty, foot, alacritty)
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dev)
      MODE="dev"
      shift
      ;;
    --prod)
      MODE="prod"
      shift
      ;;
    --no-reload)
      USE_RELOAD=0
      shift
      ;;
    --inline)
      INLINE=1
      shift
      ;;
    --service)
      # Tùy chọn nội bộ: chạy riêng một dịch vụ (backend|frontend) trong cửa sổ terminal được mở ra.
      SERVICE="${2:-}"
      if [[ "$SERVICE" != "backend" && "$SERVICE" != "frontend" ]]; then
        echo "Lỗi: --service chỉ nhận 'backend' hoặc 'frontend'." >&2
        exit 1
      fi
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Lỗi: Tùy chọn không hợp lệ: $1" >&2
      usage >&2
      exit 1
      ;;
  esac
done

load_dotenv() {
  local env_file="$1"
  local line key val
  while IFS= read -r line || [[ -n "$line" ]]; do
    line="${line%$'\r'}"
    [[ -z "${line//[[:space:]]/}" ]] && continue
    [[ "$line" =~ ^[[:space:]]*# ]] && continue
    if [[ "$line" =~ ^[[:space:]]*(export[[:space:]]+)?([A-Za-z_][A-Za-z0-9_]*)[[:space:]]*=(.*)$ ]]; then
      key="${BASH_REMATCH[2]}"
      val="${BASH_REMATCH[3]}"
      val="${val#"${val%%[![:space:]]*}"}"
      val="${val%"${val##*[![:space:]]}"}"
      if [[ "$val" =~ ^\"(.*)\"$ ]]; then
        val="${BASH_REMATCH[1]}"
      elif [[ "$val" =~ ^\'(.*)\'$ ]]; then
        val="${BASH_REMATCH[1]}"
      fi
      export "$key=$val"
    fi
  done < "$env_file"
}

check_backend_deps() {
  if [[ ! -x "$VENV_PYTHON" ]]; then
    echo "Lỗi: Không tìm thấy Python virtualenv tại $VENV_PYTHON" >&2
    echo "Vui lòng cài đặt Backend trước:" >&2
    echo "  cd Backend && python3 -m venv .venv && .venv/bin/pip install -r requirements.txt" >&2
    exit 1
  fi
  if ! command -v ffmpeg >/dev/null 2>&1 || ! command -v ffprobe >/dev/null 2>&1; then
    echo "[Cảnh báo] Không tìm thấy ffmpeg/ffprobe trong PATH. Pipeline xử lý âm thanh sẽ không chạy được." >&2
  fi
}

check_frontend_deps() {
  if ! command -v node >/dev/null 2>&1 || ! command -v npm >/dev/null 2>&1; then
    echo "Lỗi: Cần cài đặt Node.js và npm để chạy Frontend." >&2
    exit 1
  fi
}

load_env_if_present() {
  if [[ -f "$ROOT_DIR/.env" ]]; then
    echo "[Termwise] Đang nạp biến môi trường từ .env..."
    load_dotenv "$ROOT_DIR/.env"
  else
    echo "[Cảnh báo] Chưa tìm thấy tệp .env. Hãy sao chép .env.example thành .env nếu cần sử dụng tính năng LLM." >&2
  fi
}

ensure_node_modules() {
  if [[ ! -d "$FRONTEND_DIR/node_modules" ]]; then
    echo "[Termwise] Chưa có Frontend/node_modules, đang chạy npm install..."
    (cd "$FRONTEND_DIR" && npm install)
  fi
}

run_backend() {
  local args=(main:app --host "$BACKEND_HOST" --port "$BACKEND_PORT")
  if [[ "$USE_RELOAD" -eq 1 ]]; then
    args+=(--reload)
  fi
  echo "[Termwise] Backend: http://${BACKEND_HOST}:${BACKEND_PORT}  (API Docs: /docs)"
  cd "$BACKEND_DIR"
  exec "$VENV_PYTHON" -m uvicorn "${args[@]}"
}

run_frontend() {
  echo "[Termwise] Frontend: http://${FRONTEND_HOST}:${FRONTEND_PORT}"
  cd "$FRONTEND_DIR"
  exec npm run dev -- --host "$FRONTEND_HOST" --port "$FRONTEND_PORT"
}

# ---------- Chế độ nội bộ: chạy một dịch vụ trong cửa sổ terminal riêng ----------
if [[ -n "$SERVICE" ]]; then
  load_env_if_present
  if [[ "$SERVICE" == "backend" ]]; then
    check_backend_deps
    run_backend
  else
    check_frontend_deps
    ensure_node_modules
    run_frontend
  fi
fi

# ---------- Chế độ production: một tiến trình duy nhất ----------
if [[ "$MODE" == "prod" ]]; then
  check_backend_deps
  check_frontend_deps
  load_env_if_present
  ensure_node_modules
  echo "[Termwise] Đang build Frontend..."
  (cd "$FRONTEND_DIR" && npm run build)
  echo "[Termwise] Khởi chạy Backend + Frontend (production) tại http://${BACKEND_HOST}:${BACKEND_PORT}"
  cd "$BACKEND_DIR"
  exec "$VENV_PYTHON" -m uvicorn main:app --host "$BACKEND_HOST" --port "$BACKEND_PORT"
fi

check_backend_deps
check_frontend_deps

# ---------- Chế độ dev: mở 2 cửa sổ terminal riêng ----------
detect_terminal() {
  local candidates=()
  if [[ -n "${TERMINAL:-}" ]]; then
    candidates+=("$TERMINAL")
  fi
  candidates+=(kitty alacritty foot gnome-terminal konsole xfce4-terminal wezterm x-terminal-emulator xterm)
  local c
  for c in "${candidates[@]}"; do
    if command -v "$c" >/dev/null 2>&1; then
      echo "$c"
      return 0
    fi
  done
  return 1
}

# Mở một cửa sổ terminal: open_terminal <terminal> <tiêu đề> <lệnh...>
open_terminal() {
  local term="$1" title="$2"
  shift 2
  local name
  name="$(basename "$term")"
  case "$name" in
    kitty)           setsid "$term" --title "$title" "$@" >/dev/null 2>&1 & ;;
    alacritty)       setsid "$term" --title "$title" -e "$@" >/dev/null 2>&1 & ;;
    foot)            setsid "$term" --title "$title" "$@" >/dev/null 2>&1 & ;;
    wezterm)         setsid "$term" start --cwd "$ROOT_DIR" -- "$@" >/dev/null 2>&1 & ;;
    gnome-terminal)  setsid "$term" --title="$title" -- "$@" >/dev/null 2>&1 & ;;
    konsole)         setsid "$term" -p "tabtitle=$title" -e "$@" >/dev/null 2>&1 & ;;
    xfce4-terminal)  setsid "$term" --title="$title" -x "$@" >/dev/null 2>&1 & ;;
    *)               setsid "$term" -T "$title" -e "$@" >/dev/null 2>&1 & ;;
  esac
}

launch_two_terminals() {
  local term
  term="$(detect_terminal)" || return 1

  local extra=()
  if [[ "$USE_RELOAD" -eq 0 ]]; then
    extra+=(--no-reload)
  fi

  # Giữ cửa sổ mở sau khi dịch vụ dừng để đọc được log lỗi.
  local wrapper='"$@"; code=$?; echo; echo "[Termwise] Dịch vụ đã dừng (mã thoát: $code)."; read -r -p "Nhấn Enter để đóng cửa sổ..." _; exit "$code"'

  echo "[Termwise] Dùng terminal: $term"
  open_terminal "$term" "Termwise Backend" \
    bash -c "$wrapper" _ "$SCRIPT_PATH" --service backend "${extra[@]}"
  sleep 1
  open_terminal "$term" "Termwise Frontend" \
    bash -c "$wrapper" _ "$SCRIPT_PATH" --service frontend "${extra[@]}"

  echo "============================================================"
  echo "  Đã mở 2 cửa sổ terminal riêng:"
  echo "  - Backend  (API):  http://${BACKEND_HOST}:${BACKEND_PORT}/api  (Docs: /docs)"
  echo "  - Frontend (UI):   http://${FRONTEND_HOST}:${FRONTEND_PORT}"
  echo "  Đóng từng cửa sổ (hoặc Ctrl+C trong đó) để dừng dịch vụ tương ứng."
  echo "============================================================"
  return 0
}

if [[ "$INLINE" -eq 0 ]]; then
  if launch_two_terminals; then
    exit 0
  fi
  echo "[Cảnh báo] Không tìm thấy terminal emulator phù hợp; chuyển sang chạy chung trong terminal hiện tại." >&2
fi

# ---------- Chế độ --inline (hoặc fallback): cả hai trong terminal hiện tại ----------
load_env_if_present
ensure_node_modules

BACKEND_PID=""
FRONTEND_PID=""
CLEANED_UP=0

kill_tree() {
  local pid="$1"
  if [[ -z "$pid" ]]; then
    return 0
  fi
  if command -v pkill >/dev/null 2>&1; then
    pkill -TERM -P "$pid" 2>/dev/null || true
  fi
  kill -TERM "$pid" 2>/dev/null || true
}

cleanup() {
  if [[ "$CLEANED_UP" -eq 1 ]]; then
    return 0
  fi
  CLEANED_UP=1
  echo ""
  echo "[Termwise] Đang dừng Backend và Frontend..."
  kill_tree "$FRONTEND_PID"
  kill_tree "$BACKEND_PID"
  wait "$FRONTEND_PID" 2>/dev/null || true
  wait "$BACKEND_PID" 2>/dev/null || true
}

on_signal() {
  cleanup
  exit 0
}

trap on_signal INT TERM
trap cleanup EXIT

echo "[Termwise] Đang khởi chạy Backend tại http://${BACKEND_HOST}:${BACKEND_PORT} ..."
( run_backend ) &
BACKEND_PID=$!

sleep 1
if ! kill -0 "$BACKEND_PID" 2>/dev/null; then
  echo "Lỗi: Backend không thể khởi động." >&2
  wait "$BACKEND_PID" || true
  exit 1
fi

echo "[Termwise] Đang khởi chạy Frontend tại http://${FRONTEND_HOST}:${FRONTEND_PORT} ..."
( run_frontend ) &
FRONTEND_PID=$!

echo "============================================================"
echo "  Termwise đã sẵn sàng:"
echo "  - Frontend (UI):  http://${FRONTEND_HOST}:${FRONTEND_PORT}"
echo "  - Backend (API):  http://${BACKEND_HOST}:${BACKEND_PORT}/api"
echo "  - API Docs:       http://${BACKEND_HOST}:${BACKEND_PORT}/docs"
echo "  Nhấn Ctrl+C để dừng cả hai dịch vụ."
echo "============================================================"

set +e
wait -n "$BACKEND_PID" "$FRONTEND_PID"
EXIT_CODE=$?
set -e

exit "$EXIT_CODE"
