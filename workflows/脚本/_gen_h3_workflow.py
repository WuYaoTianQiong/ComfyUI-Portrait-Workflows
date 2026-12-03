"""生成 H3-Image 的 UI 格式工作流（一次性脚本，产物落到 通用工作流/）。"""
import json
import os

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(REPO, "通用工作流", "MiniMaxH3Image_T2I_GGUF_4MP_1Pass.json")

PROMPT = "写实摄影，85mm 定焦，正面半身，25 岁中国女性，黑长直发，白色棉质衬衫，站在落地窗前，午后侧逆光，浅景深，自然皮肤纹理，胶片颗粒，真实质感"
NOTE = """## MiniMax H3-Image 文生图（原生 4MP，12G 可跑）

**怎么用**：改「提示词」框，画幅在 ④ 里选比例；点运行即可。

**默认 9:16 / 4.0MiP → 1536×2720（4.2MP）**，实测热态 **33 秒**（5070 12G），原生 4MP 直出，不用再过超分。
画布必须是 **32 的倍数**（④ 的 `multiple` 填 32，别改小）；低于约 1MP 会崩脸。

**首次出图慢是正常的，不是卡死**：新提示词要先在 CPU 上编码（文本编码器 320 亿参数），额外约 **150~180 秒**（提示词越长越久；实测 362 字中文提示词约 160 秒，整张图共 195 秒）。这段时间 ComfyUI 不显示进度，但 CPU 是满载的；
同一提示词只换种子则只要 30 秒左右。**所以不适合批量扫提示词。**

**固定参数，别改**：6 步 / CFG 1 / euler / simple；负向用 `ConditioningZeroOut`（这个模型没有负向提示词）。

**Atelier 画质档**：0.1x / 0.25x / 0.5x / 0.75x / 1.0x。注意 0.1x（160×288，0.05MP）和 0.25x（384×672，0.26MP）远低于模型约 1MP 的崩脸阈值，只当草稿试构图；正式出图用 0.5x（9:16 → 768×1376，1.06MP；2:3 → 832×1248 已实测人脸正常）、0.75x 或 1.0x。

**依赖提醒**：① 用的是 GGUF 权重，需要 `ComfyUI-GGUF` **已打 2026-12-03 的补丁**
（`loader.py` 允许 minimax 架构 + `nodes.py` 读同名 `.config.json` 旁挂）。
重装/升级该插件后若报 `Unknown model architecture`，说明补丁丢了：
把 ① 换成 `UNETLoader` + `minimax_h3_image_pruned_w4a8.safetensors`（能跑，但只到 2.4MP，4MP 会慢到 164 秒）。

**适合**：单张人像过稿（皮肤毛孔、发丝比 Krea2 更实）、带中文字的图（实测零错字）、一次成 4MP。
**不适合**：批量出图、多角色宽幅（约一半概率多长腿，出图务必验手验腿）。"""

nodes = []
links = []
nid = 1


def add(t, pos, size, inputs, outputs, widgets, title=None, named=None):
    global nid
    node = {
        "id": nid, "type": t, "pos": pos, "size": size, "flags": {},
        "order": 0, "mode": 0, "inputs": inputs, "outputs": outputs,
        "properties": {"Node name for S&R": t},
        "widgets_values": widgets,
    }
    if title:
        node["title"] = title
    if named:
        node["widgets_values_named"] = named
    nodes.append(node)
    nid += 1
    return nid - 1


def w(name, typ):
    return {"name": name, "type": typ, "widget": {"name": name}, "link": None}


def i(name, typ, link):
    return {"name": name, "type": typ, "link": link}


def o(name, typ, links):
    return {"name": name, "type": typ, "links": links}


# 1 UnetLoaderGGUF
u = add("UnetLoaderGGUF", [40, 120], [420, 58],
        [w("unet_name", "COMBO")],
        [o("MODEL", "MODEL", [1])],
        ["minimax_h3_image_pruned-Q3_K_M.gguf"],
        title="① H3-Image 剪枝 Q3_K_M GGUF（8.2G，能出 4MP）",
        named={"unet_name": "minimax_h3_image_pruned-Q3_K_M.gguf"})
# 2 CLIPLoader
c = add("CLIPLoader", [40, 260], [420, 106],
        [w("clip_name", "COMBO"), w("type", "COMBO"), w("device", "COMBO")],
        [o("CLIP", "CLIP", [2])],
        ["qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors", "minimax", "cpu"],
        title="② 文本编码器（必须 device=cpu，否则抢显存）",
        named={"clip_name": "qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors", "type": "minimax", "device": "cpu"})
# 3 VAELoader
v = add("VAELoader", [40, 420], [420, 58],
        [w("vae_name", "COMBO")],
        [o("VAE", "VAE", [3, 4])],
        ["minimax_h3_image_vae_fp16.safetensors"],
        title="③ H3-Image 专用 VAE（不是视频那个）",
        named={"vae_name": "minimax_h3_image_vae_fp16.safetensors"})
# 4 ResolutionSizer（与其它文生图工作流统一，Atelier 可注入 比例/倍率）
r = add("ResolutionSizer", [40, 520], [420, 130],
        [w("aspect_ratio", "COMBO"), w("base_megapixels", "FLOAT"),
         w("quality", "COMBO"), w("multiple", "INT")],
        [o("width", "INT", [11]), o("height", "INT", [12])],
        ["9:16 (Portrait Widescreen)", 4.0, "1.0x", 32],
        title="④ 画幅（4.0MiP → 1536×2720；multiple 必须 32）",
        named={"aspect_ratio": "9:16 (Portrait Widescreen)", "base_megapixels": 4.0,
               "quality": "1.0x", "multiple": 32})
