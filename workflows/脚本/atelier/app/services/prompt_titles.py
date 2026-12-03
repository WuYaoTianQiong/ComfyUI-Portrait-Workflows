"""提示词标题规范重写：按 `batch_insert_prompts.py` 的标题生成规范整改存量标题。

## 规范（摘自 batch_insert_prompts.py docstring）

- 标题用「场景 + 服饰 + 风格」三段式，如「古风庭院·薄纱长裙·韩系冷调」；
- 总长 ≤ 30 字，每段 ≤ 8 字（这里按**显示宽度**算：中文 1、ascii 0.5，
  所以「黑白哥特Lolita」= 8，是合规的）；
- 不得机械截取长句，防止「渐变的交」「电影级质」这类乱码尾缀；
- 非 8 类结构按实际碎片自适配：只有【人物身材】的扩充条、`<主题/画幅/…>`
  这种模板型条目不套三段式。

## 为什么不用纯规则重生成

试过：纯规则从碎片里抽首短语，会产出「宽松」「白色」「躯干包裹着一层透」
「身体两侧」这类没有信息量的残句 —— 规范自己就写了「必须用 LLM 精修或手动
审核」。所以这里的做法是：**规则负责检测与校验，标题本身由人工语义提炼**，
集中在 `WORK_TITLE_OVERRIDES`，改完由本模块校验。

用法::

    python tools/fix_prompt_titles.py --report          # 只体检
    python tools/fix_prompt_titles.py --dry-run         # 看会改成什么
    python tools/fix_prompt_titles.py --apply           # 写回
"""

from __future__ import annotations

import re
from typing import Iterable

from app.services.fragment_syntax import FRAGMENT_TYPES, parse

#: 规范：每段 ≤ 8 字
SEG_MAX = 8.0
#: 规范：总长 ≤ 30 字
TITLE_MAX = 30.0
#: 规范：三段
SEG_COUNT_MAX = 3

#: 这些结尾是完整词，不算"截断"
_OK_TAIL = re.compile(
    r"(系|调|光|色|感|风|日|夜|晨|午后|晚|质感|写真|日常|摄影|胶片|逆光|"
    r"柔光|水光|晨光|夜光|冷光|暖光|直闪|45度)$"
)
#: 这些结尾是半个词，判定为截断
_TRUNCATED_TAIL = re.compile(r"(的|与|和|及|或|、|—)$")


def display_width(text: str) -> float:
    """显示宽度：中日韩/全角记 1，ascii 记 0.5。8 ≈ 8 个汉字。"""
    return sum(0.5 if ord(ch) < 0x2E80 else 1.0 for ch in text or "")


def segments(title: str | None) -> list[str]:
    return [s.strip() for s in (title or "").split("·") if s.strip()]


def title_issues(title: str | None) -> list[str]:
    """返回这条标题违反规范的原因列表（空 = 合规）。"""
    name = (title or "").strip()
    issues: list[str] = []
    if not name:
        return ["空标题"]
    if re.search(r"[，。；,;\s]$", name):
        issues.append("结尾带标点或空白")
    if "【" in name or "】" in name:
        issues.append("残留【】碎片标题")
    if "。" in name or "，" in name:
        issues.append("含句读（截断痕迹）")
    if display_width(name) > TITLE_MAX:
        issues.append(f"超长{display_width(name):.0f}")
    segs = segments(name)
    if len(segs) > SEG_COUNT_MAX:
        issues.append(f"{len(segs)}段")
    for seg in segs:
        if display_width(seg) > SEG_MAX + 0.01:
            issues.append(f"段宽{display_width(seg):.0f}「{seg}」")
            break
    if not _OK_TAIL.search(name) and _TRUNCATED_TAIL.search(name):
        issues.append("截断")
    return issues


def prompt_kind(text: str | None) -> str:
    """提示词结构类型，决定要不要套三段式。"""
    types = {f["type"] for f in parse(text or "")}
    if not types:
        return "plain"
    if not types <= set(FRAGMENT_TYPES):
        return "nonstandard"
    if len(types) < len(FRAGMENT_TYPES):
        return "partial"
    return "full8"


def audit(rows: Iterable[dict]) -> list[dict]:
    """体检：返回不合规条目及原因。rows 需要 id/name/prompt。"""
    result = []
    for row in rows:
        issues = title_issues(row.get("name"))
        if issues:
            result.append({
                "id": row["id"],
                "name": row.get("name") or "",
                "kind": prompt_kind(row.get("prompt")),
                "issues": issues,
            })
    return result


