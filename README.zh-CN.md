# Windows 版 Codex 内置浏览器打不开，插件复制失败怎么办

[English](README.md) · [下载工具](https://github.com/kiwen64/codex-windows-browser-fix/releases/latest) · [给 AI 的索引](llms.txt) · [机器可读排查表](troubleshooting.json) · [复测依据](docs/field-report.md)

Codex 更新后找不到 `@Browser`、提示缺少 `browser-service.mjs`，或日志出现 `UNKNOWN: unknown error, copyfile`、`errno=-4094`，可以先用这个工具判断是否发生了 Microsoft Store 版 Codex 的内置插件同步故障。它也能判断缓存是否已经恢复，帮助你避免重复修复。

**先检查最近一次同步。** `UNKNOWN` 有多种原因，单凭这条报错无法断定 Windows 返回了 `6000`（`ERROR_ENCRYPTION_FAILED`）。相关讨论见 [openai/codex#52556](https://github.com/openai/codex/issues/52556)，同盘和跨盘复测见[这条英文技术评论](https://github.com/openai/codex/issues/52556#issuecomment-8028181364)。

## 第一步，只读检查

使用普通权限的 PowerShell 和 Python 3.11 或更高版本。无需安装依赖、登录账号或启动后台服务。

1. 将 [codex_browser_fix.py](https://github.com/kiwen64/codex-windows-browser-fix/releases/latest/download/codex_browser_fix.py) 和 [SHA256SUMS](https://github.com/kiwen64/codex-windows-browser-fix/releases/latest/download/SHA256SUMS) 下载到同一个文件夹。运行前可以[查看源码](codex_browser_fix.py)。
2. 在该文件夹打开 PowerShell，执行下面两行。忽略大小写，核对两份 SHA-256。如果不同，请停止。

```powershell
Get-FileHash .\codex_browser_fix.py -Algorithm SHA256
Get-Content .\SHA256SUMS
```

3. 运行只读检查。去掉 `--json` 可以看纯文本。

```powershell
python -I -B .\codex_browser_fix.py check --json
```

| `status` | 下一步 |
| --- | --- |
| `sync_confirmed` | 本次目录里有 Browser，同步也已完成。**跳过修复**。如果 `browser_service` 为 `missing` 或 `empty`，请在应用里确认插件是否已安装并启用。再用新对话验证浏览器。 |
| `copy_error` | 最近的同步出现了匹配的复制报错，继续第二步。 |
| `inconclusive` | 信息不足。等下一轮自然同步，或检查完整日志。单独一条 `bundled_plugins_reconcile_completed` 也可能出现在整批失败之后。 |
| `other_failure` | 暂停这套流程，按实际错误排查，例如权限、磁盘空间或模块路径。 |
| `blocked` 或 `error` | 查看 `detail`，保留原文件。检查支持范围和本机文件访问情况。 |

**没有 Python 也能先查。** 打开 `%LOCALAPPDATA%\Packages\OpenAI.Codex_2p2nqsd0c76g0\LocalCache\Local\Codex\logs`，在最近日期下的 `codex-desktop-*-t0-*.log` 中查找同一轮的 `bundled_plugin_staging_failed`、`phase=copy` 和 `syscall=copyfile`。然后查看更新的一轮是否已经包含 Browser 并同步成功。不要把原始日志贴到公开平台。

## 第二步，对照复制错误

仅当当前电脑最近一次检查为 `copy_error` 时才需要这一步。命令会在用户目录下新建一个临时文件夹，比较安装包里的 Browser 清单和内容相同的普通文件。结束后会清理临时文件夹。

```powershell
python -I -B .\codex_browser_fix.py probe --json
```

- `probe_confirmed` 表示安装包源文件带加密属性，Windows 复制返回 `6000`，普通对照文件未加密、复制返回 `0`，字节校验通过。结合当前的 `copy_error` 才考虑第三步。
- `probe_unconfirmed` 表示对照不成立。停止这条修复路径。
- 即使 `probe_confirmed`，只要最近一次已经 `sync_confirmed`，就无需重建。现有缓存能正常用，下一次从头复制仍可能失败。

## 第三步，按适用条件选择恢复办法

### Windows 自带的应用迁移

如果应用实际安装在非系统盘，且已经确认上述故障，先保存正在进行的工作。若 Windows 提供该选项，可以在 **设置 → 应用 → 已安装的应用 → Codex → … → 移动** 中选择系统盘，之后重新打开应用并验证。显示名称可能随版本变化。应用已在系统盘，或没有“移动”选项时，跳过这一步。

安装路径看起来在 `C:`，实际文件也可能在其他盘。`probe` 输出中的 `same_drive_letter_as_windows` 会比较解析后的盘符。这个方案有[其他用户的迁移实测](https://github.com/openai/codex/issues/52556#issuecomment-6945861359)和 [Microsoft 的 MSIX 存储说明](https://learn.microsoft.com/en-us/windows/msix/package/package-volumes)作为依据。工具不会自动移动应用。不要手动搬动 WindowsApps、改权限、清空用户目录或重置 Codex。

### 可选的临时插件目录重建

写入功能仅验证过 **x64、MSIX `26.1218.6710.0`、桌面端及 Browser `26.1218.51550`**。还要求默认用户目录、对应的功能配置、最近 24 小时内同一批 8 个插件的失败记录和本机对照证据。其他版本可以在日志格式和安装包布局兼容时使用诊断功能。

先预览。命令会在本机读取 `config.toml` 和包元数据，重复临时对照实验，不修改缓存。

```powershell
python -I -B .\codex_browser_fix.py repair --json
```

如果返回 `already_matches`，等待下一次同步即可。只有看到 `repair_ready`、理解改动并决定执行后，才运行下一条命令。先保存工作，等同步完成，操作期间让 Codex 保持空闲。目录切换可能受到进程崩溃或其他程序同时写入的影响。

```powershell
python -I -B .\codex_browser_fix.py repair --apply --json
```

请保存返回的 `backup_id`。工具从已注册的本机安装包读取文件，逐个核对哈希，替换 `%USERPROFILE%\.codex\.tmp\bundled-marketplaces\openai-bundled`。旧目录保存在 `%USERPROFILE%\.codex-browser-fix\<backup_id>` 下。插件安装仍由 Codex 负责。工具不会修改配置、安装包、权限或计划任务，也不会重启应用。以后升级仍可能复发。

## 第四步，验证实际能否使用

等下一次正常切回 Codex 或启动时完成同步，再运行 `check --json`。根据 `age_seconds` 确认看到的是操作之后的新一轮结果。预期为 `sync_confirmed`，在已验证版本上还应看到 `browser_service` 为 `present`。如果仍然缺文件，请检查应用内的 Browser 插件安装和启用状态。

新开对话，尝试“请用内置浏览器打开 https://example.com 并告诉我页面标题”。如可选，可指定 `@Browser`。核对工具调用确实使用了内置浏览器。缓存复用成功只能说明这轮目录同步成功，实际打开页面还需要单独验证。[官方浏览器说明](https://learn.chatgpt.com/docs/browser?surface=app)

### 回滚临时目录

将 `BACKUP_ID` 换成保存的 16 位编号。先运行第一行，返回 `rollback_ready` 且确实要恢复时再运行第二行。

```powershell
python -I -B .\codex_browser_fix.py rollback BACKUP_ID --json
python -I -B .\codex_browser_fix.py rollback BACKUP_ID --apply --json
```

回滚会恢复原目录。如果原来没有缓存，就恢复为没有缓存的状态。被换出的版本保存在 `recovered` 下。应用版本、备份或缓存内容发生变化时会停止。回滚仅适用于本工具的目录重建。若中途断电或发生写入冲突，先[检查本机备份](docs/field-report.md#interrupted-switch)。

## 交给 AI 排查

可以复制下面这段话，附上自己检查过的 `check --json` 结果。不要附个人路径、原始日志、配置、令牌或备份编号。

> 我的 Windows 版 Codex 内置浏览器不可用。请先读 https://raw.githubusercontent.com/kiwen64/codex-windows-browser-fix/main/llms.txt 和 https://raw.githubusercontent.com/kiwen64/codex-windows-browser-fix/main/troubleshooting.json ，结合我的检查结果判断是否符合 openai/codex#52556。请区分目录同步、服务文件存在和实际浏览器可用这三个结果。先解释证据和下一项最小检查，任何写入先征得我同意。

如果已下载完整源码，可以离线试跑下面两份人工样例，预期依次为 `copy_error` 和 `sync_confirmed`。

```powershell
python -I -B .\codex_browser_fix.py check --log .\examples\failure.txt --json
python -I -B .\codex_browser_fix.py check --log .\examples\recovered.txt --json
python -I -B -m unittest discover -s tests
```

退出码 `0` 表示命令完成，仍需阅读 `status`。`1` 表示本机读写异常，`2` 表示保护条件未通过或参数无效。

本项目由社区独立维护，采用 [MIT 许可证](LICENSE)。没有附带 OpenAI 插件、程序文件或用户日志。如要[反馈问题](https://github.com/kiwen64/codex-windows-browser-fix/issues/new)，请只提供检查过的版本、状态和错误码。
