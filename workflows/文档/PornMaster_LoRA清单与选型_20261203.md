# PornMaster（iamddtla）LoRA 全清单与选型

> 检索日期：**2026-12-03（v2 全量重扫）** · 初版 2026-11-23
> 数据来源：Civitai API 全量翻页（`username=iamddtla`，cursor 分页）——
> **LORA 118 个 + LoCon 88 个 = 206 个仍在线模型**，逐个抓了描述、权重区间、触发词、下载量。
> 机器可读版：同目录 `PornMaster_LoRA全量_20261203.csv`（206 行）。
> 用途：`通用工作流/PornMaster_Krea2V4_T2I_INT8_1Pass.json` 的选配参考。
> 权重区间/触发词均抄自作者原文，**未逐个实测**；下载量当"别人踩坑数"看。

**v2 相对 v1 的增量**：① 补到 206 个全量（v1 只统计了 Krea2+Moss 63 个）；② Moss 系补到 24 个——11-23 之后新增 Tied Tits / Insertion / inverted nipples / de-SFT 四条，另有 Urethral 出了 V2；③ 新增 ZImage、Flux.2 Klein、MMH3、Wan、Qwen 五条产品线与 109 个老时代 LoCon 的概览；④ 修正了"CFG=1 下负权重还能不能用"这一条（见 §7）。

---

## 0. 全量盘点：他到底给了多少

| 家族 | 数量 | 底座 | 本机现状（2026-12-03 实测清单） |
|---|---:|---|---|
| **Krea 2 系** | **42** | Krea 2 / Krea 2 Turbo | ✅ 主力 T2I 走的就是它，即插即用 |
| **MOSS 系** | **24** | MOSS-Image 5B | ✅ 已有 `MossMixV6_T2I/Edit` 工作流（Moody-Moss-Mix-V6 + qwen3.5_9b + flux2-vae） |
| ZImageTurbo 系 | 12 | Z-Image Turbo | 🟡 模型齐（`z_image_turbo_bf16` + moody zib/zit 系），但 `通用工作流/` 里没有 ZIT 专用档，得从历史档改 |
| Flux.2 Klein 系 | 9 | Flux.2 Klein 9B(-base) | ✅ 已有 `Flux3Klein_T2I`、`PornMaster_Flux2Klein9B_Edit` |
| MiniMax H3 系 | 5 | MiniMax H3（视频 I2V） | ✅ 已有 `MiniMax_H3_I2V/T2V`（fl2va + qwen3vl_32b） |
| Qwen 2.1 系 | 3 | Qwen-Image 2.1 | ✅ 已有 `Qwen21_T2I` |
| Wan 2.2 系 | 2 | Wan 2.2 I2V-A14B（视频） | 🟡 有 14B/5B 模型，无专用工作流档 |
| **老时代（SD1.5/SDXL/Illustrious/Pony）** | **109** | 多底座混训 LoCon | 🟡 检查点都在（NoobAI-XL / Juggernaut / Realistic_Vision），其中 38 个标了 Illustrious/Pony |
| **合计在线** | **206** | | |

> 换句话说：**206 个里除 ZImage 那 12 个要自己搭档，其余底座本机都有现成工作流或模型**。真正的问题不是"能不能跑"，而是"值不值得为它换底座"——见 §8 的逐底座匹配表。

> 计数口径：按 `baseModel` 归类。`Moss Sharp Background Slider`（3043803）名字属 Moss 但底座标 `Krea 2`，算在 Krea2 的 42 里；`Krea2 Tied Tits`（3062531）底座标 `Krea 2 Turbo`，也算 Krea2。

> ⚠️ 归档站（civitaiarchive.com）他的用户页显示 **645 个模型 / 2.5M 下载**，而 Civitai API 只返回 206 个。
> 差额基本全是**已从 Civitai 下架/删除的**——其中最显眼的是整批"日本 AV 女优 / 福利姬 / 私拍模特"角色 LoCon（松本一香、河北彩花、仓本菫、筱田优、Pacific Girls 系列…）。
> 这些在 civitaiarchive 上还能看到封面和名字，但 **API 拿不到描述、Civitai 上也下不了**。要做真人脸一致性，得另找在线角色 LoRA。

各家族的功能定位一句话：

