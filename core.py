# -*- coding: utf-8 -*-
"""
核心逻辑层：词库、进度存储、遗忘曲线调度、设置、发音、联网工具
"""
import json
import os
import re
import sys
import shutil
import socket
import time
import math
import wave
import random
import datetime
import html
import logging
import threading
import urllib.request
import winsound

log = logging.getLogger("wordspell.core")

# ---------- 路径 ----------
def app_data_dir() -> str:
    """应用数据目录（用户级，写进度用）"""
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    d = os.path.join(base, "WordSpell")
    os.makedirs(d, exist_ok=True)
    return d

def resource_dir() -> str:
    """打包后或开发态下的资源目录（data/ 等只读资源）"""
    if getattr(sys, "frozen", False):
        # PyInstaller 打包后
        return os.path.join(sys._MEIPASS)  # type: ignore[attr-defined]
    return os.path.dirname(os.path.abspath(__file__))

DATA_DIR = os.path.join(resource_dir(), "data")

# ---------- 遗忘曲线档位（天） ----------
# stage 0: 新词当天（当天学 + 当天练）
# stage 1: 1 天后
# stage 2: 3 天后
# stage 3: 7 天后
# stage 4: 21 天后
# stage 5: 60 天后
# stage 6: 毕业（长期记住，不再排复习）
# 答错只降一档，不清零，避免一个词永远卡在"明天再见"
INTERVALS_DAYS = [0, 1, 3, 7, 21, 60, 120]
GRADUATE_STAGE = 6  # 到达此档即视为已掌握


