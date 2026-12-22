# -*- coding: utf-8 -*-
"""自动更新

工作流程：读取更新清单 → 比较版本 → 下载新 exe → 校验 SHA-256 → 写一个替换批处理
→ 退出程序 → 批处理等旧进程退出、把旧 exe 改名 .old、放入新 exe 并重新启动。

更新源（按优先级）：
1. 环境变量 WORDSPELL_UPDATE_FEED
2. %APPDATA%\\WordSpell\\update.json：{"feed": "清单URL"} 或 {"repo": "owner/repo"}
3. 本文件里的 GITHUB_REPO（开源发布到 GitHub Releases 后填上即可）

清单格式 A（自定义 JSON）：
  {"version": "1.2.0", "url": "WordSpell.exe", "sha256": "…", "notes": "更新说明", "size": 123}
清单格式 B（GitHub Releases API）：自动取 tag_name / body / .exe 资产 / digest。
"""
import os
import re
import sys
import json
import time
import hashlib
import subprocess
import urllib.request
import urllib.error
import logging

from version import APP_VERSION

log = logging.getLogger("wordspell.update")

GITHUB_REPO = "zaisleep/WordSpell"   # 开源仓库：GitHub Releases 自动更新源
GITHUB_API = "https://api.github.com/repos/{repo}/releases/latest"
USER_AGENT = f"WordSpell-Updater/{APP_VERSION}"


class UpdateError(Exception):
    pass


# ---------- 路径 ----------
def app_data_dir() -> str:
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    d = os.path.join(base, "WordSpell")
    try:
        os.makedirs(d, exist_ok=True)
    except Exception:
        pass
    return d


def update_dir() -> str:
    d = os.path.join(app_data_dir(), "update")
    try:
        os.makedirs(d, exist_ok=True)
    except Exception:
        pass
    return d


def config_path() -> str:
    return os.path.join(app_data_dir(), "update.json")


def current_exe() -> str:
    """正在运行的程序路径；开发态（python 直接跑）返回空串"""
    if getattr(sys, "frozen", False):
        return os.path.abspath(sys.executable)
    return ""


def _to_url(src: str) -> str:
    """http(s)/file 原样返回；本地路径转 file:// URL"""
    src = (src or "").strip()
    if re.match(r"^(https?|file)://", src, re.I):
        if src.lower().startswith("file://") and not src.lower().startswith("file:///"):
            # file://C:/x -> file:///C:/x
            src = "file:///" + src[7:].lstrip("/")
        return src
    if os.path.exists(src):
        from pathlib import Path
        return Path(os.path.abspath(src)).as_uri()
    return src


def update_feed() -> str:
    env = (os.environ.get("WORDSPELL_UPDATE_FEED") or "").strip()
    if env:
        return _to_url(env)
    cfg = {}
    try:
        p = config_path()
        if os.path.exists(p):
            with open(p, "r", encoding="utf-8") as f:
                cfg = json.load(f) or {}
    except Exception as e:
        log.warning("读取更新配置失败：%s", e)
    feed = (cfg.get("feed") or "").strip() if isinstance(cfg, dict) else ""
    if feed:
        return _to_url(os.path.expandvars(os.path.expanduser(feed)))
    repo = ""
    if isinstance(cfg, dict):
        repo = (cfg.get("repo") or "").strip()
    repo = repo or GITHUB_REPO
    if repo:
        return GITHUB_API.format(repo=repo)
    return ""


# ---------- 版本号 ----------
def parse_version(s) -> tuple:
    out = []
    for part in str(s or "").strip().lstrip("vV").split("."):
        num = ""
        for ch in part:
            if ch.isdigit():
                num += ch
            else:
                break
        out.append(int(num) if num else 0)
    while len(out) < 3:
        out.append(0)
    return tuple(out[:4])


# ---------- 清单 ----------
def _open(url: str, timeout: float = 10, accept: str = None):
    req = urllib.request.Request(url, headers={
        "User-Agent": USER_AGENT,
        "Accept": accept or "application/vnd.github+json, application/json, */*",
    })
    return urllib.request.urlopen(req, timeout=timeout)


