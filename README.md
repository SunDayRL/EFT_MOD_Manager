# EFT MOD Manager

面向 **SPT / SPTushonka** 的 Mod 管理器（PyQt6），从 `spt-deploy-studio` 独立出来，专注 Mod 清单、Forge 下载与版本兼容校验。

## 功能

- **本地 Mod 清单**：扫描已部署版本目录的客户端 Mod（`BepInEx\plugins`）与服务端 Mod（`SPT\user\mods`），客户端与服务端**同页左右分栏显示**，默认自动过滤离线版自带组件（SPTushonka / BepInEx / Fika 等），只列出用户自己安装的第三方 Mod；支持设为常用清单、手动维护、按清单核对安装状态。
- **程序缓存快照**：每次扫描/导入清单会自动存入 `%LOCALAPPDATA%\EFT MOD Manager\mod_snapshots\`，在「本地 Mod 清单」或「换版本迁移」页直接从下拉框选择即可加载，无需导出 JSON 再导入；也可以手动「把当前清单存为缓存」。
- **已下载 Mod · 换版本迁移 · 一键部署（同一页闭环）**：从程序缓存或 JSON 加载旧版清单 → 设置目标 SPT 版本并校验 → 下载兼容项（下载完自动勾选）→ 勾选已下载 Mod 点「部署选中到游戏目录」，自动按归档内路径解压到 `BepInEx\plugins` / `SPT\user\mods` 等位置；覆盖已有文件前自动备份 `.eft_mod_manager_bak`，带 Zip Slip 防护与包裹层目录剥离。客户端与服务端同页左右分栏显示。
- **Forge 在线库**：对接 [Forge 官方公开 API](https://sp-mod.com/developers)（`https://sp-mod.com/api/v0`，无需认证），按关键词搜索 Mod，读取版本历史、SemVer 兼容约束（`~5.0.0`、`^4.0.0` 等）与文件树判断客户端/服务端归属；自动选择最新兼容当前 SPT 版本的版本，已下载且文件存在的同版本会跳过重复下载。
- **换版本迁移**：导入旧版本 Mod 清单 JSON，设置目标 SPT 版本后一键校验全部；符合新版本要求的默认勾选并可直接下载，不符合的标红并说明约束原因，不会误下载。

## 开发环境

与 `spt-deploy-studio` 一致，使用 Poetry + PyCharm：

```powershell
poetry install
poetry run eft-mod-manager
poetry run pytest
```

若 PyCharm 报 `No module named 'PyQt6.QtCore'`，说明所选解释器只装了 `PyQt6-Qt6` 而缺 `PyQt6` 主包：把 Project Interpreter 设为 `.venv\Scripts\python.exe`，执行 `poetry install` 补齐依赖，或直接在 PyCharm 中重新用 Poetry 环境导入项目。

## 打包为 exe（由用户自行执行）

本项目提供打包脚本与 spec，但**不会在构建时自动编译**：

```powershell
poetry run build-exe
# 或
poetry run pyinstaller EFT_MOD_Manager.spec --noconfirm
```

产物：`dist\EFT_MOD_Manager.exe`（单文件、无控制台、自定义图标 `assets\icon.ico`）。

## 目录结构

```text
EFT_MOD_Manager/
├── pyproject.toml
├── EFT_MOD_Manager.spec
├── README.md
├── assets/icon.ico
├── scripts/build_exe.py
├── eft_mod_manager/
│   ├── __main__.py
│   ├── constants.py
│   ├── core/
│   │   ├── forge_api.py       # Forge API 客户端
│   │   ├── version_match.py   # SemVer 约束匹配与客户端/服务端识别
│   │   ├── mod_downloader.py  # 下载、SHA256、分类归档
│   │   ├── deploy_mods.py     # 安全部署归档到游戏目录（备份/防护）
│   │   ├── modlist.py         # 本地扫描、清单、比对、导入导出、内置过滤
│   │   ├── snapshots.py       # 程序缓存清单快照
│   │   ├── jsonc.py           # JSONC 注释剥离
│   │   ├── version_detect.py  # EFT/SPT/Fika 版本识别
│   │   ├── archive.py
│   │   └── environment.py
│   └── ui/
│       ├── main_window.py
│       ├── widgets.py
│       └── theme.py
└── tests/
```

## 参考

- [The Forge（sp-mod.com）](https://sp-mod.com/)
- [Forge API 文档](https://sp-mod.com/developers)
