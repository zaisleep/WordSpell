# WordSpell · 拼写记单词

> 不给选项，只给意思——把每个单词真正**拼写**出来。

![WordSpell 主界面](learn.png)

WordSpell 是一款 Windows 桌面端英语拼写记忆软件。它与市面上"看词选义"的背单词 App 相反：**只给你中文释义，逼你用键盘敲出完整英文单词**，再依据遗忘曲线自动安排每天的新词与复习，把"看着眼熟"练成"提笔会写"。

考研、高考、雅思三套词库开箱即用，单文件免安装，学习数据全部保存在本地。

|  |  |
| --- | --- |
| 版本 | ![Release](https://img.shields.io/github/v/release/zaisleep/WordSpell?color=4f7cff) |
| 平台 | ![Windows](https://img.shields.io/badge/Windows%2010%2F11-2b2b3d) |
| 技术栈 | ![Python](https://img.shields.io/badge/Python-3.13-3776ab) ![UI](https://img.shields.io/badge/UI-PySide6-41cd52) |

---

## 为什么要用它

背单词最隐蔽的错觉，是**"眼熟 = 会了"**。选择题、看图猜词都只需"认识"，考场上却要你把单词亲手拼出来。WordSpell 不提供任何提示选项：拼不出，就过不去。

- **会认**：看到 `environment`，能想起"环境"
- **会写**：看到"环境"，能敲出 `e-n-v-i-r-o-n-m-e-n-t` ← WordSpell 只训练这个

## 功能一览

**学**
- **今日学习**：每天的新词 + 到期复习合并在一个入口，先看词卡（音标 / 释义 / 例句 / 真人发音）再拼写
- **多词库**：考研 / 高考 / 雅思一键切换，进度各自独立
- **在线查词**：本地词库查不到时，自动接在线词典补释义

**练**
- **拼写判定**：逐字母实时比对，对的位置亮绿、错的位置亮红；提交后逐个字母闪出正确答案，重敲到对为止
- **形近词**：易混词、形近词专项对比训练，专治 look-alike
- **全库拼写**：按词库顺序通刷，可只看未掌握

**记**
- **遗忘曲线**：拼对一次间隔 0 → 1 → 3 → 7 → 15 → 30 → 60 天，满 60 天记为「已掌握」；拼错立刻打回当天
- **错词本**：拼错的词自动归集，单独重练，逐个消灭
- **统计打卡**：学习统计页 + 打卡图，直观看到积累

**感**
- 深色 / 浅色主题、无边框自绘标题栏、Bing 每日壁纸 / 自定义壁纸、每日金句、按键音效、音节灰点分隔

**稳**
- 一键自动更新、崩溃日志、损坏存档自动回滚、进度导入导出、一键卸载（清理程序与全部数据）

## 内置词库

| 词库 | 词数 | 数据文件 |
| --- | ---: | --- |
| 考研英语 | 4800+ | `data/words_kaoyan.json` |
| 高考英语 | 4480+ | `data/words_gaokao.json` |
| 雅思 | 5010+ | `data/words_ielts.json` |

词库是纯本地 JSON，格式简单，可按需替换成自己整理的单词表。

## 快速开始

1. 到 [Releases](https://github.com/zaisleep/WordSpell/releases) 下载最新 `WordSpell.exe`（单文件，免安装）。
2. 双击运行。首次启动会在 `%APPDATA%\WordSpell\` 生成进度与设置文件。
3. 主页点「开始今日学习」；左上角「设置」里可切换词库、调整每日新词量（默认 20）、美音 / 英音、主题、壁纸与自动更新开关。

> 发音、Bing 壁纸、在线查词与自动更新需要联网；离线时其余功能均可用。

## 自动更新

- 启动后**后台静默检查**新版本（可在设置关闭），也可在 **设置 → 数据管理 → 检查更新** 手动触发。
- 发现新版本后点一次「立即更新」即全自动完成：圆角进度卡片实时显示下载 → SHA-256 校验 → 自动退出、覆盖旧 exe、重启并清理旧版本，**无需二次确认**。
- 更新源为本仓库 [Releases](https://github.com/zaisleep/WordSpell/releases) 的 `releases/latest`。
- 可选：在 `%APPDATA%\WordSpell\update.json` 写 `{"repo": "owner/repo"}` 或 `{"feed": "清单URL"}` 覆盖默认源。
- **发布节奏**：小修小改不在每次提交时发版，攒够一批有意义的功能或修复后，再统一升版本号、发布一次。

## 卸载

在 **设置 → 数据管理 → 卸载 WordSpell** 一键卸载：确认后自动退出程序，并清理桌面快捷方式、程序目录（`%LOCALAPPDATA%\Programs\WordSpell`）与全部本地数据（`%APPDATA%\WordSpell`）。卸载不可恢复，如需保留进度请先导出备份。

## 数据与隐私

所有学习数据仅存本机，不上传任何服务器：

| 内容 | 路径 |
| --- | --- |
| 学习进度 | `%APPDATA%\WordSpell\progress.json`（自动保留 `.bak`，损坏自动回滚） |
| 设置 | `%APPDATA%\WordSpell\settings.json` |
| 日志 / 崩溃报告 | `%APPDATA%\WordSpell\logs\app.log`、`crash-*.txt` |
| 更新缓存 | `%APPDATA%\WordSpell\update\` |

换电脑复制 `progress.json` 即可迁移进度，也可在设置页导入 / 导出。

## 从源码运行 / 打包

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

发布新版本（需设置 `GH_TOKEN`，或本机已 `gh auth login`）：

```powershell
.venv\Scripts\python tools\release.py
```

## 项目结构

```
WordSpell/
├─ main.py            # 界面、各页面交互、自动更新 UI
├─ core.py            # 词库、进度、遗忘曲线调度、存档
├─ ws_update.py       # 自动更新：检查、下载、校验、替换重启
├─ ws_log.py          # 日志与崩溃报告
├─ version.py         # 版本号与构建日期
├─ data/              # 词库、单元划分、每日金句
├─ assets/            # 图标、打字音效
└─ tools/             # 发布脚本、词库单元生成脚本
```

## 反馈

遇到问题或想提词库 / 功能建议，欢迎到 [Issues](https://github.com/zaisleep/WordSpell/issues) 留言，并附上 `%APPDATA%\WordSpell\logs\` 下的日志，方便定位。