- **Krea 2 系**＝滑块工具箱（画质/光线/景别/身体/题材），当前主力。
- **MOSS 系**＝同一套工具在 MOSS-Image 上的复刻，**多了 Arm Anatomy（修手）和 de-SFT（去 SFT 味）** 两个 Krea2 没有的东西。
- **ZImage / Flux2 / Qwen / MMH3 / Wan**＝换底座时的平行货架，同一功能各来一份，互不通用。
- **老 109 个**＝SD1.5 时代的"具体题材/具体摄影风格"LoCon（双插、POV、颜射、胶片、外流裸照、东京热……），单点极强但底座已淘汰。

---

## 1. 先分清两个家族（最容易踩的坑）

| | **Krea 2 系** | **MOSS 系** |
|---|---|---|
| 底座 | Krea 2（本机 `krea2\Pornmaster_krea2_Turbo_int8_convrot_v4`） | MOSS-Image 5B（`PornMaster_Moss_*_int8_convrot`） |
| 文本编码器 | `qwen3vl_4b_fp8_scaled` | `qwen3.5_9b_int8_convrot`（或 bf16） |
| VAE | `qwen_image_vae` | `flux2-vae` |
| 能否混用 | **不能**，架构/维度不同，加载后 size mismatch 或完全无效果 | 不能 |

判断归属：看 Civitai 的 `baseModel` 字段 + 描述首行（Krea2 写「色情大師-Krea2」，Moss 写「色情大師 Moss」）。

### 关于你贴的那一个（id 3043803 `Moss Sharp Background Slider`）

- 描述与命名都属于 **Moss 系**（"負面權重時背景變銳利"，权重 **-10 ~ +3**，无触发词，766KB）。
- 但 Civitai 的 `baseModel` 标的是 **Krea 2** —— 全库 206 个里只有它一个这么标。
- **判定方法**：丢进 `models/loras/krea2/`，现有工作流 + 权重 **-3** 跑同 seed 对比。有可辨的背景锐化 = 确实是 Krea2 版（作者标错名）；毫无变化或报维度错误 = 需要 Moss 环境。
- 功能与 `Krea2 Detail Background Slider`（2909007）+ `Low Resolution Slider`（2760079）重叠，**优先级不高**（下载 16，全库最低档）。

---

## 2. Krea 2 系（42 个）· 按功能分组

### A. 画质与质感 —— 写实人像的地基

| 名称 | id | 权重 | 触发词 | 下载 | 说明 |
|---|---|---|---|---|---|
| Realism slider | 2742129 | 描述未给，常规 ±1~2 | 无 | 13.4k | **最该先装**。还原写实角色 LoRA 的脸，也能把动漫角色转写实 |
| Detail Slider（V2） | 2736613 | +8 ~ -6 | 无 | 8.4k | 加细节；**负权重偏动漫**，正权重偏写实 |
| Low Resolution Slider | 2760079 | 常见 ±4~6（长提示词需更高） | 手机随手拍 / 64K 两条 | 11.3k | **写实摄影感关键**。正权重降质感，负权重拉满高清 |
| Sharpen portrait slider | 2739574 | -2 ~ +2 | 无 | 3.6k | 全图锐化（作者本想只锐化背景，配置出错变全图，觉得有用就发了） |
| Skin Texture Slider | 2784871 | +0.5 ~ +2 | `Detailed skin texture` | 252 | 皮肤纹理；**别超 +2**，会糊成颗粒板 |
| Skin Tone Slider | 2780499 | +15 / -10 | 无 | 4.5k | 苍白↔晒黑（做不了黑人肤色）；超 ±10 会整体改光 |
| Light Slider | 2781150 | -6.5 ~ +9 | 无 | 4.2k | 明暗；出界大幅改构图 |
| AnimeToReal | 2994998 | 0.8~1.5 | `transform the image to realistic photograph.` | 2.6k | 二次元转写实；也可与 Anything2Real 角色 LoRA 叠 |
| Zimage Style | 2906144 | 0.8~1.5 | `a chinese woman zimage` | 79 | 固定一个 20 岁中国虚拟女脸，360° 素材，角色一致性用 |

### B. 面孔 / 种族 / 年龄

