# Mod 构建环境（本机与 CI）

`mod/probe` 在下面这套工具链上验证通过。表格中的路径是本机布局，换机器时只需要保证
**版本一致**，路径通过环境变量或 `--cc/--cxx` 传入即可。首次搭建或升级工具链时按本文
操作；日常构建直接看 [`../mod/README.md`](../mod/README.md) 的「构建」一节。

| 组件 | 版本 | 本机路径 |
| --- | --- | --- |
| Visual Studio Build Tools | 17.14.42 | `D:\Tools\VSBuildTools` |
| MSVC | 14.44.35207 | `D:\Tools\VSBuildTools\VC\Tools\MSVC\14.44.35207` |
| Windows SDK | 10.0.26100 | `C:\Program Files (x86)\Windows Kits\10` |
| LLVM / clang-cl | **22.1.8** | `D:\Tools\LLVM22` |
| xmake | 3.1.2 | `D:\Tools\xmake` |
| xmake 全局目录 | — | `D:\Tools\xmake-home` |
| xmake 包安装目录 | — | `D:\Tools\xmake-packages` |

> Windows SDK 被 VS 安装器固定在 C 盘；其余主体都在 D 盘。

## 构建

```powershell
$env:PATH = 'D:\Tools\xmake;' + $env:PATH
$env:XMAKE_GLOBALDIR = 'D:\Tools\xmake-home'
$env:XMAKE_PKG_INSTALLDIR = 'D:\Tools\xmake-packages'
./.github/scripts/build-mod.ps1 -LlvmRoot D:/Tools/LLVM22
```

脚本验证 LLVM 主版本为 22，以绝对路径将 `clang-cl.exe` 传给 xmake 的
`--cc` / `--cxx`，并设置 `LEVIPILOT_LLVM_ROOT`，让 SDK 包使用同一编译器。
构建使用 `-j4`。已用未经修改的 xmake 3.1.2 便携版本机验证；不再需要修改
全局 `toolchains/clang-cl/check.lua`，也不依赖开发者固定的磁盘布局。

产物在 `mod/probe/bin/probe/`：`probe.dll`、`probe.pdb`、`manifest.json`
（`"platform": "client"`）。构建日志写入 `out/ci-mod-build.log`。

脚本只在 `xmake` 的退出码非零时判失败。xmake 和 prelink 辅助程序会把进度写到
stderr，`Tee-Object` 会把它变成 `NativeCommandError`；脚本因此在两条 xmake 命令前后
临时把 `$ErrorActionPreference` 降为 `Continue`，否则一次正常的
`[Prelink]: Generating bedrock_runtime_api.lib...` 就会让构建中止（2026-11-03 修复）。

## CI 完整构建

`tests.yml` 的 `mod-build` 在 Windows 2022 runner 上安装固定版本 LLVM 22.1.8
与 xmake 3.1.2，下载前后校验发布文件的 SHA256，缓存 LLVM 22、SDK 依赖和
`xmake-repo` 克隆，再调用同一脚本编译和链接完整客户端 mod。成功产物与构建日志
作为 Actions artifacts 保留 7 天。单测在独立 job 运行。CI 不启动 Minecraft，
世界切换与输入行为由本机 live selftest 验证。

`build-mod.ps1` 的 configure 会先克隆 xmake 仓库；托管 runner 偶发连接重置
（`RPC failed` / `early EOF`）不是工程错误。脚本识别这类错误后最多重试 3 次，
每次只删除已经无法 `git rev-parse HEAD` 的残缺克隆；缓存里的完整仓库保留，
重试只需重新增量更新。

工具安装脚本见 `.github/scripts/setup-native.ps1`。如需升级工具链，版本、下载地址和
校验值应一起更新，并重新执行一次无缓存构建。

## SDK 头文件补丁（必须保留）

### LL 26.51.7 源码的完整类型/循环包含补丁

LL 的 auto-generated 头文件大量使用“前向声明 + `std::unique_ptr`/`std::vector`”，
在当前 MSVC STL 14.44 下默认析构函数会要求完整类型。补丁放在本地包仓库：

```
mod/probe/local-repo/packages/l/levilamina/xmake.lua
```

它通过 `on_install` 在包源码里补这些 include：

- `MinecraftCommands.h`：`Command`、`CommandOutputSender`、`CommandRegistry`、`DeferredCommandBase`
- `BedrockSpawner.h` / `NaturalSpawner.h`：`ActorSpawnRuleGroup`、`SpawnGroupRegistry`、`EntityTypeCache`
- `SpawnGroupRegistry.h`：`SpawnGroupData`
- `EntityTypeCache.h`：`EntityType`
- `RakPeer.h`：在文件末尾追加 `ShadowBanList.h`（解决 `RakPeer.h` ↔ `ShadowBanList.h` 循环包含）

`mod/probe/xmake.lua` 里已加：

```lua
add_repositories("local-repo local-repo")
```

这个本地仓库会覆盖上游 `levimc-repo` 里的同名 `levilamina` 包，所以补丁是可复现的；
上游包源码被 xmake `git reset` 也不会丢。

## 常见问题

- **xmake 卡在交互式 `please input: y`**：缺少 `XMAKE_GLOBALDIR` / `XMAKE_PKG_INSTALLDIR`，
  xmake 试图在项目内重新下载依赖。按上面的环境变量设置后重试。
- **复制 `probe.dll` 报 `Device or resource busy`**：游戏仍在运行。先用
  `py -3.11 driver/dev.py stop` 按保存门禁关闭目标实例；只有明确放弃未保存更改时才使用
  force 选项，不要按映像名强杀所有游戏进程。
- **xmake 拉取 Git 依赖超时或未走系统代理**：Git for Windows 默认使用 `http.sslbackend openssl`
  （基于 libcurl），不会自动读取 Windows Internet Settings 中的 `ProxyServer`。如果本机使用
  本地代理（例如 `127.0.0.1:7897`），请显式传入 `-c http.proxy=http://127.0.0.1:7897` 或在
  运行构建前设置 `HTTPS_PROXY`（如 `$env:HTTPS_PROXY = 'http://127.0.0.1:7897'`）。
- **构建吃满 CPU 导致桌面卡顿**：始终使用 `xmake -j4`，不要用默认并发。

## 另见

- 构建产物与安装步骤：[`../mod/README.md`](../mod/README.md)。
- CI 工作流：[`../.github/workflows/tests.yml`](../.github/workflows/tests.yml) 与
  [`../.github/scripts/`](../.github/scripts/)。