#: 本次人工重写的标题。键是 prompts.id。
#: 每条都满足：≤30 字、每段 ≤8 字、≤3 段、无截断、非 8 类结构不硬套三段式。
WORK_TITLE_OVERRIDES: dict[int, str] = {
    # --- 姿态类：只有 姿态/视角/[身材]，没有场景与服饰，用「姿态·细节·风格」---
    672: "球场马尾·阿根廷球衣·青春街头",
    680: "W形跪坐·背部抻开·柔韧带",
    681: "瑜伽鸽子式·反弓·柔韧写真",
    684: "仰卧屈膝·手举过头·喘息",
    # --- 古风薄纱裙系列：同一套服装换场景，场景段各不相同 ---
    718: "古风木质楼梯·薄纱刺绣·韩系冷调",
    720: "古风墙根·薄纱刺绣·韩系冷调",
    722: "古风窗台·薄纱刺绣·韩系冷调",
    725: "古风木地板·薄纱刺绣·韩系冷调",
    726: "古风床榻·薄纱刺绣·韩系冷调",
    727: "古风美人榻·薄纱刺绣·韩系冷调",
    728: "古风屏风·薄纱刺绣·韩系冷调",
    730: "古风床榻·薄纱刺绣·韩系冷调",
    731: "古风门廊·薄纱刺绣·韩系冷调",
    732: "古风床榻·薄纱刺绣·韩系冷调",
    # --- 完整 8 类：原标题被规则生成截断 ---
    1039: "美术馆白墙·黑色修身·超写实",
    1040: "废弃摩天轮·粉色开衫·夜雾胶片",
    1041: "梨花庭院·月白襦裙·胶片",
    1042: "酒店大堂·黑色丝绒旗袍·胶片",
    1043: "雨夜电话亭·奶白羽绒服·雪夜",
    1048: "纯白背景·粉色汉服·电影质感",
    1049: "庭院回廊·古风襦裙·高级感",
    1051: "高饱和蓝天·深V婚纱·蕾丝",
    1052: "现代咖啡馆·米白连衣裙·社交日常",
    1053: "法式酒店套房·白衬衫·顶级胶片",
    1054: "暖色砖墙·红色赛车T恤·自然写实",
    1055: "沙漠公路·草帽·真实摄影",
    1056: "白色床铺·细绳比基尼·Best",
    1058: "海边白墙·冷白针织上衣·CCD",
    1059: "赛博科幻·睡衣套装·凌晨2点",
    1060: "粉色卧室·蕾丝文胸·柔软梦幻",
    1061: "日式榻榻米·白色T恤·自然35mm",
    1062: "手办卧室·白色衬衫·复古CCD",
    1063: "卧室更衣区·绞花针织·手机摄影",
    1064: "窗边室内·白色浴衣·超写实",
    1065: "夜间公园·白色吊带·手机夜拍",
    1066: "窗边极简·白真丝衬衫·时尚摄影",
    1067: "窗边极简·超大衬衫·35mm胶片",
    1068: "台湾田野·白色露背背心·暖夏",
    1069: "落地镜前·透明亚克力·iPhone",
    1070: "户外·随机搭配·少女网拍",
    1072: "热带公路·浅蓝雪纺裙·胶片",
    1073: "纯白影棚·荷叶边露肩·韩系轻熟",
    1074: "白色背景·一字肩轻纱·韩系少女",
    1075: "纯白影棚·一字肩荷叶边·少女写真",
    1077: "竹林花园·汉服灵连衣裙·中国奇幻",
    1078: "豪华公寓·白色吊带·韩系生活",
    1079: "豪华公寓·浅紫紧身上衣·真实摄影",
    1093: "木质调室内·黑纱女仆装·午后逆光",
    1094: "基础提示·通用场景·iPhone写真",
    1095: "山间温泉·白色浴巾·清晨暖调",
    1097: "日本百货扶梯·白色无袖上衣·iPhone",
    # --- 单碎片身材扩充条：不套三段式 ---
    1136: "身材扩充·超巨乳·G-H",
    1142: "身材扩充·超巨乳·英文版",
    1240: "身材扩充·沙漏型·巨臀收腰",
    # --- 非标准 <主题/画幅/…> 模板：保留编号语义 ---
    1144: "PK纯人像对照·A",
    1145: "PK便利店招牌·B",
    1146: "PK书法静水流深·C",
}
