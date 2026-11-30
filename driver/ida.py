"""IDA MCP client that survives the backend's real behaviour.

The idalib supervisor opens an 892 MB `.i64`, which takes minutes and **drops
the HTTP connection** while it does. A naive `idb_open` therefore fails with
`WinError 10054` even though the worker was spawned fine. This wrapper:

* starts the supervisor detached and waits until the endpoint answers;
* opens (or reuses) a session, polling `idb_list` instead of trusting the
  `idb_open` reply, and caches the session id under `out/`;
* retries a call once if the session turns out to be unreachable;
* exposes `decompile` / `disasm` / `xrefs` / `callers` with the right params.

    py -3.11 driver/ida.py status
    py -3.11 driver/ida.py start          # supervisor + wait until ready
    py -3.11 driver/ida.py open           # cache a session (minutes on cold DB)
    py -3.11 driver/ida.py decompile 0x1431C2F50
    py -3.11 driver/ida.py xrefs 0x1431C2F50
"""

from __future__ import annotations

import argparse
import json
import os
import re
import socket
import struct
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

PORT = int(os.environ.get("IDA_MCP_PORT", "8745"))
DEFAULT_URL = os.environ.get("IDA_MCP_URL", f"http://127.0.0.1:{PORT}/mcp")
CALL_TIMEOUT = float(os.environ.get("IDA_MCP_TOOL_TIMEOUT_SEC", "1800"))
CACHE = Path("out") / "ida-session.json"
LOG = Path("out") / "ida-supervisor.log"
# The supervisor does not always bind the port we pass (its config may win), so
# the client discovers the endpoint instead of assuming one.
KNOWN_PORTS = (PORT, 13337, 8745)

TOOL_SCHEMA_HINTS: dict[str, str] = {
    "decompile": '{"addr": "0x...", "include_addresses": false}',
    "disasm": '{"addr": "0x...", "max_instructions": 100}',
    "xrefs_to": '{"addrs": ["0x..."]}',
    "callees": '{"addrs": ["0x..."]}',
    "lookup_funcs": '{"queries": ["0x... or name"]}',
    "find_bytes": '{"patterns": ["48 8B ??"]}',
    "get_bytes": '{"regions": [{"addr": "0x...", "size": 64}]}',
    "get_int": '{"queries": [{"addr": "0x...", "ty": "u32"}]}',
    "find_regex": '{"pattern": "..."}',
}


class IdaError(RuntimeError):
    """Raised when the backend cannot be reached or refuses the request."""


def default_i64() -> Path:
    explicit = os.environ.get("IDA_I64", "").strip()
    if explicit:
        return Path(explicit).expanduser()
    ver_dir = os.environ.get("LEVIPILOT_VERSION_DIR", "").strip()
    if ver_dir:
        ver_hits = sorted(Path(ver_dir).expanduser().glob("*.exe.i64"))
        if ver_hits:
            return max(ver_hits, key=lambda path: path.stat().st_mtime)
    roots: list[Path] = []
    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app:
        roots.append(Path(local_app) / "LeviLauncher" / "Instances")
    appdata = os.environ.get("APPDATA", "").strip()
    if appdata:
        roots.append(Path(appdata) / "levilauncher.exe" / "versions")
    candidates: list[Path] = []
    for root in roots:
        if root.is_dir():
            candidates.extend(sorted(root.glob("*/*.exe.i64")))
    if not candidates:
        raise IdaError("no *.exe.i64 found; pass --i64, set IDA_I64, or set LEVIPILOT_VERSION_DIR")
    return max(candidates, key=lambda path: path.stat().st_mtime)


