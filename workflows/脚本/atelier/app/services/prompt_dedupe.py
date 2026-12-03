"""提示词近重复判定与人物设定规范化。

两件事，同一个口径：**按「碎片（类型）」比较，不按整段文本比较**。

## 1. 为什么整段比会漏判

结构化提示词是 8 类碎片拼出来的。两条提示词只有「光影色调 / 画风技术」两片
真的不同时，整段字符相似度会被这两片的权重摊薄：

    卧室床铺·黄卫衣·百叶窗光  vs  卧室床铺·黄卫衣·闪光仰拍
    整段 Dice = 0.78（看起来"不像重复"）
    人物外观四片（面/身/服/姿）= 0.88~1.00（画面主体一模一样）
    场景/视角 = 0.56~1.00
    只有 光影 / 画风 = 0.04 / 0.00 ← 全部差异都在这两片

而模型拿到的正是中文原文（`injected_prompt` 不翻译），这两片在 prompt 里
排在最后、权重最低，出图自然"基本一模一样"。精确匹配自然也永远判不出来。

因此判定必须给「人物」加权：面部/服饰/姿态是主体，光影/画风只是修饰。

## 2. 为什么"亚洲人"也要在这里做

同一个原因：族裔写在 `tags` 文本、`note`、甚至英文关键词里，模型都看不到；
模型只吃正文。所以必须落到 `人物面部` 碎片——这也是
`batch_insert_prompts.py` 的信达雅规范里规定的归属：
"人物面部：脸型、五官、妆容、表情、发色、发型、肤色"。

规则刻意保守：只改族裔，**发色、眼色、发质、发型一律不动**
（银发 / 金发 / 蓝眼 是造型，不是人种）；年龄按规范归到 `人物面部` 首位，
取值 18 / 20 / 24。
"""

from __future__ import annotations

import itertools
import re
import unicodedata
from typing import Iterable, Sequence

from app.services.fragment_syntax import (
    FRAGMENT_TYPES,
    extract,
    parse,
    replace_type,
    types_in,
)

# ---------------------------------------------------------------------------
# 近重复判定
# ---------------------------------------------------------------------------

#: 各碎片的画面权重。人物外观四片是主体，光影/画风只是修饰。
FRAGMENT_WEIGHTS: dict[str, float] = {
    "人物面部": 3.0,
    "人物身材": 2.0,
    "人物服饰": 3.0,
    "姿态动作": 3.0,
    "拍摄视角": 2.0,
    "场景环境": 1.0,
    "光影色调": 0.5,
    "画风技术": 0.5,
}

#: 判定为「同一次出图」的门槛。两个数必须同时满足：
#:
#:   weighted  ≥ 0.83  各片按权重加权后的总分
#:   core_min  ≥ 0.78  面/身/服/姿四片的最小值（防止只靠场景/视角拉分）
#:
#: 用真实库 883 条（442 条 18+）调参：
#:   0.90/0.85 → 4 组，漏掉用户举例的 1397~1435（身材那片措辞不同）
#:   0.83/0.78 → 5 组，1397~1435 命中；1381~1382（另一套姿势）被正确排除
#:   0.80/0.75 → 7 组，开始把"不同身材"的变体并进来
#:
#: 调参看的是**整组 8 片**，不是整段字符相似度 —— 这正是当年漏判的原因。
DUPLICATE_WEIGHTED_MIN = 0.83
DUPLICATE_CORE_MIN = 0.78

#: 核心碎片：这几片单独设下限，避免"两片一模一样、其余很差"被加权平均糊过去。
CORE_FRAGMENTS = ("人物面部", "人物身材", "人物服饰", "姿态动作")

#: 剪枝碎片：倒排索引只在这两片上建桶。权重最高、且错词就不相似，
#: 用它们的 Dice 下界排除掉绝大多数不可能重复的对（见 `_candidate_pairs`）。
_PRUNE_FRAGMENTS = ("人物服饰", "姿态动作")

_PUNCT_RE = re.compile(
    r"[\s\u3000，。；、：,.;:!！?？【】（）()\[\]「」『』《》…—\-·\"'“”‘’/|]+"
)


def normalize_text(text: str | None) -> str:
    """去掉空白与标点、全半角归一，只留比较用的汉字/字母/数字。"""
    if not text:
        return ""
    text = unicodedata.normalize("NFKC", text)
    return _PUNCT_RE.sub("", text)


def _bigrams(text: str) -> dict[str, int]:
    norm = normalize_text(text)
    counts: dict[str, int] = {}
    for i in range(len(norm) - 1):
        gram = norm[i:i + 2]
        counts[gram] = counts.get(gram, 0) + 1
    return counts


