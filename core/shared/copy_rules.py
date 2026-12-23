"""M06/M07/M08/M09 统一屏幕文案精炼、不断词折行与硬编码假数据拦截真相源.

职责：
1. 严禁从口播 ASR 原句按固定字数机械切片（如「大字的这/种造型光」「偏滑流推/荐类的平」）。
2. 提供语义短语提取（2–8 字完整 Bullet Point / 独立短语）、不断词折行（按词界/标点/显式换行，绝不劈开双字词）。
3. 拦截口语碎词、尾虚字/半词截断、非法跨行劈词。
4. 拦截硬编码演示假数据/串题占位词（如 `clipflow.app`、`免费版 0 永久免费`、`每月 200 次执行`）及禁用硬编码 FredTalk 模板（如 `T18c-ProductPage-3x4`）。
"""
from __future__ import annotations

import json
import re
from typing import Any

# ---------------------------------------------------------------------------
# 1. 硬编码假数据模板与强领域 FredTalk 门控规则
# ---------------------------------------------------------------------------

# JSX 内部写死了不可通过 props 替换的演示假数据/假定价/假 URL，严禁进入任何生产排片或渲染
HARDCODED_UNSAFE_FREDTALK: frozenset[str] = frozenset({
    "T18c-ProductPage-3x4",
})

# 强领域专用 FredTalk 组件：仅当口播确实命中对应领域词且全部展示字段均由当期真实内容显式提供时才允许选用
DOMAIN_GATED_FREDTALK: dict[str, tuple[str, ...]] = {
    "T14c-PriceLand-3x4": ("价格", "定价", "月费", "年费", "订阅", "收费", "免费版", "付费", "费用", "会员", "套餐", "外卖钱"),
    "T15i-PlanTable-3x4": ("价格", "定价", "套餐", "档位", "免费版", "专业版", "会员", "订阅", "版本对比"),
    "T15d-CostLedger-3x4": ("成本", "账单", "开销", "花费", "费用", "预算", "支出", "合计", "明细"),
    "T17b-TerminalRun-3x4": ("命令", "终端", "代码", "脚本", "github", "git", "cli", "python", "安装", "部署"),
    "T18d-RepoCard-3x4": ("开源", "仓库", "github", "repo", "stars", "星标"),
}

# FredTalk / 模板默认假词黑名单（若未在当期脚本 / fact_check / topic 中出现，严禁出现在 props 或成片画面中）
HARDCODED_FAKE_PATTERNS: tuple[str, ...] = (
    "clipflow.app",
    "clipflow.ai",
    "clipflow-saas",
    "clipflow",
    "每月 200 次执行",
    "每月200次执行",
    "免费版 0 永久免费",
    "永久免费",
    "核心功能全开放",
    "社区支持",
    "fredtalk-site",
    "vitest run",
    "看 3 分钟演示",
    "本月新增用户",
    "每周平均省下",
    "为什么独立开发者用它",
    "国内外包/买断",
    "海外 AI 订阅制",
    "海外 AI 剪辑工具拆解",
    "实收订阅流水 · 2026.11",
    "开源平替订阅月费",
    "AI 工具月度账单（2026.11）",
    "推荐 Copy",
)

# ---------------------------------------------------------------------------
# 2. 口语碎词、虚字截断与不断词劈开检测词表
# ---------------------------------------------------------------------------

# 严禁出现在屏幕 MG 大字 / 标题 / 副标 / Bullet / sticker_label / overlay 的口语碎词
FORBIDDEN_SPOKEN_FILLERS: tuple[str, ...] = (
    "就是",
    "然后",
    "那种",
    "这种",
    "其实",
    "所以说",
    "基本上",
    "也就是说",
    "实际上",
    "比如说",
    "一般而言",
    "这个时候",
    "为啥",
    "甚至是",
    "所以这样子",
    "并且还有",
    "那先",
    "那这",
    "那就",
    "那你",
    "那我",
    "那他",
    "那第",
    "那很",
    "那每",
    "那把",
    "那偏",
    "那它",
    "那一",
    "那具",
    "啊",
    "呢",
    "嘛",
)

# 严禁作为完整短语结尾的悬空虚字（白名单合法词尾除外）
DANGLING_TAIL_CHARS: frozenset[str] = frozenset(
    "的了这种和与在把被给向对从于或及就也都还又再而但却很太更最每哪什为啥怎我你他她它们有没不让做出"
)

