<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="./assets/brand/hero-dark.svg" />
  <source media="(prefers-color-scheme: light)" srcset="./assets/brand/hero-light.svg" />
  <img src="./assets/brand/hero-light.svg" alt="Huajiao Studio Open Edition" width="100%" />
</picture>

<br/><br/>

<p>
  <strong>放入一张正脸照，自动完成抓素材、写稿核查、零漂移粗剪、自研 2.5D/3D 动效、8 套实心转场、26 道质检与封面生成。</strong>
</p>

<p>
  <sub>
    MIT License
    &nbsp;&middot;&nbsp;
    Open Pack (5 Covers / 4&times;2.5D / 2&times;3D)
    &nbsp;&middot;&nbsp;
    <a href="#05--open-vs-pro">Pro Pack &yen;39.99</a>
    &nbsp;&middot;&nbsp;
    26/26 QC
    &nbsp;&middot;&nbsp;
    1080&times;1440 &amp; 1080&times;1920 @ 30fps
  </sub>
</p>

<br/>

<img src="./assets/demos/hero-reel.gif" alt="Huajiao Studio Open Edition — Launch Reel" width="100%" />

<p>
  <sub>
    All sequences rendered directly by the repository engines &mdash; zero stock templates, zero third-party UI kits, zero real portraits.
  </sub>
</p>

</div>

<br/>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="./assets/brand/divider-dark.svg" />
  <source media="(prefers-color-scheme: light)" srcset="./assets/brand/divider-light.svg" />
  <img src="./assets/brand/divider-light.svg" alt="" width="100%" />
</picture>

<br/>

## 01 &nbsp; Covers from one portrait

<sub>IDENTITY-DRIVEN COVER ENGINE &nbsp;&middot;&nbsp; <code>core/modules/m10_cover/</code></sub>

只需在 `creator_profile/anchor_front.jpg` 放入 **1 张**平光正脸照（可选补充 3–18 张表情母版），即可自动驱动多槽位构图与杂志级版式生成 3:4 封面。开源版内置 5 套跨槽位形态，挂载 Pro 扩展包后自动热加载全量 53 套。

<br/>

<p align="center">
  <img src="./assets/demos/cover-showcase.gif" alt="One fictional studio portrait expanded into five editorial cover forms" width="100%" />
</p>

<p align="center">
  <sub>
    演示人像为 <strong>AI 生成的虚构角色（AI-generated fictional personas）</strong>，仓库不包含任何真人照片。
    内置 5 套形态：<code>#02 直闪大头撕纸反转</code> &middot; <code>#08 88&deg; 顶视蓝图风暴</code> &middot; <code>#18 牛皮纸胶带拼贴</code> &middot; <code>#23 硬核红蓝左右对决</code> &middot; <code>#30 透明白板手绘拆解</code>。
  </sub>
</p>

<br/>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="./assets/brand/divider-dark.svg" />
  <source media="(prefers-color-scheme: light)" srcset="./assets/brand/divider-light.svg" />
  <img src="./assets/brand/divider-light.svg" alt="" width="100%" />
</picture>

<br/>

## 02 &nbsp; Solid-cut transitions

<sub>ZERO ALPHA-DISSOLVE &nbsp;&middot;&nbsp; <code>core/modules/m08_compose/transitions.py</code></sub>

全部 8 套转场均为 100% 不透明实体推进与硬切引擎，严格执行 `alpha_dissolve_count == 0`，杜绝半透明鬼影叠化。成片按 30fps 原速 0–6 帧（0–200ms）执行，下方以编辑摄影 A/B 镜头慢放呈现刀锋、景深退让与透视掀页细节。

<br/>

<p align="center">
  <img src="./assets/demos/transitions-showcase.gif" alt="Eight self-authored solid-cut transition engines demonstrated on editorial photography A/B plates" width="100%" />
</p>

<br/>