# ---------- 词库 ----------
class WordBank:
    def __init__(self, path: str, book_filter=None):
        self.path = path
        with open(path, "r", encoding="utf-8") as f:
            self.all_data = json.load(f)
        self.book_filter = book_filter
        self._apply_filter()

    def _apply_filter(self):
        f = self.book_filter
        if f and f != "all":
            self.words = [w for w in self.all_data
                          if w.get("book_short") == f]
        else:
            self.words = list(self.all_data)
        # 以 word 字段为 key
        self.by_word = {w["word"]: w for w in self.words}

    def set_book_filter(self, f):
        self.book_filter = f
        self._apply_filter()

    def books(self):
        """该词库包含的分册（按出现顺序）"""
        out = []
        for w in self.all_data:
            b = w.get("book_short")
            if b and b not in out:
                out.append(b)
        return out

    def all_words(self):
        return self.words

    def units(self):
        """按"单元"分好组的词序列：[(单元名, [词...]), ...]

        - 高中词库用教材自带的 分册/单元
        - 考研、雅思词库没有单元字段，用按中文释义聚类生成的主题单元
          （data/units_kaoyan.json 等），让同一单元的单词意思相近
        """
        if getattr(self, "_units_cache", None) is not None:
            return self._units_cache
        words = self.words
        units = []

        if any(w.get("book") and w.get("unit") for w in words):
            buckets = {}
            order = []
            for w in words:
                key = (w.get("book_short") or w.get("book") or "", w.get("unit") or "")
                if key not in buckets:
                    buckets[key] = []
                    order.append(key)
                buckets[key].append(w)
            for book, unit in order:
                title = unit if not book else f"{book}·{unit}"
                for w in buckets[(book, unit)]:
                    w["_unit"] = title
                units.append((title, buckets[(book, unit)]))
            self._units_cache = units
            return units

        path = self._units_path()
        data = []
        if path and os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except Exception:
                data = []

        mapping = {}
        title_order = []
        for item in data:
            t = item.get("title") or "综合词汇"
            if t not in title_order:
                title_order.append(t)
            for wd in item.get("words", []):
                mapping[wd] = t

        buckets = {t: [] for t in title_order}
        extra = []
        for w in words:
            t = mapping.get(w["word"])
            if t and t in buckets:
                buckets[t].append(w)
            else:
                extra.append(w)
        for t in title_order:
            if buckets[t]:
                for w in buckets[t]:
                    w["_unit"] = t
                units.append((t, buckets[t]))
        for i in range(0, len(extra), 24):
            chunk = extra[i:i + 24]
            title = "综合词汇 %d" % (i // 24 + 1)
            for w in chunk:
                w["_unit"] = title
            units.append((title, chunk))
        self._units_cache = units
        return units

    def _units_path(self):
        stem = os.path.basename(self.path)
        if stem.startswith("words_"):
            stem = stem[len("words_"):]
        if stem.endswith(".json"):
            stem = stem[:-5]
        return os.path.join(os.path.dirname(self.path), f"units_{stem}.json")

    def unit_title(self, word: str):
        for w in self.words:
            if w["word"] == word:
                return w.get("_unit")
        return None

    def total(self) -> int:
        return len(self.words)


# ---------- 存档：原子写 + 读坏自动回退备份 ----------
def atomic_write_json(path: str, data) -> bool:
    """原子写入 JSON：先写 .tmp 并落盘，旧文件复制成 .bak 留底，再 os.replace 覆盖。
    中途被杀进程/断电时，原文件（或 .bak）仍然完整。失败返回 False 并记日志。"""
    d = os.path.dirname(os.path.abspath(path))
    tmp = path + ".tmp"
    try:
        os.makedirs(d, exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            try:
                os.fsync(f.fileno())
            except Exception as e:
                log.debug("fsync %s 失败：%s", tmp, e)
        if os.path.exists(path):
            try:
                shutil.copy2(path, path + ".bak")
            except Exception as e:
                log.debug("备份 %s 失败：%s", path, e)
        os.replace(tmp, path)
        return True
    except Exception:
        log.exception("写入 %s 失败", path)
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except Exception as e:
            log.debug("清理 %s 失败：%s", tmp, e)
        return False


def load_json_with_backup(path: str, default=None):
    """读 JSON；主文件坏了自动回退 .bak。返回 (data, status)
    status: ok / restored（已从备份恢复）/ corrupt（主文件与备份都坏，坏文件已改名保留）/ empty（不存在）"""
    def _read(p: str):
        with open(p, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError("根节点不是 JSON 对象")
        return data

    if not os.path.exists(path):
        return default, "empty"
    try:
        return _read(path), "ok"
    except Exception as e:
        log.error("读取 %s 失败：%s", path, e)
    bak = path + ".bak"
    if os.path.exists(bak):
        try:
            data = _read(bak)
            try:
                bad = f"{path}.corrupt-{datetime.datetime.now():%Y%m%d-%H%M%S}"
                os.replace(path, bad)
                log.warning("损坏的 %s 已保留为 %s", path, bad)
            except Exception as ee:
                log.debug("保留损坏文件失败：%s", ee)
            try:
                os.replace(bak, path)
            except Exception as ee:
                log.debug("备份回写失败：%s", ee)
                atomic_write_json(path, data)
            log.warning("%s 已从备份恢复", path)
            return data, "restored"
        except Exception as e2:
            log.error("备份 %s 也不可用：%s", bak, e2)
    try:
        bad = f"{path}.corrupt-{datetime.datetime.now():%Y%m%d-%H%M%S}"
        os.replace(path, bad)
        log.error("主文件与备份均损坏，已把 %s 改名保留为 %s", path, bad)
    except Exception as ee:
        log.debug("改名损坏文件失败：%s", ee)
    return default, "corrupt"


# ---------- 设置 ----------
DEFAULT_SETTINGS = {
    "daily_new": 20,          # 每天新学词数
    "accent": "us",           # us / uk
    "show_example": True,     # 新词页是否显示例句
    "show_phonetic": True,   # 是否显示音标
    "show_animation": True,  # 错误动画
    "show_sound": True,       # 提示音
    "bank": "kaoyan",         # 当前词库 gaokao/kaoyan/ielts
    "book_filter": "all",     # 高考教材分册筛选，all=全部
    "review_cap": 120,        # 每日复习上限（0 = 不限）
    "browse_first": True,     # 今日学习前先整体浏览一遍
    "auto_update": True,      # 启动后后台检查更新
}

class Settings:
    def __init__(self, path: str):
        self.path = path
        self.data = dict(DEFAULT_SETTINGS)
        self.load_status = "empty"      # ok / restored / corrupt / empty
        saved, status = load_json_with_backup(path, None)
        self.load_status = status
        if isinstance(saved, dict):
            self.data.update(saved)
        # 已废除的旧键「每日总量上限」：启动即清掉，不留脏数据
        if "daily_total" in self.data:
            self.data.pop("daily_total", None)
            log.info("已清除旧设置键 daily_total")
            self.save()

    def get(self, key):
        return self.data.get(key, DEFAULT_SETTINGS.get(key))

    def set(self, key, value):
        self.data[key] = value
        self.save()

    def save(self) -> bool:
        return atomic_write_json(self.path, self.data)


# ---------- 进度存储 ----------
class ProgressStore:
    """
    progress.json 结构:
    {
      "version": 1,
      "words": {
         "abandon": {
            "stage": 0..6,
            "last_review": "2026-11-04",
            "next_review": "2026-11-04",
            "correct": 0,
            "wrong": 0,
            "learned": false
         }, ...
      },
      "last_date": "2026-11-04",
      "today_new_done": 0
    }
    """
    def __init__(self, path: str):
        self.path = path
        self.load_status = "empty"      # ok / restored / corrupt / empty
        self.data = {
            "version": 1,
            "words": {},
            "last_date": "",
            "today_new_done": 0,
            "today_review_done": 0,
        }
        saved, status = load_json_with_backup(path, None)
        self.load_status = status
        if isinstance(saved, dict):
            self.data.update(saved)
        self.data.setdefault("words", {})
        if not isinstance(self.data.get("words"), dict):
            self.data["words"] = {}
        self.data.setdefault("today_new_done", 0)
        self.data.setdefault("today_review_done", 0)
        self.data.setdefault("checkin_days", [])

    def today_str(self) -> str:
        return datetime.date.today().isoformat()

    # ---------- 打卡 ----------
    def checkin_today(self) -> int:
        """完成今日任务时记一次打卡，返回连续天数。一天只记一次。"""
        today = self.today_str()
        days = [d for d in (self.data.get("checkin_days") or [])
                if isinstance(d, str) and d]
        if today not in days:
            days.append(today)
        days = sorted(set(days))[-400:]
        self.data["checkin_days"] = days
        self.save()
        return self.streak_days()

    def streak_days(self) -> int:
        """从今天（或昨天）往前数连续打卡的天数"""
        days = set(d for d in (self.data.get("checkin_days") or [])
                   if isinstance(d, str) and d)
        if not days:
            return 0
        cur = datetime.date.today()
        if cur.isoformat() not in days:
            cur -= datetime.timedelta(days=1)
            if cur.isoformat() not in days:
                return 0
        n = 0
        while cur.isoformat() in days and n < 4000:
            n += 1
            cur -= datetime.timedelta(days=1)
        return n

    def checkin_total(self) -> int:
        return len(set(self.data.get("checkin_days") or []))

    def get_state(self, word: str) -> dict:
        return self.data["words"].get(word)

    def is_new(self, word: str) -> bool:
        s = self.data["words"].get(word)
        return s is None or not s.get("learned", False)

    def add_new_word(self, word: str):
        """新词第一次学习时调用，建立记录"""
        today = self.today_str()
        self.data["words"][word] = {
            "stage": 0,
            "last_review": today,
            "next_review": today,  # 当天就学+练
            "correct": 0,
            "wrong": 0,
            "learned": True,
        }

    def record_result(self, word: str, correct: bool):
        """记录一次拼写结果，并更新下次复习时间"""
        today = self.today_str()
        s = self.data["words"].get(word)
        if s is None:
            s = {"stage": 0, "last_review": today, "next_review": today,
                 "correct": 0, "wrong": 0, "learned": True}
            self.data["words"][word] = s

        s["last_review"] = today
        if correct:
            s["correct"] = s.get("correct", 0) + 1
            s["stage"] = min(s.get("stage", 0) + 1, GRADUATE_STAGE)
        else:
            s["wrong"] = s.get("wrong", 0) + 1
            # 答错只往回落一档（不清零），避免该词第二天立刻又到期
            s["stage"] = max(0, s.get("stage", 0) - 1)

        # 计算 next_review
        days = INTERVALS_DAYS[s["stage"]]
        next_dt = datetime.date.today() + datetime.timedelta(days=days)
        s["next_review"] = next_dt.isoformat()

    def record_browse(self, word: str, known: bool):
        """浏览模块的"认识 / 不认识"：
        认识 → 直接记到 lightly-known（stage 至少 2），往后少出现；
        不认识 → 打回 stage 0、今天到期，进入学习队列。
        """
        today = self.today_str()
        s = self.data["words"].get(word)
        if s is None:
            s = {"stage": 0, "last_review": today, "next_review": today,
                 "correct": 0, "wrong": 0, "learned": True}
            self.data["words"][word] = s

        s["last_review"] = today
        if known:
            s["correct"] = s.get("correct", 0) + 1
            s["stage"] = max(s.get("stage", 0), 2)
        else:
            s["wrong"] = s.get("wrong", 0) + 1
            s["stage"] = 0

        days = INTERVALS_DAYS[s["stage"]]
        next_dt = datetime.date.today() + datetime.timedelta(days=days)
        s["next_review"] = next_dt.isoformat()
        self.save()

    def record_sweep(self, word: str, known: bool):
        """全库沉浸刷词：认识就只记一次，不动原有复习间隔；
        不认识才打回 stage 0、今天到期，最后统一去拼写。
        """
        today = self.today_str()
        s = self.data["words"].get(word)
        created = s is None
        if created:
            s = {"stage": 0, "last_review": today, "next_review": today,
                 "correct": 0, "wrong": 0, "learned": True}
            self.data["words"][word] = s
        s["last_review"] = today
        if known:
            s["correct"] = s.get("correct", 0) + 1
            s["stage"] = max(s.get("stage", 0), 2)
            s["swept"] = s.get("swept", 0) + 1
            # 没学过的词在刷词时认出来，给 3 天后复习；已有进度则保持原有间隔不变
            if created:
                s["next_review"] = (datetime.date.today()
                                    + datetime.timedelta(days=INTERVALS_DAYS[2])).isoformat()
        else:
            s["wrong"] = s.get("wrong", 0) + 1
            s["stage"] = 0
            s["next_review"] = today

    # ---------- 全库刷词的周周期 ----------
    def sweep_snapshot(self) -> dict:
        d = self.data.setdefault("sweep", {})
        return {"start": d.get("start", ""), "pos": int(d.get("pos", 0)),
                "done": d.get("done", "")}

    def sweep_new_cycle(self) -> dict:
        """开启新一周的全库浏览，回到第一个词"""
        d = self.data.setdefault("sweep", {})
        d["start"] = self.today_str()
        d["pos"] = 0
        d["done"] = ""
        self.save()
        return {"start": d["start"], "pos": 0, "done": ""}

    def sweep_set_pos(self, pos: int):
        d = self.data.setdefault("sweep", {})
        d["pos"] = max(0, int(pos))
        if not d.get("start"):
            d["start"] = self.today_str()
        self.save()

    def sweep_mark_done(self, total: int):
        d = self.data.setdefault("sweep", {})
        d["pos"] = int(total)
        d["done"] = self.today_str()
        self.save()

    def due_review_words(self, bank: WordBank, limit: int = 0):
        """今天到期的词（不含已毕业的），可按优先级只取前 limit 个。

        排序：逾期越久越优先 → 错得越多越优先 → 阶段越靠前越优先。
        limit<=0 表示不限制（全部返回）。
        """
        today = datetime.date.today()
        due = []
        for w in bank.all_words():
            st = self.data["words"].get(w["word"])
            if not st:
                continue
            if st.get("stage", 0) >= GRADUATE_STAGE:
                continue
            nxt = st.get("next_review", "9999")
            if nxt <= today.isoformat():
                try:
                    overdue = (today - datetime.date.fromisoformat(nxt)).days
                except Exception:
                    overdue = 0
                due.append((overdue, st.get("wrong", 0), st.get("stage", 0), w))
        due.sort(key=lambda t: (-t[0], -t[1], t[2]))
        words = [t[3] for t in due]
        if limit and limit > 0:
            return words[:limit]
        return words

    def new_words_to_learn(self, bank: WordBank, limit: int):
        """按单元顺序取还没学过的词（同一单元的词会连着出现）"""
        if limit <= 0:
            return []
        todo = []
        for _title, ws in bank.units():
            for w in ws:
                if self.is_new(w["word"]):
                    todo.append(w)
                    if len(todo) >= limit:
                        return todo
        return todo

    def stats(self, bank: WordBank) -> dict:
        total = bank.total()
        learned = 0
        known = 0
        due = 0
        today = self.today_str()
        for w in bank.all_words():
            st = self.data["words"].get(w["word"])
            if not st:
                continue
            if st.get("learned"):
                learned += 1
            if st.get("stage", 0) >= GRADUATE_STAGE:
                known += 1
            elif st.get("next_review", "9999") <= today:
                due += 1
        return {
            "total": total,
            "learned": learned,
            "known": known,
            "due": due,
            "new_left": total - learned,
        }

    def wrong_words(self, bank: WordBank):
        """返回所有拼错过的词（wrong>0），按错次数倒序"""
        rows = []
        for w in bank.all_words():
            st = self.data["words"].get(w["word"])
            if st and st.get("wrong", 0) > 0:
                rows.append((w, st.get("wrong", 0), st.get("correct", 0)))
        rows.sort(key=lambda r: -r[1])
        return [r[0] for r in rows]

    def export_json(self, path: str):
        with open(path, "w", encoding="utf-8") as f:
            json.dump(self.data, f, ensure_ascii=False, indent=2)

    def import_json(self, path: str) -> bool:
        try:
            with open(path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if "words" not in loaded:
                return False
            self.data = loaded
            self.save()
            return True
        except Exception:
            return False

    def save(self) -> bool:
        return atomic_write_json(self.path, self.data)

    def reset_daily_if_new_day(self):
        today = self.today_str()
        if self.data.get("last_date") != today:
            self.data["last_date"] = today
            self.data["today_new_done"] = 0
            self.data["today_review_done"] = 0
            self.save()

    def bump_today(self, kind: str):
        """当天完成一个词（new / review），累加到当日额度计数"""
        self.reset_daily_if_new_day()
        if kind == "new":
            self.data["today_new_done"] = self.data.get("today_new_done", 0) + 1
        else:
            self.data["today_review_done"] = self.data.get("today_review_done", 0) + 1
        self.save()

    def plan_for_today(self, bank: WordBank, daily_new: int, review_cap: int):
        """算出今天还能发多少：返回 (新词数, 复习数, 到期总数, 已完成新词, 已完成复习)。

        一天只发一份额度：已完成的部分会从额度里扣掉，退出重进不会重复发。
        新词额度 = 每日新词 - 今天已学新词；复习额度 = 每日复习上限 - 今天已复习
        （复习上限为 0 表示不限，到期多少发多少）。两者互不挤占。
        """
        self.reset_daily_if_new_day()
        st = self.stats(bank)
        done_new = int(self.data.get("today_new_done", 0) or 0)
        done_review = int(self.data.get("today_review_done", 0) or 0)
        quota_new = max(0, int(daily_new) - done_new)
        if review_cap > 0:
            quota_review = max(0, int(review_cap) - done_review)
        else:
            quota_review = 10 ** 9
        due_n = min(st["due"], quota_review)
        new_n = min(st["new_left"], quota_new)
        return new_n, due_n, st["due"], done_new, done_review


# ---------- 在线查词（有道词典页面） ----------
def youdao_search_url(word: str) -> str:
    return f"https://dict.youdao.com/search?q={urllib.request.quote(word)}&le=eng"


# ---------- 网络状态 ----------
def network_online(timeout: float = 2.0) -> bool:
    """快速判断当前是否可联网（连接可靠主机）"""
    for host in ("www.baidu.com", "dict.youdao.com"):
        try:
            socket.create_connection((host, 443), timeout=timeout).close()
            return True
        except Exception:
            continue
    return False


_TAG_RE = re.compile(r"<[^>]+>")

def _strip_html(text: str) -> str:
    if not text:
        return ""
    return _TAG_RE.sub("", text).strip()

def _as_list(x):
    if x is None:
        return []
    if isinstance(x, list):
        return x
    return [x]

def _http_json(url: str, timeout: float = 8.0):
    req = urllib.request.Request(
        url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "ignore"))


# ---------- 在线详细查词（有道 jsonapi：中文释义/双语例句/同义词/词组/词形） ----------
def online_lookup(word: str, timeout: float = 8.0):
    """
    返回结构化详细结果；任何异常或无内容返回 None（调用方据此回退本地）。
    """
    url = "https://dict.youdao.com/jsonapi?q=" + urllib.request.quote(word)
    try:
        d = _http_json(url, timeout)
    except Exception:
        return None

    out = {
        "usphone": "", "ukphone": "", "exam_types": [],
        "defs": [], "forms": [], "examples": [],
        "synonyms": [], "phrases": [],
    }

    ec = d.get("ec") or {}
    out["exam_types"] = _as_list(ec.get("exam_type"))
    for entry in _as_list(ec.get("word")):
        out["usphone"] = out["usphone"] or entry.get("usphone", "")
        out["ukphone"] = out["ukphone"] or entry.get("ukphone", "")
        items = []
        for trs in _as_list(entry.get("trs")):
            for tr in _as_list(trs.get("tr")):
                l = tr.get("l") or {}
                for i in _as_list(l.get("i")):
                    if isinstance(i, str):
                        items.append(i)
        if items:
            out["defs"].append({"pos": "", "items": items})
        for wf_wrap in _as_list(entry.get("wfs")):
            wf = wf_wrap.get("wf") or {}
            if wf.get("name") and wf.get("value"):
                out["forms"].append(
                    {"name": wf["name"], "value": wf["value"]})

    bp = d.get("blng_sents_part") or {}
    for pair in _as_list(bp.get("sentence-pair"))[:5]:
        en = _strip_html(pair.get("sentence-eng", ""))
        zh = (pair.get("sentence-translation") or "").strip()
        if en:
            out["examples"].append({"en": en, "zh": zh})

    syno = d.get("syno") or {}
    for wrap in _as_list(syno.get("synos")):
        s = wrap.get("syno") or {}
        words = [w.get("w", "") for w in _as_list(s.get("ws"))
                 if w.get("w")]
        if words:
            out["synonyms"].append({
                "pos": s.get("pos", ""), "words": words,
                "tran": s.get("tran", "")})

    phrs = d.get("phrs") or {}
    for wrap in _as_list(phrs.get("phrs")):
        ph = wrap.get("phr") or {}
        phrase = ((ph.get("headword") or {}).get("l") or {}).get("i", "")
        meaning = ""
        for trs in _as_list(ph.get("trs")):
            tr = trs.get("tr")
            for t in (tr if isinstance(tr, list) else [tr]):
                if isinstance(t, dict):
                    li = (t.get("l") or {}).get("i", "")
                    if isinstance(li, str) and li:
                        meaning = li
        if phrase:
            out["phrases"].append(
                {"phrase": phrase, "meaning": meaning})

    if not any((out["defs"], out["examples"], out["synonyms"],
                out["phrases"], out["forms"])):
        return None
    return out


# ---------- 在线简单中文释义（有道 suggest，兜底） ----------
def online_suggest(word: str, timeout: float = 8.0) -> str:
    url = ("https://dict.youdao.com/suggest?num=1&doctype=json&q="
           + urllib.request.quote(word))
    try:
        d = _http_json(url, timeout)
        return d["data"]["entries"][0]["explain"]
    except Exception:
        return ""


# ---------- 形近词（拼错时给出真正容易混的几个词） ----------
_EDIT_CACHE = {}


def edit_distance(a: str, b: str) -> int:
    """Levenshtein 距离（词很短，直接滚两行动态规划）"""
    if a == b:
        return 0
    if not a or not b:
        return len(a) or len(b)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1,
                           prev[j - 1] + (0 if ca == cb else 1)))
        prev = cur
    return prev[-1]


def find_word(bank, text: str):
    """查一个拼写是否真的在词库里（用来指出"你敲的其实是个别的词"）"""
    key = (text or "").strip().lower()
    if not key:
        return None
    table = getattr(bank, "_lower_map", None)
    if table is None:
        table = {}
        for w in bank.all_words():
            table.setdefault(w["word"].lower(), w)
        try:
            bank._lower_map = table
        except Exception as e:
            log.debug("缓存小写词表失败：%s", e)
    return table.get(key)


def similar_words(bank, word: str, typed: str = "", limit: int = 2):
    """按拼写接近程度从词库挑形近词，返回 [词条 dict, ...]

    排序优先：编辑距离小 → 首字母同 → 长度差小；同时把用户真敲出来的
    那个词（若库里存在）排最前，因为它才是这次混淆的直接来源。
    """
    target = (word or "").strip().lower()
    if not target:
        return []
    typed_l = (typed or "").strip().lower()
    typed_hit = find_word(bank, typed_l) if typed_l and typed_l != target else None
    out, seen = [], {target}
    if typed_hit is not None:
        out.append(typed_hit)
        seen.add(typed_hit["word"].lower())
    cands = []
    for w in bank.all_words():
        cand = (w.get("word") or "").lower()
        if not cand or not cand.isalpha() or cand in seen:
            continue
        if abs(len(cand) - len(target)) > 2:
            continue
        d = edit_distance(target, cand)
        if not (1 <= d <= 2):
            continue
        score = (d
                 + (0 if cand[:2] == target[:2] else 1.2)
                 + (0 if cand[:3] == target[:3] else 0.5)
                 + abs(len(cand) - len(target)) * 0.4)
        cands.append((score, d, cand, w))
    cands.sort(key=lambda x: (x[0], x[1], len(x[2])))
    for _s, _d, cand, w in cands:
        if len(out) >= limit + (1 if typed_hit is not None else 0):
            break
        if cand in seen:
            continue
        seen.add(cand)
        out.append(w)
    return out


# ---------- 形近词训练（独立功能：看释义，从几个拼写里挑对） ----------
def confuse_items(bank, count: int = 12, exclude=None) -> list:
    """给一批"真的存在形近词"的词出选择题。

    每题 3–4 个选项：一个正确拼写 + 若干编辑距离 1–2 的干扰项。
    干扰项释义必须和目标不同，否则一道题会有两个都说得通的答案。
    """
    pool = [w for w in bank.all_words()
            if w.get("word") and w["word"].isalpha()]
    random.shuffle(pool)
    skip = {str(x).lower() for x in (exclude or ())}
    items, taken = [], set(skip)
    for w in pool:
        if len(items) >= count:
            break
        key = w["word"].lower()
        if key in taken or len(key) < 3:
            continue
        base_def = short_def(w, 60)
        if not base_def:
            continue
        try:
            sims = similar_words(bank, key, limit=6)
        except Exception:
            sims = []
        opts = []
        for s in sims:
            sd = short_def(s, 60)
            if not sd or sd == base_def:
                continue
            if s["word"].lower() == key:
                continue
            opts.append(s)
            if len(opts) >= 3:
                break
        if len(opts) < 3:
            continue
        options = [w] + opts
        random.shuffle(options)
        items.append({
            "word": w["word"],
            "pos": w.get("pos", "") or "",
            "definition": (w.get("definition") or "").strip(),
            "options": [{"word": o["word"],
                         "definition": (o.get("definition") or "").strip(),
                         "ok": o is w} for o in options],
        })
        taken.add(key)
    return items


def short_def(w: dict, width: int = 8) -> str:
    """释义截到"第一个义项"，塞进一行提示里也不出现半截词"""
    text = (w.get("definition") or "").strip().replace(" ", "")
    if not text:
        return ""
    for sep in ("，", ",", "；", ";", "、"):
        i = text.find(sep)
        if 2 <= i <= width + 2:
            return text[:i]
    if len(text) > width:
        return text[:width] + "…"
    return text


# ---------- 发音 URL（有道免费接口） ----------
def audio_url(word: str, accent: str = "us") -> str:
    # type=1 英音, type=2 美音
    t = 2 if accent == "us" else 1
    return f"https://dict.youdao.com/dictvoice?audio={urllib.request.quote(word)}&type={t}"


def audio_cache_path(word: str, accent: str = "us") -> str:
    """发音 mp3 的本地缓存路径（同一台机器只下一次，之后离线也能听）"""
    d = os.path.join(app_data_dir(), "audio")
    try:
        os.makedirs(d, exist_ok=True)
    except Exception as e:
        log.debug("创建发音缓存目录失败：%s", e)
    tail = "us" if accent == "us" else "uk"
    return os.path.join(d, f"{word.lower()}_{tail}.mp3")


def fetch_audio_to(word: str, accent: str = "us") -> str:
    """把发音下到本地，返回可用路径；失败返回 "" """
    path = audio_cache_path(word, accent)
    try:
        if os.path.exists(path) and os.path.getsize(path) > 2000:
            return path
        if download_to(audio_url(word, accent), path):
            return path
    except Exception as e:
        log.debug("下载发音失败 %s(%s)：%s", word, accent, e)
    return ""


# ---------- 音节划分（CMU 发音词典 + 音素最大音节首 + 字母对齐） ----------
_cmu = None
_syl_cache = {}

_VOWEL_PH = {"AA","AE","AH","AO","AW","AY","EH","ER","EY","IH","IY","OW","OY","UH","UW"}
_ONSET2 = {
 "PR","PL","BR","TR","DR","KR","KL","GR","GL","FR","FL","THR","SHR",
 "SP","ST","SK","SM","SN","SW","MY","NY","PY","KY","GY","BY","TY","DY","HW",
 "THW","KW","TW","DW","GW","FY","VY","LY","RY"}
_ONSET3 = {"SPR","STR","SKR","SPL","SKW","SPY","STY","SKY"}

_LETTER_PH = {
 "a": {"AE","AH","EY","AA","EH","IY","AO"},
 "b": {"B"}, "c": {"K","S","CH"}, "d": {"D","JH"},
 "e": {"EH","IY","AH","AA"}, "f": {"F"}, "g": {"G","JH"},
 "h": {"HH"}, "i": {"IH","IY","AY","AH"}, "j": {"JH"},
 "k": {"K"}, "l": {"L"}, "m": {"M"}, "n": {"N"},
 "o": {"AA","OW","AH","UW","IY","EH"}, "p": {"P"}, "q": {"K"},
 "r": {"R"}, "s": {"S","Z","SH"}, "t": {"T","SH","CH","D"},
 "u": {"AH","UW","UH","IY"}, "v": {"V"}, "w": {"W","AH"},
 "x": {"K","S"}, "y": {"Y","IY","IH"}, "z": {"Z","S"}}
_DIGRAPH = {
 "sh":"SH","ch":"CH","th":"TH","ph":"F","ck":"K","ng":"NG","qu":"K",
 "ee":"IY","ea":"IY","oo":"UW","ou":"AW","ow":"OW","oa":"OW","ai":"EY",
 "ay":"EY","ey":"IY","ie":"IY","ei":"IY","gh":"F","wh":"W","ss":"S",
 "tt":"T","dd":"D","mm":"M","nn":"N","ll":"L","pp":"P","bb":"B","rr":"R",
 "ff":"F","ge":"JH","ce":"S","ci":"SH","ti":"SH","si":"SH","au":"AW","aw":"AW",
 "cc":"K","gg":"G"}
_TRIGRAPH = {"tch":"CH","sch":"K","igh":"AY"}

# 人工覆盖：自动算法处理不理想的发音音节
_OVERRIDE = {
 "acquire": ["ac","quire"], "arrange": ["ar","range"],
 "derive": ["de","rive"], "desire": ["de","sire"],
 "recommend": ["rec","om","mend"], "recover": ["re","cov","er"],
 "elaborate": ["e","lab","o","rate"], "executive": ["ex","ec","u","tive"],
 "expand": ["ex","pand"], "genuine": ["gen","u","ine"],
 "individual": ["in","di","vid","u","al"], "perspective": ["per","spec","tive"],
 "require": ["re","quire"], "transport": ["trans","port"],
 "voluntary": ["vol","un","tar","y"], "cooperate": ["co","op","er","ate"],
 "ability": ["a","bil","i","ty"], "curiosity": ["cu","ri","os","i","ty"],
 "available": ["a","vail","able"], "boundary": ["bound","a","ry"],
 "familiar": ["fa","mil","iar"], "priority": ["pri","or","i","ty"],
 "theory": ["the","o","ry"], "layer": ["lay","er"],
 "leisure": ["lei","sure"], "nuclear": ["nu","cle","ar"],
 "thorough": ["thor","ough"],
 "example": ["ex","am","ple"], "expense": ["ex","pense"],
 "experiment": ["ex","per","i","ment"], "exploit": ["ex","ploit"],
 "expose": ["ex","pose"], "extend": ["ex","tend"]}


def _get_cmu():
    global _cmu
    if _cmu is None:
        import cmudict
        _cmu = cmudict.dict()
    return _cmu


def _phon_syllables(phs):
    """音素层面按最大音节首切分（含 s 归前规则）"""
    base = [p[:2] for p in phs]
    nuclei = [i for i, p in enumerate(base) if p in _VOWEL_PH]
    if len(nuclei) <= 1:
        return [phs]
    cuts = []
    for k in range(len(nuclei) - 1):
        a, b = nuclei[k], nuclei[k + 1]
        c0, c1 = a + 1, b - 1
        if c0 > c1:
            cuts.append(b); continue
        if base[c0] == "S" and c1 > c0:      # s 后还有辅音，s 归前
            cuts.append(c0 + 1); continue
        cut = None
        for o in range(c0, c1 + 1):
            cluster = "".join(base[o:b])
            L = b - o
            if (L == 3 and cluster in _ONSET3) or (L == 2 and cluster in _ONSET2) or L == 1:
                cut = o; break
        cuts.append(c0 if cut is None else cut)
    syls, prev = [], 0
    for c in cuts:
        syls.append(phs[prev:c]); prev = c
    syls.append(phs[prev:])
    return syls


def _align(word, phs):
    """字母-音素 DP 对齐，返回 音素下标 -> 字母区间(ls,le)"""
    letters = list(word.lower())
    ph = [p[:2] for p in phs]
    m, n = len(letters), len(ph)
    INF = 10**6
    dp = [[INF] * (n + 1) for _ in range(m + 1)]
    back = [[None] * (n + 1) for _ in range(m + 1)]
    dp[0][0] = 0
    for i in range(m + 1):
        for j in range(n + 1):
            if dp[i][j] == INF:
                continue
            if i < m:  # 字母不发音
                c = dp[i][j] + 5
                if c < dp[i + 1][j]:
                    dp[i + 1][j] = c; back[i + 1][j] = ("sil", i, j, i, i)
            if j < n and i < m:  # 音素无独立字母
                c = dp[i][j] + 4
                if c < dp[i][j + 1]:
                    dp[i][j + 1] = c; back[i][j + 1] = ("ins", i, j, i, i)
            if i < m and j < n:
                l, p = letters[i], ph[j]
                cost = 0 if p in _LETTER_PH.get(l, set()) else 3
                if dp[i][j] + cost < dp[i + 1][j + 1]:
                    dp[i + 1][j + 1] = dp[i][j] + cost; back[i + 1][j + 1] = ("1", i, j, i, i + 1)
                if i + 1 < m and letters[i] + letters[i + 1] in _DIGRAPH:
                    dcost = -1 if _DIGRAPH[letters[i] + letters[i + 1]] == p else 4
                    if dp[i][j] + dcost < dp[i + 2][j + 1]:
                        dp[i + 2][j + 1] = dp[i][j] + dcost; back[i + 2][j + 1] = ("2", i, j, i, i + 2)
                if i + 2 < m and letters[i] + letters[i + 1] + letters[i + 2] in _TRIGRAPH:
                    tcost = -1 if _TRIGRAPH[letters[i] + letters[i + 1] + letters[i + 2]] == p else 5
                    if dp[i][j] + tcost < dp[i + 3][j + 1]:
                        dp[i + 3][j + 1] = dp[i][j] + tcost; back[i + 3][j + 1] = ("3", i, j, i, i + 3)
            if i < m and j + 1 < n and letters[i] == "x" and ph[j] == "K" and ph[j + 1] == "S":
                if dp[i][j] + 1 < dp[i + 1][j + 2]:
                    dp[i + 1][j + 2] = dp[i][j] + 1; back[i + 1][j + 2] = ("x", i, j, i, i + 1)
    span = {}
    i, j = m, n
    while i > 0 or j > 0:
        b = back[i][j]
        if b is None:
            break
        kind, pi, pj, ls, le = b
        if kind in ("1", "2", "3", "ins"):
            for q in range(pj, j):
                span[q] = (ls, le)
        if kind == "x":
            span[pj] = (ls, le); span[pj + 1] = (ls, le)
        i, j = pi, pj
    return span


def _boundary(word, span, phon_idx):
    """后音节首音素 -> 字母分界位置；双辅音落在两相同字母之间"""
    if phon_idx not in span:
        return 0
    ls, _ = span[phon_idx]
    letters = word.lower()
    if ls + 1 < len(letters) and letters[ls] == letters[ls + 1]:
        return ls + 1
    return ls


def syllable_positions(word: str):
    """返回发音音节分界位置：每个数字表示在该下标字符之前切开（如 distribute -> [3,6]）"""
    key = word.lower()
    if key in _syl_cache:
        return _syl_cache[key]
    if key in _OVERRIDE:
        parts = _OVERRIDE[key]
        cuts, pos = [], 0
        for p in parts[:-1]:
            pos += len(p); cuts.append(pos)
        _syl_cache[key] = cuts
        return cuts
    try:
        phs = _get_cmu()[key][0]
        syls = _phon_syllables(phs)
        span = _align(key, phs)
        pos, starts = 0, []
        for s in syls[:-1]:
            pos += len(s); starts.append(pos)
        cuts = sorted(set(_boundary(key, span, c) for c in starts))
        cuts = [c for c in cuts if 0 < c < len(key)]
    except Exception:
        cuts = []
    _syl_cache[key] = cuts
    return cuts

def syllable_html(word: str, dot_color: str = "#9a9a9a") -> str:
    """按发音音节在字母间插入灰色中点（·），返回富文本；字母颜色继承 QLabel 自身"""
    positions = syllable_positions(word)
    if not positions:
        return word
    parts = []
    prev = 0
    for p in positions:
        parts.append(word[prev:p])
        parts.append(f'<span style="color:{dot_color};">·</span>')
        prev = p
    parts.append(word[prev:])
    return "".join(parts)



# ---------- 每日金句（在线） ----------
QUOTE_API = "https://v1.hitokoto.cn/"          # 旧的一言接口，保留兼容
POEM_API = "https://v1.jinrishici.com/all.json"  # 今日诗词：古诗文，带作者与出处
_QUOTE_STRONG = (
    "学", "书", "读", "勤", "志", "知", "业", "才", "功",
    "积累", "跬步", "锲", "金石", "光阴", "岁月", "少年", "苦", "磨",
    "砺", "求索", "躬行", "日参省", "发愤", "读书", "明志",
)
_QUOTE_PATTERNS = (
    "学不可以", "不积跬步", "锲而不舍", "金石可镂", "日参省",
    "嗜学", "致书", "手自笔录", "以中有足乐", "业精于勤", "荒于嬉",
    "非学无以", "非志无以", "非淡泊无以明志", "勤学早", "白首方悔",
    "少年易老", "读书破万卷", "下笔如有神", "腹有诗书", "读书百遍",
    "学而不思", "思而不学", "博学之", "审问之", "慎思之", "明辨之",
    "笃行之", "少壮不努力", "岁月不待人", "路漫漫", "求索", "苦其心志",
    "劳其筋骨", "莫等闲", "白了少年头", "磨砺", "苦寒", "书山有路",
    "学海无涯", "千淘万漉", "吹尽狂沙", "长风破浪", "会当凌绝顶",
    "博观而约取", "厚积薄发", "纸上得来", "躬行", "焚膏油",
    "兀兀以穷年", "读书", "勤学", "苦读", "寒窗", "萤窗", "雪案",
    "凿壁", "偷光", "囊萤", "映雪", "悬梁", "刺股", "韦编三绝",
    "程门立雪", "牛角挂书", "三人行",
)
_QUOTE_SOURCES = (
    "劝学", "送东阳马生序", "师说", "进学解", "诫子书", "论语",
    "孟子", "礼记", "荀子",
)
_QUOTE_BAD = (
    "我爱你", "爱情", "恋爱", "分手", "暗恋", "喜欢", "喝", "酒", "醉",
    "孤独", "游戏", "动漫", "魔道", "死亡", "杀", "血", "民主", "政治",
    "革命", "马克思", "皇上", "权力", "总裁", "王爷", "伤", "痛",
)


def _quote_head(text: str) -> str:
    return (text or "").split("——", 1)[0].strip()


def _quote_relevant(text: str, source: str = "") -> bool:
    """只收学习、读书、坚持相关的句子，避免把言情/段子推上首页。"""
    t = re.sub(r"<[^>]+>", "", html.unescape(text or "")).strip()
    if not (6 <= len(t) <= 70):
        return False
    if any(w in t for w in _QUOTE_BAD):
        return False
    if any(p in t for p in _QUOTE_PATTERNS):
        return True
    # 出自《劝学》《诫子书》等明确劝学篇目的句子，即使短也放行
    if any(s in (source or "") for s in _QUOTE_SOURCES):
        return any(w in t for w in _QUOTE_STRONG)
    return False


def _poem_once():
    """取一句古诗文；返回 (适合度, 成句)。
    以前走的是"一言"随机语录，池子里大量动漫台词和网络短句，
    顶在首页很像鸡汤；换成今日诗词的古诗文接口，句句有出处。"""
    try:
        import random as _random
        url = POEM_API + "?t=" + str(_random.random())
        req = urllib.request.Request(url, headers={
            "User-Agent": "WordSpell/1.0",
            "Cache-Control": "no-cache",
        })
        with urllib.request.urlopen(req, timeout=4) as r:
            data = json.loads(r.read().decode("utf-8"))
        text = re.sub(r"<[^>]+>", "", html.unescape(
            data.get("content") or "")).replace("\n", " ").strip()
        text = text.rstrip("，。、；：")
        who = (data.get("author") or "").strip()
        book = (data.get("origin") or "").strip()
        if not text or len(text) < 6 or len(text) > 48:
            return 0, ""
        if any(w in text for w in _QUOTE_BAD):
            return 0, ""
        if who and book:
            source = f"{who}《{book}》"
        elif who:
            source = who
        elif book:
            source = f"《{book}》"
        else:
            source = ""
        # 有作者有出处的才收，宁可少一条，也不要来历不明的句子
        score = 3 if (who and book) else (1 if who else 0)
        return score, text + (f" ——{source}" if source else "")
    except Exception:
        return 0, ""


def fetch_quote_online(exclude=None) -> str:
    """并发取几句古诗文，挑一句带作者出处的；失败返回空串。"""
    from concurrent.futures import ThreadPoolExecutor
    exclude_heads = {_quote_head(x) for x in (exclude or [])}
    try:
        with ThreadPoolExecutor(max_workers=5) as pool:
            items = list(pool.map(lambda _: _poem_once(), range(5)))
    except Exception:
        return ""
    items.sort(key=lambda x: (x[0], -len(x[1])), reverse=True)
    for score, text in items:
        if text and _quote_head(text) not in exclude_heads:
            return text
    return ""


# ---------- 每日壁纸（Bing） ----------
def fetch_bing_wallpaper_url() -> str:
    """返回 Bing 每日大图的完整 URL；失败返回空串"""
    try:
        req = urllib.request.Request(
            "https://www.bing.com/HPImageArchive.aspx?format=js&idx=0&n=1&mkt=zh-CN",
            headers={"User-Agent": "Mozilla/5.0"},
        )
        with urllib.request.urlopen(req, timeout=5) as r:
            data = json.loads(r.read().decode("utf-8"))
        img = data["images"][0]
        base = img.get("urlbase") or ""
        if base:
            # 优先 4K 原图，避免大屏/缩放时壁纸被拉糊
            return "https://www.bing.com" + base + "_UHD.jpg"
        return "https://www.bing.com" + img["url"]
    except Exception:
        return ""


def download_to(url: str, dest: str) -> bool:
    try:
        from urllib.parse import urlsplit
        parts = urlsplit(url)
        ref = f"{parts.scheme}://{parts.netloc}/" if parts.netloc else ""
        req = urllib.request.Request(url, headers={
            "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                           "AppleWebKit/537.36 (KHTML, like Gecko) "
                           "Chrome/120.0 Safari/537.36"),
            "Referer": ref,
        })
        with urllib.request.urlopen(req, timeout=8) as r:
            data = r.read()
        # 先写临时文件再替换：网络中断时不会把原来的缓存清成 0 字节
        if len(data) < 1024:
            return False
        tmp = dest + ".part"
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, dest)
        return True
    except Exception:
        return False