# 允许以上述字结尾的完整合法双字词白名单（避免误伤）
VALID_TAIL_BIGRAMS: frozenset[str] = frozenset({
    "目的", "标的", "美的", "里的", "有的",
    "各种", "多种", "三种", "十种", "品种", "物种", "语种", "变种", "菌种",
    "平和", "总和", "中和", "饱和", "温和", "柔和", "谐和", "亲和",
    "参与", "赋予", "给予", "赠与",
    "存在", "内在", "外在", "实在", "自在", "所在", "健在",
    "把握", "一把", "手把", "火把",
    "植被", "棉被",
    "给力", "供给", "补给", "配给", "自给",
    "方向", "走向", "导向", "风向", "意向", "倾向", "动向", "流向", "靶向", "反向", "正向", "横向", "纵向", "双向", "单向", "定向", "面向",
    "对比", "对齐", "对应", "对手", "对决", "绝对", "相对", "配对", "针对", "核对", "校对", "比对", "成对",
    "跟从", "服从", "顺从", "盲从", "随从", "从零",
    "处于", "属于", "大于", "小于", "优于", "基于", "终于", "至于", "等于", "高于", "低于", "多于", "少于", "便于", "易于", "敢于", "善于",
    "以及", "普及", "触及", "涉及", "波及", "危及", "企及", "提及", "顾及",
    "成就", "造就", "迁就", "将就", "依旧", "早就", "本就", "练就",
    "全都", "大都", "首都", "古都", "魔都", "帝都", "全都",
    "归还", "返还", "退还", "偿还", "生还", "往还",
    "交叉", "分叉",
    "不再", "一再",
    "反而", "从而", "进而", "继而", "偶而",
    "不但", "非但",
    "的确", "准确", "精确", "明确", "正确", "真确", "确确",
    "更强", "更快", "更高", "更好", "更稳", "更新", "更省", "更多", "更少", "更低", "更近",
    "最好", "最快", "最强", "最优", "最新", "最初", "最后", "最低", "最高", "最简", "最稳", "最省", "最多", "最少",
    "核心", "作为", "因为", "成为", "行为", "认为", "以为", "无为", "有为", "人为",
    "所有", "拥有", "原有", "私有", "自有", "固有", "共有", "自我",
    "推出", "输出", "产出", "导出", "直出", "突出", "看出", "写出", "拍出", "留出", "露出",
    "操作", "制作", "合作", "工作", "动作", "写作", "创作", "原作", "运作",
    "让步", "转让", "礼让",
    "不然", "绝不", "永不", "并不",
    "才能", "可能", "性能", "功能", "技能", "智能", "全能", "赋能", "潜能",
    "学会", "机会", "体会",
})

# 严禁作为屏幕大字/标题/标签出现的无观点开场寒暄与模板钩子词
FORBIDDEN_EMPTY_HOOK_PHRASES: tuple[str, ...] = (
    "先别划走",
    "别划走",
    "不要划走",
    "点赞收藏",
    "关注我",
    "今天分享",
    "大家好",
    "听我说",
)

# 严禁作为短标题/短标签/单行短词整词出现的空泛无观点名词或残缺动作词
BARE_VAGUE_STUB_WORDS: frozenset[str] = frozenset({
    "一期",
    "平台",
    "玩法",
    "回到",
    "手上",
    "一切",
    "东西",
    "地方",
    "初拿",
})

# 严禁作为完整短语结尾的残缺半词特征（例如「第一步核心资」「播率的抖」「荐类的平」「跟着你自」「到六个名」「能火爆他」「词里面必」「真实的照」「甚至是完」）
TRUNCATED_SUFFIX_PATTERNS: tuple[str, ...] = (
    r"核心资$",
    r"张基$",
    r"一个去$",
    r"这里面有$",
    r"里面必$",
    r"词出来$",
    r"跟着你自$",
    r"到六个名$",
    r"能火爆他$",
    r"播率的抖$",
    r"荐类的平$",
    r"甚至是完$",
    r"真实的照$",
    r"片你需要$",
    r"大字的这$",
    r"种造型光$",
    r"偏滑流推$",
    r"务的我就$",
    r"拿我自己$",
    r"象为什么$",
    r"去做这个$",
    r"所以最稳$",
    r"也能做出$",
    r"有了这几$",
    r"去加$",
    r"会默认$",
    r"只放[一二两三四五六七八九十]$",
    r"^[到至][一二两三四五六七八九十]$",
    r"直接拿$",
    r"直接套$",
    r"封面上$",
    r"光影上$",
    r"懒得$",
    r"是先$",
    r"换成$",
    r"回到$",
    r"类的$",
    r"偏滑流推荐类$",
    r"质感全部$",
    r"一张是一个$",
    r"实测[:：]\s*\d+$",
    r"任何$",
    r"怎么$",
    r"为什么$",
    r"做出$",
    r"没有$",
    r"他们$",
    r"我们$",
    r"你们$",
    r"一般而言$",
    r"这个时候$",
    r"的[平抖照名自他必完去基资]$",
    r"[之的]这$",
)
_RE_TRUNCATED_SUFFIXES = tuple(re.compile(p) for p in TRUNCATED_SUFFIX_PATTERNS)

