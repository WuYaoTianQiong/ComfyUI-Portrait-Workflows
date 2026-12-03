"""`prompt_dedupe`：近重复判定与人物族裔规范化。

判重的核心断言：**整段字符相似度会漏判，按碎片加权才抓得到**。
用户举例的 1397 / 1435 就是这条规则的回归样本（整段 0.78，光影 0.04、画风 0，
但人物四片 0.88~1.0）。
"""

import pytest

from app.services import prompt_dedupe as d


# ---------------------------------------------------------------------------
# 用户举例的两条真实提示词（原样摘自 prompts.db）
# ---------------------------------------------------------------------------

BAIYE = (
    "【人物面部】一位二十出头的中国女孩，五官精致细腻，乌黑的眼瞳，柔和的眼妆，唇色自然；"
    "黑色长发凌乱，垂着刘海；她轻咬下唇，眼睛半睁，目光沉醉迷离。\n\n"
    "【人物身材】腰肢纤细，小腹平坦光滑，腹部只有浅浅的线条。\n\n"
    "【人物服饰】她穿着一件oversized的黄色卫衣，下身赤裸。\n\n"
    "【姿态动作】她躺在凌乱的床上，双腿分开，一条腿抬起，剃得干净的下体完全露出，肛门也隐约可见；"
    "她直视镜头，一只手抚着自己的唇，另一只手自然地搭在胸前。\n\n"
    "【拍摄视角】极端低角度仰拍的自拍视角，镜头贴近她的大腿，从下方往上拍。\n\n"
    "【场景环境】现代卧室，床单揉皱，枕头歪斜，立式衣柜，白色墙面。\n\n"
    "【光影色调】天花板附近亮着暖色LED灯，窗外的自然日光柔柔透进来，百叶窗的横条纹阴影落在她脸上。\n\n"
    "【画风技术】早期手机低分辨率照片，业余随手拍的质感。"
)

SHANGUANG = (
    "【人物面部】一位二十岁出头的中国女孩，五官精致，乌黑的眼瞳，柔和的眼妆，唇色自然；"
    "黑色长发凌乱垂着刘海；她轻咬下唇，眼睛半睁，目光沉醉迷离。\n\n"
    "【人物身材】腰肢纤细，小腹平坦光滑，只有浅浅的线条。\n\n"
    "【人物服饰】她穿着一件oversized的黄色卫衣，下身赤裸。\n\n"
    "【姿态动作】她躺在凌乱的床上，双腿分开，一条腿抬起，剃得干净的下体完全露出，肛门隐约可见；"
    "她直视镜头，一只手抚着唇，另一只手自然地搭在胸前。\n\n"
    "【拍摄视角】极端低角度的仰拍，镜头贴近她的大腿向上看。\n\n"
    "【场景环境】现代卧室，床单揉皱，枕头歪斜，立式衣柜，白色墙面。\n\n"
    "【光影色调】暖色灯光从上方洒下。\n\n"
    "【画风技术】闪光灯摄影风格的影像。"
)


def _structured(face="一位二十岁的中国女孩，五官精致。", body=None, **kw):
    parts = {
        "人物面部": face,
        "人物身材": body or "腰肢纤细，身形匀称。",
        "人物服饰": kw.get("服饰", "她穿着白色衬衫与牛仔裤。"),
        "姿态动作": kw.get("姿态", "她坐在窗边，看向镜头。"),
        "拍摄视角": kw.get("视角", "平视中景。"),
        "场景环境": kw.get("场景", "现代卧室。"),
        "光影色调": kw.get("光影", "暖色灯光。"),
        "画风技术": kw.get("画风", "胶片质感。"),
    }
    return "\n\n".join(f"【{k}】{v}" for k, v in parts.items())


# ---------------------------------------------------------------------------
# 判重
# ---------------------------------------------------------------------------

