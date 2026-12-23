# `creator_profile/` — 标准化创作者身份目录

只需把你自己的照片放进这个目录，整条流水线就能按你的形象、配色与语气出片，**无需改动任何源码**。

## 最少需要提供什么？

| 文件 / 目录 | 必填？ | 说明 |
| :--- | :---: | :--- |
| `anchor_front.jpg` | **必填** | **1 张**手机后置摄像头平光正脸照（无重度美颜/棚拍柔光，自然五官清晰） |
| `expressions/*.jpg` | 选填 | **3–18 张**个人表情母版（惊讶、挑眉、指点、大笑等）。不放时自动降级为仅用 `anchor_front.jpg`，也可配合生图步骤按正脸照自动补齐 |
| `brand.json` | 选填 | 复制 `brand.example.json` 改名为 `brand.json`，配置你的配色、字体与账号名 |
| `voice_profile.md` | 选填 | 复制 `voice_profile.example.md` 改名为 `voice_profile.md`，配置你的口播风格与禁用词 |

> ⚠️ `.gitignore` 已默认忽略 `anchor_front.jpg`、`expressions/*.jpg`、`brand.json` 与 `voice_profile.md`，防止你在 Fork 后误把私人照片提交到公开仓库。