# 严禁被 `/` 或 `\n` 硬劈开的常见双字中文词（一旦上行末字 + 下行首字命中，立即判为非法断词折行）
UNSPLITTABLE_BIGRAMS: frozenset[str] = frozenset({
    "这种", "那种", "推荐", "平台", "完播", "抖音", "照片", "提示", "必须", "几个",
    "出来", "名字", "自己", "服务", "形象", "火爆", "他们", "光影", "造型", "规则",
    "核心", "资产", "基础", "模板", "封面", "表情", "母版", "人物", "描边", "贴纸",
    "信息", "流量", "关注", "视频", "标题", "配色", "字体", "脚本", "创意", "派生",
    "差异", "流程", "步骤", "工具", "系统", "方案", "数据", "指标", "用户", "产品",
    "界面", "功能", "成本", "收益", "效率", "方法", "问题", "解决", "关键", "直接",
    "真实", "免费", "完整", "自动", "情绪", "张力", "塑料", "质感", "平光", "柔光",
    "棚拍", "蜡黄", "皮肤", "光泽", "外圈", "纯白", "反差", "撕裂", "钩子", "点击",
    "结构", "审美", "道理", "正脸", "锚点", "脸型", "骨感", "锁死", "惊讶", "捂头",
    "怒火", "冲天", "诀窍", "演播", "后置", "直出", "随手", "活人", "漫剧", "假象",
    "二图", "后期", "顶部", "宽度", "风格", "标准", "口播", "炸裂", "词汇", "注视",
    "截图", "保存", "分析", "动作", "原因", "同款", "拆解", "构图", "景别", "设定",
    "图层", "搭配", "创造", "能力", "形态", "框架", "整理", "打包", "外卖", "新手",
    "老板", "中小", "自媒", "媒体", "小红", "红书", "正片", "本身", "滑流", "曝光",
    "开源", "代码", "终端", "部署", "接口", "模型", "算力", "架构", "推理", "算法",
    "工作", "流水", "闭环", "巡检", "监控", "看板", "预警", "准确", "精度", "稳定",
    "预算", "利润", "毛利", "营收", "增长", "同比", "环比", "对比", "取舍", "误区",
    "正解", "权衡", "风险", "实测", "核验", "验真", "落地", "执行", "复盘", "一线",
    "观察", "判断", "结论", "要点", "痛点", "亮点", "特点", "卖点", "重点", "难点",
    "搞定", "生图", "图法", "写死", "死板", "起步", "正经", "截帧", "保存", "参考",
    "实操", "参数", "二图",
})

# 严禁作为独立短语开头的残缺碎片字（合法双字词头除外）
DANGLING_HEAD_CHARS: frozenset[str] = frozenset("的了种片个播荐务象些样头")
VALID_HEAD_BIGRAMS: frozenset[str] = frozenset({
    "个人", "个性", "个体", "个别", "个案",
    "片段", "片头", "片尾", "片场", "片源",
    "种子", "种类", "种草",
    "播放", "播客", "播报",
    "务必", "务实",
    "象限", "象征", "象牙",
    "样式", "样子", "样本", "样板", "样张",
    "头像", "头图", "头部", "头条", "头号", "头顶", "头脑",
    "一些", "这些", "那些", "哪些",
})

# ---------------------------------------------------------------------------
# 3. 语义短语提取与不断词折行
# ---------------------------------------------------------------------------

_STOP_PHRASES: frozenset[str] = frozenset({
    "这个", "那个", "这些", "那些", "因为", "所以", "但是", "不过", "其实", "已经",
    "还是", "可以", "能够", "需要", "直接", "完全", "非常", "真的", "我们", "他们",
    "你们", "自己", "什么", "怎么", "为什么", "如果", "只要", "然后", "而且", "或者",
    "就是", "没有", "不是", "这样", "那样", "一套", "一个", "很多", "大家", "里面",
    "这种", "那种", "所以说", "也就是说", "基本上", "实际上", "比如说", "为啥",
    "对不对", "一般而言", "这个时候", "别忘记", "你可以", "你需要", "我觉得",
})

# 切分口播成自然意群的边界（标点 + 口语连接词 + 强虚词），避免机械 4 字硬切；保护否定副词「并不」
_CLAUSE_SPLIT_RE = re.compile(
    r"[，。！？、；：,.\s/｜|]+|"
    r"(?:所以这样子|也就是说|所以说|实际上|基本上|比如说|一般而言|这个时候|如果说|并且还有|"
    r"然后|而且|但是|不过|其实|所以|就是|比如|因为|如果|只要|哪怕|虽然|另外|但是你|那么你|你可以|你需要|你要把|你先)"
)

_INNER_PARTICLE_SPLIT_RE = re.compile(r"[的了把在给向对从于或及和与]+")