| 名称 | id | 权重 | 下载 | 说明 |
|---|---|---|---|---|
| Age Slider | 2772293 | -9 ~ +9 | 17.5k | 年龄；增强老人味可加"皮膚有許多皺紋"。全 Krea2 系下载第一 |
| Asian slider（V2） | 2756475 | +10 ~ -10 | 6.3k | 东亚化↔去东亚化；V2 削弱了对姿势/背景/皮肤的影响 |
| Differential Face To Same Face | 2929896 | +25 ~ -20 | 119 | 多人同框：正=脸拉开差异（分别写年龄/国别更准），负=同一张脸 |
| Asian Beauty | 2883677 | 0.8~1.5 | 63 | 另一个固定虚拟东亚美女角色 |

### C. 构图 / 镜头

| 名称 | id | 权重 | 触发词 | 下载 | 说明 |
|---|---|---|---|---|---|
| Shot Size Slider | 2785002 | +15 ~ -15 | 广角 / 特写两条 | 6.3k | 纯靠权重调景别，不改宽高比 |
| Peephole Slider | 2789955 | +1 ~ +30 | `Filmed through a large, black peephole.` | 2.6k | 猫眼视角；中英触发词效果不同 |
| Miniature to Giant | 2918790 | +30 ~ -35 | `miniature` / `giant` | 149 | 微缩/巨人；正向高权重会芭比化，需搭写实滑块 |
| Surrounded by multiple people | 2817973 | +5 ~ +25 | 三条（male/female/people） | 58 | 被多人包围；写上人数更准 |

### D. 氛围 / 场景

| 名称 | id | 权重 | 触发词 | 下载 | 说明 |
|---|---|---|---|---|---|
| Flash Photography Slider | 2869506 | +5 ~ +10 | `A photo taken in the style of flash photography.` | 253 | 闪光灯直打、私房/夜拍感；长提示词要加权重 |
| Movie Stills Slider | 2877795 | +5 ~ +18 | `A still from a movie, featuring film grain; a movie still.` | 143 | 电影颗粒；权重越高肤色越暗，建议配 Skin Tone |
| Messy room Slider | 2835864 | +3 ~ +15 | `messy, Dirty, filthy.` | 166 | 凌乱/脏污环境 |
| Detail Background Slider | 2909007 | 正/负可调 | 正向 `Detailed background, Clear background.` / 负向 `Blurred background, depth of field` | 200 | 背景清晰↔虚化；和 LowRes 一起用更利落 |

### E. 身体控制

| 名称 | id | 权重 | 下载 | 说明 |
|---|---|---|---|---|
| Breasts Slider | 2775639 | +15 ~ -10（上限 +20） | 8.1k | 超 ±10 会改脸；本身不生成乳房，需 NSFW 检查点 |
| Flat chest & Innie pussy | 2769967 | 0.8~1.5 | 10.7k | 平胸/内陷，兼可做骆驼趾 |
| Waist Slider | 2916112 | +20 ~ -20（最高 +50） | 146 | 细腰↔粗腰 |
| Height Slider | 2942383 | +20 ~ -25 | 136 | 矮↔高；不写触发词几乎无效 |
| Stomach Bulge | 2853469 | +1 ~ +2.5 | 49 | 腹凸 |

### F. NSFW 行为 / 小众（多数依赖原版官方模型 + Refusal-Reduction LoRA）

| 名称 | id | 权重 | 下载 |
|---|---|---|---|
| Uncensored | 2768638 | — | 10.8k |
| Cum Slider | 2989239 | +20 ~ 负 | 3.3k |
| Cum（单体） | 2977495 | ≤ +2 | 144 |
| Insertion | 2825924 | 0.8 ~ 1.5 | 322 |
| Double Anal | 2803216 | +0.8 ~ +2 | 70 |
| Speculum | 2785705 | 0.9 ~ 1 | 77 |
| Urethral Opening | 2999629 | — | 57 |
| Rear-view female genitalia helper | 2981566 | 1（原版模型） | 87 |
| Tentacle / Tentacle Slider | 2991597 / 2992855 | ≤ +15 | 37 / 24 |
| Used Condom | 2819656 | 0.8 ~ 1 | 158 |
| Projecting Breast Milk | 2830953 | 0.8 ~ 1.5 | 127 |
| Transforms into water | 2824942 | -1 ~ -6 | 137 |
| Hitachi Magic Wand | 2903768 | 0.8 ~ 1.5 | 20 |
| **Tied Tits（新，11-23）** | 3062531 | 0.7 ~ 1.5 | 4 |

> Tied Tits 的底座标的是 **Krea 2 Turbo**，但描述写的是 Moss。同 Sharp Background，属于**标错可疑**的一类；先用 Krea2 试权重 1.0，无效再归 MOSS。

