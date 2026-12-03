#!/usr/bin/env python
"""MiniMax H3 高效版（8步 Turbo + Sage）图生视频，可指定帧数做长镜头极限测试。

用法：
  python 脚本/h3_long_video.py --length 362 --prefix GIF_H3T_15s
  python 脚本/h3_long_video.py --length 294 --prefix GIF_H3T_12s
  python 脚本/h3_long_video.py --length 243 --prefix GIF_H3T_10s

帧数必须是 17k+5 网格（124/243/294/362...），脚本会自动对齐。
"""
import argparse
import json
import sys
import time
import uuid
import urllib.request

SERVER = "http://127.0.0.1:8188"
LORA = "minimax_h3_fl2v_turbo_8step_v1.0_comfyui_resized_avg_rank_21_bf16.safetensors"
FIRST_FRAME = "wan_start_576x1024.png"

# 动作幅度大的提示词：转身、抬手、放下、侧身、头发飘动，覆盖整段时长
PROMPT_BIG = (
    "A realistic young Chinese woman with long black hair, white knit top and light blue jeans, "
    "standing in a softly lit studio. She makes large expressive movements: raises one arm high "
    "to adjust her hair, turns her whole body to the side, lowers the arm, turns back, gently "
    "sways her hips and shoulders, and lets her hair swing with the motion. "
    "Continuous full-body motion across the entire clip, stable face and clothing, "
    "full body always visible, photorealistic."
)
NEG = (
    "静态，静止不动，变形的手，多余的手指，缺腿，多腿，崩脸，换人，服装变化，"
    "文字，水印，低质量，模糊，JPEG压缩残留，畸形的肢体，手指融合，画面闪烁"
)


def snap_length(n):
    """对齐到 17k+5 网格。"""
    k = max(0, round((n - 5) / 17))
    return 17 * k + 5


def build(length, width, height, seed, prefix, prompt, steps):
    return {
        "114": {"class_type": "LoadImage", "inputs": {"image": FIRST_FRAME}},
        "200": {"class_type": "VAELoader", "inputs": {"vae_name": "minimax_h3_video_vae_fp16.safetensors"}},
        "201": {"class_type": "VAELoader", "inputs": {"vae_name": "minimax_h3_audio_vae_fp32.safetensors"}},
        "208": {"class_type": "UNETLoader", "inputs": {"unet_name": "minimax_h3_fl2va_pruned_int8_convrot.safetensors", "weight_dtype": "default"}},
        "300": {"class_type": "LoraLoaderModelOnly", "inputs": {"model": ["208", 0], "lora_name": LORA, "strength_model": 1.0}},
        "301": {"class_type": "PathchSageAttentionKJ", "inputs": {"model": ["300", 0], "sage_attention": "auto", "allow_compile": False}},
        "209": {"class_type": "CLIPLoader", "inputs": {"clip_name": "qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors", "type": "minimax", "device": "cpu"}},
        "212": {"class_type": "MiniMaxH3ImageToVideo", "inputs": {
            "clip": ["209", 0], "vae": ["200", 0], "first_frame": ["114", 0],
            "prompt": prompt, "width": width, "height": height, "length": length}},
        "204": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": "res_multistep"}},
        "205": {"class_type": "BasicScheduler", "inputs": {"model": ["301", 0], "scheduler": "simple", "steps": steps, "denoise": 1.0}},
        "210": {"class_type": "RandomNoise", "inputs": {"noise_seed": seed}},
        "207": {"class_type": "BasicGuider", "inputs": {"model": ["301", 0], "conditioning": ["212", 0]}},
        "206": {"class_type": "SamplerCustomAdvanced", "inputs": {
            "noise": ["210", 0], "guider": ["207", 0], "sampler": ["204", 0],
            "sigmas": ["205", 0], "latent_image": ["212", 1]}},
        "203": {"class_type": "VAEDecode", "inputs": {"samples": ["206", 0], "vae": ["200", 0]}},
        "202": {"class_type": "VAEDecodeAudio", "inputs": {"samples": ["206", 0], "vae": ["201", 0]}},
        "211": {"class_type": "CreateVideo", "inputs": {"images": ["203", 0], "audio": ["202", 0], "fps": 24, "bit_depth": 8}},
        "92": {"class_type": "SaveVideo", "inputs": {"video": ["211", 0], "filename_prefix": prefix, "format": "auto", "codec": "auto"}},
    }


def post(path, payload):
    req = urllib.request.Request(SERVER + path, data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(req, timeout=30).read())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--length", type=int, default=362)
    ap.add_argument("--width", type=int, default=576)
    ap.add_argument("--height", type=int, default=1024)
    ap.add_argument("--seed", type=int, default=77123)
    ap.add_argument("--steps", type=int, default=8)
    ap.add_argument("--prefix", default="GIF_H3T_long")
    ap.add_argument("--prompt", default=PROMPT_BIG)
    args = ap.parse_args()

    length = snap_length(args.length)
    print(f"requested={args.length} snapped={length} ({length/24:.2f}s) {args.width}x{args.height} steps={args.steps}", flush=True)

    api = build(length, args.width, args.height, args.seed, args.prefix, args.prompt, args.steps)
    t = time.time()
    try:
        r = post("/prompt", {"prompt": api, "client_id": str(uuid.uuid4())})
    except Exception as e:
        print("SUBMIT FAILED", repr(e), flush=True)
        return 2
    pid = r.get("prompt_id")
    if not pid:
        print("SUBMIT ERROR", json.dumps(r, ensure_ascii=False)[:800], flush=True)
        return 2
    print("submitted", pid, flush=True)

    while time.time() - t < 3600:
        try:
            h = json.loads(urllib.request.urlopen(f"{SERVER}/history/{pid}", timeout=15).read())
        except Exception:
            time.sleep(5)
            continue
        if pid in h:
            st = h[pid]["status"]
            print("status", st.get("status_str"), "elapsed", round(time.time() - t, 1), "s", flush=True)
            errs = [m for m in st.get("messages", []) if m[0] == "execution_error"]
            if errs:
                print("ERROR", json.dumps(errs, ensure_ascii=False)[:1500], flush=True)
                return 1
            print("outputs", json.dumps(h[pid]["outputs"], ensure_ascii=False)[:500], flush=True)
            return 0
        time.sleep(10)
    print("TIMEOUT after 3600s", flush=True)
    return 3


if __name__ == "__main__":
    sys.exit(main())
