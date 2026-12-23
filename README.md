<div align="center">

<img src="./assets/demos/pipeline_banner.svg" alt="Huajiao Studio Open Edition" width="100%" />

<p>
  <a href="./LICENSE"><img src="https://img.shields.io/badge/License-MIT_100%25_自研-2B4D8A?style=flat-square" alt="License" /></a>
  <img src="https://img.shields.io/badge/Open_Pack-5封面_+_4套2D_+_2套3D-CF623B?style=flat-square" alt="Open Pack" />
  <img src="https://img.shields.io/badge/Pro_Pack-¥39.99_买断-E5B633?style=flat-square&labelColor=1B1A18" alt="Pro Pack" />
  <img src="https://img.shields.io/badge/Transitions-8套_4~6f实心快切-222220?style=flat-square" alt="Transitions" />
  <img src="https://img.shields.io/badge/QC_Gate-26%2F26_PASS-2E7D32?style=flat-square" alt="QC Gate" />
</p>

**即安即装的短视频全流程 Skill：放入 1 张正脸照，自动完成抓素材 → 写稿核查 → 粗剪 → 自研 2.5D/3D 动效 → 8 套实心转场 → 26 道质检 → 封面生成**

<br/>

<img src="./assets/demos/hero_showcase.gif" alt="Huajiao Studio v0.3 Showcase: 8 Transitions, 1 Photo to 5 Covers, Self-Authored 2.5D" width="100%" />

<sub>▲ 全新 v0.3 演示主视觉：左为 `transitions.py` 真实逐帧渲染的实心快切转场 · 中为 1 张照驱动 5 套基础封面形态 · 右为自研 2.5D 引擎实时渲染（零旧片截图 · 零真人隐私 · 零第三方组件库）</sub>

</div>

---

## 核心亮点：不是几个 Prompt，而是整套可安装剪辑流程

- **真正即安即装的 Skill**：自带 `SKILL.md` + `core/run.py` + `core/doctor.py`，开箱包含完整 **M01–M10** 管线与通用 OpenAI 兼容接口（`.env` 一行换模型）。
- **100% 自研剪辑与转场引擎**（`core/modules/m08_compose/transitions.py`）：内置 **8 套 4–6 帧实心快切转场**（斜刃擦除、整页横推、共享世界摇镜、百叶压缩、急推硬切、3D 透视掀页等），严格 `alpha_dissolve_count == 0` 零鬼影叠化。
- **标准化 1 张照封面入口**（`core/modules/m10_cover/`）：最少只需 **1 张正脸照**（`creator_profile/anchor_front.jpg`），即可自动驱动基础 5 套封面形态（热挂载 `templates/pro/` 可解锁全量 53 套）。
- **100% 自研 MG 与参数化 3D 小玩具**：全部 2.5D 版式（纯手写 HTML/CSS/JS）与 3D 玩具模具（基于 MIT `three.min.js` 原生几何体代码搭出，**零外部 `.glb/.obj/.fbx` 模型**）均为原创实现，彻底剔除第三方组件库。

---

## 1. 8 套 4–6 帧实心快切转场（`transitions.py` 真实渲染）

> 下方 4×2 矩阵逐帧调用仓库内 `core/modules/m08_compose/transitions.py` 的全部 8 套引擎（2× 慢放展示刀锋、透视掀页与景深退让细节，成片按 30fps 原速 133–200ms 执行，`alpha_dissolve_count == 0`）。

<p align="center">
  <img src="./assets/demos/transitions_8pack.gif" alt="8 Solid-Cut Transition Engines" width="100%" />
</p>

---

## 2. 1 张正脸照 → 5 套基础封面形态（`templates/free/cover_forms_5.json`）

> 最少仅需提供 **1 张后置平光正脸照**（可选再加 3–18 张表情母版）。下图为原创几何人像占位演示，无任何个人真实照片；开源版内置 5 套跨槽位形态，解压 Pro 包进 `templates/pro/` 即自动热加载全量 53 套。

<p align="center">
  <img src="./assets/demos/cover_workflow_demo.gif" alt="1 Photo to 5 Free Cover Forms Workflow" width="100%" />
</p>

---

## 3. 开源内置 2.5D 版式（4 套自研引擎实时渲染）

> 全部采用仓库 `core/modules/m07_mg/web_2d/` 原创引擎 + 通用示例文案全新渲染（3:4 竖版，无旧片文案）。

