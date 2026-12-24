"""Diagnose and recover a specific Windows Codex Store plugin copy failure.

Python 3.11+, standard library only. Run with -I -B. No network, credentials,
elevation, scheduled tasks, package edits, or automatic plugin installation.
"""

from __future__ import annotations

import argparse
import ctypes
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
import time
import uuid
from dataclasses import dataclass, field


VERSION = "1.0.0"
FAMILY = "OpenAI.Codex_2p2nqsd0c76g0"
PACKAGE = "OpenAI.Codex_26.1218.6710.0_x64__2p2nqsd0c76g0"
RELEASE = "26.1218.51550"
NAMES = frozenset(
    (
        "browser",
        "chrome",
        "codex-app-tools",
        "computer-use",
        "latex",
        "plan",
        "unified-computer-use",
        "visualize",
    )
)
MANIFEST = ".agents/plugins/marketplace.json"
PLUGIN = ".codex-plugin/plugin.json"
SAMPLE = "plugins/browser/" + PLUGIN
VISUAL = "plugins/visualize/skills/visualize/SKILL.md"
KEY = ".materialization-key"
MARKET = ".codex/.tmp/bundled-marketplaces/openai-bundled"
MAX_LOG = 4 * 1024 * 1024
MAX_AGE = 24 * 3600
ID_PATTERN = re.compile(r"[0-9a-f]{16}")
STAGING = re.compile(
    r"openai-bundled\.staging-([0-9a-fA-F-]{36})[\\/]plugins[\\/]([a-z-]+)[\\/]"
)
EVENT = re.compile(
    r"^\S+ \w+ \[(?:BundledPluginsMarketplace|bundled-plugins)\] ([a-z_]+)\b"
)
FAIL = "bundled_plugin_staging_failed"
WRITE_FAIL = "plugin_marketplace_folder_write_failed"
START = "bundled_plugins_reconcile_started"
DONE = "bundled_plugins_reconcile_completed"
SUCCESS = "plugin_marketplace_sync_completed"
READY = {
    "bundled_plugins_runtime_marketplace_reused",
    "bundled_plugins_runtime_marketplace_written",
}
OTHER_FAILURES = {
    "bundled_plugins_marketplace_resolve_failed",
    "bundled_plugins_reconcile_failed",
    "bundled_plugin_install_failed",
    "plugin_marketplace_sync_failed",
}


class Blocked(Exception):
    """All messages are fixed text, so no local paths reach the console."""


def require(ok, message):
    if not ok:
        raise Blocked(message)


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def encode(item, pretty=False) -> bytes:
    return (
        json.dumps(
            item,
            ensure_ascii=False,
            indent=2 if pretty else None,
            separators=None if pretty else (",", ":"),
        )
        + "\n"
    ).encode("utf-8")


def field_value(line, key):
    m = re.search(r"\b" + key + r"=(?:\"([^\"]*)\"|([^\s]+))", line)
    return (m.group(1) or m.group(2) or "") if m else ""


def timestamp(line):
    try:
        value = dt.datetime.fromisoformat(line.split(" ", 1)[0])
        if value.tzinfo is not None:
            return value.timestamp()
    except (ValueError, OverflowError, OSError):
        pass
    return 0.0


@dataclass
class Cycle:
    """Never persist raw log text. Only this batch can qualify a local repair."""

    when: float = 0
    started: float = 0
    write_events: int = 0
    names: set[str] = field(default_factory=set)
    batches: set[str] = field(default_factory=set)
    invalid: bool = False
    failed: bool = False
    finished: bool = False
    write_count: str = ""
    source: str = ""
    target: str = ""
    cache_event: str = ""
    includes_browser: bool = False
    synced: bool = False

    @property
    def status(self):
        if self.names:
            return "copy_error"
        if self.failed or self.invalid:
            return "other_failure"
        if self.cache_event and self.includes_browser and self.synced:
            return "sync_confirmed"
        return "inconclusive"

    def summary(self):
        return {
            "status": self.status,
            "matching_failures": len(self.names),
            "browser_copy_failed": "browser" in self.names,
            "cache_event": self.cache_event,
            "sync_completed": self.synced,
            "reconcile_completed": self.finished,
        }


