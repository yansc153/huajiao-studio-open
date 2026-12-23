---
name: huajiao-studio-open
description: 即安即装的 3:4 & 9:16 短视频全流程生产 Skill（M01–M10）：放入 1 张正脸照，自动完成素材抓取、写稿核查、零漂移粗剪、两段式金字塔分镜、2.5D/3D 代码动效、8 套 4–6f 实心快切转场、26 道自动质检与封面生成。
---

# Huajiao Studio Open Edition (`M01–M10`)

## 1. 最少输入
1. 至少放入 **1 张**正脸平光照片到 `creator_profile/anchor_front.jpg`（可选放 3–18 张表情母版到 `creator_profile/expressions/`）。
2. 复制 `.env.example` 为 `.env`，填入任意 OpenAI 兼容模型地址与 Key。
3. （可选）购买 ¥39.99 Pro 创意扩展包后，解压放入 `templates/pro/` 自动解锁全量 53 套封面形态、15 套 2.5D 版式与 10 套 3D 模具。

## 2. 一键命令
```bash
# 环境体检
python3 core/doctor.py

# 跑单步（例：生成封面 M10）
python3 core/run.py --ep episodes/demo_ep --step M10

# 跑核心剪辑成片流（M06 分镜 -> M07 渲染 -> M08 合成转场 -> M09 质检）
python3 core/run.py --ep episodes/demo_ep --from M06 --to M09
```

## 3. 核心原创能力
- **100% 自研转场引擎**（`core/modules/m08_compose/transitions.py`）：8 套 4–6 帧实心快切转场（零半透明鬼影叠化）。
- **100% 自研参数化 2.5D/3D 引擎**（`core/modules/m07_mg/`）：基于 MIT `three.min.js` 原生几何体搭出，零外部 `.glb` 模型。
- **动态封面系统**（`core/modules/m10_cover/`）：内置 5 套精选基础形态（`templates/free/cover_forms_5.json`），支持热加载 Pro 53 套库。
- **26 道自动质检硬闸**（`core/modules/m09_qc/`）：覆盖音画同步、安全区、帧率、字卡可读性、极性反转与防 AI 套话。