def dice(a: dict[str, int], b: dict[str, int]) -> float:
    """Dice 系数。两片都为空算 1.0（"都没写"= 一样）。

    热点函数（一次判重要调几十万次），所以只做**不改变结果**的优化：
    遍历较短的一片求交、用局部变量避开属性查找。任何"近似"都不做 ——
    判重结论必须可复现，不能因为一条图省事的捷径悄悄变成 0。
    """
    total = sum(a.values()) + sum(b.values())
    if total == 0:
        return 1.0
    if not a or not b:
        return 0.0
    if len(a) > len(b):
        a, b = b, a
    inter = 0
    b_get = b.get
    for gram, count in a.items():
        other = b_get(gram)
        if other is not None:
            inter += count if count < other else other
    return 2.0 * inter / total


def fragment_map(text: str | None) -> dict[str, str]:
    """按类型取正文；标准 8 类里没写的补空串。重复类型取第一次出现。"""
    result: dict[str, str] = {}
    for fragment in parse(text):
        result.setdefault(fragment["type"], fragment["content"])
    for ftype in FRAGMENT_TYPES:
        result.setdefault(ftype, "")
    return result


def is_standard_structured(text: str | None) -> bool:
    """是否是标准 8 类结构化提示词（缺类不算；非标准类不算）。"""
    headers = types_in(text)
    if not headers or len(set(headers)) != len(headers):
        return False
    return set(headers) <= set(FRAGMENT_TYPES)


def similarity_profile(text_a: str | None, text_b: str | None) -> dict:
    """两条提示词的逐片相似度与加权总分。

    返回::

        {"overall": 0.78,          # 整段 Dice，只作参考
         "weighted": 0.83,         # 按 FRAGMENT_WEIGHTS 加权
         "core_min": 0.88,         # 核心四片的最小值
         "core_mean": 0.93,
         "fragments": {"人物面部": 0.94, ...}}
    """
    map_a = fragment_map(text_a)
    map_b = fragment_map(text_b)
    per: dict[str, float] = {}
    num = 0.0
    den = 0.0
    for ftype in FRAGMENT_TYPES:
        score = dice(_bigrams(map_a[ftype]), _bigrams(map_b[ftype]))
        per[ftype] = round(score, 4)
        weight = FRAGMENT_WEIGHTS[ftype]
        num += score * weight
        den += weight
    core = [per[t] for t in CORE_FRAGMENTS]
    return {
        "overall": round(dice(_bigrams(text_a or ""), _bigrams(text_b or "")), 4),
        "weighted": round(num / den, 4) if den else 0.0,
        "core_min": round(min(core), 4),
        "core_mean": round(sum(core) / len(core), 4),
        "fragments": per,
    }


def is_same_output(profile: dict) -> bool:
    """按 similarity_profile 的结果判定是否"出图基本一样"。"""
    return (
        profile["weighted"] >= DUPLICATE_WEIGHTED_MIN
        and profile["core_min"] >= DUPLICATE_CORE_MIN
    )


def _row_get(row, key: str, default=None):
    """同时支持 sqlite3.Row / dict / peewee 对象。"""
    try:
        return row[key]
    except (KeyError, IndexError, TypeError):
        return getattr(row, key, default)