_NEGATION_PREFIX_TOKENS: tuple[str, ...] = ("并不", "不是", "没有", "不要", "未能", "无法", "别")
_EXPLICIT_NEGATION_MARKERS: tuple[str, ...] = ("✗", "×", "✘", "忌", "禁", "勿", "避坑", "反例")
_RE_STUTTER_DUP = re.compile(r"([\u4e00-\u9fff]{2,4})\1")
_RE_PREFIX_SUFFIX_DUP = re.compile(r"([\u4e00-\u9fff]{2,4})[\u4e00-\u9fff]{1,2}\1")


def is_valid_tail(text: str) -> bool:
    """判断中文短语结尾是否落在完整语义词上（而非悬空虚字或半截残词）。"""
    s = str(text or "").strip()
    if not s:
        return False
    # 剥离末尾允许的符号（如 +、%、✓、!、?）
    core = s.rstrip("+%✓✗×!?！？· ")
    if not core:
        return False
    # 若结尾是 ASCII/数字（如 90%, AI, 30种+ -> 30种），单独检查
    last = core[-1]
    if last in DANGLING_TAIL_CHARS:
        # 特殊豁免：数字 + 种（如 10种 / 20种 / 30种）
        if last == "种" and len(core) >= 2 and (core[-2].isdigit() or core[-2] in "一二三四五六七八九十多各几数"):
            pass
        elif len(core) >= 2 and core[-2:] in VALID_TAIL_BIGRAMS:
            pass
        else:
            return False
    for rx in _RE_TRUNCATED_SUFFIXES:
        if rx.search(core):
            return False
    return True


def has_split_bigram_across_lines(text: str) -> list[str]:
    """检测多行（含 `/` 或 `\n`）连接处是否把常见双字词硬劈成两行。"""
    s = str(text or "").strip()
    if not any(sep in s for sep in ("/", "\n", "｜", "|")):
        return []
    parts = [p.strip() for p in re.split(r"[/\n｜|]+", s) if p.strip()]
    hits: list[str] = []
    for a, b in zip(parts, parts[1:]):
        if not a or not b:
            continue
        # 跳过带标点/勾号/数字的正常结构分隔，例如 "10种/20种" 或 "核心✓ / 核验✓"
        ca = a.rstrip("✓✗×· ")
        cb = b.lstrip("✓✗×· ")
        if not ca or not cb:
            continue
        pair = ca[-1] + cb[0]
        if pair in UNSPLITTABLE_BIGRAMS:
            hits.append(f"跨行劈词「{pair}」({a} / {b})")
        elif ca[-1] in DANGLING_TAIL_CHARS and not is_valid_tail(ca):
            hits.append(f"上行虚字断尾({a} / {b})")
        elif cb[0] in DANGLING_HEAD_CHARS and len(cb) >= 2 and cb[:2] not in VALID_HEAD_BIGRAMS:
            hits.append(f"下行残头断词({a} / {b})")
    return hits