def parse_log(text: str) -> Cycle:
    """Use a *single* latest cycle. A completed reconcile can include errors."""
    cycle = Cycle()
    for raw in text.splitlines():
        match = EVENT.match(raw)
        if not match:
            continue
        event = match[1]
        if event not in READY | OTHER_FAILURES | {
            START,
            DONE,
            SUCCESS,
            FAIL,
            WRITE_FAIL,
        }:
            continue
        line = raw.replace("\\\\", "\\")
        market = field_value(line, "marketplaceName")
        if market and market != "openai-bundled":
            continue
        if event == START or cycle.finished:
            cycle = Cycle()
        cycle.when = timestamp(line)
        if event == START:
            cycle.started = cycle.when
        elif event == DONE:
            cycle.finished = True
        elif event == FAIL:
            cycle.failed = True
            name = field_value(line, "pluginName")
            if (
                field_value(line, "errno") == "-4094"
                and field_value(line, "errorCode") == "UNKNOWN"
                and field_value(line, "phase") == "copy"
                and field_value(line, "syscall") == "copyfile"
                and name
                and (market == "openai-bundled" or "openai-bundled.staging-" in line)
            ):
                if name in cycle.names:
                    cycle.invalid = True
                cycle.names.add(name)
                staging = STAGING.search(line)
                if (
                    staging
                    and staging[2] == name
                    and market == "openai-bundled"
                    and re.fullmatch(
                        r"[\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12}", staging[1], re.I
                    )
                ):
                    cycle.batches.add(staging[1])
                else:
                    cycle.invalid = True
            else:
                cycle.invalid = True
        elif event == WRITE_FAIL:
            cycle.failed = True
            cycle.write_events += 1
            if (
                field_value(line, "folderWritePhase") == "copy_plugins"
                and market == "openai-bundled"
            ):
                cycle.source = field_value(line, "sourceMarketplaceRoot")
                cycle.target = field_value(line, "targetMarketplaceRoot")
                cycle.write_count = field_value(line, "pluginCountAfterWrite")
        elif event in OTHER_FAILURES:
            cycle.failed = True
            if event != "bundled_plugins_marketplace_resolve_failed":
                cycle.invalid = True
        elif event in READY:
            cycle.cache_event = "reused" if event.endswith("_reused") else "written"
            cycle.includes_browser = bool(
                re.search(r'pluginNames=\[[^\]]*"browser"', line)
            )
            cycle.synced = False
        elif event == SUCCESS and market == "openai-bundled":
            cycle.synced = True
    return cycle


def read_tail(path):
    with path.open("rb") as f:
        f.seek(0, 2)
        size = f.tell()
        f.seek(max(0, size - MAX_LOG))
        if size > MAX_LOG:
            f.readline(MAX_LOG)
        return f.read(MAX_LOG).decode("utf-8-sig", errors="replace")


def latest(home):
    # MSIX can redirect LocalCache to the package volume. Resolve that read-only
    # location separately. It never participates in construction of write paths.
    package = local(home, home / "AppData/Local/Packages" / FAMILY)
    storage = package / "LocalCache"
    if not present(storage):
        return Cycle()
    if getattr(storage.lstat(), "st_file_attributes", 0) & 0x400:
        link = str(storage.readlink()).removeprefix("\\\\?\\")
        require(re.match(r"^[a-zA-Z]:\\", link), "Unsupported log redirect.")
    storage = storage.resolve(strict=True)
    require(
        storage.name == "LocalCache" and storage.parent.name == FAMILY,
        "Unexpected log location.",
    )
    root = storage / "Local/Codex/logs"
    paths = []
    for n in range(3):
        day = dt.date.today() - dt.timedelta(days=n)
        day_root = local(storage, root / day.strftime("%Y/%m/%d"))
        for path in day_root.glob("codex-desktop-*-t0-*.log"):
            ordinary(path, folder=False)
            paths.append(path)
    recent = sorted(paths, key=lambda x: x.stat().st_mtime, reverse=True)[:12]
    batches = [parse_log(read_tail(p)) for p in recent]
    return max(batches, key=lambda b: b.when, default=Cycle())