def _join_relative(base_url: str, rel: str) -> str:
    if not rel:
        return rel
    if re.match(r"^(https?|file)://", rel, re.I):
        return rel
    base = base_url.rsplit("/", 1)[0]
    return base.rstrip("/") + "/" + rel.lstrip("/")


def _parse_manifest(raw, source_url: str) -> dict:
    if not isinstance(raw, dict):
        raise UpdateError("更新清单格式不正确")
    # GitHub Releases API
    if "tag_name" in raw or ("assets" in raw and "version" not in raw):
        ver = str(raw.get("tag_name") or raw.get("name") or "").strip()
        notes = raw.get("body") or ""
        url, api_url, sha, size = "", "", "", 0
        for a in (raw.get("assets") or []):
            nm = str(a.get("name") or "").lower()
            if nm.endswith(".exe"):
                url = a.get("browser_download_url") or ""
                api_url = a.get("url") or ""
                size = int(a.get("size") or 0)
                dg = str(a.get("digest") or "")
                if dg.lower().startswith("sha256:"):
                    sha = dg.split(":", 1)[1].strip()
                break
        if not url and not api_url:
            raise UpdateError("这个发行版里没有 .exe 安装包")
        if not ver:
            raise UpdateError("更新清单缺少版本号")
        return {"version": ver.lstrip("vV"), "notes": notes, "url": url,
                "api_url": api_url, "sha256": sha.lower(), "size": size}
    # 自定义清单
    ver = str(raw.get("version") or raw.get("tag_name") or "").strip()
    url = str(raw.get("url") or raw.get("download_url") or "").strip()
    sha = str(raw.get("sha256") or raw.get("digest") or "").strip().lower()
    if sha.startswith("sha256:"):
        sha = sha.split(":", 1)[1].strip()
    notes = raw.get("notes") or raw.get("body") or ""
    size = int(raw.get("size") or 0)
    if not ver or not url:
        raise UpdateError("更新清单缺少 version 或 url")
    url = _join_relative(source_url, url)
    return {"version": ver.lstrip("vV"), "notes": notes, "url": url,
            "sha256": sha, "size": size}


def check_for_update(feed: str = None, timeout: float = 10) -> dict:
    """读取清单并比较版本；返回 {has_update, version, notes, url, sha256, current, ...}"""
    url = _to_url(feed) if feed else update_feed()
    if not url:
        raise UpdateError("尚未配置更新源（可在 %APPDATA%\\WordSpell\\update.json 填 feed 或 repo）")
    try:
        with _open(url, timeout) as r:
            body = r.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        raise UpdateError(f"更新源返回 HTTP {e.code}")
    except Exception as e:
        raise UpdateError(f"连接更新源失败：{e}")
    try:
        raw = json.loads(body)
    except Exception:
        raise UpdateError("更新清单不是有效的 JSON")
    info = _parse_manifest(raw, url)
    info["current"] = APP_VERSION
    info["has_update"] = parse_version(info["version"]) > parse_version(APP_VERSION)
    info["feed"] = url
    return info