class Mcp:
    """Minimal streamable-HTTP MCP client (just what the idalib tools need)."""

    def __init__(self, url: str = DEFAULT_URL, timeout: float = 120.0) -> None:
        self.url = url
        self.timeout = timeout
        self.session = ""

    # -- transport ---------------------------------------------------------
    def _post(self, payload: dict[str, Any], timeout: float | None = None) -> str:
        request = urllib.request.Request(self.url, data=json.dumps(payload).encode(), method="POST")
        request.add_header("Content-Type", "application/json")
        request.add_header("Accept", "application/json, text/event-stream")
        if self.session:
            request.add_header("mcp-session-id", self.session)
        with urllib.request.urlopen(request, timeout=timeout or self.timeout) as response:
            self.session = response.headers.get("mcp-session-id") or self.session
            return response.read().decode()

    @staticmethod
    def _unpack(raw: str) -> Any:
        chunk = raw.split("data: ")[-1].strip().splitlines()[0]
        payload = json.loads(chunk)
        if "error" in payload:
            raise IdaError(str(payload["error"]))
        result = payload.get("result", {})
        if result.get("isError"):
            content = result.get("content") or [{}]
            raise IdaError(content[0].get("text", "tool error"))
        content = result.get("content") or []
        text = content[0].get("text", "") if content else json.dumps(result)
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return text

    @staticmethod
    def _extract_download_url(raw: str, parsed: Any) -> str | None:
        if isinstance(parsed, dict):
            meta = parsed.get("_meta")
            if isinstance(meta, dict):
                ida_meta = meta.get("ida_mcp")
                if isinstance(ida_meta, dict) and isinstance(ida_meta.get("download_url"), str):
                    return ida_meta["download_url"]
        try:
            chunk = raw.split("data: ")[-1].strip().splitlines()[0]
            payload = json.loads(chunk)
            result = payload.get("result", {})
            if isinstance(result, dict):
                meta = result.get("_meta")
                if isinstance(meta, dict):
                    ida_meta = meta.get("ida_mcp")
                    if isinstance(ida_meta, dict) and isinstance(ida_meta.get("download_url"), str):
                        return ida_meta["download_url"]
        except Exception:
            pass
        return None

    def _fetch_download(self, download_url: str, timeout: float | None = None) -> Any:
        target = urllib.parse.urljoin(self.url, download_url)
        request = urllib.request.Request(target, method="GET")
        with urllib.request.urlopen(request, timeout=timeout or self.timeout) as response:
            body = response.read().decode("utf-8", "replace")
        try:
            return json.loads(body)
        except json.JSONDecodeError:
            return body

    def initialize(self, timeout: float = 10.0) -> None:
        self._post(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "levipilot", "version": "0"},
                },
            },
            timeout=timeout,
        )

    def call(self, name: str, timeout: float | None = None, **arguments: Any) -> Any:
        if not self.session:
            self.initialize(timeout=30.0)
        raw = self._post(
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": name, "arguments": arguments},
            },
            timeout=timeout,
        )
        parsed = self._unpack(raw)
        download_url = self._extract_download_url(raw, parsed)
        if download_url:
            return self._fetch_download(download_url, timeout=timeout)
        return parsed

    # -- convenience -------------------------------------------------------
    def list_sessions(self) -> list[dict[str, Any]]:
        reply = self.call("idb_list")
        return reply.get("sessions", []) if isinstance(reply, dict) else []

    def session_healthy(self, database: str) -> bool:
        try:
            self.call("server_health", database=database, timeout=30.0)
            return True
        except Exception:
            return False

    def tools(self) -> list[str]:
        raw = self._post({"jsonrpc": "2.0", "id": 3, "method": "tools/list", "params": {}})
        payload = json.loads(raw.split("data: ")[-1].strip().splitlines()[0])
        return [tool["name"] for tool in payload["result"]["tools"]]


def endpoint_alive(url: str = DEFAULT_URL, timeout: float = 3.0) -> bool:
    host, _, port = url.split("//", 1)[1].split("/", 1)[0].partition(":")
    try:
        with socket.create_connection((host, int(port or 80)), timeout=timeout):
            return True
    except OSError:
        return False


def log_tail(log: Path | None = None, lines: int = 6) -> str:
    """Last lines of the supervisor log, for error messages."""
    try:
        text = (log or LOG).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return "  (no log)"
    return "\n".join("  " + line for line in text[-lines:])


def urls_from_log(log: Path | None = None) -> list[str]:
    """Endpoints the supervisor announced, newest last (we own this log)."""
    try:
        text = (log or LOG).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    found = re.findall(r"http://127\.0\.0\.1:(\d+)/mcp", text)
    return [f"http://127.0.0.1:{port}/mcp" for port in dict.fromkeys(found)]


def discover_url() -> str:
    """First endpoint that answers: env override, our supervisor log, known ports."""
    explicit = os.environ.get("IDA_MCP_URL")
    if explicit and endpoint_alive(explicit):
        return explicit
    for url in urls_from_log():
        if endpoint_alive(url):
            return url
    for port in KNOWN_PORTS:
        url = f"http://127.0.0.1:{port}/mcp"
        if endpoint_alive(url):
            return url
    return DEFAULT_URL