def find_duplicate_groups(
    rows: Sequence,
    *,
    weighted_min: float | None = None,
    core_min: float | None = None,
) -> list[dict]:
    """在一批提示词里找近重复组。

    `rows` 里每条至少要有 `id` / `prompt` / `name`，可按需带 `is_favorite` /
    `usage_count` / `created_at` 用来决定组内保留哪一条（见 `_keeper_score`）。

    返回按组大小降序的列表::

        [{"keeper": {...}, "dups": [{..., "similarity": {...}}, ...]}]

    只有「标准 8 类」条目参与比较：非结构化 / 非标准类提示词没有逐片口径，
    硬比会把不相干的东西凑成一组。
    """
    weighted_min = DUPLICATE_WEIGHTED_MIN if weighted_min is None else weighted_min
    core_min = DUPLICATE_CORE_MIN if core_min is None else core_min

    candidates = [r for r in rows if is_standard_structured(_row_get(r, "prompt"))]
    grams: dict[int, dict[str, dict[str, int]]] = {}
    ids: list[int] = []
    by_id: dict[int, object] = {}
    for row in candidates:
        pid = int(_row_get(row, "id"))
        fmap = fragment_map(_row_get(row, "prompt"))
        grams[pid] = {t: _bigrams(c) for t, c in fmap.items()}
        by_id[pid] = row
        ids.append(pid)

    parent = {pid: pid for pid in ids}

    def find(x: int) -> int:
        while parent[x] != parent[parent[x]]:
            parent[x] = parent[parent[x]]
        while parent[x] != x:
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb

    hits: dict[tuple[int, int], dict] = {}
    for a, b in _candidate_pairs(grams):
        ga, gb = grams[a], grams[b]
        num = den = 0.0
        per: dict[str, float] = {}
        core: list[float] = []
        for ftype in FRAGMENT_TYPES:
            score = dice(ga[ftype], gb[ftype])
            per[ftype] = round(score, 4)
            weight = FRAGMENT_WEIGHTS[ftype]
            num += score * weight
            den += weight
            if ftype in CORE_FRAGMENTS:
                core.append(score)
        weighted = num / den if den else 0.0
        if weighted < weighted_min or min(core) < core_min:
            continue
        hits[(a, b)] = {
            "weighted": round(weighted, 4),
            "core_min": round(min(core), 4),
            "fragments": per,
        }
        union(a, b)

    clusters: dict[int, list[int]] = {}
    for pid in ids:
        clusters.setdefault(find(pid), []).append(pid)

    groups: list[dict] = []
    for members in clusters.values():
        if len(members) < 2:
            continue
        members.sort()
        keeper_id = _pick_keeper(members, by_id)
        dups = []
        for pid in members:
            if pid == keeper_id:
                continue
            sim = hits.get((min(pid, keeper_id), max(pid, keeper_id)))
            if sim is None:
                sim = max(
                    (v for (x, y), v in hits.items() if pid in (x, y)),
                    key=lambda v: v["weighted"], default={},
                )
            dups.append({**_brief(by_id[pid]), "similarity": sim})
        dups.sort(key=lambda d: -(d["similarity"].get("weighted") or 0))
        groups.append({
            "keeper": _brief(by_id[keeper_id]),
            "dups": dups,
            "keeper_reason": _keeper_reason(by_id[keeper_id]),
        })
    groups.sort(key=lambda g: (-len(g["dups"]), g["keeper"]["id"]))
    return groups


def _candidate_pairs(grams: dict[int, dict[str, dict[str, int]]]):
    """用倒排索引挑出「可能重复」的对，替代 O(n²) 全量两两比较。

    ## 为什么可以安全剪枝

    判定门槛是 weighted ≥ 0.83 且面/身/服/姿四片各自 ≥ 0.78。
    对任意一片，`dice(A,B) ≤ 2·min(|A|,|B|) / (|A|+|B|)`（分子最多取到较小集合
    的全部）。反过来：只要 `2·min/(sum) < 0.78`，这一片就绝对不可能达标，
    整对直接排除 —— 这是**下界剪枝，不会漏掉任何真重复**。

    这里用【人物服饰】和【姿态动作】两片做剪枝：它们是最"骨感"的两片（错词就
    不相似），且权重最高。先按 bigram 倒排索引取候选，再逐对验下界。

    ## 规模

    真实库里 874 条标准结构 → 全量两两是 38 万对、305 万次碎片比较（约 25s）。
    倒排后每条的候选通常是个位数，实际计算量降两个数量级。
    """
    ids = sorted(grams)
    # 每条在每个剪枝碎片上的 bigram 集合
    postings: dict[str, dict[str, set[int]]] = {t: {} for t in _PRUNE_FRAGMENTS}
    sizes: dict[int, dict[str, int]] = {}
    # 剪枝碎片全空的条目（例如只有【人物身材】的扩充条）进不了任何桶，
    # 但它们**仍然可能是重复**（1127/1137、1239/1240 就是这种），单独成组比较。
    sparse: list[int] = []
    for pid in ids:
        sizes[pid] = {}
        scattered = False
        for ftype in _PRUNE_FRAGMENTS:
            bag = grams[pid].get(ftype) or {}
            sizes[pid][ftype] = sum(bag.values())
            if not bag:
                scattered = True
            for gram in bag:
                postings[ftype].setdefault(gram, set()).add(pid)
        if scattered:
            sparse.append(pid)

    seen_pairs: set[tuple[int, int]] = set()
    # 高频公共 bigram（"白色"317 条、"镜头"309 条…）建桶会炸出几万对假候选，
    # 它们对区分度毫无贡献，直接不建索引。被跳过的对不会漏判：任何真重复
    # 除了公共词以外必然还共有一批专属 bigram，仍会在别的桶里相遇。
    _HF = max(24, int(len(ids) * 0.02))
    for ftype in _PRUNE_FRAGMENTS:
        for bucket in postings[ftype].values():
            if len(bucket) < 2 or len(bucket) > _HF:
                continue
            members = sorted(bucket)
            for i, a in enumerate(members):
                for b in members[i + 1:]:
                    pair = (a, b)
                    if pair in seen_pairs:
                        continue
                    seen_pairs.add(pair)
                    if _could_match(a, b, sizes):
                        yield pair

    # 稀疏条目两两比一次（数量极少），再与全部条目的交叉对补进候选
    for pair in itertools.combinations(sparse, 2):
        if pair not in seen_pairs:
            seen_pairs.add(pair)
            yield pair
    sparse_set = set(sparse)
    for a in sparse:
        for b in ids:
            if a == b or b in sparse_set:
                continue
            pair = (a, b) if a < b else (b, a)
            if pair not in seen_pairs and _could_match(a, b, sizes):
                seen_pairs.add(pair)
                yield pair