def test_user_example_is_flagged_despite_low_text_similarity():
    """整段只有 0.78，但人物四片一致 —— 必须判成同一次出图。"""
    profile = d.similarity_profile(BAIYE, SHANGUANG)
    assert profile["overall"] < 0.85, "整段相似度本来就低，这正是不该用来判重的理由"
    assert profile["weighted"] >= d.DUPLICATE_WEIGHTED_MIN
    assert profile["core_min"] >= d.DUPLICATE_CORE_MIN
    assert d.is_same_output(profile) is True
    # 差异确实只在光影 / 画风
    assert profile["fragments"]["光影色调"] < 0.2
    assert profile["fragments"]["画风技术"] < 0.2
    assert profile["fragments"]["人物服饰"] == 1.0


def test_find_duplicate_groups_keeps_the_richer_variant():
    """组内 keeper 选正文更完整的那条（这里 1397 多写了"腹部"等细节）。"""
    rows = [
        {"id": 1435, "name": "卧室床铺·黄卫衣·闪光仰拍", "prompt": SHANGUANG,
         "is_favorite": 0, "usage_count": 0},
        {"id": 1397, "name": "卧室床铺·黄卫衣·百叶窗光", "prompt": BAIYE,
         "is_favorite": 1, "usage_count": 0},
    ]
    groups = d.find_duplicate_groups(rows)
    assert len(groups) == 1
    assert groups[0]["keeper"]["id"] == 1397
    assert [x["id"] for x in groups[0]["dups"]] == [1435]
    assert "收藏" in groups[0]["keeper_reason"]


def test_different_pose_is_not_a_duplicate():
    """换了一套姿势 + 身材，就算场景光影一样也不能合并。"""
    a = _structured(姿态="她站在落地窗前，双臂抬起伸懒腰。")
    b = _structured(姿态="她跪伏在地毯上，背部弓起，回头看向镜头。")
    profile = d.similarity_profile(a, b)
    assert profile["core_min"] < d.DUPLICATE_CORE_MIN
    assert d.is_same_output(profile) is False
    groups = d.find_duplicate_groups([
        {"id": 1, "name": "a", "prompt": a},
        {"id": 2, "name": "b", "prompt": b},
    ])
    assert groups == []


def test_identical_prompts_group_together():
    groups = d.find_duplicate_groups([
        {"id": 1, "name": "a", "prompt": _structured()},
        {"id": 2, "name": "b", "prompt": _structured()},
    ])
    assert len(groups) == 1
    assert groups[0]["dups"][0]["similarity"]["weighted"] == 1.0


def test_non_standard_prompts_are_excluded():
    """非 8 类结构化条目没有逐片口径，不参与比较。"""
    plain = "一位二十岁的女孩坐在窗边，白色衬衫，胶片质感。"
    assert d.is_standard_structured(plain) is False
    assert d.find_duplicate_groups([
        {"id": 1, "name": "a", "prompt": plain},
        {"id": 2, "name": "b", "prompt": plain},
    ]) == []


def test_weights_prioritise_character_over_lighting():
    """同样一处差异，落在人物上比落在光影上更该被判重。"""
    base = _structured()
    lighting_diff = _structured(光影="冷蓝色月光从窗外照进来。")
    pose_diff = _structured(姿态="她跪坐在地上，抬头看向镜头。")
    assert d.similarity_profile(base, lighting_diff)["weighted"] > \
        d.similarity_profile(base, pose_diff)["weighted"]


# ---------------------------------------------------------------------------
# 族裔规范化
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("face", [
    "她五官明艳，金色波浪长发；正对镜头。",
    "她容貌绝美，下巴高高抬起。",
    "一位24岁的东亚女性，脸清清楚楚。",
    "一位二十四岁以上的成年女性，脸完整入画。",
    "一位 20 多岁的成年东亚女性，浅棕色的长发。",
    "二十出头，美丽年轻的东亚女性。长直黑发。",
])
def test_normalized_face_has_asian_marker_and_head_age(face):
    out, _notes = d.normalize_face_ethnicity(face, 42)
    report = d.ethnicity_report(f"【人物面部】{out}")
    assert report["asian"] is True
    assert report["age"] is True
    assert report["age_at_head"] is True, out
    # 不能留下"一位 的"、"岁，出头"这类残句
    assert "一位 的" not in out
    assert "岁，出头" not in out
    assert "以上的成年" not in out
    assert "，，" not in out