| Engine | Frames (30fps) | Motion Mechanic |
| :--- | :---: | :--- |
| `E3_RAZOR_SLANT_WIPE` | `5f` | &minus;15&deg; 斜刃擦除，退场画面 Z 轴微缩压暗，附 2px 锐利边与实体投影 |
| `E1_GALLERY_PAN_RL` | `5f` | 实体整页右向左快推，配合速度模糊与景深退让 |
| `E2_SHARED_WORLD_PAN` | `6f` | 2160&times;1440 共享世界底板连续横摇，零像素接缝 |
| `E4_SHUTTER_SPLIT_OVERLAP` | `6f` | 旧画面左栏压缩退暗，新画面右栏破屏展开，带接触影与高光切线 |
| `E6_WHIP_ZOOM_CUT` | `5f` | 前 2f 加速推镜至 1.22&times;，0f 硬切，后 3f 破屏落位至 1.00&times; |
| `E7_DEPTH_CARD_FLIP` | `6f` | 透视梯形纸卡掀页，附边沿高光与景深退场 |
| `E8_ZOOM_PULL_THROUGH` | `6f` | 穿屏拉远切换，专用于 2.5D 与 3D 舞台交界 |
| `HARD_CUT_0F` | `0f` | 刻意节奏顿挫，零帧干脆硬切 |

<br/>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="./assets/brand/divider-dark.svg" />
  <source media="(prefers-color-scheme: light)" srcset="./assets/brand/divider-light.svg" />
  <img src="./assets/brand/divider-light.svg" alt="" width="100%" />
</picture>

<br/>

## 03 &nbsp; Self-authored 2.5D &amp; 3D stage

<sub>100% CODE-DRIVEN MOTION &nbsp;&middot;&nbsp; <code>core/modules/m07_mg/</code></sub>

所有 2.5D 杂志版式与 3D 玩具模具均为 **100% 自研代码**（纯手写 HTML/CSS/JS 与 MIT 协议 `three.min.js` 原生几何体参数化搭建），**零外部 `.glb / .obj / .fbx` 模型文件，零第三方组件库**。开源版附带 4 套 2.5D 版式与 2 套 3D 模具，可直接运行、修改或扩展。

<br/>

<p align="center">
  <img src="./assets/demos/gallery-2d-a.gif" alt="ED_L01 DepthHero and ED_L05 DiagonalClash self-authored 2.5D stage renders" width="100%" />
</p>
<p align="center">
  <sub><code>ED_L01_DepthHero</code> &mdash; 景深开场与刷痕落位 &nbsp;&middot;&nbsp; <code>ED_L05_DiagonalClash</code> &mdash; 新旧方案斜切对决</sub>
</p>

<br/>

<p align="center">
  <img src="./assets/demos/gallery-2d-b.gif" alt="ED_L08 TicketTheater and ED_L13 UIFocus self-authored 2.5D stage renders" width="100%" />
</p>
<p align="center">
  <sub><code>ED_L08_TicketTheater</code> &mdash; 票据剧场与步骤清单 &nbsp;&middot;&nbsp; <code>ED_L13_UIFocus</code> &mdash; 配置与参数逐行聚光</sub>
</p>

<br/>

<p align="center">
  <img src="./assets/demos/gallery-3d.gif" alt="ED_3D_PipelineTrack and ED_3D_FlipBox self-authored Three.js toy molds" width="100%" />
</p>
<p align="center">
  <sub><code>ED_3D_PipelineTrack</code> &mdash; 参数化流水线轨道 &nbsp;&middot;&nbsp; <code>ED_3D_FlipBox</code> &mdash; 翻转拆解玩具盒（MIT <code>three.min.js</code>）</sub>
</p>

<br/>

<details open>
<summary>Full 3:4 vertical demo reel &nbsp;&middot;&nbsp; <code>demo-reel-3x4.mp4</code> &nbsp;&middot;&nbsp; 14.9s @ 30fps</summary>
<br/>

<p align="center">
  <a href="https://github.com/yansc153/huajiao-studio-open/releases/download/v1.0.0/demo-reel-3x4.mp4">
    <img src="./assets/demos/demo-reel-preview.gif" alt="Full 3:4 vertical demo reel preview (click for 30fps MP4)" width="320" />
  </a>
</p>
<p align="center">
  <sub>虚构示例肖像 &rarr; 5 套封面形态 &rarr; 实心快切转场（<code>transitions.py</code>）&rarr; 落款（2&times; 预览）<br/>
  <a href="https://github.com/yansc153/huajiao-studio-open/releases/download/v1.0.0/demo-reel-3x4.mp4">下载高清 30fps MP4（Release v1.0.0 &middot; 1.4 MB）</a> &nbsp;&middot;&nbsp; <a href="./assets/demos/demo-reel-3x4.mp4">仓库源文件</a></sub>