def start_supervisor(i64: Path, *, log: Path | None = None, wait: float = 0.0) -> None:
    """Spawn the supervisor detached; optionally wait until the port answers."""
    if endpoint_alive(discover_url()):
        print(f"supervisor already listening on {discover_url()}", file=sys.stderr)
        return
    if not i64.exists():
        raise IdaError(f"database not found: {i64}")
    log = log or LOG
    log.parent.mkdir(parents=True, exist_ok=True)
    handle = log.open("ab")
    creation = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    # The worker's *initial* open runs under this timeout (60 s by default) and a
    # multi-GB database needs minutes: without it the supervisor dies with
    # "Tool timed out after 60.00s" before the endpoint ever binds.
    env = dict(os.environ)
    env["IDA_MCP_TOOL_TIMEOUT_SEC"] = str(int(CALL_TIMEOUT))
    subprocess.Popen(
        [
            sys.executable,
            "-m",
            "ida_pro_mcp.idalib_supervisor",
            "--verbose",
            "--port",
            str(PORT),
            str(i64),
        ],
        env=env,
        stdout=handle,
        stderr=handle,
        stdin=subprocess.DEVNULL,
        creationflags=creation,
        close_fds=True,
    )
    print(f"supervisor spawned; log -> {log}", file=sys.stderr)
    deadline = time.monotonic() + wait
    while wait and time.monotonic() < deadline:
        url = discover_url()
        if endpoint_alive(url):
            print(f"endpoint is up: {url}", file=sys.stderr)
            return
        time.sleep(3.0)


def load_cache(url: str) -> str:
    try:
        data = json.loads(CACHE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return ""
    return str(data.get("database", "")) if data.get("url") == url else ""


def store_cache(url: str, database: str, path: Path) -> None:
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    CACHE.write_text(
        json.dumps({"url": url, "database": database, "path": str(path)}, indent=1),
        encoding="utf-8",
    )


def _session_path(session: dict[str, Any]) -> str:
    return str(session.get("input_path") or session.get("filename") or "")


def live_session(mcp: Mcp, i64: Path) -> str | None:
    """Return the id of a live session for `i64`, opening nothing.

    The supervisor respawns its worker on its own, so the cached id goes
    stale while the database stays open. Adopting the live session keeps the
    driver from issuing a second `idb_open`: the database lock rejects that
    within seconds and the supervisor logs `Failed to open database`, which
    reads exactly like a broken `.i64`.
    """
    cached = load_cache(mcp.url)
    sessions = [s for s in mcp.list_sessions() if s.get("session_id")]
    for session in sessions:
        if str(session["session_id"]) == cached:
            return str(session["session_id"])
    # `input_path` is the absolute path we asked for; some builds report only
    # the file name, which is ambiguous across versions, so fall back to that
    # only when a single session is up.
    exact = [s for s in sessions if _session_path(s) == str(i64)]
    matches = exact or (sessions if len(sessions) == 1 else [])
    if not matches:
        return None
    idle = [s for s in matches if not s.get("busy")] or matches
    database = str(idle[0]["session_id"])
    store_cache(mcp.url, database, i64)
    return database


def open_session(mcp: Mcp, i64: Path, *, wait: float = 900.0) -> str:
    """Open the database and return the session id, tolerating a dropped reply."""
    adopted = live_session(mcp, i64)
    if adopted:
        print(f"reusing session {adopted}", file=sys.stderr)
        return adopted
    try:
        mcp.call("idb_open", input_path=str(i64), timeout=60.0)
    except (IdaError, urllib.error.URLError, TimeoutError, OSError) as exc:
        # Expected on a cold database: the worker keeps loading after the reply dies.
        print(f"idb_open reply lost ({exc}); polling for the session", file=sys.stderr)
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        sessions = [s for s in mcp.list_sessions() if s.get("session_id")]
        if sessions:
            database = str(sessions[0]["session_id"])
            store_cache(mcp.url, database, i64)
            print(f"session {database} ready", file=sys.stderr)
            return database
        time.sleep(5.0)
    raise IdaError(f"no session appeared within {wait:.0f}s. Supervisor log tail:\n{log_tail()}")


def clear_cache(url: str) -> None:
    try:
        data = json.loads(CACHE.read_text(encoding="utf-8"))
        if isinstance(data, dict) and url in data:
            del data[url]
            CACHE.write_text(json.dumps(data, indent=1), encoding="utf-8")
    except (OSError, json.JSONDecodeError):
        pass


_F32_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9_.])(0x[0-9A-Fa-f]{8}|-?\d{9,10})(?![A-Za-z0-9_])")


