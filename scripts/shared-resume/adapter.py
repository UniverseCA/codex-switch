"""Local shared resume adapter for codex-switch. Only a private Unix socket."""

import asyncio
import json
import os
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

root = Path(__file__).resolve().parent
cli = str((root / "official").resolve())
args = sys.argv[1:]
sys.path.insert(0, str(root / "lib"))
from websockets.asyncio.server import unix_serve

feature = "shared_local_resume_history"
if args == ["features", "list"]:
    if (
        subprocess.check_output([cli, "--version"], text=True).strip()
        != "codex-cli 0.177.3"
    ):
        os.execv(cli, [cli, *args])
    subprocess.run([cli, *args], check=True)
    print(feature, " local-adapter false")
    sys.exit()
for i in range(len(args) - 1):
    if args[i : i + 2] == ["--enable", feature]:
        del args[i : i + 2]
        break
else:
    os.execv(cli, [cli, *args])
# Use the official CLI unchanged for remote targets and non-default profiles.
if any(
    a.startswith(("--remote", "--cloud", "--env", "--profile", "-p"))
    or "cli_resume_account_check" in a
    for a in args
):
    os.execv(cli, [cli, *args])
server_args = []
for index, arg in enumerate(args):
    if arg in ("-c", "--config", "--enable", "--disable") and index + 1 < len(args):
        server_args.extend([arg, args[index + 1]])
    elif arg.startswith(("--config=", "--enable=", "--disable=")):
        server_args.append(arg)

# Resolve effective settings including project overrides. Fail closed.
probe = subprocess.run(
    [cli, "features", "list", *server_args], capture_output=True, text=True, check=False
)
if probe.returncode or not any(
    line.split()[:1] == ["cli_resume_account_check"] and line.split()[-1] == "false"
    for line in probe.stdout.splitlines()
):
    os.execv(cli, [cli, *args])
if "--no-daemon" in args:
    args.remove("--no-daemon")


async def stop(p):
    if p.returncode is None:
        p.terminate()
        try:
            await asyncio.wait_for(p.wait(), 3)
        except TimeoutError:
            p.kill()
            await p.wait()


async def bridge(ws):
    backend = await asyncio.create_subprocess_exec(
        cli,
        "app-server",
        "--listen",
        "stdio://",
        *server_args,
        stdin=-1,
        stdout=-1,
        stderr=asyncio.subprocess.DEVNULL,
        limit=128 * 1024 * 1024,
        start_new_session=True,
    )

    async def inbound():
        async for data in ws:
            # Only the interactive picker and startup resume have these IDs in 0.177.3.
            msg = json.loads(data)
            params = msg.get("params")
            request_id = msg.get("id")
            picker = str(request_id).startswith("picker-") or (
                "resume" in args
                and isinstance(request_id, int)
                and isinstance(params, dict)
                and params.get("limit") == 25
                and params.get("archived") is not None
            )
            if (
                picker
                and msg.get("method") == "thread/list"
                and isinstance(params, dict)
                and params.get("currentAccountOnly") is True
            ):
                params["currentAccountOnly"] = False
                data = json.dumps(msg, ensure_ascii=False, separators=(",", ":"))
            backend.stdin.write(
                (data.encode() if isinstance(data, str) else data) + b"\n"
            )
            await backend.stdin.drain()

    async def outbound():
        async for line in backend.stdout:
            await ws.send(line.rstrip(b"\n"), text=True)

    tasks = [asyncio.create_task(f()) for f in (inbound, outbound)]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        backend.stdin.close()
        await stop(backend)


async def main():
    with tempfile.TemporaryDirectory(prefix="cs-", dir="/tmp") as tmp:
        path = tmp + "/rpc"
        async with unix_serve(
            bridge,
            path,
            compression=None,
            max_size=128 * 1024 * 1024,
            ping_interval=None,
            close_timeout=1,
        ):
            ui = await asyncio.create_subprocess_exec(
                cli, "--remote", "unix://" + path, *args
            )
            loop = asyncio.get_running_loop()
            for sig in (signal.SIGTERM, signal.SIGHUP):
                loop.add_signal_handler(sig, ui.terminate)
            loop.add_signal_handler(signal.SIGINT, lambda: None)
            try:
                return await ui.wait()
            finally:
                await stop(ui)


sys.exit(asyncio.run(main()))