def check_copy_phrase_issues(
    text: str,
    *,
    field: str = "",
    allow_long_sentence: bool = False,
    spoken_text: str = "",
) -> list[str]:
    """对单条屏幕文案执行全面可读性校验：口语碎词 / 空洞开场词 / 残词截断 / 重复叠词 / 吞否定词 / 非法断词折行。"""
    s = str(text or "").strip()
    if not s:
        return []
    # 纯英文/代码命令/纯数字单位跳过中文口语检测
    han_chars = re.findall(r"[\u4e00-\u9fff]", s)
    if not han_chars:
        return []

    issues: list[str] = []

    # 1. 跨行劈词检测（针对 `/` 或 `\n` 分隔的双行文案，如 sticker_label）
    issues.extend(has_split_bigram_across_lines(s))

    # 1b. 无观点口播寒暄/钩子词拦截
    for hk in FORBIDDEN_EMPTY_HOOK_PHRASES:
        if hk in s:
            issues.append(f"含无观点口播寒暄/钩子词「{hk}」")
            break

    # 2. 口语碎词检测
    for fl in FORBIDDEN_SPOKEN_FILLERS:
        if fl in s:
            # 对单字语气词「啊/呢/嘛」，只要出现即判口语碎词
            issues.append(f"含口语虚词「{fl}」")
            break

    # 3. 逐行检查尾虚字/残词截断、残缺开头、裸泛词、叠词与吞否定词反转语义
    lines = [ln.strip() for ln in re.split(r"[/\n｜|]+", s) if ln.strip()]
    spoken_compact = re.sub(r"[\s，。！？、；：,.;:!?\"'“”‘’]+", "", str(spoken_text or ""))

    if len(lines) >= 2:
        norm_lines = [ln.rstrip("✓✗×。！？，、· ").strip("上下里中外") for ln in lines]
        for idx_a in range(len(norm_lines)):
            for idx_b in range(idx_a + 1, len(norm_lines)):
                if len(norm_lines[idx_a]) >= 2 and norm_lines[idx_a] == norm_lines[idx_b]:
                    issues.append(f"双行标签同义重复「{lines[idx_a]} / {lines[idx_b]}」")
                    break

    for ln in lines:
        ln_han = re.findall(r"[\u4e00-\u9fff]", ln)
        if not ln_han:
            continue
        # 去掉末尾 ✓ / 标点
        ln_core = ln.rstrip("✓✗×。！？，、· ")
        if not ln_core:
            continue
        if not is_valid_tail(ln_core):
            issues.append(f"尾部虚字或残词截断「{ln}」")
        if ln_core[0] in DANGLING_HEAD_CHARS and len(ln_core) >= 2 and ln_core[:2] not in VALID_HEAD_BIGRAMS:
            issues.append(f"行首残缺碎字「{ln}」")
        # 针对短标签/标题字段（非 caption/note/body/subtitle 长句），额外拦截纯单字或空泛裸词
        if not allow_long_sentence:
            if len(ln_core) == 1 and len(ln_han) == 1:
                issues.append(f"孤立单字「{ln}」")
            if ln_core in BARE_VAGUE_STUB_WORDS:
                issues.append(f"空泛无观点单词「{ln}」")
        # 检测结巴重复叠词（如「工作流程工作流」「字体配色字体」）
        ln_han_only = "".join(ln_han)
        if len(ln_han_only) >= 5 and (
            _RE_STUTTER_DUP.search(ln_han_only) or _RE_PREFIX_SUFFIX_DUP.search(ln_han_only)
        ):
            issues.append(f"文案重复叠词「{ln}」")
        # 检测直切口播且吞掉前置否定词导致句意反转（如「并不一样像B站小红书」->「一样像B站小红书」）
        ln_compact = re.sub(r"[\s，。！？、；：,.;:!?\"'“”‘’✓✗×·]+", "", ln_core)
        if spoken_compact and len(ln_compact) >= 4:
            pos = spoken_compact.find(ln_compact)
            if pos >= 1:
                prev_win = spoken_compact[max(0, pos - 2) : pos]
                has_neg_inside = any(neg in ln_compact for neg in _NEGATION_PREFIX_TOKENS) or any(
                    mk in ln for mk in _EXPLICIT_NEGATION_MARKERS
                )
                if not has_neg_inside:
                    for neg in _NEGATION_PREFIX_TOKENS:
                        if prev_win.endswith(neg):
                            issues.append(f"直切口播且吞掉否定词「{neg}」导致句意反转「{ln}」")
                            break

    return issues


def strip_spoken_fillers(text: str) -> str:
    """去除口语连接词与前后缀碎词，不做固定字数机械截断。"""
    s = str(text or "").strip()
    for fl in sorted(FORBIDDEN_SPOKEN_FILLERS, key=len, reverse=True):
        s = s.replace(fl, " ")
    s = re.sub(r"\s+", " ", s).strip(" ，。！？、；：,.-")
    return s


def trim_semantic_phrase(text: str, max_len: int = 8) -> str:
    """将短语裁剪到 <= max_len，严禁在双字词中间硬砍或停在虚字/残词上。"""
    s = strip_spoken_fillers(text)
    if not s:
        return ""
    if len(s) <= max_len and is_valid_tail(s):
        return s

    # 优先按标点/空格/冒号切出完整前段
    parts = [p.strip() for p in re.split(r"[，。！？、；：:,|\s]+", s) if p.strip()]
    for p in parts:
        if 2 <= len(p) <= max_len and is_valid_tail(p):
            return p

    # 再按虚词边界切分，取最贴近 max_len 的完整意群
    sub_parts = [p.strip() for p in _INNER_PARTICLE_SPLIT_RE.split(parts[0] if parts else s) if len(p.strip()) >= 2]
    for sp in sub_parts:
        if 2 <= len(sp) <= max_len and is_valid_tail(sp):
            return sp

    # 若仍超长，在 <= max_len 内向左回退，避开 UNSPLITTABLE_BIGRAMS 切点、英文单词切点与 DANGLING_TAIL_CHARS
    cand = (sub_parts[0] if sub_parts else (parts[0] if parts else s))
    if len(cand) > max_len:
        cut_pos = max_len
        while cut_pos >= 2:
            # 避开把英文单词或数字切半（如 Skill -> Skil）
            if cut_pos < len(cand) and re.match(r"[A-Za-z0-9]", cand[cut_pos - 1]) and re.match(r"[A-Za-z0-9]", cand[cut_pos]):
                cut_pos -= 1
                continue
            # 若 cut_pos 刚好把 cand[cut_pos-1 : cut_pos+1] 这个双字词劈开，往左退 1 字
            if cut_pos < len(cand) and cand[cut_pos - 1 : cut_pos + 1] in UNSPLITTABLE_BIGRAMS:
                cut_pos -= 1
                continue
            piece = cand[:cut_pos].rstrip(" ，。！？、；：,.-")
            if len(piece) >= 2 and is_valid_tail(piece) and not check_copy_phrase_issues(piece):
                return piece
            cut_pos -= 1
        return ""
    cand = cand.rstrip("的了这种和与在把被给向对从于或及，。！？、；： ")
    return cand