def _could_match(a: int, b: int, sizes: dict[int, dict[str, int]]) -> bool:
    """下界剪枝：两片剪枝碎片的 Dice 上限都必须够得到门槛。"""
    for ftype in _PRUNE_FRAGMENTS:
        na, nb = sizes[a][ftype], sizes[b][ftype]
        if na == 0 or nb == 0:
            continue  # 空片不加限制（dice 对空片记 1.0）
        ceiling = 2.0 * min(na, nb) / (na + nb)
        if ceiling < DUPLICATE_CORE_MIN:
            return False
    return True


def _keeper_score(row) -> tuple:
    """组内保留哪一条：人工标记（置顶/收藏/用过）优先，再看正文完整度，最后取新。"""
    return (
        bool(_row_get(row, "is_pinned", 0)),
        bool(_row_get(row, "is_favorite", 0)),
        min(int(_row_get(row, "usage_count", 0) or 0), 1),
        len(normalize_text(_row_get(row, "prompt", "") or "")),
        int(_row_get(row, "id", 0)),
    )


def _pick_keeper(members: Iterable[int], by_id: dict) -> int:
    return max(members, key=lambda pid: _keeper_score(by_id[pid]))


def _keeper_reason(row) -> str:
    parts = []
    if bool(_row_get(row, "is_pinned", 0)):
        parts.append("已置顶")
    if bool(_row_get(row, "is_favorite", 0)):
        parts.append("已收藏")
    if int(_row_get(row, "usage_count", 0) or 0):
        parts.append("有使用记录")
    return "、".join(parts) or "正文最完整"


def _brief(row) -> dict:
    return {
        "id": int(_row_get(row, "id")),
        "name": _row_get(row, "name", "") or "",
        "tags": _row_get(row, "tags", "") or "",
        "created_at": str(_row_get(row, "created_at", "") or ""),
        "is_favorite": bool(_row_get(row, "is_favorite", 0)),
        "prompt": _row_get(row, "prompt", "") or "",
    }


# ---------------------------------------------------------------------------
# 人物设定：族裔规范化为亚洲人（中日韩）
# ---------------------------------------------------------------------------

#: 可选的年龄，全部落在用户指定的范围里。
ASIAN_AGES: tuple[int, ...] = (18, 20, 24)

#: 已经写明亚洲身份的线索。命中即视为"已是亚洲人"。
ASIAN_MARKERS: tuple[str, ...] = (
    "中国", "中华", "华人", "华裔", "华夏", "汉族", "大陆", "内地",
    "台湾", "香港", "澳门",
    "日本", "日系", "和风", "大和",
    "韩国", "韩系", "朝鲜族",
    "亚洲", "亚裔", "东亚", "东方女性", "东方美人", "东方姑娘", "东方",
    "中日韩",
)

#: 明确的非亚洲人种描述：必须删掉，否则会和新补的亚洲设定打架。
#: 注意不含"金发/银发/蓝眼"—— 那是造型，亚洲人设定里同样成立。
FOREIGN_RACE_RE = re.compile(
    r"(?:欧美白人女性|欧美女性|欧美面孔|西方女性|西方人|白人女性|白人|白种人|"
    r"高加索人|印欧人|斯拉夫人|拉丁裔女性|拉丁裔|洋人|外国人|"
    r"金发碧眼|金发蓝眼)"
)