</p>

</details>

<br/>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="./assets/brand/divider-dark.svg" />
  <source media="(prefers-color-scheme: light)" srcset="./assets/brand/divider-light.svg" />
  <img src="./assets/brand/divider-light.svg" alt="" width="100%" />
</picture>

<br/>

## 04 &nbsp; Architecture

<sub>END-TO-END SKILL PIPELINE &nbsp;&middot;&nbsp; <code>M01 &ndash; M10</code></sub>

这不是零散的 Prompt 片段，而是一套自带 `SKILL.md`、`core/run.py` 与 `core/doctor.py` 的可安装短视频流水线：从单张正脸照与主题素材出发，通过 13 个 JSON Schema 契约严格串联写稿、核查、粗剪、分镜、渲染、合成、26 道硬闸质检与封面生成。

<br/>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="./assets/brand/architecture-dark.svg" />
  <source media="(prefers-color-scheme: light)" srcset="./assets/brand/architecture-light.svg" />
  <img src="./assets/brand/architecture-light.svg" alt="Huajiao Studio M01-M10 architecture pipeline" width="100%" />
</picture>

<br/>

<details>
<summary>Repository layout &nbsp;&middot;&nbsp; <code>huajiao-studio-open/</code></summary>
<br/>

```text
huajiao-studio-open/
├── SKILL.md                          # Agent Skill 即安即装入口
├── creator_profile/                  # 唯一需要自定义的身份目录（.gitignore 保护照片）
│   ├── anchor_front.jpg              # 必填：平光正脸照
│   ├── expressions/                  # 选填：3–18 张表情母版
│   ├── brand.example.json            # 复制为 brand.json 配置配色与禁用词
│   └── voice_profile.example.md      # 复制为 voice_profile.md 配置口播语气
├── core/
│   ├── run.py / doctor.py            # 统一调度入口与环境体检
│   ├── contracts/                    # 13 个结构契约 JSON Schema
│   ├── shared/                       # 通用 LLM 客户端、模板注册表、安全区与质检阈值
│   └── modules/
│       ├── m01_topic .. m05_cut/     # 选题、素材理解、写稿核查、事实锁死、零漂移粗剪
│       ├── m06_plan/                 # 两段式金字塔分镜排片
│       ├── m07_mg/                   # 自研 2.5D (4 套) + 3D 小玩具 (2 套) 参数化渲染器
│       ├── m08_compose/              # 8 套实心转场、人脸避让 PiP、字幕与双画幅合成
│       ├── m09_qc/                   # 26 道自动质检硬闸与 contact_sheet 输出
│       └── m10_cover/                # 动态封面引擎（自动识别 free 5 套 / pro 53 套）
├── templates/
│   ├── free/cover_forms_5.json       # 开源精选 5 套基础封面形态
│   └── pro/                          # Pro 扩展包挂载目录（解压即自动热加载）
└── assets/
    ├── brand/                        # 双主题品牌 SVG 与架构图
    └── demos/                        # 脱敏动效演示 GIF 与 3:4 成片
```

</details>

<br/>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="./assets/brand/divider-dark.svg" />
  <source media="(prefers-color-scheme: light)" srcset="./assets/brand/divider-light.svg" />
  <img src="./assets/brand/divider-light.svg" alt="" width="100%" />
</picture>

<br/>

## 05 &nbsp; Open vs Pro

<sub>TRANSPARENT PACKAGING &nbsp;&middot;&nbsp; DROP-IN EXTENSION</sub>

核心管线、8 套实心转场引擎与 26 道质检硬闸全部以 **MIT** 协议完整开源。如果你希望直接获得全量视觉资产、省下长期拆模板与调参数的时间，可按需挂载 **Pro Creative Pack**，解压至 [`templates/pro/`](./templates/pro/) 即自动生效，无订阅、无锁定。

<br/>