# ---------- 下载 ----------
def download_update(info: dict, dest: str = None, progress_cb=None,
                    timeout: float = 30) -> str:
    """下载新 exe 到 update 目录并校验；返回本地路径"""
    url = info.get("url") or ""
    if not url:
        raise UpdateError("更新清单里没有下载地址")
    path = dest or os.path.join(update_dir(), "WordSpell_update.exe")
    part = path + ".part"
    try:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    except Exception:
        pass
    expect = (info.get("sha256") or "").lower()
    size = int(info.get("size") or 0)
    # 优先走 GitHub API 资产地址（api.github.com 在国内通常可达，会 302 到 release-assets 域名）；
    # 失败再退回 browser_download_url。两条路都是流式下载，校验放在下载成功之后统一做。
    candidates = []
    if info.get("api_url"):
        candidates.append((info["api_url"], "application/octet-stream"))
    if url:
        candidates.append((url, None))
    last_err = None
    got = ""
    total = 0
    try:
        for cu, acc in candidates:
            h = hashlib.sha256()
            total = 0
            try:
                with _open(cu, timeout, accept=acc) as r, open(part, "wb") as f:
                    while True:
                        chunk = r.read(256 * 1024)
                        if not chunk:
                            break
                        f.write(chunk)
                        h.update(chunk)
                        total += len(chunk)
                        if progress_cb:
                            try:
                                progress_cb(total, size)
                            except Exception:
                                pass
                    f.flush()
                    try:
                        os.fsync(f.fileno())
                    except Exception:
                        pass
                got = h.hexdigest().lower()
                break
            except Exception as e:
                last_err = e
                got = ""
                log.warning("下载地址不可用（%s…）：%s", cu[:60], e)
                if os.path.exists(part):
                    try:
                        os.remove(part)
                    except Exception:
                        pass
        if not got:
            raise UpdateError(f"下载失败：{last_err}")
        if expect and got != expect:
            raise UpdateError(f"安装包校验失败：SHA-256 不匹配（期望 {expect[:12]}…，实际 {got[:12]}…）")
        if not expect:
            log.warning("更新清单没有提供 sha256，跳过校验（仅检查了文件头）")
        with open(part, "rb") as f:
            if f.read(2) != b"MZ":
                raise UpdateError("下载到的不是有效的 Windows 程序")
        os.replace(part, path)
        info["_actual_sha256"] = got
        info["_size"] = total
        log.info("更新包已下载并校验：%s (%d 字节, sha256=%s)", path, total, got[:12])
        return path
    except UpdateError:
        raise
    except Exception as e:
        raise UpdateError(f"下载失败：{e}")
    finally:
        if os.path.exists(part):
            try:
                os.remove(part)
            except Exception:
                pass


# ---------- 安装（替换 exe） ----------
def _dir_writable(d: str) -> bool:
    try:
        probe = os.path.join(d, f".ws_write_test_{os.getpid()}.tmp")
        with open(probe, "wb") as f:
            f.write(b"ok")
        os.remove(probe)
        return True
    except Exception:
        return False


def _write_bat(path: str, text: str):
    for enc in ("mbcs", "gbk", "utf-8"):
        try:
            with open(path, "w", encoding=enc, newline="\r\n") as f:
                f.write(text)
            return
        except (UnicodeEncodeError, LookupError):
            continue
    with open(path, "w", encoding="utf-8", errors="replace", newline="\r\n") as f:
        f.write(text)


