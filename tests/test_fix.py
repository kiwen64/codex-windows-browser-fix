"""All write tests use disposable profiles and synthetic bundles."""

import contextlib
import datetime as dt
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import codex_browser_fix as fix  # noqa: E402

FAILURE = (ROOT / "examples/failure.txt").read_text(encoding="utf-8")
SUCCESS = (ROOT / "examples/recovered.txt").read_text(encoding="utf-8")
PROOF = {
    "win32": 6000,
    "control_win32": 0,
    "stream_matches": True,
    "encrypted_source": True,
    "encrypted_control": False,
}


def cli(*args):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = fix.main([*args, "--json"])
    return code, json.loads(out.getvalue())


def make_source(root):
    source = root / "app/resources/plugins/openai-bundled"
    entries = []
    for name in sorted(fix.NAMES | {"deep-research"}):
        entries.append(
            {"name": name, "source": {"source": "local", "path": "./plugins/" + name}}
        )
        meta = {"name": name, "version": fix.RELEASE}
        fix.put(source / "plugins" / name / fix.PLUGIN, fix.encode(meta, True))
    fix.put(
        source / fix.MANIFEST,
        fix.encode({"name": "openai-bundled", "plugins": entries}, True),
    )
    for part in ("client", "service"):
        fix.put(
            source / f"plugins/browser/scripts/browser-{part}.mjs", b"// test fixture\n"
        )
    fix.put(source / fix.VISUAL, b"synthetic skill\n")
    fix.put(source / ".bundle-id", b"00000000-0000-4000-8000-000000000001\n")
    return source


def make_cycle(source):
    lines = FAILURE.splitlines()
    failures = [lines[1].replace("browser", name) for name in sorted(fix.NAMES)]
    lines[2] += (
        f' sourceMarketplaceRoot="{source}" targetMarketplaceRoot=~/{fix.MARKET}'
    )
    cycle = fix.parse_log("\n".join([lines[0], *failures, *lines[2:]]))
    cycle.started = time.time() - 12
    cycle.when = cycle.started + 2
    return cycle