# ---------- 单词配图（维基百科缩略图） ----------
def fetch_word_image_urls(word: str, hint: str = "") -> list:
    """返回单词配图的候选 URL 列表：维基百科缩略图 + 必应图片搜索（最多 6 个）
    hint 一般传中文释义，用它搜图更贴近"这个词的画面"
    """
    out = []

    # 1) 维基百科词条缩略图（海外网络可用时最快）
    try:
        url = f"https://en.wikipedia.org/api/rest_v1/page/summary/{urllib.request.quote(word)}"
        req = urllib.request.Request(url, headers={"User-Agent": "WordSpell/1.0"})
        with urllib.request.urlopen(req, timeout=4) as r:
            data = json.loads(r.read().decode("utf-8"))
        thumb = data.get("thumbnail", {}).get("source", "")
        if thumb:
            out.append(thumb)
    except Exception as e:
        log.debug("维基缩略图获取失败：%s", e)

    # 2) 必应图片搜索：优先用中文释义当关键词，多取几个候选备用
    try:
        import re
        q = urllib.request.quote(hint.strip() if hint.strip() else word)
        url = ("https://cn.bing.com/images/search?q=" + q +
               "&qft=+filterui:photo-photo+filterui:aspect-wide&form=IRFLTR&first=1")
        req = urllib.request.Request(url, headers={
            "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                           "AppleWebKit/537.36 (KHTML, like Gecko) "
                           "Chrome/120.0 Safari/537.36"),
            "Accept-Language": "zh-CN,zh;q=0.9",
        })
        with urllib.request.urlopen(req, timeout=8) as r:
            html = r.read().decode("utf-8", "ignore")
        cands = re.findall(r'murl&quot;:&quot;(.*?)&quot;', html)
        bad = ("dictionary", "dict.", "iciba", "youdao", "baike", "quword", "vocab",
               "veer", "istock", "shutterstock", "dreamstime", "gettyimages",
               "699pic", "zcool", "nipic", "58pic", "tuchong", "alamy", "huitu",
               "stock.", "logo", "watermark")
        for u in cands:
            u = u.replace("\\/", "/")
            low = u.lower()
            if not low.endswith((".jpg", ".jpeg", ".png", ".webp")) or u in out:
                continue
            if any(b in low for b in bad):
                continue
            out.append(u)
            if len(out) >= 6:
                break
    except Exception as e:
        log.debug("必应图片搜索失败：%s", e)
    return out


