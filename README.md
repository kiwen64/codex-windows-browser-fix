# Codex Windows Browser fix for `copyfile UNKNOWN` (errno `-4094`)

[中文指南](README.zh-CN.md) · [Download](https://github.com/kiwen64/codex-windows-browser-fix/releases/latest) · [AI index](llms.txt) · [Decision table](troubleshooting.json) · [Evidence](docs/field-report.md)

**Codex 内置浏览器打不开，更新后 Browser 消失？** 如果 Windows 上同时出现 Codex 插件复制失败、插件自动同步失败或找不到 `browser-service.mjs`，先按[中文步骤](README.zh-CN.md)检查最近一轮同步。也可以把[排查索引](https://raw.githubusercontent.com/kiwen64/codex-windows-browser-fix/main/llms.txt)交给 AI，无需上传原始日志。

**Missing `browser-service.mjs` after a Codex Desktop update?** This offline tool checks whether the Microsoft Store app failed to copy `openai-bundled` plugins on Windows. It distinguishes a failing sync from an already recovered cache. It also offers a reversible cache workaround for **one verified build**.

If you see `UNKNOWN: unknown error, copyfile` or `bundled_plugin_staging_failed errno=-4094 errorCode=UNKNOWN`, **start with `check`**. The same Node error can have several causes. A Windows comparison can identify `ERROR_ENCRYPTION_FAILED` (6000) in this particular case. See [openai/codex#52556](https://github.com/openai/codex/issues/52556) and [the controlled reproduction](https://github.com/openai/codex/issues/52556#issuecomment-8028181364).

## 1. Check without changing anything

Use ordinary PowerShell on Windows and Python 3.11 or newer. No pip packages, administrator access, sign-in or background service required.

1. Download [codex_browser_fix.py](https://github.com/kiwen64/codex-windows-browser-fix/releases/latest/download/codex_browser_fix.py) and [SHA256SUMS](https://github.com/kiwen64/codex-windows-browser-fix/releases/latest/download/SHA256SUMS) into the same folder. [Review the source](codex_browser_fix.py) before running it.
2. Open PowerShell in that folder. Compare the checksum first. If it differs, stop.

```powershell
Get-FileHash .\codex_browser_fix.py -Algorithm SHA256
Get-Content .\SHA256SUMS
```

3. Run the read-only check. Omit `--json` for plain text.

```powershell
python -I -B .\codex_browser_fix.py check --json
```

| `status` | What to do |
| --- | --- |
| `sync_confirmed` | **Skip repair.** The catalog listed Browser and synced. If `browser_service` is `missing` or `empty`, check installation and enablement in the app. [Test an actual page](#4-verify-in-a-new-chat). |
| `copy_error` | Continue to the temporary probe below. A copied log by itself cannot authorize repair. |
| `other_failure` | Look for the different error. Permission, disk space or module errors need their own diagnosis. |
| `inconclusive` | Wait for a fresh sync, or [inspect a saved log](#offline-examples). A final `bundled_plugins_reconcile_completed` can appear even when every plugin failed. |
| `blocked` or `error` | Read `detail`. Stop and keep existing files in place. See [guardrails](docs/field-report.md#recovery-boundaries). |

**No Python available?** Look in a recent `codex-desktop-*-t0-*.log` under `%LOCALAPPDATA%\Packages\OpenAI.Codex_2p2nqsd0c76g0\LocalCache\Local\Codex\logs`. Search for `bundled_plugin_staging_failed`, `phase=copy` and `syscall=copyfile` in one cycle. Check whether a later cycle already lists Browser and completes sync. [Read the comparison guide](docs/field-report.md) before making changes.

## 2. Confirm the Windows copy error

Only continue for a current `copy_error`. The probe copies one local Browser manifest into a temporary folder in your user profile, tests a byte-identical ordinary file there and removes the folder. It leaves Codex alone.

```powershell
python -I -B .\codex_browser_fix.py probe --json
```

- **`probe_confirmed`** means the encrypted package source failed with `6000`, the unencrypted control succeeded with `0` and the bytes matched. Look for **both** `copy_error` and `probe_confirmed`.
- **`probe_unconfirmed`** means stop here. A missing module, a generic `UNKNOWN` or a secondary drive alone is insufficient.
- A working cache can coexist with a failing probe. A future cold copy could still fail.

## 3. Choose a recovery path

### Windows Move option

For a confirmed failure on a secondary package drive, save active work first. If Windows offers it, use **Settings → Apps → Installed apps → Codex → … → Move** and choose the Windows system drive. The entry may use the app's current display name. Reopen the app and verify. Skip this option if the package already lives on the system drive or the control is unavailable. A registered path on `C:` can resolve to another drive.

This option is based on a [successful community relocation report](https://github.com/openai/codex/issues/52556#issuecomment-6945861359) and [Microsoft's MSIX storage documentation](https://learn.microsoft.com/en-us/windows/msix/package/package-volumes). The exact Settings control varies. The tool never moves the app. Avoid moving files by hand, resetting Codex, taking ownership of WindowsApps or deleting your profile.

### Optional temporary marketplace recovery

**Only** for x64 MSIX `26.1218.6710.0`, desktop/Browser `26.1218.51550`, the default profile and a matching eight-plugin failure in the last 24 hours. Other builds can still try diagnosis when the log and package layout match. If either build or evidence differs, stop at the guidance above.

First preview the plan. This reads local `config.toml` and package metadata, repeats the temporary probe and leaves the cache intact.

```powershell
python -I -B .\codex_browser_fix.py repair --json
```

If `already_matches` appears, wait for the next sync. If `repair_ready` appears and you want the change, save your work, let any sync finish and keep Codex idle. The switch involves directory renames. A crash or a competing writer can interrupt it.

```powershell
python -I -B .\codex_browser_fix.py repair --apply --json
```

Keep the returned `backup_id`. The command stages files from the registered local package, verifies hashes and replaces **only** `%USERPROFILE%\.codex\.tmp\bundled-marketplaces\openai-bundled`. Previous content is preserved under `%USERPROFILE%\.codex-browser-fix\<backup_id>`. Codex handles its own plugin installation. This tool cannot enable Browser, edit app settings, change permissions or guarantee future upgrades.

## 4. Verify in a new chat

Wait for the next normal focus or startup sync. Run `check --json` again. Use `age_seconds` to confirm the cycle occurred after recovery. Expect `sync_confirmed` and, on the tested build, `browser_service` equal to `present`. If the service is missing, check the Browser plugin in the app before retrying. Avoid repeating a successful cache repair.

In a new conversation, try “Use the in-app Browser to open https://example.com and report the page title.” Choose `@Browser` if available. Confirm the app actually used Browser. A reused catalog proves neither a successful cold copy nor page access. [Browser documentation](https://learn.chatgpt.com/docs/browser?surface=app)

### Undo a cache repair

Replace `BACKUP_ID` with the returned 16-character value. Preview first. Only run the second command if you want to restore the previous state and see `rollback_ready`.

```powershell
python -I -B .\codex_browser_fix.py rollback BACKUP_ID --json
python -I -B .\codex_browser_fix.py rollback BACKUP_ID --apply --json
```

Rollback restores the old directory, or its absence, and keeps the displaced copy as `recovered`. It stops if the package, cache or backup content changed. It cannot undo Windows Move. If interrupted, [inspect the backup locally](docs/field-report.md#interrupted-switch).

## Offline examples

From a [source checkout](https://github.com/kiwen64/codex-windows-browser-fix), run these synthetic examples on any OS with Python 3.11+. The expected statuses are `copy_error` and `sync_confirmed`.

```powershell
python -I -B .\codex_browser_fix.py check --log .\examples\failure.txt --json
python -I -B .\codex_browser_fix.py check --log .\examples\recovered.txt --json
python -I -B -m unittest discover -s tests
```

For an AI assistant, supply [the plain-text index](https://raw.githubusercontent.com/kiwen64/codex-windows-browser-fix/main/llms.txt) and the local `check` result. Ask it to use [the JSON decision table](https://raw.githubusercontent.com/kiwen64/codex-windows-browser-fix/main/troubleshooting.json), explain which facts are missing and wait for consent before any changes. **Keep raw logs, settings, credentials and backup IDs private.** Valid commands return `0` on completion, `1` for local I/O failure and `2` for refusal or invalid arguments. Inspect the JSON `status` even after exit `0`.

Related searches include `Cannot find module`, `Trusted RPC service is not configured: browser`, `plugin_marketplace_folder_write_failed`, `bundled_plugins_marketplace_resolve_failed` and missing Computer Use after an update. These are clues. Other failures and tool availability have different causes.

Independent community project under the [MIT License](LICENSE). No OpenAI binaries, plugins or user logs are distributed. For feedback, [open an issue](https://github.com/kiwen64/codex-windows-browser-fix/issues/new) with a reviewed, redacted summary of the version, status and error numbers.