def apply_update(new_exe: str, target_exe: str = None, pid: int = None,
                 relaunch: bool = True) -> str:
    """写替换批处理并后台启动（调用方随后应立刻退出程序）。返回批处理路径。"""
    target = os.path.abspath(target_exe or current_exe() or "")
    if not target:
        raise UpdateError("开发模式下不能自动更新")
    if not os.path.exists(new_exe):
        raise UpdateError("更新包不存在")
    if not os.path.exists(target):
        raise UpdateError(f"找不到当前程序：{target}")
    d = os.path.dirname(target)
    if not _dir_writable(d):
        raise UpdateError(f"安装目录没有写入权限：{d}\n请用管理员身份运行一次，或手动替换")
    pid = int(pid or os.getpid())
    bat = os.path.join(update_dir(), "apply_update.bat")
    logfile = os.path.join(app_data_dir(), "logs", "update.log")
    tmpout = os.path.join(update_dir(), "apply_tmp.txt")
    old = target + ".old"

    if relaunch:
        start_line = (f'>>"%LOG%" echo [%date% %time%] 尝试重新启动\r\n'
                      f'start "" "{target}"\r\n'
                      f'>>"%LOG%" echo [%date% %time%] 重启命令已发出 err=%errorlevel%')
    else:
        start_line = f'>>"{logfile}" echo [%date% %time%] 测试模式：不重启'

    lines = [
        "@echo off",
        "setlocal",
        f'set "NEW={new_exe}"',
        f'set "DST={target}"',
        f'set "OLD={old}"',
        f'set "LOG={logfile}"',
        f'set "TL={tmpout}"',
        f'set "PID={pid}"',
        "if not exist \"%LOG%\" type nul > \"%LOG%\"",
        '>>"%LOG%" echo [%date% %time%] 更新脚本启动 pid=%PID%',
        "set /a TRY=0",
        ":wait_exit",
        "set /a TRY+=1",
        "if %TRY% GTR 240 goto do_swap",
        # 不要用管道喂 findstr：脱离控制台的进程里 findstr 会等 stdin 一直挂住；先落临时文件再查
        'tasklist /FI "PID eq %PID%" /NH > "%TL%" 2>nul',
        'findstr /C:" %PID% " "%TL%" >nul 2>nul',
        "if not errorlevel 1 (",
        "    ping -n 1 -w 500 127.0.0.1 >nul",
        "    goto wait_exit",
        ")",
        ":do_swap",
        "ping -n 2 127.0.0.1 >nul",
        "set /a TRY=0",
        ":swap",
        "set /a TRY+=1",
        'if %TRY% GTR 80 goto fail',
        'if exist "%OLD%" del /f /q "%OLD%" >nul 2>nul',
        'move /Y "%DST%" "%OLD%" >nul 2>nul',
        "if errorlevel 1 (",
        "    ping -n 1 -w 500 127.0.0.1 >nul",
        "    goto swap",
        ")",
        'move /Y "%NEW%" "%DST%" >nul 2>nul',
        "if errorlevel 1 (",
        '    >>"%LOG%" echo [%date% %time%] 写入新版本失败，恢复旧版本',
        '    move /Y "%OLD%" "%DST%" >nul 2>nul',
        "    goto fail",
        ")",
        '>>"%LOG%" echo [%date% %time%] 已替换为新版本',
        'if exist "%TL%" del /f /q "%TL%" >nul 2>nul',
        start_line,
        "del /f /q \"%~f0\" >nul 2>nul",
        "exit /b 0",
        ":fail",
        '>>"%LOG%" echo [%date% %time%] 更新失败（旧版本已保留）',
        'if exist "%TL%" del /f /q "%TL%" >nul 2>nul',
        f'start "" "{target}"' if relaunch else "rem no relaunch",
        "exit /b 1",
    ]
    _write_bat(bat, "\r\n".join(lines) + "\r\n")
    log.info("更新批处理已生成：%s（等待旧进程 %s 退出后替换 %s）", bat, pid, target)
    flags = 0
    if os.name == "nt":
        flags = getattr(subprocess, "DETACHED_PROCESS", 0) | \
            getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    # 关键：当前进程是 PyInstaller onefile 时，环境里带着 _PYI_* / _MEIPASS 等变量，
    # 继承给批处理和它重启的新 exe 会让新进程去加载已删除的旧 _MEI 目录里的 DLL
    # （报 “Failed to load Python DLL …python313.dll”），这里必须清干净。
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith(("_PYI_", "PYINSTALLER", "_MEIPASS"))}
    subprocess.Popen(
        ["cmd.exe", "/c", bat],
        creationflags=flags,
        close_fds=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=env,
    )
    return bat


def cleanup_old_version():
    """启动时清掉上次更新留下的 .old 残留"""
    exe = current_exe()
    if not exe:
        return
    old = exe + ".old"
    if os.path.exists(old):
        try:
            os.remove(old)
            log.info("已清理旧版本残留：%s", old)
        except Exception as e:
            log.debug("清理 %s 失败（稍后自动覆盖）：%s", old, e)


