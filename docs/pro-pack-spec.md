# Open vs Pro Creative Pack (¥39.99)

<sub>SPECIFICATION &amp; RELEASE CHECKLIST</sub>

## 1. Edition Matrix

| Capability | Open Edition (MIT) | Pro Creative Pack (¥39.99 一次性买断) |
| :--- | :---: | :---: |
| `creator_profile/` 身份入口（1 张正脸照起步 / 可选表情母版） | ✓ | ✓ |
| 完整 `M01–M10` 管线（抓取 / 写稿核查 / 粗剪 / 合成 / 质检） | ✓ | ✓ |
| 8 套 0–6f 实心快切转场（`transitions.py`） | ✓ | ✓ |
| M09 26 道自动质检硬闸 | ✓ | ✓ |
| 动态封面形态库（`M10`） | **5 套**基础形态（跨 3 槽位） | **全量 53 套形态 + 可视化离线画廊 HTML** |
| 自研 2.5D 杂志动效版式 | **4 套**（`L01` / `L05` / `L08` / `L13`） | **全量 15 套 2.5D 版式** |
| 自研 Three.js 3D 玩具模具 | **2 套**（流水线轨道 / 翻转盒） | **全量 10 套 3D 模具** |
| 质检阈值预设（`qc_presets.json`） | 基础默认 | 多轮实片调优预设与精简提示词规则 |
| 后续更新 | GitHub Issues / PR | 扩展包分发频道同步更新 |

> 注：所有 2.5D 版式与 3D 玩具模具均为基于 HTML/CSS/JS 与 MIT `three.min.js` 的纯代码自研实现，无外部 `.glb / .obj / .fbx` 模型文件。

## 2. Pre-Release Security & Compliance Checklist

1. **零真人照片**：确认仓库无个人锚点照、表情母版原图或未脱敏人像源文件；演示封面仅使用 AI 生成的虚构角色。
2. **零密钥与私有环境**：全局检索确认无 `API_KEY`、`sk-`、Cookie、本机网关 IP 或私有端口。
3. **零私人稿件与未授权音频**：仅保留 `assets/brand/` 与 `assets/demos/` 脱敏演示资产。
4. **验证免费/商业边界**：确认 `templates/free/` 仅包含 5 套基础封面形态，未将 Pro 53 套库或完整 15×2.5D / 10×3D 资产误提交至公开分支。
5. **配置购买链接**：发布时在 `README.md` 与 `templates/pro/README.md` 替换正式购买/发货链接（建议注明币种 ¥39.99 人民币，若面向海外可同步提供美元定价说明）。
6. **内嵌 3:4 演示视频**：在 GitHub 网页端编辑 `README.md` 时直接拖入 `assets/demos/demo-reel-3x4.mp4`，生成原生可播放 `<video>` 区块。