| Capability | Open Edition &middot; MIT | Pro Pack &middot; &yen;39.99 买断 |
| :--- | :---: | :---: |
| `creator_profile/` 身份入口（1 张照起步） | ✓ | ✓ |
| 完整 `M01–M10` 管线（`run.py` / `doctor.py`） | ✓ | ✓ |
| 8 套实心快切转场（`transitions.py`） | ✓ | ✓ |
| M09 自动质检硬闸（26 道规则） | ✓ | ✓ |
| 动态封面形态库（`M10`） | **5 套**基础形态 | **53 套**全量形态 + 离线画廊 HTML |
| 自研 2.5D 杂志动效版式 | **4 套**（L01 / L05 / L08 / L13） | **15 套**全量版式 |
| 自研 Three.js 3D 玩具模具 | **2 套**（流水线轨道 / 翻转盒） | **10 套**全量模具 |
| 质检阈值预设（`qc_presets.json`） | 基础默认 | 多轮实片调优预设 |
| 交付与挂载方式 | 开箱即用 | 解压至 `templates/pro/` 自动热加载 |

<br/>

> **Pro Creative Pack（&yen;39.99 一次性买断）**：购买链接即将随下一版本 Release 公布。完整清单与边界见 [`docs/pro-pack-spec.md`](./docs/pro-pack-spec.md)。

<br/>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="./assets/brand/divider-dark.svg" />
  <source media="(prefers-color-scheme: light)" srcset="./assets/brand/divider-light.svg" />
  <img src="./assets/brand/divider-light.svg" alt="" width="100%" />
</picture>

<br/>

## 06 &nbsp; Quickstart

<sub>THREE STEPS &nbsp;&middot;&nbsp; OPENAI-COMPATIBLE GATEWAY</sub>

```bash
# 1. Clone and install dependencies
git clone https://github.com/yansc153/huajiao-studio-open.git
cd huajiao-studio-open
pip install -r core/requirements.txt && playwright install chromium

# 2. Add one front portrait and configure any OpenAI-compatible LLM endpoint
cp /path/to/your_front_photo.jpg creator_profile/anchor_front.jpg
cp creator_profile/brand.example.json creator_profile/brand.json
cp .env.example .env

# 3. Run health check, generate covers, or execute the edit-to-QC flow
python3 core/doctor.py
python3 core/run.py --ep episodes/demo_ep --step M10
python3 core/run.py --ep episodes/demo_ep --from M06 --to M09
```

<br/>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="./assets/brand/divider-dark.svg" />
  <source media="(prefers-color-scheme: light)" srcset="./assets/brand/divider-light.svg" />
  <img src="./assets/brand/divider-light.svg" alt="" width="100%" />
</picture>

<br/>

## 07 &nbsp; Benchmarks

<sub>VERIFIED ON A 4.6-MIN / 44-BEAT TALKING-HEAD EPISODE</sub>

| Metric | Baseline | Current |
| :--- | :---: | :---: |
| M09 automated QC gate | &mdash; | **26 / 26 PASS** |
| Embedded prompt tokens (`M03 / M06 / M10`) | 24,348 tok | **2,558 tok (&minus;89.5%)** |
| Structural defects (split words / placeholders / digit drift / polarity flip) | 13 | **0** |
| In-card redundancy (Jaccard / headline echo) | 0.146 / 0.095 | **0.127 / 0.085** |
| Output specification | &mdash; | **1080&times;1440 &amp; 1080&times;1920 @ 30fps CFR** |

<br/>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="./assets/brand/divider-dark.svg" />
  <source media="(prefers-color-scheme: light)" srcset="./assets/brand/divider-light.svg" />
  <img src="./assets/brand/divider-light.svg" alt="" width="100%" />
</picture>

<br/>

## License

- 开源管线、精选模板（5 套封面 / 4 套 2.5D / 2 套 3D）、转场引擎与文档采用 [MIT License](./LICENSE)。
- 3D 渲染基于 MIT 协议 `three.min.js`，不包含任何外部 `.glb / .obj / .fbx` 模型文件或第三方组件库。
- 演示封面中的人像均为 **AI 生成的虚构角色**，仓库不含任何个人真实照片或私有生产配置。
- `templates/pro/` 商业扩展包资产归原作者所有，仅限购买者自用，禁止二次分发或转售。
- 抓取或引用第三方公开视频素材时，请遵守对应平台协议与原作者版权。

<br/>

<p align="center">
  <sub>Huajiao Studio Open Edition &nbsp;&middot;&nbsp; Built for restrained, deterministic short-form cinema.</sub>
</p>
