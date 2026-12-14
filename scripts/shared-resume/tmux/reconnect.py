#!/usr/bin/python3 -I
"""Attach to the original Codex terminal without spawning a second writer."""
import argparse
import base64
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

TMUX = "/usr/bin/tmux"


def live_writers():
    locks = subprocess.check_output(["/usr/bin/lslocks", "-nru", "-o", "PID,PATH"], text=True)
    root = (Path.home() / ".codex/thread-writer-locks").resolve()
    for line in locks.splitlines():
        match = re.fullmatch(r"(\d+) (.+/thread-writer-locks/([a-f0-9-]{36})\.lock)", line.strip())
        if not match:
            continue
        pid, path, thread = match.groups()
        proc = Path("/proc") / pid
        try:
            if Path(path).parent != root or proc.stat().st_uid != os.getuid():
                continue
            data = (proc / "environ").read_bytes().decode(errors="replace")
            env = dict(v.split("=", 1) for v in data.split("\0") if "=" in v)
        except OSError:
            continue
        alias = Path(env.get("CODEX_HOME", "")).name or "default"
        yield thread, alias, pid, env.get("TMUX", ""), env.get("TMUX_PANE", "")


def terminal(writer):
    _, _, _, location, pane = writer
    parts = location.rsplit(",", 2)
    if len(parts) != 3 or not re.fullmatch(r"%\d+", pane):
        return None
    sock, server, _ = parts
    try:
        if not Path(sock).is_socket() or Path(sock).stat().st_uid != os.getuid():
            return None
        cmd = [TMUX, "-S", sock]
        info = subprocess.check_output(cmd + ["display-message", "-p", "-t", pane,
            "#{pid}:#{pane_id}:#{pane_dead}:#{pane_title}"], text=True,
            stderr=subprocess.DEVNULL, timeout=2).strip()
    except (OSError, subprocess.SubprocessError):
        return None
    prefix = f"{server}:{pane}:0:"
    if not info.startswith(prefix):
        return None
    title = "".join(c for c in info[len(prefix):] if c.isprintable())
    return cmd, pane, title


def main():
    parser = argparse.ArgumentParser(prog="codex-switch reconnect", description="接回持有对话写入锁的原 tmux 终端。")
    parser.add_argument("prefix", nargs="?", default="", help="对话 ID 前缀，留空则列出并选择")
    parser.add_argument("--list", action="store_true", help="只列出，不接入")
    args = parser.parse_args()
    rows = sorted((w for w in live_writers() if w[0].startswith(args.prefix)), reverse=True)
    if not rows:
        sys.exit("没有匹配的写入锁。已正常退出的对话可用 codex-switch resume 恢复。")
    interactive = sys.stdin.isatty() and sys.stdout.isatty()
    if args.list or not args.prefix or len(rows) != 1 or not interactive:
        for number, writer in enumerate(rows, 1):
            thread, alias, pid, *_ = writer
            target = terminal(writer)
            label = target[2] if target else f"原终端不可接入 (PID {pid})"
            print(f"{number:2}  {alias:10} {thread[:13]}  {label}")
        if args.list or not interactive:
            return
        answer = input("输入序号接回原终端，回车取消：").strip()
        if not answer:
            return
        if not answer.isdecimal() or not 1 <= int(answer) <= len(rows):
            sys.exit("序号无效，未接入。")
        rows = [rows[int(answer)-1]]
    attach(rows[0])


def attach(writer):
    target = terminal(writer)
    if not target or writer not in live_writers():
        sys.exit("无法安全接入。请检查原终端，或待原会话退出后再用 resume。")
    if os.environ.get("TMUX"):
        sys.exit("请在 tmux 外的新终端运行，避免嵌套。")
    cmd, pane, _ = target
    print("接入同一个终端。离开时按 Ctrl+B，松开后按 D。", flush=True)
    os.execv(TMUX, cmd + ["attach-session", "-E", "-t", pane])


def sync_live_accounts():
    """Mirror Selection::remember before the picker falls back to creator_account."""
    root = Path(os.environ.get("CODEX_SWITCH_HOME") or Path.home() / ".codex-switch")
    records = root / "session-accounts"
    for writer in live_writers():
        thread, alias, pid, *_ = writer
        try:
            # Only trust this switcher's managed account homes.
            home = root / "homes" / alias
            env = Path(f"/proc/{pid}/environ").read_bytes().split(b"\0")
            if not re.fullmatch(r"[A-Za-z0-9_.-]+", alias) or alias in (".", ".."):
                continue
            if os.fsencode(f"CODEX_HOME={home.absolute()}") not in env:
                continue
            auth = root / "profiles" / alias / "auth.json"
            if not (home / "auth.json").samefile(auth):
                continue
            tokens = json.loads(auth.read_bytes())["tokens"]
            payload = tokens["id_token"].split(".")[1]
            claims = json.loads(base64.urlsafe_b64decode(payload + "==="))["https://api.openai.com/auth"]
            account = {
                "user_id": claims.get("chatgpt_user_id") or claims.get("user_id"),
                "account_id": claims.get("chatgpt_account_id") or tokens.get("account_id"),
            }
            if not all(isinstance(v, str) and v.strip() for v in account.values()):
                continue
            records.mkdir(mode=0o700, exist_ok=True)
            path = records / (hashlib.sha256(thread.encode()).hexdigest() + ".json")
            observed = time.time_ns() // 1000
            with path.with_suffix(".lock").open("a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                old = json.loads(path.read_bytes()) if path.exists() else {}
                if old.get("account") == account or old.get("opened_at", 0) >= observed:
                    continue
                if writer not in live_writers():
                    continue
                with tempfile.NamedTemporaryFile(dir=records, mode="w", delete=False) as out:
                    json.dump({"account": account, "opened_at": observed}, out)
                os.replace(out.name, path)
        except (OSError, KeyError, ValueError, TypeError, IndexError, AttributeError):
            # A writer can exit or change profiles during discovery.
            continue


def resume_selected():
    # Only codex-switch resume gets the private PATH entry. Never pass it to Codex.
    os.environ["PATH"] = os.environ.pop("CS_RESUME_SAVED_PATH")
    cli = os.environ.pop("CS_RESUME_CLI")
    clipboard = os.environ.pop("CS_RESUME_CLIPBOARD", "")
    args = sys.argv[1:]
    if args == ["app-server", "--listen", "stdio://"]:
        sync_live_accounts()
    command = args[1:] if args[:1] == ["--no-daemon"] else args
    if len(command) >= 2 and command[0] == "resume" and sys.stdin.isatty() and sys.stdout.isatty():
        selected = command[1]
        writer = next((w for w in live_writers() if w[0] == selected), None)
        if writer:
            alias = Path(os.environ.get("CODEX_HOME", "")).name
            if writer[1] != alias:
                sys.exit(f"该对话仍由 {writer[1]} 运行。请选择原账号，或先退出原会话再切换账号。")
            if not terminal(writer):
                sys.exit(f"原对话仍在运行 (PID {writer[2]})，但没有可接入的 tmux 终端。请回到原窗口，未重复启动。")
            attach(writer)
        if clipboard:
            bridge = str(Path.home() / ".local/share/codex-windows-clipboard/session.py")
            os.environ["AGY_WINDOWS_CLIPBOARD_SESSION"] = clipboard
            os.execv(bridge, [bridge, "--vscode-resume", cli, *args])
    os.execv(cli, [cli, *args])


if __name__ == "__main__":
    if Path(sys.argv[0]).name == "codex":
        resume_selected()
    else:
        main()
