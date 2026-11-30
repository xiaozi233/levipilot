from __future__ import annotations

import json
import os
import socket
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from driver import ida


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class LogDiscoveryTests(unittest.TestCase):
    def test_urls_from_log(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / "sup.log"
            log.write_text(
                "INFO:zeromcp.mcp:  Streamable HTTP: http://127.0.0.1:8745/mcp\n"
                "INFO:zeromcp.mcp:  SSE: http://127.0.0.1:8745/sse\n"
                "INFO:zeromcp.mcp:  Streamable HTTP: http://127.0.0.1:13337/mcp\n",
                encoding="utf-8",
            )
            self.assertEqual(
                ida.urls_from_log(log),
                ["http://127.0.0.1:8745/mcp", "http://127.0.0.1:13337/mcp"],
            )

    def test_missing_log_is_empty(self) -> None:
        self.assertEqual(ida.urls_from_log(Path("does-not-exist.log")), [])
        self.assertIn("no log", ida.log_tail(Path("does-not-exist.log")))

    def test_log_tail_keeps_last_lines(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / "sup.log"
            log.write_text("a\nb\nc\nd\n", encoding="utf-8")
            self.assertEqual(ida.log_tail(log, lines=2), "  c\n  d")


class EndpointTests(unittest.TestCase):
    def test_endpoint_alive(self) -> None:
        with socket.socket() as server:
            server.bind(("127.0.0.1", 0))
            server.listen(1)
            port = server.getsockname()[1]
            self.assertTrue(ida.endpoint_alive(f"http://127.0.0.1:{port}/mcp"))
        closed = free_port()
        self.assertFalse(ida.endpoint_alive(f"http://127.0.0.1:{closed}/mcp"))


class CacheTests(unittest.TestCase):
    def test_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            original = ida.CACHE
            ida.CACHE = Path(directory) / "ida-session.json"
            try:
                self.assertEqual(ida.load_cache("http://a/mcp"), "")
                ida.store_cache("http://a/mcp", "abc123", Path("db.i64"))
                self.assertEqual(ida.load_cache("http://a/mcp"), "abc123")
                # A different endpoint must not reuse the cached session.
                self.assertEqual(ida.load_cache("http://b/mcp"), "")
                data = json.loads(ida.CACHE.read_text(encoding="utf-8"))
                self.assertEqual(data["database"], "abc123")
            finally:
                ida.CACHE = original


class _StubMcp:
    """Stands in for Mcp: one failed open, then a session appears."""

    url = "http://stub/mcp"

    def __init__(self, sessions_after: int = 2) -> None:
        self.calls: list[str] = []
        self._polls = 0
        self._sessions_after = sessions_after

    def call(self, name: str, timeout: float | None = None, **arguments: Any) -> Any:
        self.calls.append(name)
        if name == "idb_open":
            raise ida.IdaError("WinError 10054")
        return {}

    def list_sessions(self) -> list[dict[str, Any]]:
        self._polls += 1
        if self._polls < self._sessions_after:
            return []
        return [{"session_id": "s1", "worker_pid": 1}]


class OpenSessionTests(unittest.TestCase):
    def test_survives_a_lost_open_reply(self) -> None:
        stub = _StubMcp()
        with tempfile.TemporaryDirectory() as directory:
            original = ida.CACHE
            ida.CACHE = Path(directory) / "session.json"
            try:
                database = ida.open_session(stub, Path("db.i64"), wait=30.0)  # type: ignore[arg-type]
                self.assertEqual(database, "s1")
                self.assertIn("idb_open", stub.calls)
                self.assertEqual(ida.load_cache(stub.url), "s1")
            finally:
                ida.CACHE = original

    def test_reports_log_when_no_session_appears(self) -> None:
        stub = _StubMcp(sessions_after=10**9)
        with tempfile.TemporaryDirectory() as directory:
            original_cache, original_log = ida.CACHE, ida.LOG
            ida.CACHE = Path(directory) / "session.json"
            ida.LOG = Path(directory) / "sup.log"
            ida.LOG.write_text("Failed to open initial binary\n", encoding="utf-8")
            try:
                with self.assertRaises(ida.IdaError) as caught:
                    ida.open_session(stub, Path("db.i64"), wait=0.0)  # type: ignore[arg-type]
                self.assertIn("Failed to open initial binary", str(caught.exception))
            finally:
                ida.CACHE, ida.LOG = original_cache, original_log


class _LiveStub:
    """Stands in for Mcp with a fixed set of already-open sessions."""

    url = "http://stub/mcp"

    def __init__(self, sessions: list[dict[str, Any]]) -> None:
        self.sessions = sessions
        self.calls: list[str] = []

    def call(self, name: str, timeout: float | None = None, **arguments: Any) -> Any:
        self.calls.append(name)
        if name == "idb_open":
            raise ida.IdaError("Failed to open database")
        return {}

    def list_sessions(self) -> list[dict[str, Any]]:
        return [dict(session) for session in self.sessions]


class LiveSessionTests(unittest.TestCase):
    def setUp(self) -> None:
        self._directory = tempfile.TemporaryDirectory()
        self.addCleanup(self._directory.cleanup)
        original = ida.CACHE
        ida.CACHE = Path(self._directory.name) / "session.json"
        self.addCleanup(setattr, ida, "CACHE", original)

    def test_adopts_the_live_session_instead_of_opening_a_second_one(self) -> None:
        i64 = Path("D:/versions/1.26.51.01/Minecraft.Windows.exe.i64")
        stub = _LiveStub([{"session_id": "s1", "input_path": str(i64), "busy": False}])
        database = ida.open_session(stub, i64, wait=0.0)  # type: ignore[arg-type]
        self.assertEqual(database, "s1")
        self.assertNotIn("idb_open", stub.calls)
        self.assertEqual(ida.load_cache(stub.url), "s1")

    def test_prefers_the_cached_session_when_it_is_still_up(self) -> None:
        i64 = Path("db.i64")
        ida.store_cache(_LiveStub.url, "s2", i64)
        stub = _LiveStub(
            [
                {"session_id": "s1", "input_path": str(i64)},
                {"session_id": "s2", "input_path": str(i64)},
            ]
        )
        self.assertEqual(ida.live_session(stub, i64), "s2")  # type: ignore[arg-type]

    def test_a_session_for_another_database_is_not_adopted(self) -> None:
        stub = _LiveStub(
            [
                {"session_id": "s1", "input_path": "D:/a/Minecraft.Windows.exe.i64"},
                {"session_id": "s2", "input_path": "D:/b/Minecraft.Windows.exe.i64"},
            ]
        )
        self.assertIsNone(ida.live_session(stub, Path("D:/c/Minecraft.Windows.exe.i64")))

    def test_a_busy_session_is_skipped_when_another_one_is_free(self) -> None:
        i64 = Path("db.i64")
        stub = _LiveStub(
            [
                {"session_id": "s1", "input_path": str(i64), "busy": True},
                {"session_id": "s2", "input_path": str(i64), "busy": False},
            ]
        )
        self.assertEqual(ida.live_session(stub, i64), "s2")  # type: ignore[arg-type]

    def test_a_lone_session_without_a_path_is_adopted(self) -> None:
        stub = _LiveStub([{"session_id": "s1", "worker_pid": 1}])
        self.assertEqual(ida.live_session(stub, Path("db.i64")), "s1")  # type: ignore[arg-type]


class Stage4IdaEnhancementsTests(unittest.TestCase):
    def test_default_i64_checks_instances_and_version_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            inst_i64 = (
                root
                / "local"
                / "LeviLauncher"
                / "Instances"
                / "1.26.51.01"
                / "Minecraft.Windows.exe.i64"
            )
            inst_i64.parent.mkdir(parents=True)
            inst_i64.write_bytes(b"I64")
            with mock.patch.dict(
                os.environ,
                {
                    "IDA_I64": "",
                    "LEVIPILOT_VERSION_DIR": "",
                    "LOCALAPPDATA": str(root / "local"),
                    "APPDATA": str(root / "roaming"),
                },
                clear=False,
            ):
                self.assertEqual(ida.default_i64(), inst_i64)

            ver_dir = root / "ver"
            ver_i64 = ver_dir / "Minecraft.Windows.exe.i64"
            ver_i64.parent.mkdir(parents=True)
            ver_i64.write_bytes(b"I64")
            with mock.patch.dict(
                os.environ,
                {"IDA_I64": "", "LEVIPILOT_VERSION_DIR": str(ver_dir)},
                clear=False,
            ):
                self.assertEqual(ida.default_i64(), ver_i64)

    def test_annotate_f32_literals_and_schema_hints(self) -> None:
        code = "  v3 = 1130430464;\n  v4 = -1102263091;\n  ptr = 0x140001000;\n"
        annotated = ida.annotate_f32_literals(code)
        self.assertIn("1130430464 /* 0x43610000 = 225.0f */", annotated)
        self.assertIn("-1102263091 /* 0xbe4ccccd = -0.2f */", annotated)
        self.assertIn("0x140001000;", annotated)
        self.assertEqual(ida.annotate_f32_literals(annotated), annotated)

        mcp_stub = mock.MagicMock()
        mcp_stub.call.side_effect = ida.IdaError("bad args")
        with (
            mock.patch.object(ida, "connect", return_value=(mcp_stub, "sess1")) as mock_conn,
            self.assertRaisesRegex(ida.IdaError, "expected schema for get_bytes"),
        ):
            ida.call("get_bytes", i64=Path("D:/custom.i64"), addr="0x1")
        mock_conn.assert_called_once_with(i64=Path("D:/custom.i64"))

    def test_mcp_call_follows_download_url_and_stop_supervisor_port_filter(self) -> None:
        mcp = ida.Mcp("http://127.0.0.1:8745/mcp")
        mcp.session = "sess"
        rpc_reply = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 2,
                "result": {
                    "_meta": {"ida_mcp": {"download_url": "/downloads/full.json"}},
                    "content": [{"type": "text", "text": json.dumps({"code": "truncated..."})}],
                },
            }
        )
        with (
            mock.patch.object(mcp, "_post", return_value=rpc_reply),
            mock.patch.object(
                mcp, "_fetch_download", return_value={"code": "int __fastcall full() {}"}
            ) as fetch,
        ):
            res = mcp.call("decompile", addr="0x140001000")
        self.assertEqual(res, {"code": "int __fastcall full() {}"})
        fetch.assert_called_once_with("/downloads/full.json", timeout=None)

        ps_rows = json.dumps(
            [
                {"ProcessId": 111, "CommandLine": "ida-mcp --stdio"},
                {"ProcessId": 222, "CommandLine": "ida-mcp --port 8745 --headless"},
                {"ProcessId": 333, "CommandLine": "ida-mcp --port 9999"},
            ]
        )
        with mock.patch.object(
            ida.subprocess, "run", return_value=mock.MagicMock(stdout=ps_rows, returncode=0)
        ):
            self.assertEqual(ida._supervisor_pids_for_port(8745), [222])


if __name__ == "__main__":
    unittest.main()