def fetch_word_image_url(word: str) -> str:
    urls = fetch_word_image_urls(word)
    return urls[0] if urls else ""


# ---------- 音效 ----------
# 键击用真采样（hi75 麻将音，assets/sfx/tick_a|b|c.wav），
# 其余提示音现场合成，缓存在 %APPDATA%\WordSpell\sfx 里。
_SFX_SR = 44100
_SFX_DIR = None
# 音效重做了就换版本号：旧 wav 不会被缓存顶掉
_SFX_VER = "v4"
# 打包进来的真采样键击，随机取一个，连敲不会一模一样
_TICK_SAMPLES = ("tick_a", "tick_b", "tick_c")


def _sample_sfx(kind: str) -> str:
    """assets/sfx 里的真采样音效；没有就返回空串"""
    p = os.path.join(resource_dir(), "assets", "sfx", f"{kind}.wav")
    return p if os.path.exists(p) and os.path.getsize(p) > 200 else ""


# 键击采样只有 45~50ms，用 winsound 播会被它的启动延迟吃掉大半，
# 听起来就像没声音；改用 QSoundEffect 预加载，开头不会被截。
_TICK_EFFECTS = None


def _tick_effects():
    global _TICK_EFFECTS
    if _TICK_EFFECTS is None:
        effs = []
        try:
            from PySide6.QtCore import QUrl
            from PySide6.QtMultimedia import QSoundEffect
            for kind in _TICK_SAMPLES:
                p = _sample_sfx(kind)
                if not p:
                    continue
                e = QSoundEffect()
                e.setSource(QUrl.fromLocalFile(p))
                e.setVolume(1.0)
                effs.append(e)
        except Exception:
            effs = []
        _TICK_EFFECTS = effs
    return _TICK_EFFECTS


