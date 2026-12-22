# WordSpell —— 考研英语拼写记忆助手

纯键盘敲拼写的单词记忆桌面软件（PySide6 界面，PyInstaller 单文件打包），内置考研 / 高考 / 雅思词库，按遗忘曲线自动安排新词与复习，带自动更新与崩溃日志。

## 功能

- **今日学习**：每日新词 + 到期复习，先看词卡（音标 / 释义 / 例句 / 真人发音）再拼写
- **拼写判定**：逐字母比对，对的位置亮绿、错的位置亮红，提交后逐个闪正确拼写
- **错词本**：拼错自动进入错词本，可单独重练
- **形近词**：独立的形近 / 易混词专项训练
- **全库拼写**：按词库顺序通刷，可只看未掌握
- **查词**：本地词库 + 在线词典补充释义
- **多词库**：考研 / 高考 / 雅思（可在设置中切换）
- **其他**：深色 / 浅色主题、每日金句、Bing 每日壁纸、按键音效、数据导入导出、检查更新、崩溃日志

## 数据位置

- 学习进度：`%APPDATA%\WordSpell\progress.json`（自动保留 `.bak` 备份）
- 设置：`%APPDATA%\WordSpell\settings.json`
- 日志：`%APPDATA%\WordSpell\logs\app.log`、`crash-*.txt`
- 更新缓存：`%APPDATA%\WordSpell\update\`
- 更新源配置（可选，优先级高于内置仓库）：`%APPDATA%\WordSpell\update.json`，内容 `{"repo": "owner/repo"}` 或 `{"feed": "清单URL"}`

## 自动更新

程序默认从本仓库的 GitHub Releases 检查更新：

1. 启动后后台静默检查（设置里可关闭「自动检查更新」），也可以在 设置 → 数据管理 → 检查更新 手动检查
2. 读取 `https://api.github.com/repos/zaisleep/WordSpell/releases/latest` 的 `tag_name` 与 `.exe` 资产
3. 点「立即更新」后全自动：弹出与软件风格一致的圆角进度卡片（百分比、进度条、已下载/总大小）实时显示下载 → 校验 SHA-256（Release 资产带 digest 时）→ 写替换批处理 → 自动退出 → 替换旧 exe → 自动重启并清理 `.old`，无需二次确认

### 发布新版本

1. 修改 `version.py` 的 `APP_VERSION`（必须比线上版本大，如 `1.1.3`）
2. 运行 `python tools/release.py`（需要本机已登录 `gh auth login`，或设置环境变量 `GH_TOKEN`）
   - 脚本会调用 PyInstaller 重新打包 `dist\WordSpell.exe`
   - 然后 `gh release create v<版本> dist\WordSpell.exe` 发布到本仓库 Releases

也可以手动：打包后执行

```
gh release create v1.1.3 dist\WordSpell.exe -t "v1.1.3" -n "更新说明"
```

## 从源码运行 / 打包

```
python -m venv .venv
.venv\Scripts\pip install PySide6 pyinstaller cmudict
.venv\Scripts\python main.py
```

打包（Windows）：

```
.venv\Scripts\python -m PyInstaller --noconfirm --windowed --onefile --name WordSpell ^
  --icon assets\icon.ico --add-data "data;data" --add-data "assets;assets" --collect-all cmudict main.py
```

## 目录

- `main.py`：界面与交互
- `core.py`：词库、进度、调度算法、存档
- `ws_update.py`：自动更新
- `ws_log.py`：日志与崩溃收集
- `version.py`：版本号
- `data/`：词库与金句
- `assets/`：图标与音效
- `tools/`：辅助脚本（`release.py` 发布脚本等）