# WordSpell · 拼写记单词

> 不点选择题，纯靠键盘把单词拼出来的英语记忆桌面软件。

![WordSpell 主页](learn.png)

[![Version](https://img.shields.io/badge/version-1.1.3-4f7cff)](https://github.com/zaisleep/WordSpell/releases)
[![Platform](https://img.shields.io/badge/platform-Windows%2010%2F11-2b2b3d)](https://github.com/zaisleep/WordSpell/releases)
[![Python](https://img.shields.io/badge/python-3.13-3776ab)](https://www.python.org/)
[![UI](https://img.shields.io/badge/UI-PySide6-41cd52)](https://doc.qt.io/qtforpython-6/)

WordSpell 是一款面向考研 / 高考 / 雅思备考的单词拼写记忆桌面软件。它不靠"看熟了就算会"，而是**只给中文释义，逼你把整个英文单词敲出来**；再按艾宾浩斯遗忘曲线自动安排每天的新词与复习，把"会认"变成"会写"。

界面基于 PySide6 自绘，支持深 / 浅双主题、Bing 每日壁纸与每日金句；自动更新、崩溃日志、原子存档均已内置，学习数据全部保存在本地。

---

## ✨ 功能特色

| 模块 | 说明 |
| --- | --- |
| **今日学习** | 每日新词 + 到期复习；先看词卡（音标 / 释义 / 例句 / 真人发音），再进入拼写 |
| **拼写判定** | 逐字母实时比对：对的位置亮绿、错的位置亮红；提交后逐个字母闪出正确拼写，必须重敲到对为止 |
| **遗忘曲线** | 拼对一次间隔 0 → 1 → 3 → 7 → 15 → 30 → 60 天，满 60 天记为「已掌握」；拼错立刻打回当天重练 |
| **错词本** | 拼错的词自动收入错词本，可单独重练、逐个消灭 |
| **形近词** | 易混 / 形近词专项对比训练，专治 look-alike 混淆 |
| **全库拼写** | 按词库顺序通刷，可只看未掌握的词 |
| **在线查词** | 本地词库 + 在线词典补充释义，随时查词补义 |
| **多词库** | 考研 / 高考 / 雅思一键切换，词库与进度分别独立记录 |
| **个性外观** | 深色 / 浅色主题、Bing 每日壁纸 / 自定义壁纸、每日金句、打字音效、音节灰点提示 |
| **省心机制** | 一键自动更新（圆角进度卡片）、崩溃日志、损坏存档自动回滚、学习进度导入导出 |

## 📚 内置词库

| 词库 | 词数 | 数据文件 |
| --- | ---: | --- |
| 考研英语 | 4800+ | `data/words_kaoyan.json` |
| 高考英语 | 4480+ | `data/words_gaokao.json` |
| 雅思 | 5010+ | `data/words_ielts.json` |

> 词库为本地 JSON，格式简单，可自行追加或替换为自己整理的单词表。

## 📥 下载与使用

1. 前往 [Releases](https://github.com/zaisleep/WordSpell/releases) 下载最新 `WordSpell.exe`（单文件，免安装）。
2. 双击运行即可；首次启动会在 `%APPDATA%\WordSpell\` 下生成进度与设置文件。
3. 在主页点「开始今日学习」；在左上角「设置」里可切换词库、调整每日新词量（默认 20）、美音 / 英音、主题、壁纸与自动更新开关。

> 发音、Bing 壁纸与在线查词需要联网；离线时其余功能均可正常使用。

## 🔄 自动更新

- 启动后后台静默检查更新（可在设置中关闭），也可在 **设置 → 数据管理 → 检查更新** 手动触发。
- 发现新版本后点一次「立即更新」即可：程序弹出与软件风格一致的圆角进度卡片实时显示下载进度 → 校验 SHA-256 → 自动退出、替换旧 exe、重启并清理旧版本，全程无需二次确认。
- 更新源为本仓库的 [GitHub Releases](https://github.com/zaisleep/WordSpell/releases)（读取 `releases/latest` 的 tag 与 `WordSpell.exe` 资产及其 `digest`）。
- 可选配置：在 `%APPDATA%\WordSpell\update.json` 写入 `{"repo": "owner/repo"}` 或 `{"feed": "清单URL"}` 可覆盖默认更新源。
- **发布节奏**：小修小改不再逐条发 Release，攒够一批有意义的功能或修复后再升版本号、统一发布一次。

## 🗂 数据与隐私

所有学习数据仅保存在本机，不上传任何服务器：

| 内容 | 路径 |
| --- | --- |
| 学习进度 | `%APPDATA%\WordSpell\progress.json`（自动保留 `.bak` 备份，损坏自动回滚） |
| 设置 | `%APPDATA%\WordSpell\settings.json` |
| 日志 / 崩溃报告 | `%APPDATA%\WordSpell\logs\app.log`、`crash-*.txt` |
| 更新缓存 | `%APPDATA%\WordSpell\update\` |

换电脑时复制 `progress.json` 即可迁移进度，也可在设置页导入 / 导出。

## 🛠 从源码运行 / 打包

```powershell
python -m venv .venv
.venv\Scripts\pip install PySide6 pyinstaller cmudict
.venv\Scripts\python main.py
```

打包单文件 exe（Windows）：

```powershell
.venv\Scripts\python -m PyInstaller --noconfirm --windowed --onefile --name WordSpell `
  --icon assets\icon.ico --add-data "data;data" --add-data "assets;assets" --collect-all cmudict main.py
```

发布新版本（需先设置环境变量 `GH_TOKEN`，或本机执行过 `gh auth login`）：

```powershell
.venv\Scripts\python tools\release.py
```

脚本会重新打包 `dist\WordSpell.exe` 并创建对应的 GitHub Release。

## 📁 项目结构

```
WordSpell/
├─ main.py            # 界面、页面交互、自动更新 UI、打卡图
├─ core.py            # 词库、进度、遗忘曲线调度、存档
├─ ws_update.py       # 自动更新：检查、下载、校验、替换重启
├─ ws_log.py          # 日志与崩溃报告
├─ version.py         # 版本号与构建日期
├─ data/              # 词库、单元划分、每日金句
├─ assets/            # 图标、打字音效
└─ tools/             # 发布脚本、词库单元生成脚本
```

## 📮 反馈

使用中遇到问题或有词库 / 功能建议，欢迎在 [Issues](https://github.com/zaisleep/WordSpell/issues) 留言，或附上 `%APPDATA%\WordSpell\logs\` 下的日志，方便定位问题。