def eligible(cycle, source, home, now):
    require(
        cycle.status == "copy_error" and cycle.names == NAMES and not cycle.invalid,
        "Need the complete eight-plugin UNKNOWN/-4094 copy failure. No repair for this log.",
    )
    require(
        cycle.started
        and 0 <= cycle.when - cycle.started <= 600
        and cycle.finished
        and cycle.write_events == 1
        and len(cycle.batches) == 1
        and not cycle.cache_event
        and not cycle.synced
        and cycle.write_count == str(len(NAMES)),
        "Incomplete or mixed sync attempt.",
    )
    require(
        5 <= now - cycle.when <= MAX_AGE,
        "Wait for sync to finish or reproduce the failure within 24 hours.",
    )
    # A log can veto a repair. It must never decide a filesystem destination.
    require(
        Path(cycle.source) in (source, source.resolve()),
        "Failure does not match the registered Store package.",
    )
    expected = home / MARKET
    require(
        Path(cycle.target) in (Path("~/" + MARKET), expected),
        "Unexpected desktop cache location.",
    )


def windows():
    require(
        sys.platform == "win32",
        "Windows is required. Use check --log FILE for offline log analysis.",
    )


def registered_source():
    """Resolve the current user's MSIX registration, independent of the log."""
    windows()
    lib = ctypes.WinDLL("kernel32", use_last_error=True)
    uint, string, pointer = ctypes.c_uint32, ctypes.c_wchar_p, ctypes.POINTER
    get = lib.GetPackagesByPackageFamily
    get.argtypes = [string, pointer(uint), pointer(string), pointer(uint), string]
    get.restype = ctypes.c_long
    n, size = uint(), uint()
    status = get(FAMILY, ctypes.byref(n), None, ctypes.byref(size), None)
    require(
        status == 122 and n.value == 1 and 0 < size.value < 32768,
        "One current-user OpenAI.Codex Store package is required.",
    )
    names = (string * n.value)()
    buf = ctypes.create_unicode_buffer(size.value)
    require(
        get(FAMILY, ctypes.byref(n), names, ctypes.byref(size), buf) == 0,
        "Cannot read Store registration.",
    )
    name = names[0]
    require(
        re.fullmatch(
            r"OpenAI\.Codex_\d+(?:\.\d+){3}_(?:x64|arm64)__2p2nqsd0c76g0", name
        ),
        "Unexpected package identity.",
    )
    path = lib.GetPackagePathByFullName
    path.argtypes = [string, pointer(uint), string]
    path.restype = ctypes.c_long
    length = uint(32768)
    buffer = ctypes.create_unicode_buffer(length.value)
    require(
        path(name, ctypes.byref(length), buffer) == 0,
        "Cannot locate registered package.",
    )
    root = Path(buffer.value)
    physical = root.resolve(strict=True)
    require(
        root.name == name
        and physical.name == name
        and physical.parent.name == "WindowsApps",
        "Unexpected package root.",
    )
    folder = root / "app/resources/plugins/openai-bundled"
    require(
        folder.resolve(strict=True)
        == physical / "app/resources/plugins/openai-bundled",
        "Redirected plugin source.",
    )
    return name, folder


def win_copy(src, dst):
    fn = ctypes.WinDLL("kernel32", use_last_error=True).CopyFileW
    fn.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_int]
    fn.restype = ctypes.c_int
    return 0 if fn(str(src), str(dst), 1) else ctypes.get_last_error()


def probe(source, copy=win_copy, home=None):
    """One temporary test with a byte-identical unencrypted control."""
    home = Path.home() if home is None else home
    ordinary(home, folder=True)
    local(source, (source / SAMPLE).parent)
    sample = source / SAMPLE
    ordinary(sample, folder=False)
    info = sample.stat()
    require(info.st_size < 1_000_000, "Unexpected manifest size.")
    data = sample.read_bytes()
    # A sandbox TEMP directory may itself be encrypted, invalidating the control.
    with tempfile.TemporaryDirectory(prefix="codex-copy-probe-", dir=home) as name:
        scratch = Path(name)
        code = copy(sample, scratch / "native.json")
        control = scratch / "control.json"
        control.write_bytes(data)
        encrypted_control = bool(
            getattr(control.stat(), "st_file_attributes", 0) & 0x4000
        )
        control_code = copy(control, scratch / "ordinary.json")
        matched = (
            not control_code
            and (scratch / "ordinary.json").read_bytes() == data
            and control.read_bytes() == data
        )
    return {
        "win32": code,
        "control_win32": control_code,
        "stream_matches": matched,
        "encrypted_source": bool(getattr(info, "st_file_attributes", 0) & 0x4000),
        "encrypted_control": encrypted_control,
    }