def extract_semantic_phrases(
    text: str,
    *,
    min_len: int = 2,
    max_len: int = 8,
    max_items: int = 6,
) -> list[str]:
    """从口播句中按语义边界提取 2–8 字完整可读短语（绝不使用 4 字贪婪正则硬切）。"""
    raw = str(text or "").strip()
    if not raw:
        return []
    clauses = [c.strip() for c in _CLAUSE_SPLIT_RE.split(raw) if c.strip()]
    out: list[str] = []
    seen: set[str] = set()

    def _add(cand: str) -> None:
        c = strip_spoken_fillers(cand)
        # 去掉开头单个虚字
        while len(c) > 2 and c[0] in DANGLING_HEAD_CHARS:
            c = c[1:]
        c = c.strip(" ，。！？、；：,.-")
        if not c or len(c) < min_len:
            return
        if len(c) > max_len:
            c = trim_semantic_phrase(c, max_len)
        if not c or len(c) < min_len or len(c) > max_len:
            return
        if c in _STOP_PHRASES or c in seen:
            return
        if check_copy_phrase_issues(c):
            return
        seen.add(c)
        out.append(c)

    for cl in clauses:
        # 1. 先尝试按虚词切出紧凑名词/动宾短语
        pieces = [p.strip() for p in _INNER_PARTICLE_SPLIT_RE.split(cl) if len(p.strip()) >= 2]
        for p in pieces:
            if len(p) <= max_len:
                _add(p)
            else:
                # 在长无标点串中优先匹配词典中的完整词组，避免把双字词硬劈
                matched_spans = _extract_dictionary_phrases(p, min_len=min_len, max_len=max_len)
                if matched_spans:
                    for ms in matched_spans:
                        _add(ms)
                else:
                    _add(trim_semantic_phrase(p, max_len))
            if len(out) >= max_items:
                return out
    return out


def _extract_dictionary_phrases(chunk: str, *, min_len: int = 2, max_len: int = 8) -> list[str]:
    """在无标点长中文串里优先按 UNSPLITTABLE_BIGRAMS 词界拼接 2–max_len 字完整短语。"""
    s = str(chunk or "")
    n = len(s)
    if n <= max_len:
        return [s] if len(s) >= min_len else []

    # 简单贪婪分词：优先匹配 2 字已知完整词，其次 1 字单字
    tokens: list[str] = []
    i = 0
    while i < n:
        # 连续英文/数字整体作为一个 token
        m_en = re.match(r"[A-Za-z0-9.%+-]+", s[i:])
        if m_en:
            tokens.append(m_en.group(0))
            i += len(m_en.group(0))
            continue
        if i + 2 <= n and s[i : i + 2] in UNSPLITTABLE_BIGRAMS:
            tokens.append(s[i : i + 2])
            i += 2
            continue
        tokens.append(s[i])
        i += 1

    # 将连续的 2 字实词聚合成 2–max_len 字短语
    phrases: list[str] = []
    buf = ""
    for tok in tokens:
        if len(tok) == 1 and tok in DANGLING_TAIL_CHARS | DANGLING_HEAD_CHARS:
            if len(buf) >= min_len:
                phrases.append(buf)
            buf = ""
            continue
        if len(buf) + len(tok) <= max_len:
            buf += tok
        else:
            if len(buf) >= min_len:
                phrases.append(buf)
            buf = tok
    if len(buf) >= min_len:
        phrases.append(buf)
    return phrases


def wrap_chinese_no_split(text: str, max_chars_per_line: int = 8) -> list[str]:
    """语义不断词折行：优先按显式 `\\n`/`/` 分行，超长时只在词界折行，绝不劈开双字词或英文词。"""
    raw = str(text or "").strip()
    if not raw:
        return []
    if any(sep in raw for sep in ("\n", "/", "｜", "|")):
        return [p.strip() for p in re.split(r"[\n/｜|]+", raw) if p.strip()]
    if len(raw) <= max_chars_per_line:
        return [raw]

    # 按标点先拆
    punct_parts = [p.strip() for p in re.split(r"[，。！？、；：,]+", raw) if p.strip()]
    if len(punct_parts) >= 2 and all(len(p) <= max_chars_per_line for p in punct_parts):
        return punct_parts

    # 按完整词 token 流折行，绝不把 UNSPLITTABLE_BIGRAMS 劈开
    tokens: list[str] = []
    i = 0
    n = len(raw)
    while i < n:
        m_en = re.match(r"[A-Za-z0-9.%+-]+", raw[i:])
        if m_en:
            tokens.append(m_en.group(0))
            i += len(m_en.group(0))
            continue
        if raw[i].isspace():
            i += 1
            continue
        if i + 2 <= n and raw[i : i + 2] in UNSPLITTABLE_BIGRAMS:
            tokens.append(raw[i : i + 2])
            i += 2
            continue
        tokens.append(raw[i])
        i += 1

    lines: list[str] = []
    cur = ""
    for tok in tokens:
        if cur and len(cur) + len(tok) > max_chars_per_line:
            lines.append(cur)
            cur = tok
        else:
            cur += tok
    if cur:
        lines.append(cur)
    return lines