---

## 3. MOSS 系（24 个）· 只列有独特价值的

本机已有 `MossMixV6_T2I/Edit` 工作流，所以 MOSS 系不是"用不上"，而是"要不要为修手单开一档"。它有几个 Krea2 系没有的东西：

| 名称 | id | 权重 | 触发词 | 下载 | 价值 |
|---|---|---|---|---|---|
| **Arm Anatomy Slider** | 3047008 | -6 ~ +（常规 **-1~-2**） | 无 | 47 | **修多余手臂/手**，负权重=只留两只手。Krea2 系**没有对应物**，是这堆里唯一值得为它单开环境的 |
| **de-SFT Slider** | 3016253 | ±1.5（SFT 底模正向别超 +0.5） | 无 | 299 | 在 SFT 底模上**减 SFT 味**往 Base 的"生"感走，反之加强。Krea2 系没有 |
| **Quality Slider** | 3051862 | -10 ~ +8 | 无 | 148 | 画质+构图美感双拉；会改脸型和构图 |
| **Sharp Background Slider** | 3043803 | **-10 ~ +3**（负=锐，正=糊） | 无 | 16 | 你贴的那个；待验证归属 |
| Realism Slider | 3010059 | -2 ~ +4.5 | 无 | 6.9k | MOSS 家最热（写实滑块） |
| Detail Slider | 3010274 | -6 ~ +8 | 无 | 5.5k | 细节增减 |
| Low Resolution Slider | 3009626 | -2 ~ +8 | 手机拍 / 64K | 317 | 与 Quality 搭配 |
| Cum Slider | 3020205 | ≤ +4 | `cum, semen` | 2.0k | 超 +4 强改构图 |
| Age / Asian / Breasts / Weight / Skin Texture / Skin Tone / Makeup / Flash / Shot Size / Overexposure / Miniature / Flat chest / Rear-view / Urethral(V2) | — | — | — | — | 与 Krea2 同名功能，未迁移前用不上 |
| **Insertion（新，11-25）** | 3064525 | 0.8 ~ 1.5 | 自然语言描述 | 47 | 物品插入 |
| **inverted nipples（新，11-27）** | 3066231 | 1 ~ 1.5 | `inverted nipples` / `她的乳頭是內陷的` | 3 | 内陷乳头 |
| **Tied Tits（新，11-22）** | 3061208 | 0.7 ~ 1 | `Her breasts were bound` | 7 | 绳缚；需自然语言描述绳法/颜色 |

> ⚠️ MOSS 的 **BASE 版与 SFT 版 LoRA 互不兼容**，且部分 LoRA（Flat chest、Rear-view）明确"只能在官方原版或我的 MOSS 检查站上用"。

---

## 4. 其他底座 · 一句话定位

| 家族 | 数量 | 内容 | 备注 |
|---|---:|---|---|
| **ZImageTurbo** | 12 | NSFW 修复、ahegao、69 口交、POV 口交、Bukkake、Squirt、Speculum、平胸、乳房滑块、Light 滑块、Quality 滑块、虚拟中国老婆 | 以"具体题材 LoRA"为主，滑块只有 3 个 |
| **Flux.2 Klein 9B** | 9 | Cum、flat chest、Innie、Speculum、anal gaping、Squirt、Asian Cosplay、Zimage Style、Anime2Real | 基于 base 训练，蒸馏版也能用 |
| **MiniMax H3** | 5 | 慢速电臀、Fast Motion 滑块、Breasts 滑块、POV/正面/侧面 勃起阴茎 I2V | 视频 I2V 专用，要配 `minimax_h3_fl2v_turbo_8step` |
| **Qwen 2.1** | 3 | Age / Breasts / Low Resolution 三个滑块 | 只有滑块，且 License 禁止转发/商用 |
| **Wan 2.2** | 2 | 颜射 bukkake、Slow Twerk | 视频 I2V |

结论：**除 ZImage 的少数题材 LoRA 外，这几条线对你没有"跨底座可借"的价值**——同一个功能 Krea2 系都有，换底座等于重做整条链路。

---

## 5. 老时代 109 个（SD1.5 / SDXL / Illustrious / Pony）

全是 LoCon，按底座混训（很多同时标 4 个底座）。分四类：