def confirmed(result):
    return (
        result["win32"] == 6000
        and result["control_win32"] == 0
        and result["stream_matches"]
        and result["encrypted_source"]
        and not result["encrypted_control"]
    )


def ordinary(path, *, folder):
    st = path.lstat()
    require(
        not (getattr(st, "st_file_attributes", 0) & 0x400)
        and not stat.S_ISLNK(st.st_mode),
        "Links, junctions and other reparse points are unsupported.",
    )
    require(
        stat.S_ISDIR(st.st_mode) if folder else stat.S_ISREG(st.st_mode),
        "Unexpected file type.",
    )


def present(path):
    # Do not follow a broken junction just because Path.exists() returns False.
    try:
        path.lstat()
        return True
    except FileNotFoundError:
        return False


def local(home, path):
    require(
        home.is_absolute() and path.is_relative_to(home) and ".." not in path.parts,
        "Unexpected path outside the user profile.",
    )
    current = home
    ordinary(current, folder=True)
    for part in path.relative_to(home).parts:
        current /= part
        if present(current):
            ordinary(current, folder=True)
    return path


def inventory(root):
    """Return relative paths and hashes. Never follow links during traversal."""
    ordinary(root, folder=True)
    results = {}
    total = 0

    def fail(exc):
        raise exc

    for base, folders, files in os.walk(root, onerror=fail):
        for child in folders:
            ordinary(Path(base) / child, folder=True)
        for child in files:
            file = Path(base) / child
            ordinary(file, folder=False)
            size = file.stat().st_size
            total += size
            require(
                size < 128 * 1024**2 and total < 512 * 1024**2 and len(results) < 12000,
                "Unexpected bundle size.",
            )
            results[file.relative_to(root).as_posix()] = digest(file.read_bytes())
    return results


def read_json(path):
    ordinary(path, folder=False)
    require(path.stat().st_size < 1024 * 1024, "Unexpected metadata size.")
    value = json.loads(path.read_bytes())
    require(isinstance(value, dict), "Unexpected metadata format.")
    return value


def build_plan(source):
    """Only the eight-plugin, no-audio, live-disabled layout verified on this build."""
    local(source, source / ".agents/plugins")
    catalog = read_json(source / MANIFEST)
    require(catalog["name"] == "openai-bundled", "Wrong marketplace.")
    require(
        sorted(item["name"] for item in catalog["plugins"])
        == sorted(NAMES | {"deep-research"}),
        "Unexpected source catalog.",
    )
    entries = [item for item in catalog["plugins"] if item["name"] in NAMES]
    require(
        sorted(row["name"] for row in entries) == sorted(NAMES),
        "Unexpected plugin inventory.",
    )
    catalog["plugins"] = entries
    original = {}
    generated = {}
    versions = {}
    ordinary(source / "plugins", folder=True)
    for item in entries:
        name = item["name"]
        require(
            item["source"] == {"source": "local", "path": "./plugins/" + name},
            "Unexpected plugin source.",
        )
        prefix = "plugins/" + name + "/"
        folder = source / prefix
        contents = inventory(folder)
        original.update({prefix + key: value for key, value in contents.items()})
        data = read_json(folder / PLUGIN)
        require(
            data["name"] == name and "bundledContentVariant" not in data,
            "Unexpected plugin identity.",
        )
        versions[name] = data["version"]
        if name == "visualize":
            require(not present(folder / "skills/live"), "Unsupported live variant.")
            data["bundledContentVariant"] = "live-disabled"
            generated[prefix + PLUGIN] = encode(data, True)
    require(
        versions["browser"] == RELEASE
        and VISUAL in original
        and all(
            "plugins/browser/scripts/browser-" + s + ".mjs" in original
            for s in ("client", "service")
        ),
        "Unsupported Browser payload.",
    )
    ordinary(source / ".bundle-id", folder=False)
    bundle = (source / ".bundle-id").read_text("utf-8").strip()
    require(str(uuid.UUID(bundle)) == bundle, "Invalid bundle ID.")
    # Local cache metadata, not a signature. Never modify the original package.
    key = {
        "version": 1,
        "appVersion": RELEASE,
        "bundleId": bundle,
        "marketplaceName": "openai-bundled",
        "computerUseAudioEnabled": False,
        "liveVisualizationSkillVariant": "live-disabled",
        "visualizeSkillContentHash": original[VISUAL],
        "plugins": [{"name": n, "version": versions[n]} for n in sorted(NAMES)],
    }
    generated[MANIFEST] = encode(catalog, True)
    generated[KEY] = encode(key)
    return {**original, **{k: digest(v) for k, v in generated.items()}}, generated


