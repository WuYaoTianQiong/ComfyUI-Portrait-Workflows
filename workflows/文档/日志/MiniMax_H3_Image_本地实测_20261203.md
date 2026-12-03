# MiniMax H3-Image 本地实测（2026-12-03）

> 目的：验证 11-11/11-12「12G 不可行」的旧结论是否仍成立，并与现役主力 `PornMaster Krea2 V4 int8` 做同参对照。
> 复现脚本：`脚本/h3_ab_run.py`（提交 + 计时 + 显存采样）、`脚本/_ab_metrics.py`（锐度/裁切）。
> 输出图前缀：`AB_H3_*` / `AB_KREA2_*`，均在 `F:\ComfyUI_Migration\output\`。

## 一、环境与权重

| 项 | 值 |
|---|---|
| GPU / 内存 | RTX 5070 12 GB（12.79 GB）/ 32 GB |
| ComfyUI | 0.45.2（模板包 0.11.106，torch 2.9.0+cu130） |
| DiT | `minimax_h3_image_pruned_w4a8.safetensors`，12,549,794,530 B（11.69 GiB），SHA256 `517cc19b…381dbb` ✅ |
| 文本编码器 | `qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors` 15.69 GB（**本机已有**，原为 H3 视频下载） |
| VAE | `minimax_h3_image_vae_fp16.safetensors` 1,168,505,312 B，SHA256 `d80e9c2e…8721af` ✅ |
| 采样 | 6 步 / CFG 1 / euler / simple；负向 `ConditioningZeroOut` |
| 关键设置 | `CLIPLoader(type=minimax, device=cpu)` —— **TE 必须放 CPU**，否则与 DiT 抢显存 |

> 模板原值（勿猜）：DiT 用 `UNETLoader`，不是 `UnetLoaderGGUF`。

## 二、实测结果

同提示词（写实人像，85mm 半身，落地窗侧逆光）、同 seed 42、同尺寸 1152×2048（2.36 MP）：

| 场景 | H3-Image w4a8 | PornMaster Krea2 V4 int8 |
|---|---|---|
| 冷启（含首次加载） | **232.8 s** | 45.0 s |
| 热态采样（换 seed） | **10.2 s** / 峰值 11.34 GB | **33.6 s** / 峰值 11.34 GB |
| 全图锐度（拉普拉斯方差） | **204.4** | 54.8 |
| 人脸区裁切锐度 | 374.6 | 115.5 |

原生 4 MP 档（1536×2688，4.13 MP，纯采样、无编码）：

| 模型 | 耗时 | 每 MP 耗时 | 备注 |
|---|---|---|---|
| H3-Image w4a8 | **164.3 s** | 39.7 s/MP | 相对 2.36 MP 劣化 **9 倍**，构图更紧、背景出现一块过曝白斑 |
| Krea2 V4 int8 | 50.6 s | 12.3 s/MP | 线性放大，画面干净 |

中文排版（1584×1584，2.51 MP，同 seed 42）：

| 模型 | 耗时 | 结果 |
|---|---|---|
| H3-Image | 首跑 160.8 s / 采样 10.2 s | 主标题「青山石村」+ 副标题「山水之间·人间烟火」**全对**，宋体层级正确 |
| Krea2 V4 int8 | 36.2 s | 主标题对，副标题写成「山水之**面**·人**闯**烟**水**」→ **3 处错字** |

## 三、结论

1. **旧结论已失效，但只对一半**：12G 能跑（w4a8 / GGUF Q3 都能进），但 **w4a8 只适合 ≤2.4 MP**。超过约 2.4 MP 后权重占满显存，激活溢出，每 MP 成本从 4.3 s 跳到 39.7 s（9 倍劣化）。**换 GGUF Q3 后 4MP 是 32.7 s，「原生 4MP」在本机成立（见第四节）。**
2. **真正的速度优势在 2.4 MP 以内**：同尺寸下 H3 10.2 s vs Krea2 33.6 s（3.3×）。Krea2 V4 int8 权重 13.16 GiB 本身也在溢出，所以被拉慢。
3. **最大隐性成本是文本编码**：32B TE 走 CPU，**每换一个新提示词约 +150 s**；同提示词换 seed 则为 0（ComfyUI 执行缓存命中）。批量跑 200 条提示词 = 约 8 小时纯编码，**不适合批量**。
4. **画质取向不同，不是简单更强**：H3 皮肤毛孔、雀斑、发丝更实，观感更接近真照片；Krea2 更平滑、更"精修"。人像成片选谁取决于要不要这种"未修图感"。
5. **中文排版 H3 明确更准**（全对 vs 3 处错字），与官方定位一致。

## 四、GGUF 路线（2026-12-03 晚：已打通）

- 权重：`Hearthscale/MiniMax-H3-Image-GGUF` 的 `minimax_h3_image_pruned-Q3_K_M.gguf`（8,768,254,560 B，SHA256 `17eda720…` ✅），落在 `models/diffusion_models/`。
- **两道坎 + 两个补丁**（都在 `custom_nodes/ComfyUI-GGUF/`，不在本仓库）：
  1. `loader.py` 的 `gguf_sd_loader`：`IMG_ARCH_LIST` 无 minimax、`detect_arch` 抛 `Unknown model architecture` → 在 except 里按权重键（`video_patch_proj` + `condition_proj`）放行。备份 `loader.py.bak_20261203`。
  2. `nodes.py` 的 `load_unet`：GGUF 转换时没带 `config` 元数据 → `MiniMaxH3ImageModel.__init__() missing 1 required positional argument: 'pdd_sigmas'`。解法是读同名旁挂 `<gguf>.config.json`（内容直接取自官方 w4a8 safetensors 头部的 `__metadata__.config`，含 `pdd_steps` 与 7 个 `pdd_sigmas`）。
- **实测结果（1536×2688 / 4.13MP）**：

| 档位 | 纯采样耗时 | 每 MP | 峰值显存 | 画面 |
|---|---|---|---|---|
| w4a8 | 164.3 s | 39.7 s | 11.55 GB | 背景有过曝白块 |
| **GGUF Q3_K_M** | **32.7 s** | 7.9 s | **10.81 GB** | 干净，窗光正常 |
| Krea2 V4 int8（同尺寸） | 50.6 s | 12.3 s | 11.34 GB | 干净 |

- 冷启 261.3 s（8.8G 权重首次读盘 + CPU 编码），同一进程内换种子即回到 32.7 s。
- 结论修正：**「12G 跑不了原生 4MP」只对 w4a8 成立**。GGUF Q3 是当前本机 4MP 文生图最快的一条，比「Krea2 出 2.4MP 再走 SeedVR2 超分」（50.6 + 约 44 s）还快一半。
- 副作用：**升级 ComfyUI-GGUF 会覆盖补丁**，届时报 `Unknown model architecture` 或 `missing pdd_sigmas`，按上面两条重打即可。

## 五、用法建议（若接入）

- 场景：**单张过稿**（人像真实感）、**带中文字的图**（海报/封面/信息图）、**一次成 4MP**。
- 参数：GGUF Q3 + 6 步 CFG1 euler simple，画幅 32 的倍数、≥1MP；4.0MiP 9:16 → 1536×2720 实测正常。
- 不要用于：批量提示词扫图（新提示词编码税 150 s/条）。
- 出图必查：宽画幅多人可能多长腿（社区约一半概率）、小尺寸人脸会被重画。