<table>
  <tr>
    <td align="center" width="25%">
      <img src="./assets/demos/layout_l01_hero.gif" alt="ED_L01 DepthHero" width="100%" />
      <br/><b>ED_L01 · 景深开场</b>
      <br/><sub>标题钩子与刷痕落位</sub>
    </td>
    <td align="center" width="25%">
      <img src="./assets/demos/layout_l05_clash.gif" alt="ED_L05 DiagonalClash" width="100%" />
      <br/><b>ED_L05 · 斜切对决</b>
      <br/><sub>新旧方案前后反差</sub>
    </td>
    <td align="center" width="25%">
      <img src="./assets/demos/layout_l08_ticket.gif" alt="ED_L08 TicketTheater" width="100%" />
      <br/><b>ED_L08 · 票据剧场</b>
      <br/><sub>三步清单与避坑卡</sub>
    </td>
    <td align="center" width="25%">
      <img src="./assets/demos/layout_l13_uifocus.gif" alt="ED_L13 UIFocus" width="100%" />
      <br/><b>ED_L13 · 实操聚光</b>
      <br/><sub>配置与参数逐行高亮</sub>
    </td>
  </tr>
</table>

---

## 4. 精选 3D 小玩具模具（2 套纯代码参数化几何体）

> 基于 MIT 协议 `three.min.js` 原生盒子/圆柱/弹簧物理代码构建，零外部 3D 模型文件。

<table>
  <tr>
    <td align="center" width="50%">
      <img src="./assets/demos/toy_pipeline_3d.gif" alt="ED_3D PipelineTrack" width="76%" />
      <br/><b>ED_3D_PipelineTrack · 模块化流水线轨道</b>
      <br/><sub>多步自动化流转与步骤牌弹起</sub>
    </td>
    <td align="center" width="50%">
      <img src="./assets/demos/toy_flipbox_3d.gif" alt="ED_3D FlipBox" width="76%" />
      <br/><b>ED_3D_FlipBox · 翻转拆解玩具盒</b>
      <br/><sub>开盖弹出核心卖点与机制卡片</sub>
    </td>
  </tr>
</table>

<details>
<summary><b>🎬 18 秒纯自研合辑演示视频（<code>demo_reel_3x4.mp4</code>，708 KB）</b></summary>
<br/>

已用 `transitions.py` 实心快切将上述全部全新通用 2.5D、3D 与 5 套封面收尾卡串成 3:4 竖版成片：[`./assets/demos/demo_reel_3x4.mp4`](./assets/demos/demo_reel_3x4.mp4)（可在 GitHub 网页编辑 README 时直接拖入变身原生 `<video>` 播放器）。

</details>

---

## 仓库结构（一目了然）

```text
huajiao-studio-open/
├── SKILL.md                          # Agent Skill 即安即装入口说明
├── creator_profile/                  # 【你只需要改这里】至少放 1 张正脸照
│   ├── anchor_front.jpg              #   必填：后置平光正脸照（.gitignore 已保护）
│   ├── expressions/                  #   选填：3–18 张表情母版
│   ├── brand.example.json            #   复制为 brand.json 改你的配色/禁用词
│   └── voice_profile.example.md      #   复制为 voice_profile.md 改你的口播语气
├── core/                             # 完整可运行剪辑流水线（M01–M10）
│   ├── run.py / doctor.py            #   统一入口 & 一键环境体检
│   ├── contracts/                    #   13 个结构契约 JSON Schema
│   ├── shared/                       #   通用 LLM 客户端 / 模板注册表 / 几何安全区 / 质检阈值
│   └── modules/
│       ├── m01_topic .. m05_cut/     #   选题、素材理解、写稿核查、事实锁死、零漂移粗剪
│       ├── m06_plan/                 #   两段式金字塔导演（Pass1 + Pass2 + Round2 定向重写）
│       ├── m07_mg/                   #   渲染引擎 + 4 套自研 2.5D + 2 套自研 3D 小玩具
│       ├── m08_compose/              #   8 套 4–6f 转场引擎 + 人脸避让 PiP + 字幕 + 双画幅合成
│       ├── m09_qc/                   #   26 道自动质检硬闸 + contact_sheet 生成
│       └── m10_cover/                #   动态封面系统（自动加载 free 5 套 / pro 53 套）
├── templates/
│   ├── free/cover_forms_5.json       # 开源精选 5 套基础封面形态
│   └── pro/                          # ¥39.99 商业扩展包挂载目录（解压即解锁全量）
└── assets/demos/                     # 全新 v0.3 通用脱敏动效 GIF 与演示视频
```

