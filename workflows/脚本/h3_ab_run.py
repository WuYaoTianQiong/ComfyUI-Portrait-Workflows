"""H3-Image vs PornMaster Krea2 V4 对照测试执行器（只读提交，不改工作流文件）。

用法：
    python h3_ab_run.py h3        --w 1152 --h 2048 --seed 42 --ratio 2.36
    python h3_ab_run.py krea2     --w 1152 --h 2048 --seed 42
所有结果写入 --prefix 指定的文件名前缀，并在 stdout 打印 JSON 结果。
"""
import argparse
import json
import os
import subprocess
import sys
import threading
import time
import urllib.request
import uuid

BASE = "http://127.0.0.1:8188"
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "脚本", "atelier"))
sys.path.insert(0, os.path.join(REPO, "脚本", "atelier", "app", "services"))

KREA2_WF = os.path.join(REPO, "通用工作流", "PornMaster_Krea2V4_T2I_INT8_1Pass.json")


def http_json(url, payload=None, timeout=30):
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        body = r.read()
    return json.loads(body) if body else {}


def vram_probe(stop, out):
    peak = None
    while not stop.is_set():
        try:
            s = http_json(BASE + "/system_stats", timeout=5)
            free = s["devices"][0]["vram_free"]
            used = s["devices"][0]["vram_total"] - free
            peak = used if peak is None else max(peak, used)
        except Exception:
            pass
        time.sleep(0.4)
    out["peak_used"] = peak


def build_h3(prompt, w, h, seed, prefix, steps=6, gguf=False):
    if gguf:
        unet = {"class_type": "UnetLoaderGGUF",
                "inputs": {"unet_name": "minimax_h3_image_pruned-Q3_K_M.gguf"}}
    else:
        unet = {"class_type": "UNETLoader",
                "inputs": {"unet_name": "minimax_h3_image_pruned_w4a8.safetensors",
                           "weight_dtype": "default"}}
    return {
        "1": unet,
        "2": {"class_type": "CLIPLoader",
              "inputs": {"clip_name": "qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors",
                         "type": "minimax", "device": "cpu"}},
        "3": {"class_type": "VAELoader",
              "inputs": {"vae_name": "minimax_h3_image_vae_fp16.safetensors"}},
        "4": {"class_type": "MiniMaxH3ImageConditioning",
              "inputs": {"clip": ["2", 0], "vae": ["3", 0], "prompt": prompt,
                         "width": w, "height": h}},
        "5": {"class_type": "ConditioningZeroOut",
              "inputs": {"conditioning": ["4", 0]}},
        "6": {"class_type": "KSampler",
              "inputs": {"model": ["1", 0], "positive": ["4", 0], "negative": ["5", 0],
                         "latent_image": ["4", 1], "seed": seed, "steps": steps, "cfg": 1.0,
                         "sampler_name": "euler", "scheduler": "simple", "denoise": 1.0}},
        "7": {"class_type": "VAEDecode",
              "inputs": {"samples": ["6", 0], "vae": ["3", 0]}},
        "8": {"class_type": "SaveImage",
              "inputs": {"images": ["7", 0], "filename_prefix": prefix}},
    }


def build_krea2(prompt, w, h, seed, prefix):
    """手工重建 PornMaster_Krea2V4_T2I_INT8_1Pass 的单程 8 步链路（原图双程节点为 bypass）。"""
    return {
        "1": {"class_type": "UNETLoader",
              "inputs": {"unet_name": "krea2\\Pornmaster_krea2_Turbo_int8_convrot_v4.safetensors",
                         "weight_dtype": "default"}},
        "2": {"class_type": "CLIPLoader",
              "inputs": {"clip_name": "krea2\\qwen3vl_4b_fp8_scaled.safetensors",
                         "type": "krea2", "device": "default"}},
        "3": {"class_type": "VAELoader",
              "inputs": {"vae_name": "krea2\\qwen_image_vae.safetensors"}},
        "4": {"class_type": "CLIPTextEncode",
              "inputs": {"clip": ["2", 0], "text": prompt}},
        "5": {"class_type": "ConditioningZeroOut",
              "inputs": {"conditioning": ["4", 0]}},
        "6": {"class_type": "EmptyLatentImage",
              "inputs": {"width": w, "height": h, "batch_size": 1}},
        "7": {"class_type": "KSamplerAdvanced",
              "inputs": {"model": ["1", 0], "positive": ["4", 0], "negative": ["5", 0],
                         "latent_image": ["6", 0], "add_noise": "enable", "noise_seed": seed,
                         "steps": 8, "cfg": 1.0, "sampler_name": "euler", "scheduler": "simple",
                         "start_at_step": 0, "end_at_step": 8,
                         "return_with_leftover_noise": "disable"}},
        "8": {"class_type": "VAEDecode",
              "inputs": {"samples": ["7", 0], "vae": ["3", 0]}},
        "9": {"class_type": "SaveImage",
              "inputs": {"images": ["8", 0], "filename_prefix": prefix}},
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("case", choices=["h3", "krea2"])
    ap.add_argument("--prompt", required=True)
    ap.add_argument("--w", type=int, required=True)
    ap.add_argument("--h", type=int, required=True)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--steps", type=int, default=0)
    ap.add_argument("--prefix", default="AB_H3")
    ap.add_argument("--gguf", action="store_true", help="用 GGUF Q3_K_M 代替 w4a8")
    args = ap.parse_args()

    if args.case == "h3":
        api = build_h3(args.prompt, args.w, args.h, args.seed, args.prefix,
                       steps=args.steps or 6, gguf=args.gguf)
    else:
        api = build_krea2(args.prompt, args.w, args.h, args.seed, args.prefix)

    stop = threading.Event()
    probe = {}
    th = threading.Thread(target=vram_probe, args=(stop, probe), daemon=True)
    th.start()

    t0 = time.time()
    resp = http_json(BASE + "/prompt", {"prompt": api, "client_id": str(uuid.uuid4())})
    pid = resp.get("prompt_id")
    if not pid:
        stop.set()
        print(json.dumps({"error": "submit failed", "resp": resp}, ensure_ascii=False))
        return 1

    hist = None
    while time.time() - t0 < 1800:
        try:
            h = http_json(f"{BASE}/history/{pid}")
            if pid in h:
                hist = h[pid]
                break
        except Exception:
            pass
        time.sleep(1.0)
    elapsed = time.time() - t0
    stop.set()
    th.join(timeout=3)

    if hist is None:
        print(json.dumps({"error": "timeout", "prompt_id": pid, "elapsed": elapsed}, ensure_ascii=False))
        return 2

    status = hist.get("status", {})
    images = []
    for node_out in (hist.get("outputs") or {}).values():
        for img in node_out.get("images", []) or []:
            images.append(img)
    result = {
        "case": args.case,
        "prompt_id": pid,
        "elapsed_s": round(elapsed, 1),
        "peak_vram_gib": round((probe.get("peak_used") or 0) / 1024 ** 3, 2),
        "status": status.get("status_str"),
        "images": images,
        "messages": [m for m in status.get("messages", []) if m[0] in ("execution_error", "execution_interrupted")],
    }
    print(json.dumps(result, ensure_ascii=False))
    return 0 if status.get("status_str") == "success" else 3


if __name__ == "__main__":
    sys.exit(main())
