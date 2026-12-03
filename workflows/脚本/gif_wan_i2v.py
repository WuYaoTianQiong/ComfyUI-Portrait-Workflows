"""GIF A 路线：Wan2.2 5B 图生视频（真连续动作）+ 可选 SeedVR2 2 倍超分。

用法：
    python 脚本/gif_wan_i2v.py
输入：input/wan_start_576x1024.png（可用 Krea2 先出全身底图再裁成 576×1024）
输出：output/GIF_Wan2V5B_natural_00001_.mp4（576×1024 / 49 帧 / 24fps）

若要做 2K 版：
1. 把 mp4 拆帧到 input/wan_frames/
2. 用 SeedVR2VideoUpscaler，resolution=1152 / max_resolution=2048 / batch_size=5 /
   temporal_overlap=2 / color_correction=lab / blocks_to_swap=36
3. SaveAnimatedWEBP quality=92 → output/GIF_Wan2V5B_up2x_00001_.webp
"""
import json
import os
import sys
import time
import urllib.request
import uuid

BASE = "http://127.0.0.1:8188"

PROMPT = (
    "A realistic young Chinese woman with long black hair, white knit top and light blue jeans, "
    "standing naturally. She gently raises one hand to adjust her hair, then lowers it, "
    "with a subtle body sway. Her hair and sleeves move slightly in the breeze. "
    "Continuous smooth natural motion, stable face and clothing, full body visible, "
    "soft studio light, photorealistic."
)
NEGATIVE = (
    "静态，静止不动，变形的手，多余的手指，缺腿，多腿，崩脸，换人，服装变化，文字，水印，"
    "低质量，模糊，JPEG压缩残留，畸形的肢体，手指融合，画面闪烁"
)


def post(url, payload, timeout=30):
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read() or b"{}")


def main():
    api = {
        "37": {"class_type": "UnetLoaderGGUF",
               "inputs": {"unet_name": "Wan2.2-TI2V-5B-Q6_K.gguf"}},
        "38": {"class_type": "CLIPLoader",
               "inputs": {"clip_name": "umt5_xxl_fp8_e4m3fn_scaled.safetensors",
                          "type": "wan", "device": "default"}},
        "39": {"class_type": "VAELoader", "inputs": {"vae_name": "wan2.2_vae.safetensors"}},
        "48": {"class_type": "ModelSamplingSD3", "inputs": {"model": ["37", 0], "shift": 8.0}},
        "0": {"class_type": "LoadImage",
              "inputs": {"image": "wan_start_576x1024.png", "upload": "image"}},
        "55": {"class_type": "Wan22ImageToVideoLatent",
               "inputs": {"vae": ["39", 0], "width": 576, "height": 1024,
                          "length": 49, "batch_size": 1, "start_image": ["0", 0]}},
        "6": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["38", 0], "text": PROMPT}},
        "7": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["38", 0], "text": NEGATIVE}},
        "3": {"class_type": "KSampler",
              "inputs": {"model": ["48", 0], "seed": 77123, "steps": 20, "cfg": 5.0,
                         "sampler_name": "uni_pc", "scheduler": "simple",
                         "positive": ["6", 0], "negative": ["7", 0],
                         "latent_image": ["55", 0], "denoise": 1.0}},
        "8": {"class_type": "VAEDecode", "inputs": {"samples": ["3", 0], "vae": ["39", 0]}},
        "57": {"class_type": "CreateVideo", "inputs": {"images": ["8", 0], "fps": 24.0}},
        "58": {"class_type": "SaveVideo",
               "inputs": {"video": ["57", 0], "filename_prefix": "GIF_Wan2V5B_natural",
                          "format": "auto", "codec": "auto"}},
    }

    t0 = time.time()
    resp = post(BASE + "/prompt", {"prompt": api, "client_id": str(uuid.uuid4())})
    pid = resp.get("prompt_id")
    if not pid:
        raise SystemExit(f"提交失败：{resp}")
    while time.time() - t0 < 2400:
        hist = json.loads(urllib.request.urlopen(f"{BASE}/history/{pid}", timeout=15).read())
        if pid in hist:
            st = hist[pid]["status"]
            print("status:", st.get("status_str"), "elapsed:", round(time.time() - t0, 1), "s")
            if st.get("status_str") != "success":
                print(json.dumps([m for m in st.get("messages", []) if m[0] == "execution_error"], ensure_ascii=False)[:1200])
                return 1
            print(json.dumps(hist[pid]["outputs"], ensure_ascii=False)[:600])
            return 0
        time.sleep(3)
    raise SystemExit("超时")


if __name__ == "__main__":
    sys.exit(main())