---

## 原子级全流程（M01 → M10）

```mermaid
flowchart LR
    P["00 照片入口<br/>creator_profile/"] --> M1["M01-M02<br/>素材抓取<br/>+ 镜头理解"]
    M1 --> M3["M03-M04<br/>写稿 + 事实核查<br/>红线锁死"]
    M3 --> M5["M05<br/>Whisper<br/>零漂移粗剪"]
    M5 --> M6["M06<br/>两段式金字塔<br/>分镜排片"]
    M6 --> M7["M07<br/>自研 2.5D/3D<br/>参数化渲染"]
    M7 --> M8["M08<br/>8 套 4-6f 转场<br/>双画幅合成"]
    M8 --> M9["M09<br/>26 道硬闸质检<br/>contact_sheet"]
    M9 --> M10["M10<br/>封面生成<br/>5 免费 / 53 Pro"]
```

---

## 开源内置 vs Pro 商业扩展包（¥39.99 买断）

| 能力模块 | Open Edition（开源免费 · MIT） | Pro Creative Pack（**¥39.99 一次性买断**） |
| :--- | :---: | :---: |
| 标准化 `creator_profile/` 身份入口 | ✅ | ✅ |
| 完整 **M01–M10** 剪辑流水线（含 `run.py` / `doctor.py`） | ✅ | ✅ |
| **8 套 4–6f 实心快切转场**（`transitions.py`） | ✅ | ✅ |
| **M09 26 道自动质检硬闸** | ✅ | ✅ |
| **M10 可运行封面生成系统** | ✅（**内置 5 套基础形态**） | **全量 53 套形态 + 离线画廊 HTML** |
| **自研 2.5D 复古杂志动效版式** | **精选 4 套**（L01/L05/L08/L13） | **全量 15 套完整版式** |
| **自研 Three.js 3D 小玩具模具** | **精选 2 套**（流水线轨道 / 翻转盒） | **全量 10 套完整模具** |
| 扩展包挂载方式 | 开箱即用 | 解压进 [`templates/pro/`](./templates/pro/) 自动热加载 |

> 👉 **获取 ¥39.99 完整创意包**：即将开放购买链接（关注仓库 Release 动态）。  
> 详细规格与发布清单见 [`docs/pro-pack-spec.md`](./docs/pro-pack-spec.md)。

---

## 3 步安装跑通

```bash
# 1. 克隆并安装依赖
git clone https://github.com/yansc153/huajiao-studio-open.git
cd huajiao-studio-open
pip install -r core/requirements.txt
playwright install chromium

# 2. 配置身份照片与任意 OpenAI 兼容模型
cp /path/to/your_front_photo.jpg creator_profile/anchor_front.jpg
cp creator_profile/brand.example.json creator_profile/brand.json
cp .env.example .env  # 填入 OPENAI_BASE_URL / OPENAI_API_KEY

# 3. 环境体检 & 跑单步封面 / 完整成片流
python3 core/doctor.py
python3 core/run.py --ep episodes/demo_ep --step M10
python3 core/run.py --ep episodes/demo_ep --from M06 --to M09
```

---

## 实证验收指标

在一期 4.6 分钟 / 44 拍的真实口播样片全链路验收中，本流水线实测：

| 指标 | 优化前基线 | 当前实测 |
| :--- | :---: | :---: |
| M09 自动化质检硬闸 | — | **26 / 26 PASS** |
| 内嵌 Prompt Token 消耗（M03/M06/M10） | 24,348 tok | **2,558 tok（-89.5%）** |
| 跨拍劈词 / 占位词 / 数字串题 / 极性反转 | 13 处 | **0 处** |
| 卡内重复度（Jaccard / 标题回声） | 0.146 / 0.095 | **0.127 / 0.085** |
| 输出规格 | — | **1080×1440 (3:4) & 1080×1920 (9:16) · 30fps CFR** |

---

## 许可证与声明

- 开源骨架、精选模板与文档采用 [MIT License](./LICENSE)；渲染引擎使用 MIT 协议 `three.min.js`，**无任何第三方 3D 模型文件或组件库**。
- `templates/pro/` 商业扩展包资产归原作者所有，仅限购买者自用，禁止二次分发或转售。
- 抓取或引用第三方公开视频素材时，请遵守对应平台协议与原作者版权。
