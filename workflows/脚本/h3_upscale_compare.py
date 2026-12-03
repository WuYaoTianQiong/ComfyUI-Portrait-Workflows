#!/usr/bin/env python
"""SeedVR2 视频超分对照：把 H3 高效版出的低清帧超到目标分辨率。

用途：回答"低清直出再超分"是否优于"高清直出"。
输入帧目录由 --frames 指定，输出 WebP 动图。

用法：
  python 脚本/h3_upscale_compare.py --frames F:/ComfyUI_Migration/input/h3_15s_frames --target 1152 --prefix H3T_15s_up2x
"""
import argparse
import json
import sys
import time
import uuid
import urllib.request

SERVER = "http://127.0.0.1:8188"


def post(path, payload):
    req = urllib.request.Request(SERVER + path, data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(req, timeout=30).read())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--frames", required=True)
    ap.add_argument("--target", type=int, default=1152, help="目标短边分辨率")
    ap.add_argument("--prefix", default="H3T_upscale")
    ap.add_argument("--batch", type=int, default=5)
    ap.add_argument("--fps", type=float, default=24.0)
    args = ap.parse_args()

    api = {
        "1": {"class_type": "LoadImagesFromFolderKJ", "inputs": {
            "folder": args.frames, "width": -1, "height": -1, "keep_aspect_ratio": "crop",
            "image_load_cap": 0, "start_index": 0, "include_subfolders": False}},
        "2": {"class_type": "SeedVR2LoadDiTModel", "inputs": {
            "model": "seedvr2_ema_7b_fp8_e4m3fn_mixed_block35_fp16.safetensors",
            "device": "cuda:0", "blocks_to_swap": 36, "swap_io_components": True,
            "offload_device": "cpu", "cache_model": True, "attention_mode": "sageattn_2"}},
        "3": {"class_type": "SeedVR2LoadVAEModel", "inputs": {
            "model": "ema_vae_fp16.safetensors", "device": "cuda:0",
            "encode_tiled": True, "encode_tile_size": 512, "encode_tile_overlap": 64,
            "decode_tiled": True, "decode_tile_size": 512, "decode_tile_overlap": 64,
            "tile_debug": "false", "offload_device": "cpu", "cache_model": False}},
        "4": {"class_type": "SeedVR2VideoUpscaler", "inputs": {
            "image": ["1", 0], "dit": ["2", 0], "vae": ["3", 0], "seed": 42,
            "resolution": args.target, "max_resolution": 2048, "batch_size": args.batch,
            "uniform_batch_size": False, "color_correction": "lab", "temporal_overlap": 2,
            "prepend_frames": 0, "input_noise_scale": 0.0, "latent_noise_scale": 0.0,
            "offload_device": "cpu", "enable_debug": False}},
        "5": {"class_type": "SaveAnimatedWEBP", "inputs": {
            "images": ["4", 0], "filename_prefix": args.prefix, "fps": args.fps,
            "lossless": False, "quality": 92, "method": "slowest"}},
    }

    t = time.time()
    try:
        r = post("/prompt", {"prompt": api, "client_id": str(uuid.uuid4())})
    except Exception as e:
        print("SUBMIT FAILED", repr(e))
        return 2
    pid = r.get("prompt_id")
    if not pid:
        print("SUBMIT ERROR", json.dumps(r, ensure_ascii=False)[:800])
        return 2
    print("submitted", pid, "target", args.target, "frames dir", args.frames, flush=True)

    while time.time() - t < 5400:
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
                print("ERROR", json.dumps(errs, ensure_ascii=False)[:1500])
                return 1
            print("outputs", json.dumps(h[pid]["outputs"], ensure_ascii=False)[:400])
            return 0
        time.sleep(10)
    print("TIMEOUT")
    return 3


if __name__ == "__main__":
    sys.exit(main())