#: 面部在正文里"确实画了脸"的写法。男性 / 老人 / 孩子同样要算 —— 早先漏了
#: 男性面容词，导致"男子转过身来，冲镜头微笑"被当成"没有脸"直接跳过。
#: 只有发色/发质的片段也算（"浅棕色的长发"显然是在描画这个人）。
#: "睫毛/唇膏/耳环"这种只剩妆面的片段也算：脸虽没明说，但显然是这个人。
FACE_PRESENT_RE = re.compile(
    r"脸|面容|五官|容貌|眉眼|长相|眼睛|瞳孔|眸|妆容|"
    r"男性|男子|男人|男孩|少年|老人|老汉|大叔|"
    r"肤色|面部|头发|长发|短发|发色|波波头|刘海|马尾|"
    r"金发|银发|碧眼|蓝眼|睫毛|唇膏|口红|耳环|耳饰|美瞳", re.IGNORECASE)
#: 明确"不露脸 / 看不到脸"：这类条目不塞族裔，塞了也是给空气加戏。
FACE_HIDDEN_RE = re.compile(
    r"不露脸|看不到脸|不收脸|不收脸部|不入画|不在画框|不露面部|看不到五官|"
    r"脸埋在|脸埋向|脸落在画框|脸在画框之外|面部不可见|脸根本不在画框|"
    r"脸被.{0,10}挡住|只留.{0,6}背影|从背后看到"
)

#: 只认 18~24 的数字年龄；"70多岁""五十岁"这类要留给老人/配角，不能碰。
_EIGHTEEN_TO_24 = r"(?:1[89]|2[0-4])"

#: 年龄写法（视为"已写明年龄"）。**只认 18/20/24 附近**：五六十岁、七十多岁
#: 是配角或老人，不能被当成已设定的人物年龄，更不能被改写。
#: 每个 pattern 内部的长备选排在前面："20 多岁" 不能先被短分支吃掉。
AGE_PATTERNS: tuple[re.Pattern, ...] = (
    re.compile(rf"{_EIGHTEEN_TO_24}\s*多岁"),
    re.compile(rf"{_EIGHTEEN_TO_24}\s*岁"),
    re.compile(r"二十[一二三四五六七八九]?(?:出头|上下|多岁|多)"),
    re.compile(r"二十[一二三四五六七八九]?岁"),
    re.compile(r"一?十[八九](?:出头|上下|多)"),
    re.compile(r"一?十[八九]\s*岁"),
)

#: 明确的"上了年纪"描写：老人 / 老头 / 五六十岁…。命中时即使族裔不明也只补
#: 族裔，**不补年轻年龄** —— "一位18岁的日本老人"是明显的自相矛盾。
ELDER_RE = re.compile(
    r"老人|老汉|老头|老伯|大爷|老太|老妪|老太太|七十|八十|九十|六十|五十|年迈|上了年纪")

#: 只匹配"年龄"那一截本身（长写法优先）。
#: 注意顺序：`20 多岁` 必须整体先匹配，否则 `\d+岁` 之外的"多岁"分支会
#: 在别处找到第一个孤立的"多"字，把年龄当成不存在。
#:
#: 只认 **18~24 这一档** 的写法 —— "70多岁的日本老人""五十岁"不在用户要求的
#: 范围内，绝不能当成"已写明年龄"然后被改写成 24 岁（真出过这个事故：
#: 一位七十多岁的老人被改成 24 岁）。
AGE_PATTERN_RE = re.compile(
    rf"{_EIGHTEEN_TO_24}\s*多岁"
    rf"|{_EIGHTEEN_TO_24}\s*岁"
    r"|一?十[八九](?:出头|上下|多岁|多|岁)"
    r"|二十[一二三四五六七八九]?(?:出头|上下|多岁|多)"
    r"|二十[一二三四五六七八九]?岁"
)

#: 人群称谓：用于"东亚{人群}"拼接，避免在男子/老人/孩子身上写"女性"。
_FEMALE_WORDS = ("女孩", "女子", "女性", "女人", "姑娘", "少女", "女生", "妇人", "小姐")
_MALE_WORDS = ("男子", "男人", "男性", "男孩", "少年", "男生", "老人", "老汉", "大叔", "司机")
_KID_WORDS = ("孩子", "小孩", "儿童", "婴儿")

#: 标签 / 备注里的族裔词归一：命中的标签文本替换。
LABEL_REPLACEMENTS: tuple[tuple[re.Pattern, str], ...] = (
    (re.compile(r"金发碧眼|金发蓝眼"), "亚洲人"),
    (re.compile(r"欧美风?"), "亚洲风"),
    (re.compile(r"西方女性|白种人|白人|洋人|外国人"), "亚洲人"),
)