def find_hardcoded_fake_hits(
    text_or_obj: Any,
    *,
    allowed_corpus: str = "",
) -> list[str]:
    """检查 props / 文本中是否出现未在当期脚本/台账/topic 中出现过的 FredTalk 硬编码假数据。"""
    blob = (
        text_or_obj
        if isinstance(text_or_obj, str)
        else json.dumps(text_or_obj, ensure_ascii=False)
    )
    low_blob = blob.lower()
    low_corpus = str(allowed_corpus or "").lower()
    hits: list[str] = []
    for pat in HARDCODED_FAKE_PATTERNS:
        p_low = pat.lower()
        if p_low in low_blob and p_low not in low_corpus:
            hits.append(pat)
    return hits


def check_fredtalk_domain_gate(template_id: str, spoken_text: str) -> str | None:
    """校验 FredTalk 组件准入：禁用硬编码组件，强领域组件必须命中当句口播关键词。"""
    tid = str(template_id or "").strip()
    if tid in HARDCODED_UNSAFE_FREDTALK:
        return f"模板 {tid} 含不可替换的硬编码假页面/假定价数据（clipflow.app），严禁使用"
    if tid in DOMAIN_GATED_FREDTALK:
        kws = DOMAIN_GATED_FREDTALK[tid]
        low = str(spoken_text or "").lower()
        if not any(kw in low for kw in kws):
            return f"强领域模板 {tid} 未命中当句口播领域关键词({', '.join(kws[:5])})，禁止串题复用"
    return None


# ---------------------------------------------------------------------------
# 5. 生产实证内容质量共享解析器（供 M06 / M09 单源复用，零反向依赖）
# ---------------------------------------------------------------------------

try:
    import jieba as _jieba_shared  # type: ignore[import-untyped]
except ImportError:
    _jieba_shared = None

_CN_DIGIT_MAP: dict[str, int] = {
    "零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
    "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
}
_CN_UNIT_MAP: dict[str, int] = {"十": 10, "百": 100, "千": 1000}
_RE_CN_NUM = re.compile(r"[一二两三四五六七八九十百千万亿]+")
_RE_ARABIC_NUM = re.compile(r"\d+(?:,\d{3})*(?:\.\d+)?")
_RE_ARABIC_SCALE = re.compile(r"(\d+(?:\.\d+)?)\s*([万亿])")

# 实证 AI 空词表（注意：不全局封杀本频道合法主题词「自动化」，仅拦截明确 AI 腔空词与空洞 stamp）
EMPIRICAL_AI_SLOP_PHRASES: tuple[str, ...] = (
    "强封面驱动差异",
    "实操方法论",
    "质感分水岭",
    "视觉张力",
    "高效派生",
    "质量极高",
    "效果极好",
    "极具张力",
    "打造极强点击吸引力",
    "干货直出",
    "核心前提",
    "稳妥起步",
    "无缝填入",
    "轻资产高复用",
)
EMPIRICAL_ABSTRACT_SLOP_RE = re.compile(
    r"(?:方法论|驱动力|分水岭|新范式|矩阵化|全景图|天花板|赋能层|全链路)"
)
FORBIDDEN_TEMPLATE_PLACEHOLDERS: tuple[str, ...] = (
    "环节1流转",
    "环节2流转",
    "环节3流转",
    "环节一自动推进",
    "环节二自动推进",
    "环节三自动推进",
    "结果输出",
    "轻资产高复用",
    "输入采集",
    "自动处理",
)
NEGATIVE_POLARITY_CUES: tuple[str, ...] = (
    "反例", "误区", "避坑", "千万别", "不要", "别直接", "别拿", "别用", "最怕",
    "没人点", "没有人点", "没人点击", "没人看", "白搭", "没流量", "完播崩", "划走了",
    "死板", "塑料", "雷同", "蜡黄", "太假", "违和", "翻车", "踩坑", "陷阱", "光感差",
    "堆砌", "堆满", "糊成一团", "没重点", "扎心", "痛点", "失败", "错在", "白做", "廉价", "假光",
)
FOUR_CHAR_COLON_RE = re.compile(r"^[\u4e00-\u9fff]{4}[：:]")
FOUR_CHAR_COUPLET_RE = re.compile(r"^[\u4e00-\u9fff]{4}\s*/\s*[\u4e00-\u9fff]{4}$")
DANGLING_PRONOUN_HEAD_RE = re.compile(r"^(?:后者|前者|它|它们|这个|这种|那个|那种|一句话|这样|那样)")
FILLER_STICKER_HEAD_RE = re.compile(r"^(?:这个|那个|这种|那种|特别|非常|方法特别|出来|任何|一些)")
EMPTY_HOOK_KICKERS: tuple[str, ...] = ("别急着划走", "先别划走", "别划走", "今天分享", "大家好", "欢迎来到")


