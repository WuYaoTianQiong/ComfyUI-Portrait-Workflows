"""B 路线：用 Qwen21 + VNCCS 生成同一人物的多姿势关键帧。

用法：python 脚本/gif_pose_frames.py front diag high low side
输出：F:\\ComfyUI_Migration\\output\\gif_frames\\
"""
import json
import os
import sys
import time
import urllib.request
import uuid

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WF = os.path.join(REPO, "图库专用工作流", "图库专用_Qwen21+VNCCS_三图_25步_单人.api.json")
OUT_DIR = r"F:\ComfyUI_Migration\output\gif_frames"
BASE = "http://127.0.0.1:8188"

PROMPT = (
    "写实摄影，全身人像。严格参考第一张姿势图的身体姿态、四肢位置与镜头角度，"
    "保留第二张图的人物面部与发型，保留第三张图的服装（米白色针织上衣、浅蓝色牛仔裤、白色运动鞋）。"
    "人物为同一位 25 岁中国女性，黑色长直发，浅灰色摄影棚背景，柔和正面光，真实皮肤质感，"
    "全身完整入镜，不要裁切手脚，不要改变服装和脸。"
)


def post(url, payload, timeout=30):
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read() or b"{}")


def main():
    poses = sys.argv[1:] or ["front"]
    os.makedirs(OUT_DIR, exist_ok=True)
    api = json.load(open(WF, encoding="utf-8"))
    api["8"]["inputs"]["prompt"] = PROMPT
    api["8"]["inputs"]["negative_prompt"] = "变形的手，多余的手指，缺腿，多腿，崩脸，文字，水印"
    api["8"]["inputs"]["resolution"] = 768
    api["2"]["inputs"]["image"] = "gif_portrait_ref.png"
    api["3"]["inputs"]["image"] = "gif_costume_ref.png"
    api["9"]["inputs"]["steps"] = 20
    api["9"]["inputs"]["cfg"] = 2.0

    for idx, pose in enumerate(poses):
        src = f"pose_{pose}.png"
        if not os.path.isfile(os.path.join(r"F:\ComfyUI_Migration\input", src)):
            print("缺少姿势图：", src)
            continue
        api["1"]["inputs"]["image"] = src
        api["9"]["inputs"]["seed"] = 77123 + idx
        api["11"]["inputs"]["filename_prefix"] = f"gif_frames/P{idx:02d}_{pose}"
        t0 = time.time()
        resp = post(BASE + "/prompt", {"prompt": api, "client_id": str(uuid.uuid4())})
        pid = resp.get("prompt_id")
        if not pid:
            print("提交失败", resp)
            continue
        while time.time() - t0 < 900:
            hist = json.loads(urllib.request.urlopen(f"{BASE}/history/{pid}", timeout=15).read())
            if pid in hist:
                st = hist[pid]["status"]
                imgs = [i["filename"] for o in hist[pid]["outputs"].values() for i in o.get("images", [])]
                print(pose, st.get("status_str"), round(time.time() - t0, 1), "s", imgs, flush=True)
                if st.get("status_str") != "success":
                    print(json.dumps([m for m in st.get("messages", []) if m[0] == "execution_error"], ensure_ascii=False)[:600])
                break
            time.sleep(2)


if __name__ == "__main__":
    main()