def has_asian_marker(text: str | None) -> bool:
    if not text:
        return False
    return any(marker in text for marker in ASIAN_MARKERS)


def has_age_marker(text: str | None) -> bool:
    if not text:
        return False
    return any(pattern.search(text) for pattern in AGE_PATTERNS)


def face_visible(face_text: str | None) -> bool:
    """面部碎片里有没有"脸确实会入画"的描写。"""
    if not face_text:
        return False
    if FACE_HIDDEN_RE.search(face_text):
        return False
    return bool(FACE_PRESENT_RE.search(face_text))


def pick_age(prompt_id: int = 0) -> int:
    """按 id 稳定轮换 18 / 20 / 24，避免所有条目被改成同一个年龄。"""
    return ASIAN_AGES[abs(int(prompt_id)) % len(ASIAN_AGES)]


def _persona_noun(face_text: str) -> str:
    """根据正文里已有的称谓挑"女孩 / 女子 / 男性"，新写时不硬套女性。"""
    for word in _MALE_WORDS:
        if word in face_text:
            return "男性"
    for word in _KID_WORDS:
        if word in face_text:
            return "孩子"
    for word in _FEMALE_WORDS:
        if word in face_text:
            return "女性"
    return "女性"


def _canon_age(age_word: str) -> int:
    """"22 岁" / "二十出头" → 归到 ASIAN_AGES 里最近的一档。"""
    digits = re.search(r"\d{1,2}", age_word or "")
    if digits:
        value = int(digits.group(0))
    elif "十八" in age_word:
        value = 18
    elif "二十四" in age_word:
        value = 24
    elif "二十三" in age_word:
        value = 24
    elif "二十二" in age_word:
        value = 20
    else:
        value = 20
    return min(ASIAN_AGES, key=lambda age: (abs(age - value), age))


def _age_at_head(face_text: str) -> bool:
    """年龄是否出现在【人物面部】的第一小节里（规范要求它在靠前位置）。

    两种合格的写法都算：
        "一位二十岁的中国女孩，五官精致"    ← 年龄在第一小节
        "20岁，东亚女性，五官精致"           ← 年龄独立成段在最前
    埋在后半句（"…整个人二十二岁左右的气质"）不算。
    """
    head = (face_text or "").split("，", 1)[0]
    if re.fullmatch(r"\s*\d{1,2}\s*岁", head):
        return True
    return bool(AGE_PATTERN_RE.search(head))


def _strip_age_phrase(text: str, new_age: int) -> str:
    """摘掉一处年龄短语及它的引导词/修饰，返回剩余正文（不含年龄）。

    库里的写法有四种，都要吃干净：
        "二十出头，美丽年轻的东亚女性"     → "美丽年轻的东亚女性"
        "一位 20 多岁的成年东亚女性"        → "成年东亚女性"
        "二十岁的东亚女孩"                  → "东亚女孩"
        "二十多岁左右的亚洲年轻女性"        → "亚洲年轻女性"
    """
    match = AGE_PATTERN_RE.search(text or "")
    if not match:
        return (text or "").strip()
    start, end = match.span()
    left, right = text[:start], text[end:]

    # 左侧：吃掉"一位/一名/约/二十岁的"这类年龄专属引导词
    left = re.sub(
        r"(?:一位|一名|一个)?\s*(?:约|大约)?\s*(?:的\s*)?$", "", left)

    # 右侧：先吃掉挂在年龄上的模糊修饰
    right = re.sub(
        r"^\s*(?:多岁以上|岁以上|岁以下|以上|以下|出头|上下|左右|多岁|多|来岁|岁)\s*",
        "", right)
    right = re.sub(r"^\s*(?:的|，|,)\s*", "", right)
    # 再吃掉"成年/年轻/可爱/美丽"这类纯年龄评价词（只在句首年龄后出现时）
    if not left.strip() and new_age:
        right = re.sub(
            r"^(?:明确)?(?:成年|年轻|可爱|美丽|漂亮的?|的)+\s*", "", right)

    rest = (left + right).strip("，, 、；;。")
    return rest


def _move_age_to_head(face_text: str, new_age: int) -> str:
    """把句中/句尾的年龄描述摘出来，改写成"{new_age}岁"放在句首。

    年龄在原句里往往挂着修饰（"二十出头，美丽年轻的…"、"一位约 22 岁的…"），
    直接删会留下"出头，""一位 的"这种残句，所以连修饰一起吃干净。
    """
    text = _strip_age_phrase(face_text, new_age)
    text = re.sub(r"\s*[，,；;]\s*(?=[，,；;。])", "", text)
    text = re.sub(r"[，,]{2,}", "，", text).strip("，, ；、。")
    if not text:
        return f"{new_age}岁"
    return f"{new_age}岁，{text}"


