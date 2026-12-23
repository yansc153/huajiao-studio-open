<div align="center">

<img src="./assets/demos/pipeline_banner.svg" alt="Huajiao Studio Open Edition" width="100%" />

<p>
  <a href="./LICENSE"><img src="https://img.shields.io/badge/License-MIT_骨架-2B4D8A?style=flat-square" alt="License" /></a>
  <img src="https://img.shields.io/badge/Free_Templates-5_套封面形态-CF623B?style=flat-square" alt="Free Templates" />
  <img src="https://img.shields.io/badge/Pro_Creative_Pack-¥39.99_买断-E5B633?style=flat-square&labelColor=1B1A18" alt="Pro Pack" />
  <img src="https://img.shields.io/badge/Output-3:4_%26_9:16_30fps-222220?style=flat-square" alt="Output" />
  <img src="https://img.shields.io/badge/QC_Gate-26%2F26_PASS-2E7D32?style=flat-square" alt="QC Gate" />
</p>

**给一张你的正脸照，自动走完短视频工业化全流程：抓素材 → 写稿核查 → 粗剪 → 2.5D/3D 动效成片 → 26 道自动质检**

<br/>

<img src="./assets/demos/hero_showcase.gif" alt="Huajiao Studio 3D & 2.5D Motion Showcase" width="100%" />

<sub>▲ 全部为代码实时渲染的 3:4 真实成片动效切片（Three.js 3D 模具 + 复古杂志 2.5D 版式），零剪辑软件手工 K 帧</sub>

</div>

---

## 为什么做这个开源项目？

做知识/科技短视频最耗时间的，从来不是录那 3 分钟口播，而是：**找素材、写防翻车脚本、剪气口、做信息卡片、做不像 AI 假脸的高点击封面、反复检查字幕和画面。**

**Huajiao Studio Open Edition** 把这套跑通的原子级流水线标准化并开源出来：

- **开源版（免费）**：完整标准化入口 + 原子级工作流骨架 + **5 套精选爆款封面形态**（跨大头反转 / 俯拍风暴 / 撕纸朋克 / 红蓝对决 / 透明白板），让你 **零修改源码** 跑通第一期。
- **商业创意包（¥39.99 买断）**：解锁全量 **53 套创意封面形态（含离线可视化画廊）+ 15 套 2.5D 版式 + 10 套 3D 玩具模具 + 26 道实证质检预设**，解压挂载即用。

---

## 标准化输入：至少只要 1 张照片

任何创作者只要按下面目录放好自己的素材，就能把整套风格换成「你自己的样子」：

```text
creator_profile/
├── anchor_front.jpg          # 【必填】1 张手机后置平光正脸照（清晰无重美颜）
├── expressions/              # 【选填】3–18 张你的表情母版（惊讶/挑眉/指点/大笑）
│   └── ...                   #   不传也能直接用 anchor_front.jpg 跑通
├── brand.json                # 【选填】配色、字体、账号名与禁用词（见 brand.example.json）
└── voice_profile.md          # 【选填】你的口播语气规则（见 voice_profile.example.md）
```

> 🔒 **隐私保护**：`.gitignore` 已默认屏蔽 `creator_profile/` 下的全部私人照片与配置文件，Fork 后不会误传到公开仓库。本开源仓**不含任何作者本人原照或私有密钥**。

---

## 原子级全流程（M01 → M11）

```mermaid
flowchart LR
    P["00 照片入口<br/>creator_profile/"] --> M1["M01-M02<br/>B站素材抓取<br/>+ 镜头理解"]
    M1 --> M3["M03-M04<br/>写稿 + 事实核查<br/>红线锁死"]
    M3 --> M5["M05<br/>本地 Whisper<br/>零漂移粗剪"]
    M5 --> M6["M06<br/>两段式金字塔<br/>分镜写卡"]
    M6 --> M7["M07<br/>2.5D / 3D<br/>代码渲染"]
    M7 --> M8["M08<br/>双画幅合成<br/>3:4 & 9:16"]
    M8 --> M9["M09<br/>26 道硬闸质检<br/>contact_sheet"]
    M9 --> M10["M10-M11<br/>封面生成<br/>+ 发布打包"]
```

---

## 真实动效演示（逐环节预览）

> 下面 6 张 GIF 全部截取自真实渲染的 **3:4 竖版成片** 独立 MG 镜头（100% 代码驱动，已调至 GitHub 秒开体积）。

<table>
  <tr>
    <td align="center" width="33%">
      <img src="./assets/demos/01_pipeline_track_3d.gif" alt="3D PipelineTrack" width="100%" />
      <br/><b>M06 → M07 · 3D 流水线轨道</b>
      <br/><sub>多步流程 / 自动化拆解</sub>
    </td>
    <td align="center" width="33%">
      <img src="./assets/demos/02_ui_focus_2d.gif" alt="2D UIFocus" width="100%" />
      <br/><b>M07 · 2.5D 实操焦点聚光</b>
      <br/><sub>提示词 / 教程参数逐行高亮</sub>
    </td>
    <td align="center" width="33%">
      <img src="./assets/demos/03_flip_box_3d.gif" alt="3D FlipBox" width="100%" />
      <br/><b>M07 · 3D 翻转对比盒</b>
      <br/><sub>误区 vs 正解机制拆解</sub>
    </td>
  </tr>
  <tr>
    <td align="center" width="33%">
      <img src="./assets/demos/04_ticket_theater_2d.gif" alt="2D TicketTheater" width="100%" />
      <br/><b>M07 · 复古票据连弹剧场</b>
      <br/><sub>避坑提醒 / 清单卡</sub>
    </td>
    <td align="center" width="33%">
      <img src="./assets/demos/05_phone_stage_3d.gif" alt="3D PhoneStage" width="100%" />
      <br/><b>M07 · 3D 竖屏手机舞台</b>
      <br/><sub>移动端界面与产品展示</sub>
    </td>
    <td align="center" width="33%">
      <img src="./assets/demos/06_score_bars_ft.gif" alt="ScoreBars" width="100%" />
      <br/><b>M07 · 动态数据跑分条</b>
      <br/><sub>量化对比 / 关键数字落定</sub>
    </td>
  </tr>