def parse_chinese_numeral(raw: str) -> int | None:
    """将中文数字（覆盖 十/百/千/万/亿，如 五十三 / 十五万 / 四百五十万）解析为整数。"""
    s = str(raw or "").strip()
    if not s or not all(ch in _CN_DIGIT_MAP or ch in _CN_UNIT_MAP or ch in ("万", "亿") for ch in s):
        return None
    if s in _CN_DIGIT_MAP:
        return _CN_DIGIT_MAP[s]

    def _parse_sec(sec: str) -> int:
        total, cur = 0, 0
        for ch in sec:
            if ch in _CN_DIGIT_MAP:
                cur = _CN_DIGIT_MAP[ch]
            elif ch in _CN_UNIT_MAP:
                total += (cur if cur != 0 else 1) * _CN_UNIT_MAP[ch]
                cur = 0
        return total + cur

    total_all = 0
    rem = s
    if "亿" in rem:
        left, rem = rem.split("亿", 1)
        total_all += (_parse_sec(left) or 1) * 100_000_000
    if "万" in rem:
        left, rem = rem.split("万", 1)
        total_all += (_parse_sec(left) or 1) * 10_000
    if rem:
        total_all += _parse_sec(rem)
    return total_all if total_all > 0 else None


def extract_spoken_number_tokens(text: str) -> set[str]:
    """抽取文本中阿拉伯数字与中文数字的标准核心值（支持 15万/450万/五十三）。"""
    s = str(text or "")
    out: set[str] = set()
    for m in _RE_ARABIC_NUM.finditer(s):
        core = m.group(0).replace(",", "")
        if len(core) == 4 and core.startswith("202"):
            continue
        out.add(core.rstrip("0").rstrip(".") if "." in core else core)
    for m in _RE_ARABIC_SCALE.finditer(s):
        try:
            base = float(m.group(1))
            scale = 10_000 if m.group(2) == "万" else 100_000_000
            val = base * scale
            out.add(str(int(val)) if val.is_integer() else str(val))
            out.add(m.group(1))
        except ValueError:
            pass
    for m in _RE_CN_NUM.finditer(s):
        tok = m.group(0)
        end_pos = m.end()
        nxt = s[end_pos : end_pos + 1]
        if tok == "一" and nxt in ("般", "直", "起", "下", "点", "定", "样", "套", "些", "旦", "味", "边", "面", "致", "贯", "眼", "张", "步", "个", "句", "次", "回", "切"):
            continue
        if tok == "两" and nxt in ("类", "种", "套", "边", "头", "者", "面", "侧", "端", "步"):
            continue
        val = parse_chinese_numeral(tok)
        if val is not None:
            if nxt == "成" and 1 <= val <= 9:
                out.add(str(val * 10))
                continue
            out.add(str(val))
            if val >= 10_000 and val % 10_000 == 0:
                out.add(str(val // 10_000))
    return out


def is_cross_beat_word_split(prev_text: str, next_text: str) -> bool:
    """检测相邻两拍边界是否把双字或多字中文词硬劈开（如 视|频、服|务）。"""
    a = str(prev_text or "").rstrip()
    b = str(next_text or "").lstrip()
    if not a or not b or a[-1] in "，。！？、；：,.!?;:":
        return False
    pair = a[-1] + b[0]
    if not re.match(r"^[\u4e00-\u9fff]{2}$", pair):
        return False
    if pair in UNSPLITTABLE_BIGRAMS:
        return True
    if _jieba_shared is not None:
        window = a[-4:] + b[:4]
        split_pos = len(a[-4:])
        cur_pos = 0
        for tok in _jieba_shared.lcut(window):
            nxt_pos = cur_pos + len(tok)
            if cur_pos < split_pos < nxt_pos and len(tok) >= 2:
                return True
            cur_pos = nxt_pos
    return False


_NEGATED_CUE_PREFIX_RE = re.compile(
    r"(?:没有任何|没有|告别|拒绝|远离|杜绝|消除|不带|不含|零|去|防|无)[\u4e00-\u9fffA-Za-z0-9]{0,3}$"
)


def is_negative_polarity_context(text: str) -> bool:
    """判断语境是否属反例/痛点（忽略被否定词反转的正面表达，如「没有任何塑料感」「告别蜡黄」）。"""
    s = str(text or "")
    for cue in NEGATIVE_POLARITY_CUES:
        start = 0
        while True:
            pos = s.find(cue, start)
            if pos < 0:
                break
            prefix = s[max(0, pos - 6) : pos]
            if not _NEGATED_CUE_PREFIX_RE.search(prefix):
                return True
            start = pos + len(cue)
    return False
