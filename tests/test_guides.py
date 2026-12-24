"""Keep the public machine-readable guide and the CLI in sync."""

import contextlib
import io
import json
from pathlib import Path
import re
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import codex_browser_fix as fix  # noqa: E402


class Guides(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.info = json.loads((ROOT / "troubleshooting.json").read_bytes())

    def test_decision_table_covers_cli(self):
        source = (ROOT / "codex_browser_fix.py").read_text(encoding="utf-8")
        statuses = set(fix.NEXT)
        statuses.update(re.findall(r'"status": "([a-z_]+)"', source))
        statuses.add("rollback_ready")
        table = self.info["decision_table"]
        self.assertEqual({i["status"] for i in table}, statuses)
        self.assertTrue(all(i["action"] for i in table))
        self.assertFalse(self.info["cli"]["automatic_remediation"])

    def test_machine_commands_parse_but_are_not_executed(self):
        for name, item in self.info["cli"]["commands"].items():
            with self.subTest(command=name):
                prefix = "python -I -B .\\codex_browser_fix.py "
                self.assertTrue(item["command"].startswith(prefix))
                args = fix.arguments(item["command"].removeprefix(prefix).split())
                self.assertTrue(args.json)
                self.assertEqual(getattr(args, "apply", False), "requires" in item)

    def test_apply_must_be_spelled_out(self):
        for argv in (
            ["repair", "--app"],
            ["rollback", "0" * 16, "--a"],
            ["check", "--apply"],
            ["repair", "--log", "untrusted"],
            ["repair", "--force"],
        ):
            with (
                contextlib.redirect_stderr(io.StringIO()),
                self.assertRaises(SystemExit) as exc,
            ):
                fix.arguments(argv)
            self.assertEqual(exc.exception.code, 2)

    def test_limits_match(self):
        info = self.info["repair_limits"]
        self.assertEqual(info["failed_plugins"], sorted(fix.NAMES))
        self.assertEqual(info["desktop_browser"], fix.RELEASE)
        self.assertEqual(info["msix"], fix.PACKAGE.split("_")[1])
        self.assertEqual(info["architecture"], fix.PACKAGE.split("_")[2])
        self.assertEqual(info["max_age_seconds"], fix.MAX_AGE)
        self.assertTrue(fix.confirmed(self.info["diagnosis"]["probe_required"]))

    def test_examples_match_documented_contract(self):
        for item in self.info["synthetic_logs"]:
            text = io.StringIO()
            with contextlib.redirect_stdout(text):
                result = fix.main(
                    ["--json", "check", "--log", str(ROOT / item["file"])]
                )
            self.assertEqual(result, 0)
            data = json.loads(text.getvalue())
            self.assertEqual(data["status"], item["expected_status"])
            self.assertEqual(data["schema_version"], self.info["schema_version"])
            self.assertEqual(data["scope"], "file")
            self.assertEqual(data["version"], fix.VERSION)

    def test_conflict_probe_confirmed_and_sync_confirmed(self):
        cycle = fix.parse_log(
            (ROOT / "examples/recovered.txt").read_text(encoding="utf-8")
        )
        with (
            patch.object(fix, "windows"),
            patch.object(fix.time, "time", return_value=cycle.when + 1),
            patch.object(fix, "latest", return_value=cycle),
            patch.object(fix, "service_state", return_value="missing"),
        ):
            result = fix.dispatch(fix.arguments(["check"]))
        self.assertEqual(result["status"], "sync_confirmed")
        self.assertIn("installation", result["next"])
        self.assertNotIn("repair --apply", result["next"])

    def test_guide_links_and_keywords(self):
        for name in (
            "README.md",
            "README.zh-CN.md",
            "llms.txt",
            "docs/field-report.md",
        ):
            path = ROOT / name
            content = path.read_text(encoding="utf-8")
            for key in ("-4094", "6000", "browser-service.mjs", "52556", fix.RELEASE):
                self.assertIn(key, content, name)
            for href in re.findall(r"\]\(([^)]+)\)", content):
                if not href.startswith(("https://", "#")):
                    local = (path.parent / href.split("#")[0]).resolve()
                    self.assertTrue(
                        local.is_relative_to(ROOT) and local.is_file(), href
                    )
            self.assertEqual(content.count(chr(96) * 3) % 2, 0, name)

    def test_checksum(self):
        checksum = (ROOT / "SHA256SUMS").read_text(encoding="ascii").strip()
        self.assertEqual(
            checksum,
            fix.digest((ROOT / "codex_browser_fix.py").read_bytes())
            + "  codex_browser_fix.py",
        )


if __name__ == "__main__":
    unittest.main()
