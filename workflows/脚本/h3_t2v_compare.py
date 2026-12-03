#!/usr/bin/env python
"""MiniMax H3 文生视频（T2V）对照：与 h3_long_video.py 的 I2V 同参数，便于公平比较。

用法：python 脚本/h3_t2v_compare.py --length 243 --prefix GIF_H3T_T2V_10s
"""
import argparse
import json
import sys
import time
import uuid
import urllib.request

SERVER = "http://127.0.0.1:8188"
LORA = "minimax_h3_fl2v_turbo_8step_v1.0_comfyui_resized_avg_rank_21_bf16.safetensors"
PROMPT = (
    "A realistic young Chinese woman with long black hair, white knit top and light blue jeans, "
    "standing in a softly lit studio. She makes large expressive movements: raises one arm high "
    "to adjust her hair, turns her whole body to the side, lowers the arm, turns back, gently "
    "sways her hips and shoulders, and lets her hair swing with the motion. "
    "Continuous full-body motion across the entire clip, stable face and clothing, "
    "full body always visible, photorealistic."
)


def snap(n):
    return 17 * max(0, round((n - 5) / 17)) + 5


def build(length, w, h, seed, prefix, steps, prompt):
    return {
        "200": {"class_type": "VAELoader", "inputs": {"vae_name": "minimax_h3_video_vae_fp16.safetensors"}},
        "201": {"class_type": "VAELoader", "inputs": {"vae_name": "minimax_h3_audio_vae_fp32.safetensors"}},
        "208": {"class_type": "UNETLoader", "inputs": {"unet_name": "minimax_h3_fl2va_pruned_int8_convrot.safetensors", "weight_dtype": "default"}},
        "300": {"class_type": "LoraLoaderModelOnly", "inputs": {"model": ["208", 0], "lora_name": LORA, "strength_model": 1.0}},
        "301": {"class_type": "PathchSageAttentionKJ", "inputs": {"model": ["300", 0], "sage_attention": "auto", "allow_compile": False}},
        "209": {"class_type": "CLIPLoader", "inputs": {"clip_name": "qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors", "type": "minimax", "device": "cpu"}},
        "212": {"class_type": "EmptyMiniMaxH3LatentAV", "inputs": {"width": w, "height": h, "length": length}},
        "213": {"class_type": "MiniMaxH3ImageConditioning", "inputs": {"clip": ["209", 0], "prompt": prompt,
                                                                        "width": w, "height": h}},
        "204": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": "res_multistep"}},
        "205": {"class_type": "BasicScheduler", "inputs": {"model": ["301", 0], "scheduler": "simple", "steps": steps, "denoise": 1.0}},
        "210": {"class_type": "RandomNoise", "inputs": {"noise_seed": seed}},
        "207": {"class_type": "BasicGuider", "inputs": {"model": ["301", 0], "conditioning": ["213", 0]}},
        "206": {"class_type": "SamplerCustomAdvanced", "inputs": {
            "noise": ["210", 0], "guider": ["207", 0], "sampler": ["204", 0],
            "sigmas": ["205", 0], "latent_image": ["212", 0]}},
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
    ap.add_argument("--length", type=int, default=243)
    ap.add_argument("--width", type=int, default=576)
    ap.add_argument("--height", type=int, default=1024)
    ap.add_argument("--seed", type=int, default=77123)
    ap.add_argument("--steps", type=int, default=8)
    ap.add_argument("--prefix", default="GIF_H3T_T2V")
    ap.add_argument("--prompt", default=PROMPT)
    a = ap.parse_args()
    length = snap(a.length)
    print(f"T2V length={length} ({length/24:.2f}s) {a.width}x{a.height} steps={a.steps}", flush=True)
    api = build(length, a.width, a.height, a.seed, a.prefix, a.steps, a.prompt)
    t = time.time()
    try:
        r = post("/prompt", {"prompt": api, "client_id": str(uuid.uuid4())})
    except Exception as e:
        print("SUBMIT FAILED", repr(e)); return 2
    pid = r.get("prompt_id")
    if not pid:
        print("SUBMIT ERROR", json.dumps(r, ensure_ascii=False)[:900]); return 2
    print("submitted", pid, flush=True)
    while time.time() - t < 2400:
        try:
            h = json.loads(urllib.request.urlopen(f"{SERVER}/history/{pid}", timeout=15).read())
        except Exception:
            time.sleep(5); continue
        if pid in h:
            st = h[pid]["status"]
            print("status", st.get("status_str"), "elapsed", round(time.time()-t,1), "s", flush=True)
            errs = [m for m in st.get("messages",[]) if m[0]=="execution_error"]
            if errs:
                print("ERROR", json.dumps(errs, ensure_ascii=False)[:1500]); return 1
            print("outputs", json.dumps(h[pid]["outputs"], ensure_ascii=False)[:400])
            return 0
        time.sleep(10)
    print("TIMEOUT"); return 3


if __name__ == "__main__":
    sys.exit(main())
