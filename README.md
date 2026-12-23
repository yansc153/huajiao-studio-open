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

<img src="./assets/demos/hero_showcase.gif" alt="Huajiao Studio 3D Motion Showcase" width="100%" />

<sub>▲ 全部为仓库内 **100% 原创参数化代码** 实时渲染的 3:4 真实成片动效（基于 MIT 协议 Three.js 原生几何体搭出，零外部 `.glb` 模型，零第三方组件库）</sub>

</div>

---

## v0.2 核心亮点：不是几个 Prompt，而是整套可安装剪辑流程

- **真正即安即装的 Skill**：自带 `SKILL.md` + `core/run.py` + `core/doctor.py`，开箱包含完整 **M01–M10** 管线与通用 OpenAI 兼容接口（`.env` 一行换模型）。
- **100% 自研剪辑与转场引擎**（`core/modules/m08_compose/transitions.py`）：内置 **8 套 4–6 帧实心快切转场**（斜刃擦除、整页横推、共享世界摇镜、百叶压缩、急推硬切、3D 掀页等），严格 `alpha_dissolve_count == 0` 零鬼影叠化。
- **100% 自研 MG 与 3D 小玩具**：
  - 全部 2.5D 版式（纯手写 HTML/CSS/JS）与 3D 玩具模具（纯参数化 Three.js 几何体）均为原创实现，**彻底剔除第三方组件库**，版权干净清晰。
  - **开源版精选内置**：**4 套 2.5D 版式** + **2 套 3D 玩具模具** + **5 套基础封面形态**（动态加载，支持热挂载 Pro 扩展包）。
- **标准化身份入口**：最少只需 **1 张正脸照**（`creator_profile/anchor_front.jpg`），有条件再放 3–18 张表情母版，即可把封面和整套视觉换成「你自己的样子」。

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
│       ├── m01_topic .. m05_cut/     #   选题、B站/素材理解、写稿核查、事实锁死、零漂移粗剪
│       ├── m06_plan/                 #   两段式金字塔导演（Pass1 + Pass2 + Round2 定向重写）
│       ├── m07_mg/                   #   渲染引擎 + 4 套自研 2.5D + 2 套自研 3D 小玩具
│       ├── m08_compose/              #   8 套 4–6f 转场引擎 + 人脸避让 PiP + 字幕 + 双画幅合成
│       ├── m09_qc/                   #   26 道自动质检硬闸 + contact_sheet 生成
│       └── m10_cover/                #   动态封面系统（自动加载 free 5 套 / pro 53 套）
├── templates/
│   ├── free/cover_forms_5.json       # 开源精选 5 套基础封面形态
│   └── pro/                          # ¥39.99 商业扩展包挂载目录（解压即解锁全量）
└── assets/demos/                     # 100% 自研脱敏动效 GIF 与 14s 演示视频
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

## 自研动效与转场演示（零第三方模型/组件）

> 下方全部 6 支 GIF 均截取自真实渲染的 **3:4 竖版成片**（100% 自研代码渲染，已调至 GitHub 秒开体积）。

<table>
  <tr>
    <td align="center" width="33%">
      <img src="./assets/demos/01_pipeline_track_3d.gif" alt="3D PipelineTrack" width="100%" />
      <br/><b>【开源内置 · 3D】流水线轨道</b>
      <br/><sub>多步流程与自动化拆解</sub>
    </td>
    <td align="center" width="33%">
      <img src="./assets/demos/02_ui_focus_2d.gif" alt="2D UIFocus" width="100%" />
      <br/><b>【开源内置 · 2.5D】实操焦点聚光</b>
      <br/><sub>提示词 / 界面参数逐行高亮</sub>
    </td>
    <td align="center" width="33%">
      <img src="./assets/demos/03_flip_box_3d.gif" alt="3D FlipBox" width="100%" />
      <br/><b>【开源内置 · 3D】翻转对比盒</b>
      <br/><sub>误区 vs 正解机制拆解</sub>
    </td>
  </tr>
  <tr>
    <td align="center" width="33%">
      <img src="./assets/demos/04_ticket_theater_2d.gif" alt="2D TicketTheater" width="100%" />
      <br/><b>【开源内置 · 2.5D】复古票据剧场</b>
      <br/><sub>步骤清单与避坑卡</sub>
    </td>
    <td align="center" width="33%">
      <img src="./assets/demos/06_diagonal_clash_2d.gif" alt="2D DiagonalClash" width="100%" />
      <br/><b>【开源内置 · 2.5D】斜切撞色对决</b>
      <br/><sub>新旧方案前后反差</sub>
    </td>
    <td align="center" width="33%">
      <img src="./assets/demos/05_giant_stat_2d.gif" alt="2D GiantStat" width="100%" />
      <br/><b>【Pro 扩展 preview · 2.5D】数字雕塑</b>
      <br/><sub>硬核数据与朱红印章落定</sub>
    </td>
  </tr>
</table>

<details>
<summary><b>🎬 14 秒纯自研合辑演示视频（<code>demo_reel_3x4.mp4</code>，795 KB）</b></summary>
<br/>

文件位置：[`./assets/demos/demo_reel_3x4.mp4`](./assets/demos/demo_reel_3x4.mp4)（推送后可拖入 GitHub README 网页编辑器直接变身原生 `<video>` 播放器）。

</details>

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