def _sfx_dir() -> str:
    global _SFX_DIR
    if _SFX_DIR is None:
        d = os.path.join(app_data_dir(), "sfx")
        try:
            os.makedirs(d, exist_ok=True)
        except Exception as e:
            log.debug("创建音效目录失败：%s", e)
        _SFX_DIR = d
    return _SFX_DIR


def _write_wav(path: str, samples) -> None:
    import struct
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(_SFX_SR)
        buf = bytearray()
        for v in samples:
            buf += struct.pack("<h", int(max(-1.0, min(1.0, v)) * 32767))
        w.writeframes(bytes(buf))


def _notes(seq, gap=0.02) -> list:
    """一串音符：每项 (频率, 时长秒, 音量)，正弦基频 + 一点二次谐波"""
    sr = _SFX_SR
    out = []
    for freq, dur, amp in seq:
        n = int(sr * dur)
        for i in range(n):
            t = i / sr
            env = min(1.0, t / 0.006) * math.exp(-t / (dur * 0.52))
            s = (math.sin(2 * math.pi * freq * t)
                 + 0.26 * math.sin(4 * math.pi * freq * t))
            out.append(s * env * amp)
        out.extend([0.0] * int(sr * gap))
    return out


def _render_tick(seed: int) -> list:
    """麻将音：麻将牌落在桌面上的那一下——起手干脆、主体厚实低沉、
    带一点被外壳收住的"空"回响；三个变体只差几十赫兹，连敲不像复读机。"""
    sr = _SFX_SR
    rnd = random.Random(seed)
    j = rnd.uniform(-0.04, 0.04)          # 每个变体的音高抖动
    n = int(sr * 0.105)
    out = []
    lp = 0.0
    # 主体共振：(频率, 权重, 衰减速度)；低频最厚，中频负责"牌"的实体感
    body_f = [(298, 0.62, 33.0), (191, 0.44, 38.0), (452, 0.20, 20.0),
              (742, 0.055, 14.0), (97, 0.22, 50.0)]
    for i in range(n):
        t = i / sr
        # 起手那一下的噪声：只留几毫秒的"啪"，压得很低，绝不尖
        lp += 0.32 * (rnd.uniform(-1.0, 1.0) - lp)
        snap = lp * math.exp(-t * 430.0)
        body = 0.0
        for freq, amp, decay in body_f:
            body += amp * math.sin(2 * math.pi * freq * (1 + j) * t) * math.exp(-t * decay)
        # 一丝瓷质的亮头，只占很小比例，负责"脆"
        ping = 0.012 * math.sin(2 * math.pi * 1360 * (1 + j) * t) * math.exp(-t * 95.0)
        attack = min(1.0, t / 0.0013)
        out.append((body + snap * 0.32 + ping) * attack)
    peak = max(abs(v) for v in out) or 1.0
    return [v / peak * 0.34 for v in out]