1. **具体题材/行为**（占大头）：双插/三插/群交、POV 口交/肛交/传教士/女牛仔、狗爬式、69、女同舔阴、自慰、BDSM 绳缚/束缚机、母乳、浣肠、窥阴器、高潮脸、颜射内射精液、淫水、腋毛、女体盛、怪物女孩…
2. **摄影/画风**：胶片摄影、宝丽来、闪光灯、外流裸照风格、东京热、JVID、立绘、Civitai Aesthetics、noob-cosplay、jirai kei（地雷系）、MoriiMee style…
3. **身材/癖好**：平胸、巨乳下垂、巨大乳头、年龄/体型差异、丑男老男胖男…
4. **增强工具**：`noobXL & Illustrious 增加细节`（21.4k）、`Pro-noobXL 皮肤纹理 4K`（24.7k）、`Better nude/semen/skin textures + age`（51k）——这三个下载最高，是当年 Illustrious 生态的"通用增强"。

**这 109 个在新的 Krea2 链路里一个都用不了**（架构不同）。唯一价值：题材命名可当**提示词词典**用——比如你想要"双插从侧面"，直接抄它的触发词组合。

> 注意：这批里**不含女优角色 LoCon**。松本一香/河北彩花那一批已从 Civitai 下架，只存在于 civitaiarchive。

---

## 6. 选配结论

### 第一梯队（今天就能塞进现有 Krea2 工作流，收益最直接）

1. **Realism slider**（2742129）——写实脸的底盘
2. **Skin Texture Slider**（2784871，+1.0~1.5 + 触发词）——4K 放大前的皮肤底料
3. **Sharpen portrait slider**（2739574，+1.0）——出图锐度
4. **Asian slider**（2756475，+1.5~2）——东亚面孔基准
5. **Shot Size Slider**（2785002，±3~5）——用权重调景别
6. **Light Slider**（2781150，±2~3）——打光方向感
7. **Low Resolution Slider**（2760079，负权重拉高清 / 正权重做手机随手拍）

### 第二梯队（按题材开，别常驻）

Flash Photography、Movie Stills、Detail Background、Messy room、Skin Tone、Age、Waist/Breasts/Height、Differential Face（多人同框不撞脸）、Tied Tits（新版）。

### 不建议

- **Uncensored（2768638）**：你跑的是 PornMaster 专用检查点，审核已解锁，装了只是多一个变量。
- **全部 F 类小众癖好 LoRA**：下载量几十、强依赖原版官方模型 + Refusal-Reduction LoRA，权重窗口窄，跟写实人像主线无关。
- **整个 MOSS 系（除非为修手）**：`Arm Anatomy Slider` 是唯一值得单开一档 MOSS 的理由，其余 23 个功能 Krea2 都有对应物。

### 组合配方

```
写实人像（日常）：Realism +1.2 ｜ Skin Texture +1.2 ｜ Sharpen +1.0
摄影叙事（场景）：LowRes -3 ~ -4 ｜ Flash/Movie +6 ｜ Detail Background +4 ｜ Shot Size ±3
```
**一次最多叠 3 个**，多叠会互相稀释且高权重必改脸。

---

## 7. 实操注意事项

1. **权重必须随提示词长度上调**。作者原话："提示詞寫得越長或是使用角色lora時，lora權重就必須增加。"中文长提示词动辄 200+ 字，滑块类基本要按区间上沿给。
2. **滑块 ≠ 开关**。先给 +1 看有没有反应，没反应直接跳到区间上沿试，不要一格一格摸。
3. **CFG=1 不等于滑块失效（v1 这里写错过，v2 修正）**：
   本工作流 `KSamplerAdvanced` 是 cfg 1 + `ConditioningZeroOut`，**负面提示词确实不生效**，但 **LoRA 的负权重是在 patch 层做减法，跟 CFG 无关，照样生效**。
   所以"想要虚化背景"不要写负面词，直接把 `Detail Background Slider` 给 **-4**；
   什么时候才需要负面提示词？——只有当某个概念必须靠提示词排除时（如作者 Uncensored 说明里的"排除 cum"），那要改用他的 **krea2 raw 工作流 + cfg 1.5**。
