# Why Windows Codex can log `copyfile UNKNOWN` and still finish reconciliation

[English guide](../README.md) · [中文指南](../README.zh-CN.md) · [Decision table](../troubleshooting.json)

## Field report

The [original issue](https://github.com/openai/codex/issues/52556) describes a Store install with a packaged Browser service, a missing cached `browser-service.mjs` and failed bundled plugin provisioning. A separate contributor [reported a successful move to the system volume](https://github.com/openai/codex/issues/52556#issuecomment-6945861359). The [following controlled comparison](https://github.com/openai/codex/issues/52556#issuecomment-8028181364) used Windows x64 build 26300, MSIX `26.1218.6710.0`, desktop/Browser `26.1218.51550`, bundled Node `24.24.0` and libuv `1.52.1`.

### One variable at a time

1. Locate the installed Browser manifest at `app/resources/plugins/openai-bundled/plugins/browser/.codex-plugin/plugin.json` inside the registered Store package. The registration path resolved to a secondary volume. The file carried `FILE_ATTRIBUTE_ENCRYPTED`.
2. Read the bytes into a fresh ordinary file. Check its bytes and confirm that its encrypted attribute is clear.
3. Compare Windows `CopyFileW` with bundled Node `fs.promises.copyFile`. Use new destination names on the system volume and on the same secondary volume as the package. Compare registered and resolved paths. No edits to the installed package are required.

| Source | Destination | Win32 | Bundled Node |
| --- | --- | --- | --- |
| Encrypted packaged manifest | System volume | `6000` | `UNKNOWN`, `errno=-4094` |
| Encrypted packaged manifest | Same secondary volume | `6000` | `UNKNOWN`, `errno=-4094` |
| Ordinary file with identical bytes | Both tested volumes | Success | Success |

Streamed bytes retained their SHA-256. The same-volume result rules out a cross-drive boundary as a necessary condition on this machine. These observations establish a reproducible copy failure in the tested environment. They cannot establish the cause of every `UNKNOWN`.

The downloadable probe is narrower than this experiment. It calls Win32 on one manifest and its control under the current user profile. It never executes Node. During follow-up testing, one sandbox's default temporary location marked the control encrypted and both native copies succeeded. This is why the tool checks the control's attributes explicitly. It reports an inconclusive comparison as `probe_unconfirmed`.

### What likely happens

Windows encrypts MSIX package files on non-system package volumes. When copying an encrypted source, Windows may fail to establish destination encryption and return `ERROR_ENCRYPTION_FAILED`, code `6000`. See Microsoft's [package volumes](https://learn.microsoft.com/en-us/windows/msix/package/package-volumes), [CopyFileW behavior](https://learn.microsoft.com/en-us/windows/win32/api/winbase/nf-winbase-copyfilew) and [system error list](https://learn.microsoft.com/en-us/windows/win32/debug/system-error-codes--6000-8199-).

In this libuv version the [Windows copy path](https://github.com/libuv/libuv/blob/v1.52.1/src/win/fs.c#L2291) uses `CopyFileW` and the [error translator](https://github.com/libuv/libuv/blob/v1.52.1/src/win/error.c#L167) has a generic `UV_UNKNOWN` fallback. On this machine the bundled Node surfaced `-4094`. The observed desktop fallback checked numeric errno `6000`. That mismatch explains why the fallback could be missed. Guarding on all `UNKNOWN` errors would also catch unrelated failures.

### What the logs prove

| Evidence from a single focus cycle | Interpretation |
| --- | --- |
| Eight `bundled_plugin_staging_failed` events from one staging directory, `plugin_marketplace_folder_write_failed` at `copy_plugins` and `bundled_plugins_marketplace_resolve_failed` | Marketplace preparation failed. |
| `bundled_plugins_reconcile_completed` after those errors | Reconciliation reached its end. This event also occurs after success. |
| A later `bundled_plugins_runtime_marketplace_reused` listing Browser and `plugin_marketplace_sync_completed` for `openai-bundled`, without copy errors | The matching marketplace was reused and synced on that cycle. |
| Cached `browser-service.mjs` present | A file exists. Browser installation, enablement, access and real page navigation are separate checks. |

The original recovery used a local procedure to prepare the matching marketplace and plugin state. The later sync reused eight entries. Reuse leaves cold provisioning untested. The published tool reconstructs **only the temporary marketplace**. In an isolated directory, its 310 relative file paths and SHA-256 values matched the working marketplace for this build. The directory switch and rollback were exercised there. The public write command was never run against the active profile during this comparison.

For regression testing, exercise cold provisioning on an encrypted secondary Store volume, check actual Browser initialization, trigger a second sync and include an unrelated `UNKNOWN` error as a negative control.

## Recovery boundaries

- `check` reads up to the last 4 MiB from each of at most 12 recent desktop main-process logs in the last three local date folders. It selects the newest recognized cycle by timestamp. Cycles older than 24 hours or in the future are inconclusive. Rotation, truncated lines and changed event formats can hide evidence. `check --log FILE` reads only the tail of the supplied UTF-8 file and never qualifies a local write.
- For the validated package and default home, `browser_service` reports `present`, `missing`, `empty` or `unknown` for the versioned cache. A different build or inaccessible path yields `unknown`. The tool does not follow a user-supplied service path.
- `repair` requires x64 package `OpenAI.Codex_26.1218.6710.0_x64__2p2nqsd0c76g0`, Browser `26.1218.51550`, the default home, a matching executable and app version, audio disabled, the tested `live-disabled` visualization layout and no explicit Browser disablement. It reads local TOML for these checks. It never prints configuration fields or calls a remote service.
- The failure must have a start, a completion, eight distinct failed plugins sharing one staging ID and one `copy_plugins` folder-write failure. The cycle must finish within ten minutes and be between 5 seconds and 24 hours old. Both package and target paths must agree with the current installation. Log strings never become write destinations.
- The expected entries are `browser`, `chrome`, `codex-app-tools`, `computer-use`, `latex`, `plan`, `unified-computer-use` and `visualize`. The source catalog also includes `deep-research`, which was absent from the observed eight-plugin selection. The tool refuses an unknown source layout.
- With `--apply`, the tool stages ordinary local files and generates three cache metadata files. These are `.agents/plugins/marketplace.json` for the selected entries, the visualization manifest with its content variant, and `.materialization-key` for the observed version and feature settings. The installed MSIX, its permissions and `.codex/plugins/cache` are left untouched.
- File-set comparisons use relative names and SHA-256 of the primary file contents. They do not attest to the publisher, ACLs, timestamps, alternate streams or empty directories. Use a trusted local Windows account. The checks cannot isolate a malicious process with the same user rights.
- The tool rejects redirected write directories and checks for recent desktop staging, changed settings and content. It has no cross-process lock on Codex. Keep the app idle. There is no watcher, network client, scheduled task or automatic upgrade behavior.

## Interrupted switch

The old marketplace and the replacement are renamed separately. The tool attempts to restore the old directory if the second rename fails and the destination is still free. If another process fills the destination, it preserves that directory.

If an interruption occurs, stop retrying. Keep `%USERPROFILE%\.codex-browser-fix` private. A new 16-character directory may contain `staged`, `record.json`, `original` or `recovered`. A preview via `rollback BACKUP_ID --json` checks whether the recorded file sets still match. If it refuses, do not overwrite either copy. Preserve both for local review. A successful rollback keeps the displaced version as `recovered`. Backup directories can consume disk space and are never automatically deleted.

## Reproducing the parser safely

The [failure fixture](../examples/failure.txt) deliberately contains only one matching plugin. It demonstrates a false positive from `reconcile_completed` without meeting repair requirements. The [recovery fixture](../examples/recovered.txt) represents a subsequent, separate cycle. Both are synthetic. The [tests](../tests/test_fix.py) construct disposable profiles for the full eight-plugin case, content verification, refusal paths and rollback.
