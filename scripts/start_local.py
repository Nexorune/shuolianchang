"""Start the local preview independently of the terminal that launched it."""
import argparse
import fcntl
import json
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / ".local-runtime"
FRONT_URL = "http://127.0.0.1:3000/"
HEALTH_URL = "http://127.0.0.1:8000/api/v1/health"


def ready(url):
    try:
        with urllib.request.urlopen(url, timeout=2) as response:
            if url == HEALTH_URL:
                return json.load(response).get("status") == "ok"
            return response.status == 200
    except (OSError, ValueError, urllib.error.URLError):
        return False


def occupied(port):
    with socket.socket() as connection:
        connection.settimeout(1)
        return connection.connect_ex(("127.0.0.1", port)) == 0


def start(name, command, directory, url, port):
    if ready(url):
        print(f"{name}已就绪，复用现有服务。", flush=True)
        return
    if occupied(port):
        raise RuntimeError(f"端口 {port} 已被占用，但服务未就绪。未关闭任何现有进程。")
    log_path = RUNTIME / f"{port}.log"
    with log_path.open("ab") as log:
        process = subprocess.Popen(
            command, cwd=directory, stdin=subprocess.DEVNULL,
            stdout=log, stderr=subprocess.STDOUT, start_new_session=True,
        )
    (RUNTIME / f"{port}.pid").write_text(str(process.pid))
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        if ready(url):
            print(f"{name}已启动。", flush=True)
            return
        if process.poll() is not None:
            raise RuntimeError(f"{name}启动失败，日志：{log_path}")
        time.sleep(0.5)
    raise RuntimeError(f"{name}尚未就绪，日志：{log_path}。请稍后重新双击启动。")


def main():
    parser = argparse.ArgumentParser(description="启动说练场本机预览")
    parser.add_argument("--no-open", action="store_true", help="不打开浏览器")
    args = parser.parse_args()
    RUNTIME.mkdir(exist_ok=True)
    with (RUNTIME / "startup.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        python = ROOT / ".venv/bin/python"
        node = shutil.which("node")
        if not node:
            fallback = Path.home() / ".local/bin/node"
            node = str(fallback) if fallback.is_file() else None
        next_cli = ROOT / "frontend/node_modules/next/dist/bin/next"
        if not python.exists() or not node or not next_cli.exists():
            raise RuntimeError("缺少 Python 虚拟环境或 Node.js/前端依赖，请按 README 的首次启动说明安装。")
        start("后端", [str(python), "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8000"], ROOT / "backend", HEALTH_URL, 8000)
        mode = "start" if (ROOT / "frontend/.next/BUILD_ID").is_file() else "dev"
        start("前端", [node, str(next_cli), mode, "--hostname", "127.0.0.1", "--port", "3000"], ROOT / "frontend", FRONT_URL, 3000)
        print(f"说练场已就绪：{FRONT_URL}", flush=True)
    if not args.no_open:
        subprocess.run(["open", FRONT_URL], check=True)


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, subprocess.SubprocessError) as error:
        print(f"启动未完成：{error}", file=sys.stderr)
        sys.exit(1)