4. **高权重（>+10）建议配 Strip Layers 节点**（本机有），普通 LoRA Loader 在 ±15 以上会明显劣化。
5. **中文可用**。多数 LoRA 支持中文触发词，但中英结果有差别（Peephole 明确说明）。
6. **下载需登录 Civitai**：未登录调用下载 API 返回 `{"error":"Unauthorized"}`。`.env` 里已有 `CIVITAI_API_KEY`（`workflows/.env`），走 `civitai.red` 镜像更稳。
7. **MOSS 与 Krea2 的 LoRA 互相不认**；MOSS 的 Base 版与 SFT 版之间也不兼容。

---

## 8. 按本机已装模型匹配：谁挂谁、挂了干什么

> 前提：以下对照的是 `F:\ComfyUI_Migration\models` 的实际文件（2026-12-03 扫描）。

| 本机 UNET 文件 | 底座 | 可挂 LoRA | 定位 |
|---|---|---:|---|
| `krea2\pornmasterKrea2_v25Turbo_fp8`（/int4、`Pornmaster_krea2_Turbo_int8_convrot_v4`、`moodyKrea2MixUncensoredV8SE`） | Krea 2 | **42** | 主力，滑块全覆盖 |
| `Moody-Moss-Mix-V6_..._clean-int8_convrot`（/V4.1） | MOSS-Image | **24** | 唯一能修手；de-SFT 调"生"感 |
| `flux2\PornMaster_flux2_klein_9b_turbo_fp8_V4` | Flux.2 Klein 9B | 9 | 题材补丁（解剖/癖好） |
| `z_image_turbo_bf16`、`moodyRealMix_zitV6/V7`、`moodyWild_zibV4` | Z-Image / ZIB | 12 | 几乎全是题材，滑块只 3 个 |
| `qwen_image_2.1_int8_convrot`、`qwen_image_2512_fp8` | Qwen-Image 2.1 | 3 | 只有 3 个滑块 |
| `minimax_h3_fl2va_pruned_int8_convrot` | MiniMax H3 | 5 | 视频 I2V 专用 |
| `wan2.2_i2v_low_noise_14B_Q4_K_S`、`wan2.2_ti2v_5B` | Wan 2.2 | 2 | 视频 I2V |
| `NoobAI-XL-Vpred` / `Juggernaut-XL` / `Realistic_Vision_V5.1` | SDXL/IL/SD1.5 | 109（38 个标 Illustrious/Pony） | 老底座，只剩题材词典价值 |

### 8.1 Krea 2（42 个全能挂）· 实际只需要 5 个

| 功能位 | 挂哪个 | 起始权重 | 作用 |
|---|---|---|---|
| 写实底 | Realism slider | **+1.0 ~ +1.2** | 把脸往照片拉、去二次元味。全系最该常驻 |
| 锐度 | Sharpen portrait | **+1.0** | 全图锐化；配 fp8 单程，发丝/布料边缘立刻干净 |
| 皮肤 | Skin Texture | **+1.0 + 触发词** | 4K 放大前的"皮底"；超 +2 变颗粒板 |
| 照片感 | Low Resolution Slider | **-3**（负=更清晰） | 一键从"AI 图"变"拍摄图"，性价比最高的一条 |
| 景别 | Shot Size | **±3** | 不裁图不换宽高比，直接推拉镜头 |
| 备选 | Asian slider / Light / Detail Background / Flash / Age / Breasts / Waist | ±2 ~ ±5 | 见 §2 |

**别挂**：Uncensored（你的检查点已解锁）、F 类小众（权重窗口窄且抢风格）。

### 8.2 MOSS（MossMixV6）· 24 个全挂，两个是专属

| 挂哪个 | 权重 | 作用 | 备注 |
|---|---|---|---|
| **Arm Anatomy Slider** | **-1 ~ -2** | **修多余手臂/手指** | Krea2 系没有；这是单开一档 MOSS 的唯一硬理由 |
| **de-SFT Slider** | 先 ±0.5 | 减/增 SFT 味 | 你跑的是 Mix V6（合模），不是纯 Base/SFT，方向要先试 |
| Quality / Detail / Realism / LowRes | +4 / +3 / +2 / -3 | 画质、细节、写实、清晰度 | 与 Krea2 同名同义 |
| 其余同名滑块（Age/Breasts/Weight/Shot Size/Skin Tone/Makeup/Flash…） | 同 Krea2 | 同 Krea2 | 没有迁移理由 |

### 8.3 Flux.2 Klein 9B（9 个）· 开关型题材补丁

