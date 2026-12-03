"""GIF B 路线的第二步：把关键帧目录用 RIFE 插帧并导出动图。

前置：
- 关键帧放在 F:\\ComfyUI_Migration\\input\\gif_seq\\（文件名按播放顺序排序）
- ComfyUI-Frame-Interpolation 已装、rife49.pth 在 ckpts/rife/

用法：
    python 脚本/gif_rife_interpolate.py [帧目录名] [倍率] [输出前缀]
默认：gif_seq 4 GIF_B_RIFE

输出：output/<前缀>_00001_.webp，再用 Pillow 转同名 .gif
"""
import json
import os
import sys
import time
import urllib.request
import uuid

BASE = "http://127.0.0.1:8188"
INPUT_DIR = r"F:\ComfyUI_Migration\input"
OUTPUT_DIR = r"F:\ComfyUI_Migration\output"


def post(url, payload, timeout=30):
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read() or b"{}")


def main():
    folder = sys.argv[1] if len(sys.argv) > 1 else "gif_seq"
    multiplier = int(sys.argv[2]) if len(sys.argv) > 2 else 4
    prefix = sys.argv[3] if len(sys.argv) > 3 else "GIF_B_RIFE"
    src = os.path.join(INPUT_DIR, folder)
    if not os.path.isdir(src):
        raise SystemExit(f"帧目录不存在：{src}")

    api = {
        "1": {"class_type": "LoadImagesFromFolderKJ",
              "inputs": {"folder": src, "width": -1, "height": -1,
                         "keep_aspect_ratio": "crop", "image_load_cap": 0,
                         "start_index": 0, "include_subfolders": False}},
        "2": {"class_type": "RIFE VFI",
              "inputs": {"ckpt_name": "rife49.pth", "frames": ["1", 0],
                         "clear_cache_after_n_frames": 3, "multiplier": multiplier,
                         "fast_mode": True, "ensemble": True, "scale_factor": 1.0,
                         "dtype": "float16", "torch_compile": False, "batch_size": 1}},
        "3": {"class_type": "SaveAnimatedWEBP",
              "inputs": {"images": ["2", 0], "filename_prefix": prefix,
                         "fps": 12.0, "lossless": False, "quality": 82, "method": "fastest"}},
    }

    t0 = time.time()
    resp = post(BASE + "/prompt", {"prompt": api, "client_id": str(uuid.uuid4())})
    pid = resp.get("prompt_id")
    if not pid:
        raise SystemExit(f"提交失败：{resp}")
    webp = None
    while time.time() - t0 < 900:
        hist = json.loads(urllib.request.urlopen(f"{BASE}/history/{pid}", timeout=15).read())
        if pid in hist:
            st = hist[pid]["status"]
            print("status:", st.get("status_str"), "elapsed:", round(time.time() - t0, 1), "s")
            if st.get("status_str") != "success":
                print(json.dumps([m for m in st.get("messages", []) if m[0] == "execution_error"], ensure_ascii=False)[:1200])
                return 1
            for o in hist[pid]["outputs"].values():
                for img in o.get("images", []):
                    webp = os.path.join(OUTPUT_DIR, img["filename"])
            break
        time.sleep(2)

    if not webp:
        raise SystemExit("没有输出动图")

    from PIL import Image

    anim = Image.open(webp)
    frames = []
    for i in range(anim.n_frames):
        anim.seek(i)
        frames.append(anim.convert("RGB").copy())
    gif_path = os.path.splitext(webp)[0] + ".gif"
    frames[0].save(gif_path, save_all=True, append_images=frames[1:],
                   duration=83, loop=0, optimize=True)
    print("WebP:", webp)
    print("GIF :", gif_path)
    print("帧数:", len(frames))
    return 0


if __name__ == "__main__":
    sys.exit(main())
