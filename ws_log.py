# -*- coding: utf-8 -*-
"""日志与崩溃收集

- 运行日志：%APPDATA%\\WordSpell\\logs\\app.log（1MB 轮转，保留 3 份）
- 崩溃报告：%APPDATA%\\WordSpell\\logs\\crash-YYYYMMDD-HHMMSS-pid.txt
  含版本、系统、Python、堆栈、最近 40 行运行日志
- 钩子：sys.excepthook（主线程）、threading.excepthook（子线程）、Qt 消息处理器
"""
import os
import sys
import time
import platform
import threading
import traceback
import logging
from logging.handlers import RotatingFileHandler

from version import APP_VERSION, BUILD_DATE

LOG_NAME = "app.log"
MAX_BYTES = 1024 * 1024
BACKUP_COUNT = 3


def data_dir() -> str:
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(base, "WordSpell")


def logs_dir() -> str:
    d = os.path.join(data_dir(), "logs")
    try:
        os.makedirs(d, exist_ok=True)
    except Exception:
        pass
    return d


log = logging.getLogger("wordspell")
_ready = False


def setup_logging(console: bool = False):
    """初始化轮转文件日志（重复调用只生效一次）"""
    global _ready
    if _ready:
        return log
    _ready = True
    log.setLevel(logging.DEBUG)
    log.propagate = False
    try:
        os.makedirs(logs_dir(), exist_ok=True)
        fh = RotatingFileHandler(
            os.path.join(logs_dir(), LOG_NAME), maxBytes=MAX_BYTES,
            backupCount=BACKUP_COUNT, encoding="utf-8")
        fh.setLevel(logging.DEBUG)
        fh.setFormatter(logging.Formatter(
            "%(asctime)s.%(msecs)03d %(levelname)-7s [%(name)s] %(message)s",
            "%Y-%m-%d %H:%M:%S"))
        log.addHandler(fh)
    except Exception:
        pass
    if console and sys.stderr is not None:
        try:
            sh = logging.StreamHandler(sys.stderr)
            sh.setLevel(logging.WARNING)
            sh.setFormatter(logging.Formatter("%(levelname)s [%(name)s] %(message)s"))
            log.addHandler(sh)
        except Exception:
            pass
    log.info("========== WordSpell v%s (%s) 启动 | pid=%s | python=%s | %s ==========",
             APP_VERSION, BUILD_DATE, os.getpid(), platform.python_version(),
             platform.platform())
    return log


def tail_log(n: int = 40) -> str:
    """取运行日志最后 n 行，附进崩溃报告"""
    try:
        p = os.path.join(logs_dir(), LOG_NAME)
        with open(p, "r", encoding="utf-8", errors="replace") as f:
            return "".join(f.readlines()[-n:])
    except Exception:
        return ""


def write_crash_report(exc_type, exc, tb, source: str = "main", extra: str = "") -> str:
    """把一次崩溃写成 crash-*.txt，返回文件路径"""
    ts = time.strftime("%Y%m%d-%H%M%S")
    base = os.path.join(logs_dir(), f"crash-{ts}-{os.getpid()}")
    path = base + ".txt"
    n = 1
    while os.path.exists(path):
        path = f"{base}-{n}.txt"
        n += 1
    try:
        tb_text = "".join(traceback.format_exception(exc_type, exc, tb))
    except Exception:
        tb_text = f"{exc_type}: {exc}\n"
    header = [
        f"WordSpell 崩溃报告",
        f"版本: v{APP_VERSION} ({BUILD_DATE})",
        f"时间: {time.strftime('%Y-%m-%d %H:%M:%S')}",
        f"来源: {source}",
        f"系统: {platform.platform()}",
        f"Python: {platform.python_version()}",
        f"可执行文件: {sys.executable}",
        f"进程: pid={os.getpid()}",
        "",
        "---------- 堆栈 ----------",
        tb_text,
    ]
    if extra:
        header += ["---------- 附加信息 ----------", extra, ""]
    tail = tail_log(40)
    if tail:
        header += ["---------- 最近运行日志 ----------", tail]
    text = "\n".join(header)
    try:
        os.makedirs(logs_dir(), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            try:
                os.fsync(f.fileno())
            except Exception:
                pass
        os.replace(tmp, path)
    except Exception:
        # 最后手段：直接写，不再讲究
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
        except Exception:
            pass
    try:
        log.critical("崩溃报告已写入 %s\n%s", path, tb_text)
    except Exception:
        pass
    return path


def _safe_call(fn, *args):
    if fn is None:
        return
    try:
        fn(*args)
    except Exception:
        try:
            log.exception("崩溃回调自身出错")
        except Exception:
            pass


def install_excepthooks(on_crash=None):
    """接管未捕获异常：写崩溃报告，再交给 on_crash(exc_type, exc, tb, path)"""
    def _hook(t, v, tb):
        if issubclass(t, KeyboardInterrupt):
            sys.__excepthook__(t, v, tb)
            return
        path = write_crash_report(t, v, tb, source="主线程")
        _safe_call(on_crash, t, v, tb, path)

    sys.excepthook = _hook

    def _thread_hook(args):
        if args.exc_type is SystemExit:
            return
        tname = getattr(args.thread, "name", "?") if args.thread else "?"
        path = write_crash_report(args.exc_type, args.exc_value, args.exc_traceback,
                                  source=f"子线程 {tname}")
        _safe_call(on_crash, args.exc_type, args.exc_value, args.exc_traceback, path)

    threading.excepthook = _thread_hook
    log.info("崩溃钩子已安装")


_qt_installed = False


def install_qt_message_handler():
    """把 Qt 的警告/严重消息写进日志；致命消息落成崩溃文件"""
    global _qt_installed
    if _qt_installed:
        return
    _qt_installed = True
    try:
        from PySide6.QtCore import qInstallMessageHandler, QtMsgType
    except Exception:
        return

    def _handler(mode, ctx, msg):
        try:
            if mode == QtMsgType.QtDebugMsg:
                return
            name = {
                QtMsgType.QtInfoMsg: "INFO",
                QtMsgType.QtWarningMsg: "WARN",
                QtMsgType.QtCriticalMsg: "CRIT",
                QtMsgType.QtFatalMsg: "FATAL",
            }.get(mode, str(mode))
            log.warning("Qt[%s] %s", name, msg)
            if mode == QtMsgType.QtFatalMsg:
                ts = time.strftime("%Y%m%d-%H%M%S")
                p = os.path.join(logs_dir(), f"crash-{ts}-{os.getpid()}-qt.txt")
                with open(p, "w", encoding="utf-8") as f:
                    f.write(f"WordSpell Qt 致命错误\n版本: v{APP_VERSION}\n时间: {ts}\n\n{msg}\n\n")
                    f.write(tail_log(40))
        except Exception:
            pass

    qInstallMessageHandler(_handler)