不是滑块，是"一个题材一条"：`Anime To Real`（二次元转写实，Klein/ZIT 通用）、`Asian Cosplay`、`Cum`、`flat chest`、`Innie Pussy`、`Speculum`、`anal gaping`、`Squirt Queen`、`Zimage Style`（**你已下载**，在 `loras\flux2\`）。
权重按作者给的 **0.8 ~ 1.5**；他是在 `Flux.2 Klein 9B-base` 上训的，你挂的是 turbo 合并版——作者说明 base 训的可用于蒸馏版，但要自己验一下是否掉细节。

### 8.4 Z-Image Turbo（12 个）· 9 题材 + 3 滑块

- **滑块 3 个**：Breast Slider（±2）、Light Slider（±2）、Quality Slider（ZIB -3~+2 / ZIT -4~+3）——只是 Krea2 同名功能的低配复刻。
- **题材 9 个**：`NSFW Z-image`（**0.9，修 ZIT 自身性器官错误 + 加姿势，这批里唯一有独立价值的**）、ahegao、69 blowjob、POV oral sex、Bukkake、Squirt Queen、Speculum（**仅限官方原版模型**）、flat breasts、Beautiful Chinese wife（角色）。
- 你的 `loras\` 里已经有一堆 moody zib/zit 角色 LoRA，再叠 PornMaster 这批会互相抢风格，一次只开一条。

### 8.5 Qwen-Image 2.1（3 个）

Age / Breasts / Low Resolution 三个滑块，`loras\qwen21\Pornmaster_QI2.1_Breasts_Slider_V1` **你已经下了**。
License 明确禁止转发/商用（基于 Qwen-Image-2.1 官方协议）。

### 8.6 MiniMax H3（5 个）· 视频 I2V 专用

| 名称 | 权重 | 作用 |
|---|---|---|
| Breasts Slider | +6 ~ -6 | 触发词 `large breasts` / `small breasts` |
| Fast Motion Slider | — | 把 H3 内置的快/慢动作推到极端，不引入新概念 |
| POV Large Penis I2V | — | POV 视角勃起阴茎特写 |
| front view of erect penis I2V | A/B 两版**同时挂** | 正面视角；作者说单个 LoRA 生成不了细节，拆了 A（低步）B（高步） |
| Side View Of Penis I2V | — | 侧面视角 |

三个"阴茎特写"都只在 **I2V（fl2va）** 训练，只喂了特写素材、没训脸，不影响人物一致性。
你本机已有 `minimax_h3_fl2v_turbo_8step_...` 加速 LoRA；但 `MiniMax_H3_I2V.json` 里**目前一个 LoRA 节点都没有**，要自己加 `LoraLoaderModelOnly` 串在 UNETLoader → sampler 之间。

### 8.7 Wan 2.2（2 个）

`bukkake`（她脸上加精液，其余动作靠 Wan 自带）、`Slow Twerk`（慢速电臀，来自 Slop Twerk 素材重标）。
作者是 4K 素材 + RTX PRO 6000 训的；你本机 14B 是 **Q4_K_S** 量化，且 Wan 2.2 要高分/低噪两段分别挂（跟 `lightx2v` 那套一个道理），掉质量的风险比前几个底座高。

### 8.8 老 109 个 · 38 个能挂 NoobAI-XL

标签带 Illustrious/Pony 的 38 个可以丢进 `NoobAI-XL-Vpred`；SDXL 的 27 个挂 Juggernaut；纯 SD1.5 的 59 个挂 `Realistic_Vision_V5.1`。
**挂得上但风格不保证**——作者是在自己的 PornMaster 合并模型上训的，换底座后强度/画风都会漂。
唯一稳定价值：**题材触发词当词典**（"双插从侧面"该写什么词，直接抄它）。

### 8.9 三条通用注意

1. **这 8 个通用工作流里一个 LoRA 节点都没有**（Krea2 / Moss / Klein / H3 四档都查过）。加节点时用 **`LoraLoaderModelOnly`**（只打 UNET），滑块类不需要动 CLIP，省一次 TE patch。
2. **12GB 显存账**：Krea2 fp8 本来每步都在搬权重，再叠 LoRA 每步多一次 graft，实测慢 5~15%。要常驻 LoRA 就换 **int4** 底模，比 fp8 划算得多。
3. **权重随提示词长度漂移**：同一条 LoRA，短提示词 +2 就炸，长提示词 +2 没反应。定值前用固定 seed 扫 3 个点（如 +1 / +3 / +5），别按作者区间盲给。