def annotate_f32_literals(code: str) -> str:
    """Append ``/* 0x........ = <float>f */`` comments on IEEE-754 float32 integer literals."""
    out_lines: list[str] = []
    for line in code.splitlines():
        if "/* 0x" in line:
            out_lines.append(line)
            continue

        def _repl(match: re.Match[str]) -> str:
            token = match.group(1)
            try:
                val = int(token, 16) if token.lower().startswith("0x") else int(token, 10)
            except ValueError:
                return token
            if val < -0x80000000 or val > 0xFFFFFFFF:
                return token
            u32 = val & 0xFFFFFFFF
            if not (0x38000000 <= u32 <= 0x4E000000 or 0xB8000000 <= u32 <= 0xCE000000):
                return token
            fval = struct.unpack("<f", struct.pack("<I", u32))[0]
            if not (1e-5 <= abs(fval) <= 1e7):
                return token
            formatted = f"{fval:.7g}"
            if "." not in formatted and "e" not in formatted:
                formatted += ".0"
            return f"{token} /* {u32:#010x} = {formatted}f */"

        out_lines.append(_F32_TOKEN_RE.sub(_repl, line))
    return "\n".join(out_lines) + ("\n" if code.endswith("\n") else "")


def _warn_large_function(address: str, *, threshold: int = 16384) -> None:
    try:
        from driver import pe_map

        with pe_map.PeImage(pe_map.default_exe()) as image:
            span = image.function_at(int(address, 0))
            if span is not None and (span[1] - span[0]) > threshold:
                size = span[1] - span[0]
                print(
                    f"warning: function {address} is {size} bytes (>{threshold} B); "
                    "Hex-Rays may time out — consider `py -3.11 driver/pe_map.py --func "
                    f"{address}`",
                    file=sys.stderr,
                )
    except Exception:
        pass


def _supervisor_pids_for_port(port: int) -> list[int]:
    """Return PIDs of HTTP ``ida-mcp`` supervisors explicitly bound to ``--port <port>``."""
    try:
        res = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                "Get-CimInstance Win32_Process | Where-Object { "
                "$_.CommandLine -and $_.CommandLine -like '*ida*--port*' -and "
                "$_.CommandLine -notlike '*--stdio*' } | "
                "Select-Object ProcessId,CommandLine | ConvertTo-Json -Compress",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
            timeout=15,
        )
    except OSError:
        return []
    raw = (res.stdout or "").strip()
    if not raw:
        return []
    rows = json.loads(raw)
    if isinstance(rows, dict):
        rows = [rows]
    pids: list[int] = []
    port_pat = re.compile(rf"--port(?:=|\s+){port}\b")
    for row in rows:
        cmdline = str(row.get("CommandLine") or "")
        if "--stdio" in cmdline:
            continue
        if port_pat.search(cmdline):
            pids.append(int(row["ProcessId"]))
    return pids


def stop_supervisor(*, port: int | None = None) -> dict[str, Any]:
    """Close open IDB sessions cleanly, then stop the ``--port`` HTTP supervisor."""
    url = f"http://127.0.0.1:{port}/mcp" if port is not None else discover_url()
    parsed = urllib.parse.urlparse(url)
    target_port = port if port is not None else (parsed.port or PORT)
    closed: list[str] = []
    if endpoint_alive(url):
        mcp = Mcp(url)
        mcp.initialize(timeout=30.0)
        for session in mcp.list_sessions():
            sid = str(session.get("session_id") or "")
            if not sid:
                continue
            mcp.call("idb_close", database=sid, save=True, timeout=120.0)
            closed.append(sid)
        clear_cache(url)
    pids = _supervisor_pids_for_port(target_port)
    stopped: list[int] = []
    for pid in pids:
        res = subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True, check=False)
        if res.returncode == 0:
            stopped.append(pid)
    return {"url": url, "port": target_port, "closed": closed, "stopped_pids": stopped}


def connect(
    *, open_if_needed: bool = True, wait: float = 900.0, i64: Path | None = None
) -> tuple[Mcp, str]:
    """Return a client plus a live session id (opening one when needed)."""
    mcp = Mcp(discover_url())
    if not endpoint_alive(mcp.url):
        raise IdaError("IDA MCP endpoint is down; run `py -3.11 driver/ida.py start` first")
    mcp.initialize(timeout=30.0)
    resolved_i64 = i64 or default_i64()
    session = live_session(mcp, resolved_i64)
    if session and mcp.session_healthy(session):
        return mcp, session
    if not open_if_needed:
        raise IdaError("no live session; run `py -3.11 driver/ida.py open`")
    return mcp, open_session(mcp, resolved_i64, wait=wait)