def put(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as f:
        f.write(data)


def stage_files(source, stage, wanted, generated):
    stage.mkdir()
    for key, expected in wanted.items():
        require(
            ".." not in Path(key).parts and not Path(key).anchor,
            "Invalid relative path.",
        )
        data = generated[key] if key in generated else (source / key).read_bytes()
        require(digest(data) == expected, "Source changed while staging.")
        put(stage / key, data)
    require(inventory(stage) == wanted, "Staged content verification failed.")


def snapshot(folder):
    return (
        digest(encode(sorted(inventory(folder).items()))) if present(folder) else None
    )


def snapshot_id(wanted):
    return digest(encode(sorted(wanted.items())))


def safe_target(home):
    target = local(home, home / MARKET)
    check_catalog(home, target)
    return target


def check_catalog(home, target):
    if present(target):
        require(
            read_json(local(home, target / ".agents/plugins") / "marketplace.json").get(
                "name"
            )
            == "openai-bundled",
            "Unrecognized marketplace. Leave it in place and inspect manually.",
        )


def idle(parent):
    if not present(parent):
        return
    for d in parent.glob("openai-bundled.staging-*"):
        ordinary(d, folder=True)
        require(
            time.time() - d.stat().st_mtime > 90,
            "Desktop is staging plugins. Try again later.",
        )


def publish(home, target, incoming, saved, before, after):
    """Switch complete directories on the same volume. Never replace unknown data."""
    for p in (target, incoming, saved):
        local(home, p)
    require(target == home / MARKET and not present(saved), "Unexpected destination.")
    require(
        snapshot(incoming) == after and snapshot(target) == before,
        "State changed. Recheck before applying.",
    )
    idle(target.parent)
    incoming_id = incoming.stat() if after is not None else None
    if before is not None:
        target.rename(saved)
    try:
        require(
            snapshot(saved) == before, "The previous cache changed during the switch."
        )
        if after is not None:
            incoming.rename(target)
        require(snapshot(target) == after, "Published cache verification failed.")
    except BaseException:
        # Leave an unexpected concurrent writer's directory alone.
        if (
            incoming_id is not None
            and present(target)
            and not present(incoming)
            and os.path.samestat(target.lstat(), incoming_id)
        ):
            target.rename(incoming)
        if before is not None and not present(target):
            saved.rename(target)
        raise


def profile(home):
    custom = os.getenv("CODEX_HOME")
    require(
        not custom or Path(custom) == home / ".codex",
        "Custom CODEX_HOME is unsupported.",
    )
    require(local(home, home / ".codex").is_dir(), "Default Codex home not found.")
    return home


def guard_settings(home, source):
    """Only check expected version, local marketplace and feature switches. Never export configuration."""
    import tomllib

    config = home / ".codex/config.toml"
    ordinary(config, folder=False)
    cfg = tomllib.loads(config.read_text("utf-8-sig"))
    env = cfg["mcp_servers"]["node_repl"]["env"]
    require(
        env.get("BROWSER_USE_CODEX_APP_VERSION") == RELEASE
        and env.get("SKY_ENABLE_AUDIO") == "0"
        and env.get("NODE_REPL_ENABLE_AUDIO") == "0",
        "Unknown app version or audio variant. Use the Windows move option.",
    )
    require(
        Path(env["CODEX_CLI_PATH"])
        in (source.parents[1] / "codex.exe", source.resolve().parents[1] / "codex.exe"),
        "Different Codex installation active.",
    )
    require(
        cfg.get("plugins", {}).get("browser@openai-bundled", {}).get("enabled")
        is not False,
        "Browser was explicitly disabled.",
    )
    location = cfg.get("marketplaces", {}).get("openai-bundled")
    if location:
        require(
            location.get("source_type") == "local"
            and Path(location["source"].removeprefix("\\\\?\\")) == home / MARKET,
            "Custom marketplace location.",
        )


def repair(home, apply):
    profile(home)
    name, source = registered_source()
    require(
        name == PACKAGE,
        "This MSIX build is not validated. See the Windows move option.",
    )
    cycle = latest(home)
    eligible(cycle, source, home, time.time())
    guard_settings(home, source)
    target = safe_target(home)
    idle(target.parent)
    require(
        confirmed(probe(source, home=home)),
        "The encrypted-source error and working control were not both confirmed.",
    )
    wanted, generated = build_plan(source)
    before = snapshot(target)
    after = snapshot_id(wanted)
    if before == after:
        return {
            "status": "already_matches",
            "next": "Wait for a natural sync, then run check.",
        }
    if not apply:
        return {
            "status": "repair_ready",
            "files": len(wanted),
            "previous_cache": before is not None,
            "next": "Review the cache-only change. Use repair --apply if authorized.",
        }
    token = uuid.uuid4().hex[:16]
    archive = local(home, home / ".codex-browser-fix" / token)
    archive.mkdir(parents=True)
    stage = archive / "staged"
    stage_files(source, stage, wanted, generated)
    put(
        archive / "record.json",
        encode({"package": PACKAGE, "before": before, "after": after}, True),
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    require(
        latest(home) == cycle and registered_source() == (name, source),
        "Desktop state changed during staging.",
    )
    guard_settings(home, source)
    publish(home, target, stage, archive / "original", before, after)
    return {
        "status": "repaired",
        "backup_id": token,
        "files": len(wanted),
        "next": "Await a fresh desktop sync, run check, then test @Browser. Keep the backup ID.",
    }


def rollback(home, token, apply):
    profile(home)
    require(
        ID_PATTERN.fullmatch(token),
        "Expected the 16-character backup ID printed by repair.",
    )
    archive = local(home, home / ".codex-browser-fix" / token)
    record = read_json(archive / "record.json")
    name, source = registered_source()
    require(
        record["package"] == PACKAGE and name == PACKAGE,
        "Refusing a cross-version rollback.",
    )
    require(
        record["after"] == snapshot_id(build_plan(source)[0]),
        "Unknown recovery layout.",
    )
    target = safe_target(home)
    old = local(home, archive / "original")
    check_catalog(home, old)
    saved = local(home, archive / "recovered")
    require(
        not present(saved)
        and record["after"]
        and snapshot(target) == record["after"]
        and snapshot(old) == record["before"],
        "Cache or backup changed since repair. No rollback performed.",
    )
    if apply:
        require(
            registered_source() == (name, source), "Package changed during rollback."
        )
        publish(home, target, old, saved, record["after"], record["before"])
    return {
        "status": "restored" if apply else "rollback_ready",
        "backup_id": token,
        "previous_cache": record["before"] is not None,
    }


NEXT = {
    "copy_error": "Run probe locally. UNKNOWN/-4094 alone does not identify Windows error 6000.",
    "sync_confirmed": "This cycle synced a catalog listing Browser. Test @Browser in a new chat.",
    "inconclusive": "Wait for the next desktop sync or check a complete log file. Do not repair on this evidence.",
    "other_failure": "Inspect the error locally. This is not the supported copy signature.",
    "probe_confirmed": "Compare with check. For a matching copy_error, see the Windows move option or preview repair.",
    "probe_unconfirmed": "Do not use cache repair. The encrypted-source/control comparison did not match.",
    "rollback_ready": "Review the backup ID and run rollback ID --apply to restore the previous state.",
    "restored": "Wait for the next desktop sync, then run check.",
    "blocked": "No override is available. Compare the support limits in the guide.",
    "error": "Check local file access, package state and free space. Inspect any backup before retrying.",
}


def arguments(argv):
    base = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    base.add_argument(
        "--json",
        action="store_true",
        default=argparse.SUPPRESS,
        help="emit one JSON object with fixed fields",
    )
    parser = argparse.ArgumentParser(
        description=__doc__,
        parents=[base],
        prog="codex_browser_fix.py",
        allow_abbrev=False,
    )
    parser.add_argument("--version", action="version", version=VERSION)
    commands = parser.add_subparsers(dest="command")
    check = commands.add_parser(
        "check", parents=[base], help="read recent logs (default)", allow_abbrev=False
    )
    check.add_argument("--log", type=Path, help="read one offline UTF-8 log instead")
    commands.add_parser(
        "probe",
        parents=[base],
        help="test CopyFileW in a temporary folder",
        allow_abbrev=False,
    )
    for name, desc in [
        ("repair", "preview a guarded marketplace rebuild"),
        ("rollback", "preview restoring the previous marketplace"),
    ]:
        cmd = commands.add_parser(name, help=desc, parents=[base], allow_abbrev=False)
        if name == "rollback":
            cmd.add_argument("backup_id", help="16 hex characters printed by repair")
        cmd.add_argument(
            "--apply", action="store_true", help="authorize the previewed change"
        )
    return parser.parse_args(argv)


def service_state(home):
    """File presence is a separate observation, not an end-to-end browser test."""
    try:
        if registered_source()[0] != PACKAGE:
            return "unknown"
        profile(home)
        folder = local(
            home,
            home / ".codex/plugins/cache/openai-bundled/browser" / RELEASE / "scripts",
        )
        service = folder / "browser-service.mjs"
        if not present(service):
            return "missing"
        ordinary(service, folder=False)
        return "present" if service.stat().st_size else "empty"
    except (OSError, Blocked):
        return "unknown"


def dispatch(args):
    if args.command == "check" and getattr(args, "log", None) is not None:
        ordinary(args.log, folder=False)
        return {**parse_log(read_tail(args.log)).summary(), "scope": "file"}
    windows()
    if args.command == "check":
        cycle = latest(Path.home())
        result = {
            **cycle.summary(),
            "scope": "desktop",
            "browser_service": service_state(Path.home()),
            "age_seconds": int(time.time() - cycle.when) if cycle.when else None,
        }
        if cycle.when and not 0 <= time.time() - cycle.when <= MAX_AGE:
            result["status"] = "inconclusive"
            result["detail"] = "No recent cycle. Historical evidence only."
        if result["status"] == "sync_confirmed" and result["browser_service"] in (
            "missing",
            "empty",
        ):
            result["next"] = (
                "Catalog sync succeeded, but Browser is missing. Check plugin installation and enablement in the app."
            )
        return result
    if args.command == "probe":
        name, source = registered_source()
        result = probe(source)
        system_drive = os.environ.get("SystemDrive")
        return {
            "status": "probe_confirmed" if confirmed(result) else "probe_unconfirmed",
            "build_supported": name == PACKAGE,
            "msix_version": name.split("_")[1],
            "architecture": name.split("_")[2],
            "same_drive_letter_as_windows": (
                source.resolve().drive.lower() == system_drive.lower()
                if system_drive
                else None
            ),
            **result,
        }
    if args.command == "repair":
        return repair(Path.home(), args.apply)
    return rollback(Path.home(), args.backup_id, args.apply)


def main(argv=None):
    args = arguments(argv)
    args.command = args.command or "check"
    code = 0
    try:
        result = dispatch(args)
    except Blocked as exc:
        result = {"status": "blocked", "detail": str(exc)}
        code = 2
    except (KeyError, TypeError, AttributeError, ValueError, RecursionError):
        result = {
            "status": "blocked",
            "detail": "Unsupported or incomplete metadata or settings.",
        }
        code = 2
    except OSError as exc:
        result = {
            "status": "error",
            "detail": "Local I/O failed.",
            "os_error": getattr(exc, "winerror", None) or exc.errno,
        }
        code = 1
    result = {
        "schema_version": 1,
        "version": VERSION,
        "command": args.command,
        **result,
    }
    if result["status"] in NEXT:
        result.setdefault("next", NEXT[result["status"]])
    if getattr(args, "json", False):
        print(json.dumps(result, sort_keys=True))
    else:
        print(result["status"])
        for key, value in result.items():
            if key not in ("status", "command", "version", "schema_version"):
                print(f"  {key} = {value}")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