# ---------- 卸载 ----------
def uninstall() -> str:
    """写卸载批处理并后台启动（调用方随后应立刻退出程序）。

    批处理会等待当前进程退出后，依次删除：
    1. 桌面快捷方式（当前用户桌面 + 公共桌面）
    2. 安装目录（%LOCALAPPDATA%\\Programs\\WordSpell）
    3. 全部用户数据（%APPDATA%\\WordSpell：进度 / 设置 / 日志 / 更新缓存 / 凭据）
    返回批处理路径。
    """
    if not getattr(sys, "frozen", False):
        raise UpdateError("开发模式下不能卸载（需运行打包后的 exe）")
    data = app_data_dir()
    local = os.environ.get("LOCALAPPDATA") or ""
    install = os.path.join(local, "Programs", "WordSpell") if local else ""
    desktop = os.path.join(os.path.expanduser("~"), "Desktop", "WordSpell.lnk")
    public = os.path.join(os.environ.get("PUBLIC") or r"C:\Users\Public",
                          "Desktop", "WordSpell.lnk")
    pid = os.getpid()
    tmpdir = os.environ.get("TEMP") or os.path.dirname(install) or os.path.expanduser("~")
    bat = os.path.join(tmpdir, f"WordSpell_uninstall_{pid}.bat")
    tl = os.path.join(tmpdir, f"WordSpell_uninstall_{pid}.tmp")
    logfile = os.path.join(tmpdir, f"WordSpell_uninstall_{pid}.log")

    lines = [
        "@echo off",
        "setlocal EnableDelayedExpansion",
        f'set "PID={pid}"',
        f'set "INSTALL={install}"',
        f'set "DATA={data}"',
        f'set "LNK1={desktop}"',
        f'set "LNK2={public}"',
        f'set "TL={tl}"',
        f'set "LOG={logfile}"',
        f'>>"%LOG%" echo [%date% %time%] 卸载脚本启动 pid=%PID%',
        "set /a TRY=0",
        ":wait_exit",
        "set /a TRY+=1",
        "if !TRY! GTR 600 goto cleanup",
        'tasklist /FI "PID eq %PID%" /NH > "%TL%" 2>nul',
        'findstr /C:" %PID% " "%TL%" >nul 2>nul',
        "if not errorlevel 1 (",
        "    ping -n 1 -w 500 127.0.0.1 >nul",
        "    goto wait_exit",
        ")",
        ":cleanup",
        "ping -n 2 127.0.0.1 >nul",
        'if exist "%LNK1%" del /f /q "%LNK1%" >nul 2>nul',
        'if exist "%LNK2%" del /f /q "%LNK2%" >nul 2>nul',
        "set /a TRY2=0",
        ":rm_install",
        "set /a TRY2+=1",
        'if exist "%INSTALL%" (',
        '    rd /s /q "%INSTALL%" >nul 2>nul',
        "    if exist \"%INSTALL%\" (",
        "        if !TRY2! LSS 30 (",
        "            ping -n 1 -w 400 127.0.0.1 >nul",
        "            goto rm_install",
        "        )",
        "    )",
        ")",
        "set /a TRY3=0",
        ":rm_data",
        "set /a TRY3+=1",
        'if exist "%DATA%" (',
        '    rd /s /q "%DATA%" >nul 2>nul',
        "    if exist \"%DATA%\" (",
        "        if !TRY3! LSS 30 (",
        "            ping -n 1 -w 400 127.0.0.1 >nul",
        "            goto rm_data",
        "        )",
        "    )",
        ")",
        f'>>"%LOG%" echo [%date% %time%] 卸载完成 install_exist=%INSTALL% data_exist=%DATA%',
        'if exist "%TL%" del /f /q "%TL%" >nul 2>nul',
        "del /f /q \"%~f0\" >nul 2>nul",
        "exit /b 0",
    ]
    _write_bat(bat, "\r\n".join(lines) + "\r\n")
    log.info("卸载批处理已生成：%s（等待进程 %s 退出后清理）", bat, pid)
    flags = 0
    if os.name == "nt":
        flags = getattr(subprocess, "DETACHED_PROCESS", 0) | \
            getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith(("_PYI_", "PYINSTALLER", "_MEIPASS"))}
    subprocess.Popen(
        ["cmd.exe", "/c", bat],
        creationflags=flags,
        close_fds=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=env,
    )
    return bat