# 5 Conditioning
cnd = add("MiniMaxH3ImageConditioning", [520, 120], [460, 300],
          [i("clip", "CLIP", 2), i("vae", "VAE", 3),
           {"name": "images.image_1", "type": "IMAGE", "shape": 7, "link": None},
           {"name": "prompt", "type": "STRING", "widget": {"name": "prompt"}, "link": None},
           {"name": "width", "type": "INT", "widget": {"name": "width"}, "link": 11},
           {"name": "height", "type": "INT", "widget": {"name": "height"}, "link": 12}],
          [o("positive", "CONDITIONING", [5, 6]), o("LATENT", "LATENT", [7])],
          [PROMPT, 1536, 2720],
          title="⑤ 提示词（宽高由 ④ 决定）",
          named={"prompt": PROMPT, "width": 1536, "height": 2720})
# 6 zero out
z = add("ConditioningZeroOut", [1020, 120], [240, 46],
        [i("conditioning", "CONDITIONING", 5)],
        [o("CONDITIONING", "CONDITIONING", [8])],
        None, title="⑥ 负向置零（本模型无负向）")
# 7 KSampler
k = add("KSampler", [1020, 220], [320, 262],
        [i("model", "MODEL", 1), i("positive", "CONDITIONING", 6),
         i("negative", "CONDITIONING", 8), i("latent_image", "LATENT", 7),
         w("seed", "INT"), w("control_after_generate", "COMBO"), w("steps", "INT"),
         w("cfg", "FLOAT"), w("sampler_name", "COMBO"), w("scheduler", "COMBO"),
         w("denoise", "FLOAT")],
        [o("LATENT", "LATENT", [9])],
        [42, "randomize", 6, 1, "euler", "simple", 1],
        title="⑦ 采样：6 步 / CFG1（别改）",
        named={"seed": 42, "steps": 6, "cfg": 1, "sampler_name": "euler", "scheduler": "simple", "denoise": 1})
# 8 VAEDecode
d = add("VAEDecode", [1400, 220], [210, 46],
        [i("samples", "LATENT", 9), i("vae", "VAE", 4)],
        [o("IMAGE", "IMAGE", [10])],
        None)  # noqa: E741
# 9 SaveImage
s = add("SaveImage", [1400, 320], [420, 400],
        [i("images", "IMAGE", 10), w("filename_prefix", "STRING")],
        [],
        ["MiniMaxH3Image_T2I_GGUF"],
        title="⑧ 出图（文件名前缀可改）",
        named={"filename_prefix": "MiniMaxH3Image_T2I_GGUF"})
# 10 note
note = add("MarkdownNote", [520, 470], [460, 460],
           [], [], [NOTE], title="使用说明")

links = [
    [1, u, 0, k, 0, "MODEL"],
    [2, c, 0, cnd, 0, "CLIP"],
    [3, v, 0, cnd, 1, "VAE"],
    [4, v, 0, d, 1, "VAE"],
    [5, cnd, 0, z, 0, "CONDITIONING"],
    [6, cnd, 0, k, 1, "CONDITIONING"],
    [7, cnd, 1, k, 3, "LATENT"],
    [8, z, 0, k, 2, "CONDITIONING"],
    [9, k, 0, d, 0, "LATENT"],
    [10, d, 0, s, 0, "IMAGE"],
    [11, r, 0, cnd, 4, "INT"],
    [12, r, 1, cnd, 5, "INT"],
]

# —— 一致性自检：每个 input.link 必须能在 links 里找到，且目标槽位回指该节点 ——
by_id = {n["id"]: n for n in nodes}
link_map = {l[0]: l for l in links}
for n in nodes:
    for slot, inp in enumerate(n.get("inputs") or []):
        lid = inp.get("link")
        if lid is None:
            continue
        assert lid in link_map, f"节点 {n['id']} 的 {inp['name']} 引用了不存在的 link {lid}"
        _, src, sslot, dst, dslot, typ = link_map[lid]
        assert dst == n["id"] and dslot == slot, \
            f"link {lid} 目标不符：期望 {n['id']}/{slot}，实际 {dst}/{dslot}"
        assert (by_id[src]["outputs"][sslot]["links"] or []), f"link {lid} 源槽位未登记"
        assert lid in by_id[src]["outputs"][sslot]["links"], f"link {lid} 未写入源输出的 links"
for lid, src, sslot, dst, dslot, typ in links:
    assert dst in by_id and dslot < len(by_id[dst]["inputs"]), f"link {lid} 目标槽位越界"
print("link 自检通过：", len(links), "条连线")

for idx, n in enumerate(nodes):
    n["order"] = idx

wf = {
    "id": "8f3c1a6e-0d2b-4c55-9a11-4a0c1b7d2e01",
    "revision": 0,
    "last_node_id": max(n["id"] for n in nodes),
    "last_link_id": len(links),
    "nodes": nodes,
    "links": links,
    "groups": [],
    "config": {},
    "extra": {
        "ds": {"scale": 0.85, "offset": [0, 0]},
        # 4.0MiP 为基准：>1.0x 会到 6.5MP 以上，12G 必溢出（实测 4.13MP 已 10.8GB）
        "atelier": {
            # 按用户要求开放 0.1x / 0.25x；注意 H3 低于约 1MP 会崩脸（0.1x 约 0.04MP、0.25x 约 0.26MP）
            "quality_tiers": ["0.1x", "0.25x", "0.5x", "0.75x", "1.0x"],
            "default_quality": "1.0x",
        },
    },
    "version": 0.4,
}

os.makedirs(os.path.dirname(OUT), exist_ok=True)
with open(OUT, "w", encoding="utf-8") as f:
    json.dump(wf, f, ensure_ascii=False, indent=2)
print("written:", OUT, os.path.getsize(OUT), "bytes")