def _prepend_persona_if_absent(
    face_text: str, age: int, with_age: bool = True,
) -> str:
    """补人设前缀；句首已有"东亚女性/亚洲女性/日本女人"这类称谓时改写它，不叠加。

    `with_age=False` 用于"七十多岁的日本老人"这类：族裔已写明（日），不做任何
    改动 —— 年龄已经由"七十多岁"表达了，再塞 18/20/24 就自相矛盾。
    """
    text = (face_text or "").lstrip("。，, ")
    if not text:
        return f"{age}岁" if with_age else text

    if not with_age:
        # 老人：族裔已写明就原样返回；没写明也只补族裔，不碰年龄
        if has_asian_marker(text):
            return text
        return re.sub(r"^(?:一位|一名|一个)?", "一位东亚", text, count=1)

    parts = text.split("，", 1)
    head, tail = parts[0], (parts[1] if len(parts) > 1 else "")
    noun = _persona_noun(text)

    # 1) 句首已经是一个人设短语（"亚洲年轻女性"/"东亚女性模特"/"日本面孔"）
    if re.search(r"(东亚|亚洲|亚裔|东方|中国|日本|韩国)", head) and re.search(
            r"女性|女孩|女人|女子|姑娘|少女|女生|男人|男子|男性|面孔|模特", head):
        persona = re.sub(r"^(?:一位|一名|一个|年轻的?|成年的?)", "", head).strip()
        persona = re.sub(r"^(?:一位|一名|一个)", "", persona).strip()
        merged = f"一位{age}岁的{persona}" if persona else f"一位{age}岁的东亚{noun}"
        return merged + (f"，{tail}" if tail else "")

    # 2) 句首只是"她/他"：直接换成完整人设，别写成"东亚女性，她余光…"
    if head.strip() in ("她", "他") and tail:
        return f"一位{age}岁的东亚{noun}，{tail}"

    return f"一位{age}岁的东亚{noun}，{text}"


def _prepend_persona(face_text: str, age: int) -> str:
    """在句首补"一位{age}岁的东亚{noun}"。已有年龄时原位改写。"""
    text = (face_text or "").lstrip("。，, ")
    if has_age_marker(text):
        return _move_age_to_head(text, _canon_age(_age_word(text)))
    noun = _persona_noun(text)
    return f"一位{age}岁的东亚{noun}，{text}"


def _age_word(face_text: str) -> str:
    match = AGE_PATTERN_RE.search(face_text or "")
    return re.sub(r"\s+", "", match.group(0)) if match else ""


def normalize_face_ethnicity(
    face_text: str, prompt_id: int = 0,
) -> tuple[str, list[str]]:
    """把 `人物面部` 碎片改写成"亚洲人"。返回 (新正文, 变更说明)。

    已经是亚洲人且年龄在句首时原样返回、说明为空。

    保守规则：
      - 只在**确实描画了脸**的碎片上补，背面 / 不露脸的碎片不动；
      - 删掉明确的非亚洲人种词（欧美/白人/…），但保留银发金发蓝眼等造型；
      - 年龄缺失时才补，取 ASIAN_AGES 里的一条（18/20/24）；
      - 年龄出现在句中时挪到句首 —— 规范要求年龄归【人物面部】，位置越靠前
        模型越吃得准。
    """
    notes: list[str] = []
    original = face_text or ""
    result = original.lstrip("。，, ")
    if not face_visible(result):
        return original, notes

    foreign = sorted({m.group(0) for m in FOREIGN_RACE_RE.finditer(result)})
    if foreign:
        result = FOREIGN_RACE_RE.sub("", result)
        result = re.sub(r"[，,]{2,}", "，", result).strip("，, ")
        notes.append("移除人种描述：" + "、".join(foreign))

    if not has_asian_marker(result):
        if has_age_marker(result):
            age = _canon_age(_age_word(result))
            result = _move_age_to_head(result, age)
            noun = _persona_noun(result)
            # "20岁，亚洲年轻女性，…" → "一位20岁的东亚女性，…"：把年龄+称谓
            # 合成一句规范的人设开头，别让模型看到两个互相打架的年龄/族裔。
            result = re.sub(
                rf"^{age}岁，?", rf"一位{age}岁的东亚{noun}，", result)
            notes.append(f"补族裔：东亚{noun}（年龄{age}岁）")
        else:
            age = pick_age(prompt_id)
            if ELDER_RE.search(result):
                # 配角是老人：只补族裔，年龄跟着"老人"走，不硬塞 18/20/24
                result = _prepend_persona_if_absent(result, 60, with_age=False)
                notes.append("补族裔：东亚（老人，不补年龄）")
            else:
                result = _prepend_persona_if_absent(result, age)
                notes.append(f"补族裔 + 年龄：{age}岁")
    elif not has_age_marker(result):
        if ELDER_RE.search(result):
            return result, notes
        age = pick_age(prompt_id)
        result = f"{age}岁，{result}"
        notes.append(f"补年龄：{age}岁")
    elif not _age_at_head(result):
        age = _canon_age(_age_word(result))
        result = _move_age_to_head(result, age)
        notes.append(f"年龄移到句首：{age}岁")
    else:
        result = _dedupe_head_noun(result)
        return result, notes

    result = _dedupe_head_noun(result)
    result = re.sub(r"\s*[，,；;]\s*(?=[，,；;])", "", result)
    result = re.sub(r"[，,]{2,}", "，", result).strip("，, ")
    return result, notes