</table>

<details>
<summary><b>🎬 点击查看 12 秒合辑演示视频（<code>demo_reel_3x4.mp4</code>，666 KB）</b></summary>
<br/>

本地文件位于 [`./assets/demos/demo_reel_3x4.mp4`](./assets/demos/demo_reel_3x4.mp4)。  
> 提示：推送到 GitHub 后，把该 MP4 直接拖进 README 网页编辑器即可自动生成原生可播放 `<video>` 播放器。

</details>

---

## 开源内置：5 套精选基础封面形态

位置：[`templates/free/cover_forms_5.json`](./templates/free/cover_forms_5.json)

| 编号 | 形态名 | 构图槽位 | 最适合的选题 |
| :---: | :--- | :--- | :--- |
| `#02` | **直闪大头撕纸反转** | `proportion_bighead` | 情绪冲击、颠覆常识、避坑钩子 |
| `#08` | **88° 顶视蓝图风暴** | `angle_tactile` | 方法拆解、清单盘点、桌面实操 |
| `#18` | **牛皮纸胶带拼贴** | `angle_tactile` | 对比复盘、笔记干货、观点反差 |
| `#23` | **硬核红蓝左右对决** | `surreal_clash` | 新旧对比、踩坑 vs 正解、A/B 实测 |
| `#30` | **透明白板手绘拆解** | `angle_tactile` | 流程教学、原理科普、步骤讲解 |

---

## Open Edition vs Pro 商业扩展包（¥39.99）

| 模块 | Open Edition（免费开源） | Pro Creative Pack（**¥39.99 一次性买断**） |
| :--- | :---: | :---: |
| 标准化 `creator_profile/` 身份入口 | ✅ | ✅ |
| 原子级短视频流水线（拉素材 → 粗剪 → 合成 → 质检） | ✅ | ✅ |
| 创意封面形态库 | **5 套基础形态** | **全量 53 套 + 离线可视化画廊 HTML** |
| 2.5D 复古杂志动效版式 | 基础示例骨架 | **全量 15 套完整版式** |
| Three.js 3D 立体玩具模具 | — | **全量 10 套完整模具** |
| M09 26 道实证质检预设与去 AI 味规则 | 基础规则 | **全量调优阈值包** |
| 挂载方式 | 开箱即用 | 解压放入 [`templates/pro/`](./templates/pro/) 自动识别 |

> 👉 **获取 ¥39.99 完整创意包**：即将开放购买链接（关注 Issues / 发布动态获取上线通知）。  
> 详细清单与对比见 [`docs/pro-pack-spec.md`](./docs/pro-pack-spec.md)。

---

## 真实实证验收数据（不吹牛，看指标）

在一期 4.6 分钟 / 44 拍的真实口播样片全链路验收中，重构后的管线实测：

| 指标 | 优化前基线 | 当前管线实测 |
| :--- | :---: | :---: |
| M09 自动化质检硬闸 | — | **26 / 26 PASS** |
| 内嵌 Prompt Token 消耗（M03/M06/M10） | 24,348 tok | **2,558 tok（-89.5%）** |
| 跨拍劈词 / 占位词 / 数字串题 / 极性反转 | 13 处 | **0 处** |
| 卡内重复度（Jaccard / 标题回声） | 0.146 / 0.095 | **0.127 / 0.085** |
| 输出规格 | — | **1080×1440 (3:4) & 1080×1920 (9:16) · 30fps CFR** |

---

## 3 步快速上手

```bash
# 1. 克隆仓库
git clone https://github.com/yansc153/huajiao-studio-open.git
cd huajiao-studio-open

# 2. 放入你的照片（至少 1 张正脸照）
cp /path/to/your_front_photo.jpg creator_profile/anchor_front.jpg
cp creator_profile/brand.example.json creator_profile/brand.json

# 3. （可选）如果你购买了 ¥39.99 完整创意包，解压到 templates/pro/
#    管线会自动识别并解锁全量 53 套封面形态与 25 套 2D/3D 正片动效
```

> 📌 完整运行环境说明（Python 3.14 / FFmpeg / Node / Playwright）与 LLM API 配置将在后续提交的 `core/` 代码包中随 `doctor.py` 一键体检脚本发布。

---

## 许可证与声明

- 骨架与开源文档采用 [MIT License](./LICENSE)。
- `templates/pro/` 商业扩展包资产归原作者所有，仅限购买者个人/自用账号使用，禁止二次分发或转售。
- 使用 B 站等第三方公开视频素材时，请遵守对应平台协议与创作者版权声明。
