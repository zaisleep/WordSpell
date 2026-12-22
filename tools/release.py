# -*- coding: utf-8 -*-
"""一键发布新版本：改好 version.py 的 APP_VERSION 后运行本脚本。

流程：PyInstaller 打包 dist/WordSpell.exe → 用 gh CLI 创建 GitHub Release 并上传 exe。
需要：已安装 PyInstaller、GitHub CLI（gh），且已 gh auth login 或设置 GH_TOKEN。
"""
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from version import APP_VERSION, BUILD_DATE  # noqa: E402

REPO = "zaisleep/WordSpell"


def _token() -> str:
    t = (os.environ.get("GH_TOKEN") or "").strip()
    if t:
        return t
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    p = os.path.join(base, "WordSpell", "github_token.txt")
    if os.path.exists(p):
        with open(p, "r", encoding="utf-8") as f:
            return f.read().strip()
    return ""


def main() -> int:
    os.chdir(ROOT)
    py = sys.executable
    tok = _token()
    if not tok:
        print("没有 GitHub 令牌：请设置 GH_TOKEN 环境变量，或把令牌写入 %APPDATA%\\WordSpell\\github_token.txt")
        return 1
    print(f"[1/3] 打包 WordSpell v{APP_VERSION} ({BUILD_DATE}) ...")
    cmd = [
        py, "-m", "PyInstaller", "--noconfirm", "--windowed", "--onefile",
        "--name", "WordSpell", "--icon", os.path.join("assets", "icon.ico"),
        "--add-data", "data;data", "--add-data", "assets;assets",
        "--collect-all", "cmudict", "main.py",
    ]
    if subprocess.call(cmd) != 0:
        print("打包失败")
        return 1
    exe = os.path.join(ROOT, "dist", "WordSpell.exe")
    if not os.path.exists(exe):
        print("找不到 dist/WordSpell.exe")
        return 1
    print(f"[2/3] 上传发布 v{APP_VERSION} ...")
    notes = f"v{APP_VERSION}（{BUILD_DATE}）自动发布。"
    env = dict(os.environ)
    env["GH_TOKEN"] = tok
    r = subprocess.call([
        "gh", "release", "create", f"v{APP_VERSION}", exe,
        "--repo", REPO, "--title", f"v{APP_VERSION}", "--notes", notes,
    ], env=env)
    if r != 0:
        print("发布失败（检查 gh auth login 或 GH_TOKEN）")
        return 1
    print(f"[3/3] 完成：https://github.com/{REPO}/releases/tag/v{APP_VERSION}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())