def test_already_compliant_face_is_left_alone():
    """已经写清族裔、年龄也在句首的片段不该被反复改写（幂等）。"""
    for face in ("一位 20 多岁的成年东亚女性，浅棕色的长发。",
                 "一位二十四岁的日本女性，脸完整入画。",
                 "二十出头，美丽年轻的东亚女性。长直黑发。"):
        out, notes = d.normalize_face_ethnicity(face, 42)
        assert notes == []
        assert out == face


def test_normalization_is_idempotent():
    """跑两次结果必须一样，否则批量任务重放会把正文越改越乱。"""
    for face in ("她五官精致，眼神平静。",
                 "一位二十岁的白人女性，金发碧眼。",
                 "一位二十岁的中国女孩，五官精致。",
                 "她五官精致，乌黑的长发，整个人二十二岁左右的气质。"):
        once, _ = d.normalize_face_ethnicity(face, 7)
        twice, notes2 = d.normalize_face_ethnicity(once, 7)
        assert twice == once, f"{face} → {once} → {twice}"
        assert notes2 == []


def test_already_asian_and_aged_prompt_is_untouched():
    text = _structured(face="一位二十岁的中国女孩，五官精致。")
    out, notes = d.normalize_prompt(text, 7)
    assert notes == []
    assert out == text


def test_missing_ethnicity_gets_asian_persona():
    out, notes = d.normalize_prompt(_structured(face="她五官精致，眼神平静。"), 11)
    assert any("补族裔" in n for n in notes)
    assert "东亚" in out or "亚洲" in out


def test_hair_and_eye_colour_are_preserved():
    """银发 / 金发 / 蓝眼 是造型，不是人种 —— 不能被一起改掉。"""
    face = "一位二十岁的东亚女孩，银白色的长发，清澈的大蓝眼睛。"
    out, notes = d.normalize_prompt(_structured(face=face), 3)
    assert "银白色的长发" in out
    assert "大蓝眼睛" in out
    assert notes == []


def test_foreign_race_words_are_removed():
    face = "一位二十岁的白人女性，金发碧眼。"
    out, _ = d.normalize_face_ethnicity(face, 5)
    assert "白人" not in out
    assert "金发碧眼" not in out
    assert d.ethnicity_report(f"【人物面部】{out}")["asian"] is True


def test_hidden_face_is_not_stuffed_with_ethnicity():
    """明确不露脸的片段不塞族裔（塞了也没用，只会污染正文）。"""
    face = "画面不收脸部，只到颈部。"
    out, notes = d.normalize_face_ethnicity(face, 1)
    assert out == face
    assert notes == []


def test_age_uses_only_allowed_values():
    seen = set()
    for pid in range(6):
        out, _ = d.normalize_face_ethnicity("她五官精致，眼神平静。", pid)
        assert out.startswith("一位")
        seen.add(out.split("岁")[0][-2:])
    assert seen <= {"18", "20", "24"}


def test_male_subject_does_not_become_female():
    """男子 / 老人 不能被改写成"东亚女性"。"""
    out, _ = d.normalize_face_ethnicity("男子转过身来，冲镜头微笑。", 2)
    assert "女性" not in out
    assert "东亚男性" in out


def test_age_moves_to_head_when_buried_mid_sentence():
    face = "她五官精致，乌黑的长发，温柔的眼妆，整个人二十二岁左右的气质。"
    out, notes = d.normalize_face_ethnicity(face, 4)
    # 年龄必须出现在第一小节，且被归到 18/20/24 里的一档
    first = out.split("，", 1)[0]
    assert d.AGE_PATTERN_RE.search(first)
    assert "左右的气质" not in out


def test_label_text_normalised():
    assert d.normalize_label_text("欧美风, 女孩") == ("亚洲风, 女孩", True)
    assert d.normalize_label_text("女孩, 卧室") == ("女孩, 卧室", False)
