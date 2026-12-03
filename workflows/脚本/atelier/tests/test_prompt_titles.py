"""标题规范（batch_insert_prompts.py）与整改表的一致性。"""

import pytest

from app.services.fragment_syntax import render
from app.services.prompt_titles import (
    SEG_MAX,
    TITLE_MAX,
    WORK_TITLE_OVERRIDES,
    audit,
    prompt_kind,
    segments,
    title_issues,
    display_width,
)

FULL8 = render([
    {"type": "人物面部", "content": "一位二十岁的中国女孩。"},
    {"type": "人物身材", "content": "腰肢纤细。"},
    {"type": "人物服饰", "content": "白色一字肩轻纱上衣。"},
    {"type": "姿态动作", "content": "站在窗边。"},
    {"type": "拍摄视角", "content": "平视中景。"},
    {"type": "场景环境", "content": "纯白背景。"},
    {"type": "光影色调", "content": "柔和自然光。"},
    {"type": "画风技术", "content": "韩系真实感少女写真。"},
])


@pytest.mark.parametrize("title", [
    "古风庭院·薄纱长裙·韩系冷调",
    "雨夜电话亭·奶白羽绒服·雪夜",
    "漫展舞台·黑白哥特Lolita·蓝白冷光",  # ascii 按 0.5 计，8 字合规
    "身材扩充·超巨乳·G-H",
])
def test_compliant_titles_pass(title):
    assert title_issues(title) == []


@pytest.mark.parametrize("title,reason", [
    ("明亮粉色系的卧室。柔·一件粉色的蕾丝文胸·柔软且梦幻的", "句读"),
    ("现代美术馆巨大白墙前·黑色修身短款上衣·超写实高级摄", "段宽"),
    ("一间传统日式榻榻米房·宽松的白色圆领T恤·自然35mm", "段宽"),
    ("【姿态动作】仰卧，双腿屈膝抬起到半空，膝", "残留"),
    ("百货商场扶梯上掉落的手提包", "段宽"),
])
def test_bad_titles_are_flagged(title, reason):
    assert any(reason in i for i in title_issues(title)), title_issues(title)


def test_every_override_complies_with_spec():
    """整改表里每一条新标题都必须过规范，否则写库会失败。"""
    for pid, title in WORK_TITLE_OVERRIDES.items():
        assert title_issues(title) == [], f"{pid} {title!r} -> {title_issues(title)}"
        assert display_width(title) <= TITLE_MAX
        assert len(segments(title)) <= 3
        for seg in segments(title):
            assert display_width(seg) <= SEG_MAX + 0.01, (pid, seg)


def test_override_has_no_truncated_half_words():
    """防止「渐变的交」「电影级质」这类半词尾缀回潮。"""
    for pid, title in WORK_TITLE_OVERRIDES.items():
        assert not title.endswith(("的", "与", "和", "、", "，", "。")), (pid, title)
        assert "。" not in title and "，" not in title, (pid, title)


def test_prompt_kind_distinguishes_structures():
    assert prompt_kind(FULL8) == "full8"
    assert prompt_kind("【人物身材】\n超巨乳。") == "partial"
    assert prompt_kind("【主题】\nA\n\n【画幅】\nB") == "nonstandard"
    assert prompt_kind("只是一段纯文本。") == "plain"


def test_single_fragment_titles_dont_force_three_segments():
    """身材扩充条没有场景/服饰，硬套三段式会造假信息。"""
    rows = [{"id": 1, "name": "身材·超巨乳（G-H 视觉）", "prompt": "【人物身材】\n超巨大。"}]
    assert audit(rows)[0]["kind"] == "partial"
    assert WORK_TITLE_OVERRIDES[1136].count("·") == 2
    assert "场景" not in WORK_TITLE_OVERRIDES[1136]


def test_audit_returns_only_bad_rows():
    rows = [
        {"id": 1, "name": "古风庭院·薄纱长裙·韩系冷调", "prompt": FULL8},
        {"id": 2, "name": "一间传统日式榻榻米房·宽松的白色圆领T恤·自然35mm", "prompt": FULL8},
    ]
    bad = audit(rows)
    assert [b["id"] for b in bad] == [2]
