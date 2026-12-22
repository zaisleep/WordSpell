# -*- coding: utf-8 -*-
"""根据中文释义生成“主题单元”，让相邻单词在意思上有关联"""
import json, re, collections, os

STOP = {"的", "了", "一个", "一种", "使", "某人", "某物", "事物", "表示", "进行",
        "状态", "性质", "人", "事", "物", "与", "等", "或", "和", "在", "把", "被",
        "是", "有", "做", "为", "对", "从", "向", "去", "来", "称为", "叫做",
        "通常", "常用", "不", "很", "非常", "指", "即", "也", "又", "而", "地",
        "着", "过", "们", "这", "那", "其", "之", "于", "以", "及", "并",
        "可", "能", "会", "要", "将", "已经", "正在", "多", "少", "大", "小",
        "副词", "名词", "动词", "形容词", "介词", "连词", "代词", "缩写", "复数",
        # 词典噪声词（来自附加的计算机/语法词条，不是真实语义主题）
        "内部命令", "外部命令", "命令", "文件名", "驱动器", "磁盘", "计算机",
        "电脑", "程序", "复数形式", "名词复数", "的复数", "的复数形式",
        "的名词", "的原形", "过去式", "过去分词", "现在分词", "比较级", "最高级",
        "美国英语", "英国英语", "美语", "英语", "中文", "缩写词", "简称",
        "某人的", "某物的", "与格", "宾格", "主格", "所有格", "音标"}

CJK = re.compile(r"[^\u4e00-\u9fff]+")

def tokens(definition: str):
    """取出释义里的中文词（2 字以上）"""
    t = CJK.sub(" ", definition or "")
    raw = t.split()
    out = []
    for r in raw:
        r = r.strip()
        if r.startswith("的") or r.startswith("地"):
            continue
        if 2 <= len(r) <= 5 and r not in STOP:
            out.append(r)
    return out

def build(words, unit_size=24, max_per_token=26):
    assigned = {}
    units = []
    group = collections.defaultdict(list)
    for i, w in enumerate(words):
        for tk in set(tokens(w.get("definition", ""))):
            group[tk].append(i)

    # 高频主题词优先成单元
    order = sorted(group.items(), key=lambda kv: (-len(kv[1]), kv[0]))
    leftovers = []
    for tk, idxs in order:
        if len(idxs) < 3:
            continue
        picked = []
        for i in idxs:
            if i not in assigned:
                picked.append(i)
            if len(picked) >= max_per_token:
                break
        if len(picked) < 3:
            continue
        uid = len(units)
        units.append({"title": tk, "words": []})
        for i in sorted(picked):
            assigned[i] = uid
            units[uid]["words"].append(words[i]["word"])

    # 没归类的按原顺序分块
    rest = [i for i in range(len(words)) if i not in assigned]
    for k in range(0, len(rest), unit_size):
        uid = len(units)
        units.append({"title": "综合词汇 %d" % (uid + 1), "words": []})
        for i in rest[k:k + unit_size]:
            assigned[i] = uid
            units[uid]["words"].append(words[i]["word"])
    return units

if __name__ == "__main__":
    DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data")
    for f, out in [("words_kaoyan.json", "units_kaoyan.json"),
                   ("words_ielts.json", "units_ielts.json")]:
        src = os.path.join(DATA, f)
        words = json.load(open(src, encoding="utf-8"))
        units = build(words)
        print(f, "->", len(units), "个单元，平均", round(len(words) / len(units), 1), "词")
        for u in units[:8]:
            print("  ", u["title"], len(u["words"]), u["words"][:6])
        big = [u for u in units if len(u["words"]) > 40]
        print("  超 40 词的单元:", len(big))
        json.dump(units, open(os.path.join(DATA, out), "w", encoding="utf-8"),
                  ensure_ascii=False)
