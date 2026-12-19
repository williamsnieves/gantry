#!/usr/bin/env python3
"""Start the project's application for the Probe gate, and record every request made to it.

    python3 .harness/bin/live.py check [--project .]    # start it, wait until it answers, stop it

Ten reviewers reading code do not see what one person using the product sees.
The Probe gate uses the running application from outside. This is the part of
it that needs no judgement: the application is started by a program, on a free
port, with data in a temporary directory, and stopped whatever happens. The
gate never starts anything.

How it is started is written in `.harness/project.yaml`, by a person:

    run:
      confirmed: true
      command: "uv run uvicorn app.main:app --port {port}"
      ready: "/healthz"
      setup: "uv run python -m app.migrate"
      env:
        DATABASE_PATH: "{data}/app.db"

`{port}` is the port it has to listen on and `{data}` a directory that is
empty at the start and deleted at the end. `setup` is optional and runs first,
with the same environment. `gantry inspect --write` proposes the block with
`confirmed: false`; nothing is run until a person reads the commands and sets
it to `true`.

The gate does not talk to the application directly. It is given the address of
a recorder in front of it, which forwards each request and writes it down with
its answer. A gate that made no request has no result, whatever it reports.

Standard library only.
"""
from __future__ import annotations

import argparse
import contextlib
import http.client
import json
import os
import re
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PROJECT_FILE = ".harness/project.yaml"
HOST = "127.0.0.1"
READY_SECONDS = 60
SETUP_SECONDS = 180
MAX_BODY = 4000          # characters of a request or an answer kept in the record
KEY = re.compile(r"^  (\w+):\s*(.*?)\s*$")
ENV = re.compile(r"^    ([A-Za-z_][A-Za-z0-9_]*):\s*(.*?)\s*$")


class LiveError(Exception):
    pass


def value_of(raw: str) -> str:
    raw = raw.split(" #", 1)[0].strip()
    if raw.startswith('"'):
        try:
            return str(json.loads(raw))
        except json.JSONDecodeError:
            return raw.strip('"')
    return raw.strip("'")


def settings(root: Path) -> dict | None:
    """The `run:` block of `.harness/project.yaml`, or None when the project has none."""
    try:
        lines = (root / PROJECT_FILE).read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    found: dict = {"env": {}}
    inside = in_env = False
    for line in lines:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if not line.startswith(" "):
            inside, in_env = line.rstrip() == "run:", False
        elif inside and ENV.match(line) and in_env:
            found["env"][ENV.match(line).group(1)] = value_of(ENV.match(line).group(2))
        elif inside and KEY.match(line):
            name, raw = KEY.match(line).groups()
            in_env = name == "env"
            if not in_env:
                found[name] = value_of(raw)
    return found if found.get("command") else None


def confirmed(root: Path) -> bool:
    """A person read the commands and said they may be run."""
    found = settings(root)
    return bool(found) and str(found.get("confirmed", "")).lower() == "true"


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind((HOST, 0))
        return probe.getsockname()[1]


def stop(process: subprocess.Popen) -> None:
    """Stop the application and whatever it started."""
    if process.poll() is not None:
        return
    for sign, wait in ((signal.SIGTERM, 5), (getattr(signal, "SIGKILL", signal.SIGTERM), 5)):
        with contextlib.suppress(OSError):
            if hasattr(os, "killpg"):
                os.killpg(process.pid, sign)
            else:
                process.send_signal(sign)
        with contextlib.suppress(subprocess.TimeoutExpired):
            process.wait(timeout=wait)
            return


class Recorder(ThreadingHTTPServer):
    """Forwards every request to the application and appends it, with its answer, to a file."""
    daemon_threads = True

    def __init__(self, target: int, record: Path):
        self.target, self.record, self.count, self.lock = target, record, 0, threading.Lock()
        super().__init__((HOST, 0), Forward)

    def note(self, entry: dict) -> None:
        with self.lock:
            self.count += 1
            with self.record.open("a", encoding="utf-8") as file:
                file.write(json.dumps({"n": self.count, **entry}) + "\n")