def call(tool: str, *, i64: Path | None = None, **arguments: Any) -> Any:
    """Call a tool, re-opening the session once if it turns out to be stale."""
    mcp, session = connect(i64=i64)
    try:
        return mcp.call(tool, database=session, **arguments)
    except IdaError as exc:
        if "not reachable" in str(exc):
            print("session went stale; re-opening", file=sys.stderr)
            session = open_session(mcp, i64 or default_i64(), wait=900.0)
            try:
                return mcp.call(tool, database=session, **arguments)
            except IdaError as retry_exc:
                hint = TOOL_SCHEMA_HINTS.get(tool)
                if hint:
                    raise IdaError(
                        f"{retry_exc}\n  expected schema for {tool}: {hint}"
                    ) from retry_exc
                raise
        hint = TOOL_SCHEMA_HINTS.get(tool)
        if hint:
            raise IdaError(f"{exc}\n  expected schema for {tool}: {hint}") from exc
        raise


def main() -> int:
    epilog = "Tool argument schemas:\n" + "\n".join(
        f"  {k:12s} {v}" for k, v in TOOL_SCHEMA_HINTS.items()
    )
    parser = argparse.ArgumentParser(
        description=__doc__.splitlines()[0],
        epilog=epilog,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "action",
        choices=[
            "status",
            "start",
            "open",
            "stop",
            "tools",
            "decompile",
            "disasm",
            "xrefs",
            "callers",
            "call",
        ],
    )
    parser.add_argument("target", nargs="?", help="address or tool name")
    parser.add_argument("--i64", type=Path, default=None)
    parser.add_argument("--port", type=int, default=None, help="HTTP supervisor port for stop")
    parser.add_argument("--args", default="{}", help="JSON arguments for `call`")
    parser.add_argument("--wait", type=float, default=900.0, help="seconds to wait for a session")
    parser.add_argument("--out", type=Path, default=None, help="write the result to a file")
    parser.add_argument(
        "--no-annotate-f32",
        action="store_true",
        help="disable inline float32 literal annotations in decompile output",
    )
    args = parser.parse_args()

    if args.action == "status":
        url = discover_url()
        alive = endpoint_alive(url)
        print(f"endpoint {url}: {'up' if alive else 'down'}")
        if alive:
            mcp = Mcp(url)
            mcp.initialize(timeout=30.0)
            for session in mcp.list_sessions():
                print(
                    f"  session {session.get('session_id')}  "
                    f"pid {session.get('worker_pid')}  busy {session.get('busy')}  "
                    f"{session.get('filename')}"
                )
            print(f"  cached: {load_cache(mcp.url) or '(none)'}")
        return 0

    if args.action == "start":
        start_supervisor(args.i64 or default_i64(), wait=max(args.wait, 1.0))
        url = discover_url()
        print(f"supervisor {'ready on ' + url if endpoint_alive(url) else 'not answering yet'}")
        return 0

    if args.action == "stop":
        info = stop_supervisor(port=args.port)
        print(json.dumps(info, ensure_ascii=False))
        return 0

    if args.action == "open":
        mcp = Mcp(discover_url())
        if not endpoint_alive(mcp.url):
            raise IdaError("start the supervisor first")
        mcp.initialize(timeout=30.0)
        database = open_session(mcp, args.i64 or default_i64(), wait=args.wait)
        print(database)
        return 0

    if args.action == "tools":
        mcp = Mcp(discover_url())
        mcp.initialize(timeout=30.0)
        print("\n".join(mcp.tools()))
        return 0

    if args.action == "call":
        if not args.target:
            parser.error("call needs a tool name")
        result = call(args.target, i64=args.i64, **json.loads(args.args))
    else:
        if not args.target:
            parser.error(f"{args.action} needs an address")
        address = args.target if args.target.startswith("0x") else hex(int(args.target, 0))
        if args.action == "decompile":
            _warn_large_function(address)
            result = call("decompile", i64=args.i64, addr=address, include_addresses=False)
        elif args.action == "disasm":
            result = call("disasm", i64=args.i64, addr=address)
        elif args.action == "xrefs":
            result = call("xrefs_to", i64=args.i64, addrs=[address])
        else:
            result = call("xrefs_to", i64=args.i64, addrs=[address])
            rows = result[0].get("xrefs", []) if isinstance(result, list) and result else []
            result = [row for row in rows if row.get("type") == "code"]

    text = result.get("code", result) if isinstance(result, dict) else result
    text = text if isinstance(text, str) else json.dumps(text, ensure_ascii=False, indent=1)
    if args.action == "decompile" and not args.no_annotate_f32:
        text = annotate_f32_literals(text)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8")
        print(f"wrote {args.out} ({len(text)} chars)")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
