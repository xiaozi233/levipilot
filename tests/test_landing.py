from __future__ import annotations

import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from driver import landing

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills" / "bedrock-re"


def run_landing(root: Path, *args: str) -> int:
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        return landing.main(["--findings-root", str(root), *args])


def begin(root: Path, case: str = "demo") -> int:
    return run_landing(root, "begin", "--case", case, "--goal", "unit test")


def probe(root: Path, case: str = "demo", scope: str = "unit") -> int:
    return run_landing(
        root,
        "probe",
        "--case",
        case,
        "--scope",
        scope,
        "--",
        sys.executable,
        "-c",
        "print('ok')",
    )


def write_claims(root: Path, claims: list[dict[str, object]]) -> Path:
    path = root / "claims.json"
    path.write_text(json.dumps({"claims": claims}), encoding="utf-8")
    return path


class LandingTests(unittest.TestCase):
    def test_begin_probe_claim_end_close(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(begin(root), 0)
            self.assertEqual(probe(root), 0)
            case_dir = root / "1.26.51.01" / "cases" / "demo"
            self.assertTrue((case_dir / "old-account.md").exists())
            claims = write_claims(
                root,
                [
                    {
                        "hypothesis": "probe writes stdout",
                        "result": "confirmed",
                        "evidence_tier": "code",
                        "static_closure": "probe branch mirrors stdout into .out",
                        "evidence": "[代码] branch; [实测] output contains ok",
                        "probe_ref": "r01-001",
                    }
                ],
            )
            self.assertEqual(run_landing(root, "claim", "--case", "demo", "--file", str(claims)), 0)
            self.assertEqual(run_landing(root, "end", "--case", "demo"), 0)
            case_dir = root / "1.26.51.01" / "cases" / "demo"
            facts = (case_dir / "facts.md").read_text(encoding="utf-8")
            resume = (case_dir / "resume.md").read_text(encoding="utf-8")
            self.assertIn("static closure", facts)
            self.assertIn("Confirmed", resume)
            self.assertEqual(
                run_landing(root, "close", "--case", "demo", "--skip-tests", "--skip-public"),
                0,
            )
            self.assertTrue((case_dir / "report.md").exists())

    def test_a_retracted_claim_stays_visible_in_the_resume(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(begin(root), 0)
            self.assertEqual(probe(root), 0)
            claims = write_claims(
                root,
                [
                    {
                        "hypothesis": "the gate is the jump key",
                        "result": "live-only",
                        "evidence_tier": "live",
                        "evidence": "[实测] no blip while the jump key is held down",
                    },
                    {
                        "hypothesis": "the gate is vy, not the jump key",
                        "result": "refuted",
                        "evidence_tier": "live",
                        "evidence": "[实测] levitation without jump still triggers it",
                        "erratum_of": "r01-002",
                    },
                ],
            )
            self.assertEqual(run_landing(root, "claim", "--case", "demo", "--file", str(claims)), 0)
            self.assertEqual(run_landing(root, "end", "--case", "demo"), 0)
            resume = (root / "1.26.51.01" / "cases" / "demo" / "resume.md").read_text(
                encoding="utf-8"
            )
            self.assertIn("Retracted / errata", resume)
            self.assertIn("erratum of r01-002", resume)
            # the withdrawn wording may only live under the erratum, never under Open
            head, _, retracted_part = resume.partition("## Retracted / errata")
            self.assertNotIn("the gate is the jump key", head)
            self.assertIn("原命题: the gate is the jump key", retracted_part)

    def test_confirmed_with_dynamic_only_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(begin(root), 0)
            self.assertEqual(probe(root), 0)
            claims = write_claims(
                root,
                [
                    {
                        "hypothesis": "only observed",
                        "result": "confirmed",
                        "evidence_tier": "live",
                        "evidence": "[实测] saw it",
                    }
                ],
            )
            self.assertEqual(
                run_landing(root, "claim", "--case", "demo", "--file", str(claims)),
                2,
            )

    def test_pending_gate_and_abandon(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(begin(root), 0)
            self.assertEqual(probe(root), 0)
            self.assertEqual(begin(root), 2)
            self.assertEqual(
                run_landing(root, "abandon", "--case", "demo", "--reason", "unit cleanup"),
                0,
            )
            self.assertEqual(begin(root), 0)

    def test_probe_records_scenario(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(begin(root), 0)
            self.assertEqual(
                run_landing(
                    root,
                    "probe",
                    "--case",
                    "demo",
                    "--scope",
                    "scenario test",
                    "--scenario",
                    "out/demo/scenario.jsonl",
                    "--",
                    sys.executable,
                    "-c",
                    "print('ok')",
                ),
                0,
            )
            journal = root / "1.26.51.01" / "cases" / "demo" / "journal.jsonl"
            record = json.loads(journal.read_text(encoding="utf-8").splitlines()[0])
            self.assertEqual(record["probe"]["scenario"], "out/demo/scenario.jsonl")

    def test_probe_requires_scope(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(begin(root), 0)
            self.assertEqual(
                run_landing(
                    root,
                    "probe",
                    "--case",
                    "demo",
                    "--",
                    sys.executable,
                    "-c",
                    "print('ok')",
                ),
                2,
            )

    def test_lint_report_rejects_confirmed_without_static_closure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            case_dir = root / "1.26.51.01" / "cases" / "bad"
            case_dir.mkdir(parents=True)
            record = {
                "id": "r01-001",
                "round": 1,
                "seq": 1,
                "ts": "2026-10-28T00:00:00Z",
                "version": "1.26.51.01",
                "case": "bad",
                "kind": "claim",
                "origin": "manual",
                "hypothesis": "only observed",
                "probe": None,
                "result": "confirmed",
                "evidence_tier": "code",
                "static_closure": None,
                "evidence": "[代码] nothing",
                "roles": {},
            }
            (case_dir / "journal.jsonl").write_text(json.dumps(record) + "\n", encoding="utf-8")
            lint = SKILL / "checks" / "lint_report.py"
            completed = subprocess.run(
                [
                    sys.executable,
                    str(lint),
                    "--findings-root",
                    str(root),
                    "--version",
                    "1.26.51.01",
                    "--case",
                    "bad",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(completed.returncode, 1)
            self.assertIn("static_closure", completed.stderr)

    def test_lint_report_rejects_pending_probe(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(begin(root), 0)
            self.assertEqual(probe(root), 0)
            lint = SKILL / "checks" / "lint_report.py"
            completed = subprocess.run(
                [
                    sys.executable,
                    str(lint),
                    "--findings-root",
                    str(root),
                    "--version",
                    "1.26.51.01",
                    "--case",
                    "demo",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(completed.returncode, 1)
            self.assertIn("pending", completed.stderr)


class SkillChecksTests(unittest.TestCase):
    def test_lint_skill(self) -> None:
        completed = subprocess.run(
            [sys.executable, str(SKILL / "checks" / "lint_skill.py")],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)

    def test_lint_public(self) -> None:
        completed = subprocess.run(
            [sys.executable, str(SKILL / "checks" / "lint_public.py")],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)

    def test_roles_check(self) -> None:
        completed = subprocess.run(
            [sys.executable, str(SKILL / "roles" / "resolve.py"), "--check"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("roles resolved", completed.stdout)

    def test_ida_dry_run(self) -> None:
        completed = subprocess.run(
            [
                sys.executable,
                str(SKILL / "tools" / "ida.py"),
                "--dry-run",
                "call",
                "decompile",
                "--args",
                '{"address":"0x141177690"}',
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("decompile", completed.stdout)


class ScrubPathsTests(unittest.TestCase):
    def test_workspace_and_profile_paths_are_dropped(self) -> None:
        home = str(Path.home())
        text = "\n".join(
            [
                'File "' + str(landing.ROOT) + '\\driver\\x.py", line 1',
                "site-packages at " + home + "\\AppData\\Roaming\\x",
                "plain line",
            ]
        )
        out = landing.scrub_paths(text)
        self.assertNotIn("mcbe-harness", out)
        self.assertNotIn("Users" + "\\", out)
        self.assertIn("driver\\x.py", out)
        self.assertIn("plain line", out)

    def test_empty_text_is_untouched(self) -> None:
        self.assertEqual(landing.scrub_paths(""), "")

    def test_claim_stdin_and_inline_modes(self) -> None:
        import io
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            landing.main(
                ["--findings-root", str(root), "begin", "--case", "demo", "--goal", "verify"]
            )
            payload = json.dumps(
                {
                    "hypothesis": "from stdin",
                    "result": "confirmed",
                    "evidence_tier": "code",
                    "static_closure": "fn 0x1000",
                    "evidence": "[代码] test",
                }
            )
            with patch.object(landing.sys, "stdin", io.StringIO(payload)):
                rc = landing.main(
                    ["--findings-root", str(root), "claim", "--case", "demo", "--stdin"]
                )
            self.assertEqual(rc, 0)

            rc = landing.main(
                [
                    "--findings-root",
                    str(root),
                    "claim",
                    "--case",
                    "demo",
                    "--hypothesis",
                    "inline claim",
                    "--result",
                    "live-only",
                    "--tier",
                    "live",
                    "--evidence",
                    "[实测] observed",
                ]
            )
            self.assertEqual(rc, 0)
            records = landing.read_journal(root, landing.DEFAULT_VERSION, "demo")
            claims = [r for r in records if r.get("kind") == "claim"]
            self.assertEqual([c["hypothesis"] for c in claims], ["from stdin", "inline claim"])

    def test_published_anchor_validation_and_end_close(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            landing.main(
                ["--findings-root", str(root), "begin", "--case", "demo", "--goal", "verify"]
            )
            bad = json.dumps(
                {
                    "hypothesis": "bad anchor",
                    "result": "confirmed",
                    "evidence_tier": "code",
                    "static_closure": "fn 0x1000",
                    "evidence": "[代码] test",
                    "published": "docs/notes/climb-blocks-12651.md#definitely-missing-anchor",
                }
            )
            with self.assertRaises(landing.LandingError):
                landing.validate_claim(json.loads(bad), set())

            good_anchor = "docs/notes/climb-blocks-12651.md#1-全游戏可攀爬方块清单代码-常量"
            rc = landing.main(
                [
                    "--findings-root",
                    str(root),
                    "claim",
                    "--case",
                    "demo",
                    "--hypothesis",
                    "valid anchor",
                    "--result",
                    "confirmed",
                    "--tier",
                    "code",
                    "--static-closure",
                    "fn 0x1000",
                    "--evidence",
                    "[代码] verified",
                    "--published",
                    good_anchor,
                ]
            )
            self.assertEqual(rc, 0)
            with (
                contextlib.redirect_stdout(io.StringIO()),
                contextlib.redirect_stderr(io.StringIO()),
            ):
                rc_end = landing.main(
                    [
                        "--findings-root",
                        str(root),
                        "end",
                        "--case",
                        "demo",
                        "--close",
                        "--skip-public",
                        "--skip-tests",
                    ]
                )
            self.assertEqual(rc_end, 0)
            case_data = landing.read_case(root, landing.DEFAULT_VERSION, "demo")
            self.assertEqual(case_data["status"], "closed")
            resume = (root / landing.DEFAULT_VERSION / "cases" / "demo" / "resume.md").read_text(
                encoding="utf-8"
            )
            self.assertIn("- closed", resume)

    def test_closed_case_with_live_only_claim_reports_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with (
                contextlib.redirect_stdout(io.StringIO()),
                contextlib.redirect_stderr(io.StringIO()),
            ):
                landing.main(
                    ["--findings-root", str(root), "begin", "--case", "live", "--goal", "measure"]
                )
                rc_claim = landing.main(
                    [
                        "--findings-root",
                        str(root),
                        "claim",
                        "--case",
                        "live",
                        "--hypothesis",
                        "measurement only",
                        "--result",
                        "live-only",
                        "--tier",
                        "live",
                        "--evidence",
                        "[实测] observed",
                    ]
                )
                rc_end = landing.main(
                    [
                        "--findings-root",
                        str(root),
                        "end",
                        "--case",
                        "live",
                        "--close",
                        "--skip-public",
                        "--skip-tests",
                    ]
                )
            self.assertEqual(rc_claim, 0)
            self.assertEqual(rc_end, 0)
            case_data = landing.read_case(root, landing.DEFAULT_VERSION, "live")
            self.assertEqual(case_data["status"], "closed")
            resume = (root / landing.DEFAULT_VERSION / "cases" / "live" / "resume.md").read_text(
                encoding="utf-8"
            )
            # The closed marker reflects the case status; the live-only claim is
            # still listed under "Open / pending" for the next investigator.
            self.assertIn("- closed", resume)
            self.assertIn("measurement only", resume)

    def test_lf_outputs_reopen_round_link_abandon_and_report_retraction(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src_py = root / "src_probe.py"
            src_py.write_bytes(b"print('hi')\r\n")
            with (
                contextlib.redirect_stdout(io.StringIO()),
                contextlib.redirect_stderr(io.StringIO()),
            ):
                rc_begin = landing.main(
                    ["--findings-root", str(root), "begin", "--case", "lf-case", "--goal", "g1"]
                )
                rc_probe = landing.main(
                    [
                        "--findings-root",
                        str(root),
                        "probe",
                        "--case",
                        "lf-case",
                        "--scope",
                        "s1",
                        "--",
                        sys.executable,
                        str(src_py),
                    ]
                )
            self.assertEqual(rc_begin, 0)
            self.assertEqual(rc_probe, 0)
            probe_copy = root / "1.26.51.01" / "cases" / "lf-case" / "probes" / "r01-001.py"
            out_copy = root / "1.26.51.01" / "cases" / "lf-case" / "probes" / "r01-001.out"
            self.assertNotIn(b"\r\n", probe_copy.read_bytes())
            self.assertNotIn(b"\r\n", out_copy.read_bytes())

            # Link r01-001 via decision, then claim + erratum, then close & reopen.
            with (
                contextlib.redirect_stdout(io.StringIO()),
                contextlib.redirect_stderr(io.StringIO()),
            ):
                rc_link = landing.main(
                    [
                        "--findings-root",
                        str(root),
                        "link",
                        "--case",
                        "lf-case",
                        "--probe",
                        "r01-001",
                        "--reason",
                        "used externally",
                    ]
                )
                rc_c1 = landing.main(
                    [
                        "--findings-root",
                        str(root),
                        "claim",
                        "--case",
                        "lf-case",
                        "--hypothesis",
                        "old value 1.5",
                        "--result",
                        "confirmed",
                        "--tier",
                        "code",
                        "--static-closure",
                        "fn 0x140001000",
                        "--evidence",
                        "[代码] old",
                        "--round",
                        "2",
                    ]
                )
                rc_c2 = landing.main(
                    [
                        "--findings-root",
                        str(root),
                        "claim",
                        "--case",
                        "lf-case",
                        "--hypothesis",
                        "fixed value 2.0",
                        "--result",
                        "confirmed",
                        "--tier",
                        "code",
                        "--static-closure",
                        "fn 0x140002000",
                        "--evidence",
                        "[代码] new",
                        "--erratum-of",
                        "r02-003",
                        "--round",
                        "2",
                    ]
                )
                rc_close = landing.main(
                    [
                        "--findings-root",
                        str(root),
                        "close",
                        "--case",
                        "lf-case",
                        "--skip-public",
                        "--skip-tests",
                    ]
                )
            self.assertEqual((rc_link, rc_c1, rc_c2, rc_close), (0, 0, 0, 0))
            case_dir = root / "1.26.51.01" / "cases" / "lf-case"
            report_bytes = (case_dir / "report.md").read_bytes()
            self.assertNotIn(b"\r\n", report_bytes)
            self.assertIn("已被 r02-004 撤回/勘误", report_bytes.decode("utf-8"))

            # Reopening a closed case via begin auto-increments current_round, and abandon stays out of Open/pending.
            with (
                contextlib.redirect_stdout(io.StringIO()),
                contextlib.redirect_stderr(io.StringIO()),
            ):
                landing.main(["--findings-root", str(root), "begin", "--case", "lf-case"])
                self.assertEqual(
                    landing.read_case(root, "1.26.51.01", "lf-case")["current_round"], 2
                )
                landing.main(
                    ["--findings-root", str(root), "reopen", "--case", "lf-case", "--round", "4"]
                )
                self.assertEqual(
                    landing.read_case(root, "1.26.51.01", "lf-case")["current_round"], 4
                )
                landing.main(
                    [
                        "--findings-root",
                        str(root),
                        "probe",
                        "--case",
                        "lf-case",
                        "--scope",
                        "to abandon",
                        "--",
                        sys.executable,
                        "-c",
                        "print(1)",
                    ]
                )
                landing.main(
                    [
                        "--findings-root",
                        str(root),
                        "abandon",
                        "--case",
                        "lf-case",
                        "--reason",
                        "retry",
                    ]
                )
                landing.main(["--findings-root", str(root), "end", "--case", "lf-case"])
            resume_text = (case_dir / "resume.md").read_text(encoding="utf-8")
            open_part = resume_text.split("## Open / pending", 1)[1].split("## ", 1)[0]
            self.assertNotIn("to abandon", open_part)

    def test_lint_report_check_anchors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            case_dir = root / "1.26.51.01" / "cases" / "anchor-bad"
            case_dir.mkdir(parents=True)
            record = {
                "id": "r01-001",
                "round": 1,
                "seq": 1,
                "ts": "2026-10-28T00:00:00Z",
                "version": "1.26.51.01",
                "case": "anchor-bad",
                "kind": "claim",
                "origin": "manual",
                "hypothesis": "stale anchor",
                "probe": None,
                "result": "confirmed",
                "evidence_tier": "code",
                "static_closure": "fn 0x1000",
                "evidence": "[代码] test",
                "published": "docs/notes/climb-blocks-12651.md#nonexistent-anchor-xyz",
                "roles": {},
            }
            (case_dir / "journal.jsonl").write_text(json.dumps(record) + "\n", encoding="utf-8")
            lint = SKILL / "checks" / "lint_report.py"
            without_flag = subprocess.run(
                [
                    sys.executable,
                    str(lint),
                    "--findings-root",
                    str(root),
                    "--version",
                    "1.26.51.01",
                    "--case",
                    "anchor-bad",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(without_flag.returncode, 0, without_flag.stderr)
            with_flag = subprocess.run(
                [
                    sys.executable,
                    str(lint),
                    "--findings-root",
                    str(root),
                    "--version",
                    "1.26.51.01",
                    "--case",
                    "anchor-bad",
                    "--check-anchors",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(with_flag.returncode, 1)
            self.assertIn("published anchor not found", with_flag.stderr)


if __name__ == "__main__":
    unittest.main()