def _render(kind: str) -> list:
    sr = _SFX_SR
    if kind.startswith("tick"):
        return _render_tick({"tick1": 11, "tick2": 23, "tick3": 37}.get(kind, 11))
    if kind in ("card_up", "card_down"):
        # 切换卡片：两颗短短的高音"叮"，像指尖把卡弹过去；
        # 往上翻 1180→1620，往下翻反过来，按键那记低频麻将音不会跟它混
        a, b = (1180, 1620) if kind == "card_up" else (1620, 1180)
        return _notes([(a, 0.042, 0.30), (b, 0.060, 0.34)], 0.004)
    if kind == "select":
        # 切换卡片：比按钮更轻、更靠后的一声"嗒"，像把卡片放回槽里
        n = int(sr * 0.062)
        out = []
        lp = 0.0
        for i in range(n):
            t = i / sr
            lp += 0.15 * (random.uniform(-1.0, 1.0) - lp)
            body = (math.sin(2 * math.pi * 405 * t) * math.exp(-t * 44.0)
                    + math.sin(2 * math.pi * 203 * t) * 0.42 * math.exp(-t * 32.0))
            env = min(1.0, t / 0.004)
            out.append((body * 0.62 + lp * math.exp(-t * 38.0) * 1.3) * env * 0.52)
        return out
    if kind == "click":
        # 轻点：一声闷软的木质感，不刺耳
        n = int(sr * 0.072)
        out = []
        for i in range(n):
            t = i / sr
            env = min(1.0, t / 0.003) * math.exp(-t * 46.0)
            s = (math.sin(2 * math.pi * 560 * t) * 0.62
                 + math.sin(2 * math.pi * 1120 * t) * 0.20
                 + math.sin(2 * math.pi * 1680 * t) * 0.08)
            out.append(s * env * 0.86)
        return out
    if kind == "ok":
        return _notes([(1046, 0.085, 0.44), (1568, 0.20, 0.52)], 0.012)
    if kind == "bad":
        return _notes([(246, 0.15, 0.42), (196, 0.20, 0.40)], 0.012)
    if kind == "done":
        return _notes([(659, 0.10, 0.42), (880, 0.10, 0.46), (1319, 0.24, 0.55)], 0.008)
    return []