class Logs(unittest.TestCase):
    def test_does_not_mistake_reconcile_for_success(self):
        cycle = fix.parse_log(FAILURE)
        self.assertTrue(cycle.finished)
        self.assertEqual(cycle.status, "copy_error")
        self.assertTrue(cycle.summary()["browser_copy_failed"])
        self.assertEqual(fix.parse_log(FAILURE.splitlines()[-1]).status, "inconclusive")

    def test_use_latest_only(self):
        self.assertEqual(
            fix.parse_log(FAILURE + "\n" + SUCCESS).status, "sync_confirmed"
        )
        self.assertEqual(fix.parse_log(SUCCESS + "\n" + FAILURE).status, "copy_error")
        self.assertEqual(
            fix.parse_log(SUCCESS + "\n" + FAILURE.splitlines()[0]).status,
            "inconclusive",
        )

    def test_wrong_cause(self):
        for variant in (
            FAILURE.replace("-4094", "-4048"),
            FAILURE.replace("UNKNOWN", "EACCES"),
            FAILURE.replace("phase=copy", "phase=metadata"),
            FAILURE.replace("syscall=copyfile", "syscall=open"),
        ):
            with self.subTest(variant=variant):
                self.assertEqual(fix.parse_log(variant).status, "other_failure")

    def test_no_bare_error_inference(self):
        self.assertEqual(
            fix.parse_log("UNKNOWN: unknown error, copyfile").status, "inconclusive"
        )
        self.assertEqual(
            fix.parse_log("Cannot find module browser-service.mjs").status,
            "inconclusive",
        )

    def test_success_requires_both_events(self):
        for variant in (
            SUCCESS.replace('"browser"', '"other"'),
            SUCCESS.replace("openai-bundled", "foreign"),
            SUCCESS.replace("plugin_marketplace_sync_completed", "disabled"),
            SUCCESS.replace("bundled_plugins_runtime_marketplace_reused", "disabled"),
        ):
            self.assertEqual(fix.parse_log(variant).status, "inconclusive")

    def test_file_mode_never_inspects_host(self):
        with (
            patch.object(fix, "registered_source", side_effect=AssertionError),
            patch.object(fix, "latest", side_effect=AssertionError),
        ):
            for file, status in (
                ("failure", "copy_error"),
                ("recovered", "sync_confirmed"),
            ):
                code, out = cli(
                    "check", "--log", str(ROOT / "examples" / (file + ".txt"))
                )
                self.assertEqual(
                    (code, out["status"], out["scope"]), (0, status, "file")
                )
                self.assertNotIn("browser_service", out)

    def test_no_paths_or_raw_text_in_json(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sensitive.txt"
            path.write_text(
                FAILURE.replace("browser", "private-sentinel"), encoding="utf-8"
            )
            code, out = cli("check", "--log", str(path))
            self.assertEqual(code, 0)
            self.assertNotIn("private-sentinel", str(out))
            self.assertNotIn("sensitive.txt", str(out))
            code, out = cli("check", "--log", str(path.parent / "private-sentinel"))
            self.assertEqual(code, 1)
            self.assertNotIn("private-sentinel", str(out))

    def test_no_args_is_read_only(self):
        with (
            patch.object(fix, "windows"),
            patch.object(fix, "latest", return_value=fix.Cycle()),
            patch.object(fix, "service_state", return_value="unknown"),
            patch.object(fix, "probe", side_effect=AssertionError),
        ):
            code, out = cli()
            self.assertEqual(
                (code, out["command"], out["status"]), (0, "check", "inconclusive")
            )

    def test_old_success_is_inconclusive(self):
        with (
            patch.object(fix, "windows"),
            patch.object(fix, "latest", return_value=fix.parse_log(SUCCESS)),
            patch.object(fix, "service_state", return_value="missing"),
            patch.object(fix.time, "time", return_value=2_000_000_000),
        ):
            self.assertEqual(cli("check")[1]["status"], "inconclusive")

    def test_confirmed_needs_encrypted_source_clean_control_and_exact_codes(self):
        self.assertTrue(fix.confirmed(PROOF))
        for key, value in (
            ("win32", 0),
            ("win32", 5),
            ("control_win32", 6000),
            ("stream_matches", False),
            ("encrypted_source", False),
            ("encrypted_control", True),
        ):
            self.assertFalse(fix.confirmed({**PROOF, key: value}))


class Sandbox(unittest.TestCase):
    def setUp(self):
        # MSIX sandbox TEMP may encrypt files or disallow directory renames.
        tmp = tempfile.TemporaryDirectory(dir=ROOT, prefix="fix-test-")
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / "Test User"
        self.target = self.home / fix.MARKET
        self.source = make_source(Path(tmp.name) / "Installed Store")
        self.cycle = make_cycle(self.source)
        self.config = self.home / ".codex/config.toml"
        self.settings = f'''[mcp_servers.node_repl.env]
BROWSER_USE_CODEX_APP_VERSION="{fix.RELEASE}"
SKY_ENABLE_AUDIO="0"
NODE_REPL_ENABLE_AUDIO="0"
CODEX_CLI_PATH={json.dumps(str(self.source.parents[1] / "codex.exe"))}
[plugins."browser@openai-bundled"]
enabled=true
[marketplaces.openai-bundled]
source_type="local"
source={json.dumps(str(self.target))}
'''
        fix.put(self.config, self.settings.encode())
        self.enterContext(
            patch.dict(os.environ, {"CODEX_HOME": str(self.home / ".codex")})
        )
        self.enterContext(patch.object(fix, "windows"))
        self.enterContext(
            patch.object(
                fix, "registered_source", return_value=(fix.PACKAGE, self.source)
            )
        )
        self.enterContext(patch.object(Path, "home", return_value=self.home))

    def test_probe_cleans_up(self):
        calls = []

        def copier(src, dst):
            calls.append(src)
            if len(calls) == 1:
                return 6000
            dst.write_bytes(src.read_bytes())
            return 0

        result = fix.probe(self.source, copy=copier, home=self.home)
        self.assertEqual(
            (result["win32"], result["control_win32"], result["stream_matches"]),
            (6000, 0, True),
        )
        self.assertEqual(len(calls), 2)
        self.assertFalse(calls[-1].exists())

    def test_real_log_selection_with_fake_directories(self):
        logs = (
            self.home
            / "AppData/Local/Packages"
            / fix.FAMILY
            / "LocalCache/Local/Codex/logs"
            / dt.date.today().strftime("%Y/%m/%d")
        )
        fix.put(logs / "codex-desktop-example-t0-0.log", SUCCESS.encode())
        fix.put(logs / "codex-desktop-example-t0-1.log", FAILURE.encode())
        self.assertEqual(fix.latest(self.home).status, "sync_confirmed")

    def test_unsupported_custom_destination(self):
        for attr, value in [
            ("source", str(self.home)),
            ("target", str(self.home)),
            ("started", 0),
            ("finished", False),
            ("invalid", True),
            ("write_count", "7"),
            ("write_events", 2),
            ("batches", {"a", "b"}),
            ("names", {"browser"}),
            ("synced", True),
        ]:
            with self.subTest(field=attr), patch.object(self.cycle, attr, value):
                with self.assertRaises(fix.Blocked):
                    fix.eligible(self.cycle, self.source, self.home, time.time())

    def test_rejects_stale_or_inflight_sync(self):
        for now in (
            self.cycle.when + 1,
            self.cycle.when - 1,
            self.cycle.when + fix.MAX_AGE + 1,
        ):
            with self.assertRaises(fix.Blocked):
                fix.eligible(self.cycle, self.source, self.home, now)

    def test_service_is_separate_from_marketplace(self):
        self.assertEqual(fix.service_state(self.home), "missing")
        folder = (
            self.home
            / ".codex/plugins/cache/openai-bundled/browser"
            / fix.RELEASE
            / "scripts"
        )
        fix.put(folder / "browser-service.mjs", b"// synthetic")
        self.assertEqual(fix.service_state(self.home), "present")

    def test_rejects_unexpected_plugin_source(self):
        data = fix.read_json(self.source / fix.MANIFEST)
        data["plugins"][0]["source"]["path"] = "../outside"
        (self.source / fix.MANIFEST).write_bytes(fix.encode(data))
        with self.assertRaises(fix.Blocked):
            fix.build_plan(self.source)

    def test_unsafe_stage_path(self):
        stage = self.home / "staged"
        with self.assertRaises(fix.Blocked):
            fix.stage_files(
                self.source, stage, {"../escape": fix.digest(b"")}, {"../escape": b""}
            )
        self.assertFalse((self.home / "escape").exists())

    def test_rejects_links_or_windows_junctions(self):
        link = self.home / "link"
        try:
            link.symlink_to(self.source, target_is_directory=True)
        except OSError:
            if sys.platform != "win32":
                raise
            # Exercise a real junction without requiring the symlink privilege.
            import _winapi

            try:
                _winapi.CreateJunction(str(self.source), str(link))
            except PermissionError:
                self.skipTest("Windows sandbox disallows both symlinks and junctions")
        with self.assertRaises(fix.Blocked):
            fix.local(self.home, link)


class Recovery(unittest.TestCase):
    def setUp(self):
        Sandbox.setUp(self)
        self.latest = self.enterContext(
            patch.object(fix, "latest", return_value=self.cycle)
        )
        self.probe = self.enterContext(patch.object(fix, "probe", return_value=PROOF))

    def old(self):
        fix.put(
            self.target / fix.MANIFEST,
            fix.encode({"name": "openai-bundled", "plugins": []}),
        )
        fix.put(self.target / "previous.txt", b"preserve this\n")

    def apply(self):
        code, result = cli("repair", "--apply")
        self.assertEqual((code, result["status"]), (0, "repaired"), result)
        return result["backup_id"]

    def test_roundtrip_both_states(self):
        for exists in (False, True):
            with self.subTest(previous=exists):
                if exists:
                    self.old()
                original = fix.snapshot(self.target)
                source_before = fix.snapshot(self.source)
                token = self.apply()
                self.assertEqual(fix.snapshot(self.source), source_before)
                self.assertEqual(self.config.read_bytes(), self.settings.encode())
                self.assertFalse((self.home / ".codex/plugins/cache").exists())
                self.assertEqual(
                    fix.snapshot(self.target),
                    fix.snapshot_id(fix.build_plan(self.source)[0]),
                )
                meta = fix.read_json(self.target / fix.KEY)
                self.assertEqual(
                    [p["name"] for p in meta["plugins"]], sorted(fix.NAMES)
                )
                self.assertFalse((self.target / "plugins/deep-research").exists())
                self.assertEqual(
                    fix.read_json(self.target / "plugins/visualize" / fix.PLUGIN)[
                        "bundledContentVariant"
                    ],
                    "live-disabled",
                )
                self.assertEqual(
                    cli("repair", "--apply")[1]["status"], "already_matches"
                )
                ref = fix.snapshot(self.home)
                self.assertEqual(cli("rollback", token)[1]["status"], "rollback_ready")
                self.assertEqual(fix.snapshot(self.home), ref)
                self.assertEqual(
                    cli("rollback", token, "--apply")[1]["status"], "restored"
                )
                self.assertEqual(fix.snapshot(self.target), original)
                self.assertEqual(cli("rollback", token, "--apply")[0], 2)

    def test_repair_preview_no_change(self):
        self.old()
        ref = fix.snapshot(self.home)
        code, result = cli("repair")
        self.assertEqual((code, result["status"]), (0, "repair_ready"))
        self.assertEqual(ref, fix.snapshot(self.home))
        self.assertFalse((self.home / ".codex-browser-fix").exists())

    def test_rejects_wrong_version(self):
        with patch.object(
            fix, "registered_source", return_value=("unknown", self.source)
        ):
            self.assertEqual(cli("repair", "--apply")[0], 2)
            self.probe.assert_not_called()

    def test_rejects_failed_control(self):
        self.probe.return_value = {**PROOF, "encrypted_control": True}
        self.assertEqual(cli("repair", "--apply")[0], 2)
        self.assertFalse(self.target.exists())

    def test_no_repair_when_successful(self):
        self.latest.return_value = fix.parse_log(SUCCESS)
        self.assertEqual(cli("repair", "--apply")[0], 2)
        self.probe.assert_not_called()

    def test_rejects_other_configuration(self):
        for change in (
            self.settings.replace("enabled=true", "enabled=false"),
            self.settings.replace('SKY_ENABLE_AUDIO="0"', 'SKY_ENABLE_AUDIO="1"'),
            self.settings.replace(fix.RELEASE, "stale"),
            self.settings.replace('openai-bundled"\n', 'unrelated"\n'),
            "invalid configuration",
        ):
            if change == self.settings:
                continue
            self.config.write_bytes(change.encode())
            self.assertEqual(cli("repair", "--apply")[0], 2)
        self.probe.assert_not_called()

    def test_rejects_custom_home(self):
        with patch.dict(os.environ, {"CODEX_HOME": str(self.home / "custom")}):
            self.assertEqual(cli("repair", "--apply")[0], 2)

    def test_busy(self):
        (self.target.parent / "openai-bundled.staging-123").mkdir(parents=True)
        self.assertEqual(cli("repair", "--apply")[0], 2)
        self.assertFalse(self.target.exists())

    def test_rejects_arbitrary_destination(self):
        fix.put(self.target / fix.MANIFEST, fix.encode({"name": "something-else"}))
        self.assertEqual(cli("repair", "--apply")[0], 2)
        self.assertEqual(
            fix.read_json(self.target / fix.MANIFEST)["name"], "something-else"
        )

    def test_rollback_integrity(self):
        self.old()
        token = self.apply()
        for path in [
            self.target,
            self.home / ".codex-browser-fix" / token / "original",
        ]:
            marker = path / "touched"
            fix.put(marker, b"unexpected change")
            self.assertEqual(cli("rollback", token, "--apply")[0], 2)
            self.assertTrue(marker.exists())
            marker.unlink()
        with patch.object(fix, "registered_source", return_value=("new", self.source)):
            self.assertEqual(cli("rollback", token, "--apply")[0], 2)

    def test_rollback_path_rejected(self):
        for token in ("..", "../backup", "1234567890abcdef/", "f" * 15, "X" * 16):
            self.assertEqual(cli("rollback", token, "--apply")[0], 2)

    def test_detects_state_change_before_publish(self):
        self.old()
        before = fix.snapshot(self.target)
        self.latest.side_effect = [self.cycle, fix.parse_log(SUCCESS)]
        self.assertEqual(cli("repair", "--apply")[0], 2)
        self.assertEqual(fix.snapshot(self.target), before)

    def test_locks_restore_old_directory(self):
        self.old()
        before = fix.snapshot(self.target)
        original_rename = Path.rename

        def locked(stage, dest):
            if stage.name == "staged":
                raise PermissionError("fixture")
            return original_rename(stage, dest)

        with patch.object(Path, "rename", locked):
            self.assertEqual(cli("repair", "--apply")[0], 1)
        self.assertEqual(fix.snapshot(self.target), before)

    def test_verification_failure_undoes_only_our_stage(self):
        self.old()
        before = fix.snapshot(self.target)
        original_rename = Path.rename

        def corrupt(stage, dest):
            result = original_rename(stage, dest)
            if stage.name == "staged":
                fix.put(dest / "test.txt", b"fault")
            return result

        with patch.object(Path, "rename", corrupt):
            self.assertEqual(cli("repair", "--apply")[0], 2)
        self.assertEqual(fix.snapshot(self.target), before)

    def test_concurrent_writer_is_preserved(self):
        self.old()
        original_rename = Path.rename

        def race(stage, dest):
            if stage.name == "staged":
                fix.put(dest / "busy", b"do not clobber")
                raise FileExistsError("race")
            return original_rename(stage, dest)

        with patch.object(Path, "rename", race):
            self.assertEqual(cli("repair", "--apply")[0], 1)
        self.assertEqual((self.target / "busy").read_bytes(), b"do not clobber")
        original = list(
            (self.home / ".codex-browser-fix").glob("*/original/previous.txt")
        )
        self.assertEqual(len(original), 1)


if __name__ == "__main__":
    unittest.main()