def _dedupe_head_noun(face_text: str) -> str:
    """清掉句首"东亚女性，女性，…"这种重复称谓，以及"成年年轻"这类叠词。"""
    text = face_text or ""
    text = re.sub(r"(成年)(年轻)(的?)(?=亚洲|东亚|日本|中国|韩国|东方)", r"\1\3\2", text)
    text = re.sub(r"(明确成年)(年轻)(的?)(?=亚洲|东亚|日本|中国|韩国|东方)", r"\1\2\3", text)
    match = re.match(
        r"^(?P<persona>一位\d{1,2}岁的(?:东亚|亚洲|日本|中国|韩国)?女性|一位\d{1,2}岁的(?:东亚|亚洲)?(?:女孩|男人|男子|男性))"
        r"([，,]\s*)(?P<rest>.+)$",
        text,
    )
    if match:
        rest = match.group("rest")
        rest = re.sub(r"^(?:女性|女性模特|成年女性|年轻女性|女孩|女人)[，,]\s*", "", rest)
        text = match.group("persona") + match.group(2) + rest
    return text


def normalize_prompt(
    text: str | None, prompt_id: int = 0,
) -> tuple[str, list[str]]:
    """把一条提示词里的人物统一成亚洲人。返回 (新正文, 变更说明)。

    只改【人物面部】这一片（规范里它才装族裔/年龄）；标签与备注另由
    `normalize_label_text` 处理，因为模型只看正文。
    """
    body = text or ""
    if not is_standard_structured(body):
        # 非标准结构没有逐片归属，只做"明示外国人"的补救
        cleaned = FOREIGN_RACE_RE.sub("", body)
        cleaned = re.sub(r"[，,]{2,}", "，", cleaned)
        if cleaned != body:
            return cleaned, ["移除人种描述（非标准结构）"]
        return body, []

    face = extract(body, "人物面部")
    face_body = re.sub(r"^【人物面部】\s*", "", face)
    new_face, notes = normalize_face_ethnicity(face_body, prompt_id)
    if not notes:
        return body, []
    updated = replace_type(body, "人物面部", new_face)
    if updated is None:
        return body, []
    return updated, notes


def normalize_label_text(text: str | None) -> tuple[str, bool]:
    """标签 / 备注里的族裔词归一。返回 (新文本, 是否改动)。"""
    if not text:
        return text or "", False
    result = text
    for pattern, repl in LABEL_REPLACEMENTS:
        result = pattern.sub(repl, result)
    return result, result != text


def split_label_names(text: str | None) -> list[str]:
    """标签文本 → 去重保序的标签名（与 tagging.split_tags 同口径）。"""
    names: list[str] = []
    for part in re.split(r"[,，;；]", text or ""):
        name = part.strip()
        if name and name not in names:
            names.append(name)
    return names


def ethnicity_report(text: str | None) -> dict:
    """给单条提示词做一次族裔体检（只读，不修改）。"""
    body = text or ""
    face = extract(body, "人物面部")
    face_body = re.sub(r"^【人物面部】\s*", "", face)
    return {
        "structured": is_standard_structured(body),
        "asian": has_asian_marker(body),
        "age": has_age_marker(face_body),
        "age_at_head": _age_at_head(face_body),
        "face_visible": face_visible(face_body),
        "foreign": [m.group(0) for m in FOREIGN_RACE_RE.finditer(body)],
        "face": face_body,
    }