def _play_sfx(kind: str) -> None:
    try:
        path = _sample_sfx(kind)
        if not path:
            path = os.path.join(_sfx_dir(), f"{kind}_{_SFX_VER}.wav")
            if not os.path.exists(path) or os.path.getsize(path) < 200:
                _write_wav(path, _render(kind))
        winsound.PlaySound(path, winsound.SND_FILENAME
                           | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
    except Exception as e:
        log.debug("播放音效 %s 失败：%s", kind, e)


def play_correct():
    """拼对了：轻快的上行两连音（异步，不阻塞UI）"""
    _play_sfx("ok")


def play_wrong():
    """拼错了：低沉两连音"""
    _play_sfx("bad")


def play_finish():
    """完成：上行三连音"""
    _play_sfx("done")


def play_tick():
    """敲字母：hi75 真采样键击（三段轮着来，连敲不会一模一样）"""
    effs = _tick_effects()
    if effs:
        try:
            random.choice(effs).play()
            return
        except Exception as e:
            log.debug("键击采样播放失败：%s", e)
    _play_sfx(random.choice(_TICK_SAMPLES))


def play_click():
    """点按钮：一声轻点"""
    _play_sfx("click")


def play_select():
    """切换卡片 / 换选中项：一声更轻的回位声"""
    _play_sfx("select")


def play_card(direction: int = 1):
    """切卡片：一声轻亮的弹片，往上翻和往下翻音高相反，
    和键击那记麻将音完全是两路，闭眼也分得清"""
    _play_sfx("card_up" if direction >= 0 else "card_down")


# ---------- 工具：在后台线程跑 ----------
def run_async(fn):
    t = threading.Thread(target=fn, daemon=True)
    t.start()
    return t