class Forward(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_: object) -> None:  # the record is the log
        pass

    def forward(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        started = time.time()
        entry = {"at": round(started, 3), "method": self.command, "path": self.path, "request": body.decode("utf-8", "replace")[:MAX_BODY]}
        try:
            link = http.client.HTTPConnection(HOST, self.server.target, timeout=60)
            headers = {name: value for name, value in self.headers.items() if name.lower() not in ("host", "connection", "proxy-connection")}
            link.request(self.command, self.path, body=body or None, headers=headers)
            answer = link.getresponse()
            data = answer.read()
            status, sent = answer.status, [(name, value) for name, value in answer.getheaders()
                                           if name.lower() not in ("transfer-encoding", "connection", "content-length")]
            link.close()
        except OSError as error:
            status, sent, data = 502, [("Content-Type", "text/plain")], f"the application did not answer: {error}".encode()
        self.server.note({**entry, "status": status, "ms": round((time.time() - started) * 1000),
                          "answer": data.decode("utf-8", "replace")[:MAX_BODY]})
        self.send_response(status)
        for name, value in sent:
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = do_OPTIONS = forward


class Running:
    """The application while the gate uses it. `url` is the recorder's address; `requests` is how many it has seen."""

    def __init__(self, process: subprocess.Popen, recorder: Recorder, data: Path, log: Path, port: int):
        self.process, self.recorder, self.data, self.log, self.port = process, recorder, data, log, port
        self.url = f"http://{HOST}:{recorder.server_address[1]}"

    @property
    def requests(self) -> int:
        return self.recorder.count

    def close(self) -> None:
        with contextlib.suppress(Exception):
            self.recorder.shutdown()
            self.recorder.server_close()
        stop(self.process)
        shutil.rmtree(self.data, ignore_errors=True)


def tail(path: Path, lines: int = 12) -> str:
    try:
        return "\n".join(path.read_text(encoding="utf-8", errors="replace").splitlines()[-lines:])
    except OSError:
        return ""


def answers(port: int, path: str) -> bool:
    try:
        link = http.client.HTTPConnection(HOST, port, timeout=3)
        link.request("GET", path if path.startswith("/") else "/" + path)
        status = link.getresponse().status
        link.close()
        return status < 500
    except OSError:
        return False


def start(root: Path, folder: Path) -> Running:
    """Start the application as `.harness/project.yaml` says and wait until it answers. Raises LiveError with the reason."""
    found = settings(root)
    if not found:
        raise LiveError(f"{PROJECT_FILE} has no `run:` block with a command")
    if str(found.get("confirmed", "")).lower() != "true":
        raise LiveError(f"the `run:` block of {PROJECT_FILE} is not confirmed; a person reads its commands and sets `confirmed: true`")
    port, data = free_port(), Path(tempfile.mkdtemp(prefix="gantry-live-"))
    fill = lambda text: text.replace("{port}", str(port)).replace("{data}", str(data))
    env = {**os.environ, **{name: fill(value) for name, value in found["env"].items()}}
    folder.mkdir(parents=True, exist_ok=True)
    log, record = folder / "probe-app.log", folder / "probe-requests.jsonl"
    record.write_text("", encoding="utf-8")
    try:
        with log.open("w", encoding="utf-8") as out:
            if found.get("setup"):
                try:
                    done = subprocess.run(shlex.split(fill(found["setup"])), cwd=root, env=env, stdout=out, stderr=subprocess.STDOUT,
                                          timeout=SETUP_SECONDS)
                except (OSError, ValueError, subprocess.TimeoutExpired) as error:
                    raise LiveError(f"the setup command could not finish: {error}") from None
                if done.returncode != 0:
                    raise LiveError(f"the setup command ended with exit {done.returncode}:\n{tail(log)}")
            try:
                process = subprocess.Popen(shlex.split(fill(found["command"])), cwd=root, env=env, stdout=out, stderr=subprocess.STDOUT,
                                           stdin=subprocess.DEVNULL, start_new_session=True)
            except (OSError, ValueError) as error:
                raise LiveError(f"the application could not be started: {error}") from None
    except LiveError:
        shutil.rmtree(data, ignore_errors=True)
        raise
    deadline, ready = time.monotonic() + READY_SECONDS, found.get("ready") or "/"
    while not answers(port, ready):
        if process.poll() is not None or time.monotonic() > deadline:
            why = f"it ended with exit {process.returncode}" if process.poll() is not None else \
                f"it did not answer on {ready} within {READY_SECONDS} s"
            stop(process)
            shutil.rmtree(data, ignore_errors=True)
            raise LiveError(f"the application did not come up: {why}:\n{tail(log)}")
        time.sleep(0.3)
    recorder = Recorder(port, record)
    threading.Thread(target=recorder.serve_forever, daemon=True).start()
    return Running(process, recorder, data, log, port)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="live.py", description="Start the project's application as the Probe gate would.")
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser("check", help="Start it, wait until it answers, make one request through the recorder, stop it")
    check.add_argument("--project", default=".")
    args = parser.parse_args(argv)
    root = Path(args.project).resolve()
    with tempfile.TemporaryDirectory(prefix="gantry-live-check-") as folder:
        try:
            running = start(root, Path(folder))
        except LiveError as error:
            print(f"LIVE: FAIL\n  {error}")
            return 1
        try:
            ready = (settings(root) or {}).get("ready") or "/"
            link = http.client.HTTPConnection(HOST, running.recorder.server_address[1], timeout=10)
            link.request("GET", ready)
            status = link.getresponse().status
            link.close()
        finally:
            running.close()
    print(f"LIVE: PASS\n  the application started, answered {status} on {ready} and was stopped; its data was temporary")
    return 0


if __name__ == "__main__":
    sys.exit(main())
