# -*- coding: utf-8 -*-
"""抽帧 + OCR：把「画面上的拼写」取回来，给专名纠错提供证据。

为什么需要它：语音识别对专有名词几乎必错，而且**换大模型也不解决**（实测 small 和
medium、CPU 和 GPU，`Cloud`/`GPD` 的错法完全一致）。而正确写法通常就印在画面上——
字幕、标题卡、输入框、安装输出。所以这里做两件事：

1. 挑最值得看的帧（低置信段 + 含可疑拉丁词 + 均匀采样），抽出来 OCR；
2. 把 OCR 结果和转写对照：
   - 拉丁词：画面上出现一个「转写里从没出现过的拼写」，且与某个转写词很像 → 候选修正
   - 中文：不自动猜，只把「这一段画面上写的是什么」列出来给人看

OCR 引擎是可选依赖（`pip install 'vsum-cli[ocr] @ git+https://github.com/mudwing-chen/vsum'`），
没装就明确报错，不影响其他功能。
"""
import argparse
import json
import os
import re
import subprocess
import sys

from . import atomic, phonetics
from .pipeline import InputError
from .textnorm import safe_term
from .timefmt import mmss
from .toolpath import which
from .transcribe import DependencyError

TOKEN = re.compile(r"[A-Za-z][A-Za-z0-9_.\-]{2,}")
CJK_RUN = re.compile(r"[\u4e00-\u9fff]{2,}")

# 这些词在画面上高频出现但不是专名，别拿它们当候选
STOP = set("""
the and for you are but not with this that have has had was were will would can could
app apps code data file files name type user users team tool tools model models agent
skill video videos audio voice image images text word words open close start stop new old
good best fast slow high low small big make take get give use work run build test error
issue bug fix line point case part side system service server client version update install
setup set config default option value result step way thing time day year month week hour
minute second pro max mini ultra plus lite air note play store shop
png jpg jpeg gif mp4 mp3 http https www com cn html css js py
""".split())


def latin_tokens(text):
    """抽出长度 >=3 的拉丁词，小写去重，丢掉常见词。"""
    out = []
    for tok in TOKEN.findall(text or ""):
        low = tok.strip("._-").lower()
        if len(low) < 3 or low in STOP:
            continue
        out.append(low)
    return out


def ratio(a, b):
    """两串的相似度 0..1（不依赖 difflib 的 autojunk 行为）。"""
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    la, lb = len(a), len(b)
    prev = list(range(lb + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return 1.0 - prev[-1] / float(max(la, lb))


def char_diff(a, b, max_ops=4):
    """对齐两段文字，返回差异片段 [(转写片段, 画面片段)]。

    返回的是**带一个字符上下文**的片段。中文错法多是同音单字（加/嘉、大/那），
    只给单字没法安全替换——「大」几乎每句都有；带上前后各一个字（「有加奖」/「有嘉奖」、
    「罗大」/「罗那」）就变成只在那个词里生效的替换。
    """
    import difflib

    if not a or not b:
        return []
    ops = []
    last_end = 0
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            continue
        if i2 - i1 > 6 or j2 - j1 > 6:
            continue
        left = 1 if (i1 > max(last_end, 0) and j1 > 0) else 0
        ai, bj = i1 - left, j1 - left
        a_frag = a[max(0, ai):min(len(a), i2 + 1)]
        b_frag = b[max(0, bj):min(len(b), j2 + 1)]
        if a_frag and b_frag and a_frag != b_frag:
            ops.append((a_frag, b_frag))
        last_end = i2 + 1
        if len(ops) >= max_ops:
            break
    return ops


def _edits(a, b):
    """Levenshtein 距离（只用于很短的词，直接两行动态规划）。"""
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


TRIVIAL = re.compile(r"[\s，。、；：？！,.;:?!\-—…·\"'“”‘’()（）\[\]【】]+")


def _trivial(a, b):
    """只差标点/空白/大小写的差异不算错字。

    第一版没过滤这些，真实跑一遍出来的四条候选全是
    「l。」→「l」「源sk」→「源Sk」这种，把真候选淹了。
    """
    return TRIVIAL.sub("", a or "").lower() == TRIVIAL.sub("", b or "").lower()


def local_vocab(segments, sec, before=8.0, after=3.0):
    """只在这个时间窗里的转写词表。

    标题卡常常比台词晚一两秒出现，整片词表去比会把八竿子打不着的词配进来；
    限定窗口后，「画面这一屏」只和「这几秒说的话」对照。
    """
    vocab = {}
    for s in segments:
        start = float(s.get("start") or 0.0)
        if start < sec - before or start > sec + after:
            continue
        for tok in latin_tokens(s.get("text") or ""):
            vocab[tok] = vocab.get(tok, 0) + 1
    return vocab


def near_tokens(frame_text, vocab, max_edits=2):
    """同长度、编辑距离 <= max_edits 的拉丁词对。

    语料里最典型的就是 Wipe / Vibe：读音和形状都不一样（Soundex 是 W100 / V100），
    形状相似度只有 0.5，前两条通道都够不到——但画面上明明白白写着 Vibe。
    这种只作为**候选**给出（applicable=False，不参与自动改），让人看一眼。
    """
    out = []
    for tok in TOKEN.findall(frame_text or ""):
        clean = tok.strip("._-")
        low = clean.lower()
        if len(low) < 4 or low in STOP or low in vocab:
            continue
        best, best_r = None, 0.0
        for surface in vocab:
            if len(surface) != len(low) or len(surface) < 4:
                continue
            if _edits(low, surface) > max_edits:
                continue
            r = ratio(low, surface)
            if r > best_r:
                best, best_r = surface, r
        if best:
            out.append({"canonical": clean, "surface": best,
                        "ratio": round(best_r, 3), "why": "near"})
    return out


def best_match(ocr_text, segments, sec, before=3.0, after=8.0):
    """画面上的这一行，最像哪一段转写？

    字幕和语音不是严格对齐的：画面常常比这句话早一点或晚一点出现（实测差一整句）。
    所以不能只取「包含这一秒」的那段，要在时间窗里找最像的那段。

    一帧里常常同时有标题卡和烧进画面的字幕（「Vibe 知识大赏」+「这个话题已经几十亿
    播放量了」），整块文本和任何一句都不像。所以要**逐行**也比一遍，取最像的那一行。
    返回 (段, 相似度)；找不到够像的返回 (None, 0)。
    """
    probes = [ln.strip() for ln in (ocr_text or "").split("\n") if ln.strip()]
    if not probes:
        probes = [ocr_text or ""]
    best, best_r = None, 0.0
    for s in segments:
        start = float(s.get("start") or 0.0)
        if start < sec - before or start > sec + after:
            continue
        text = s.get("text") or ""
        if not text:
            continue
        for probe in probes:
            r = ratio(probe, text)
            if r > best_r:
                best, best_r = s, r
    return best, best_r


def best_line(text, transcript):
    """这一帧里和某句转写最像的那一行，逐字差异要拿它算，不能拿整块。"""
    lines = [ln.strip() for ln in (text or "").split("\n") if ln.strip()]
    if not lines:
        return ""
    return max(lines, key=lambda ln: ratio(ln, transcript))


# 逐字对齐用的分词：拉丁词一串、数字（带小数点）一串、每个汉字各算一个。
# 不能直接用字符比：中英混排时 SequenceMatcher 会把「Vibe」和「Web」对齐成
# 「V」+ 一堆插入的字符，差异片段碎成单字，反而认不出来。
TOKEN_ANY = re.compile(r"[A-Za-z]+|[0-9]+(?:\.[0-9]+)*|[\u3400-\u9fff]")
_NUM = re.compile(r"[0-9]+(?:\.[0-9]+)*")
_ALNUM = re.compile(r"[A-Za-z0-9._-]")


def _token_spans(text):
    return [(m.start(), m.end(), m.group(0).lower()) for m in TOKEN_ANY.finditer(text or "")]


def _run_chars(tokens, lo, hi):
    return sum(len(t[2]) for t in tokens[max(0, lo):max(0, hi)])


def _glue_numbers(a, b, sa, ea, sb, eb):
    """把紧跟在差异片段后面的数字并进来。

    转写会把「Opus 5.5」听成一个词「OBS5.5」；只换字母部分会得到「opus5.5」
    （空格丢了）。数字两边对得上，就一起换。
    """
    if ea >= len(a):
        return sa, ea, sb, eb
    ma = re.match(r"\s*(" + _NUM.pattern + r")", a[ea:])
    if not ma:
        return sa, ea, sb, eb
    mb = re.match(r"\s*" + re.escape(ma.group(1)), b[eb:])
    if not mb:
        return sa, ea, sb, eb
    return sa, ea + ma.end(), sb, eb + mb.end()


def context_diffs(transcript, frame_line, anchor_min=2, max_span=10):
    """同一句里只有中间一小段不同：把不同的那一段当候选。

    画面「Vibe 知识大赏」/ 转写「Web知识大赏」：形状相似度 0.55，Soundex 一个
    W100 一个 V100，前三条通道全都够不到——但「知识大赏」四个字一模一样。
    「OBS5.5」/「opus 5.5」同理。上下文一致比「词本身像不像」更可靠，
    因为它同时约束了位置和边界。

    返回 [(转写里的写法, 画面上的写法, 是否可采用)]。
    """
    import difflib

    a = transcript or ""
    b = frame_line or ""
    if not a or not b or a == b:
        return []
    if ratio(a, b) < 0.5:      # 两句根本不是同一句，局部相同不足以当证据
        return []
    at, bt = _token_spans(a), _token_spans(b)
    if len(at) < 2 or len(bt) < 2:
        return []
    sm = difflib.SequenceMatcher(None, [t[2] for t in at], [t[2] for t in bt], autojunk=False)
    out = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            continue
        if i2 - i1 == 0 or j2 - j1 == 0:    # 纯增删：没有「这一处写法」可言
            continue
        # 上下文有多长：差异左右两侧各看两个词，取较长的一侧
        anchor = max(_run_chars(at, i1 - 2, i1), _run_chars(at, i2, i2 + 2))
        if anchor < anchor_min:
            continue
        sa, ea = at[i1][0], at[i2 - 1][1]
        sb, eb = bt[j1][0], bt[j2 - 1][1]
        sa, ea, sb, eb = _glue_numbers(a, b, sa, ea, sb, eb)
        left = a[sa:ea].strip()
        right = b[sb:eb].strip()
        if not left or not right or left == right or _trivial(left, right):
            continue
        if len(left) > max_span or len(right) > max_span:
            continue
        if left.lower() in STOP and right.lower() in STOP:
            continue
        # 词数也要对得上：词数不同的对齐不可靠（「订10」→「20」这种），直接不要
        if len(_token_spans(left)) != len(_token_spans(right)):
            continue
        # 数字别自动改：「10万」→「20万」在画面上常常只是实时计数，不是读音错误；
        # 两边的数字串对不上就只报不改
        same_digits = sorted(re.findall(r"[0-9]+", left)) == sorted(re.findall(r"[0-9]+", right))
        applicable = len(left) >= 2 and len(right) >= 2 and same_digits
        out.append((left, right, applicable))
    return out


def context_candidates(pairs):
    """把「同上下文换词」的差异聚成候选：同一处在多帧成立才更可信。"""
    agg = {}
    for p in pairs:
        for a, b, ok in p.get("context") or []:
            key = (a, b)
            cur = agg.get(key)
            if cur:
                cur["hits"] += 1
                cur["times"].append(p["sec"])
                cur["applicable"] = cur["applicable"] and ok
            else:
                agg[key] = {"surface": a, "canonical": b, "hits": 1,
                            "times": [p["sec"]],
                            "ratio": round(p.get("similarity") or 0, 3),
                            "why": "context", "kind": "context", "applicable": ok}
    return list(agg.values())


def _alpha_num(tok):
    """把一个词拆成（字母部分, 数字部分, 有没有数字）。OBS5.5 -> (obs, 55, True)。"""
    alpha = "".join(re.findall(r"[A-Za-z]+", tok or "")).lower()
    nums = re.findall(r"[0-9]+(?:\.[0-9]+)*", tok or "")
    return alpha, "".join(n.replace(".", "") for n in nums), bool(nums)


def version_tokens(frame_text, vocab):
    """画面「Opus 5.5」/ 转写「OBS5.5」：数字串一样、字母读音一样，就是同一个东西。

    这条通道**不要求整句像**：标题卡常常是一整句英文（Introducing Claude Opus 5.5），
    台词里只念了型号；整句相似度太低，前面几条通道全都够不到。
    另一条必要条件是「画面上是两个词、转写粘成一个」，所以先试相邻两词的拼接。
    """
    # 画面这一侧要连数字一起取词：「Opus 5.5」的 5.5 不是拉丁词，用 TOKEN 会漏掉。
    # 保留原大小写（canonical 要写回正文），比较时 _alpha_num 自己会转小写。
    toks = [m.group(0) for m in TOKEN_ANY.finditer(frame_text or "")]
    cands = list(toks)
    for i in range(len(toks) - 1):
        # 用空格拼：画面是「Opus 5.5」，写回正文也该有那个空格
        cands.append(toks[i] + " " + toks[i + 1])
    out = []
    for surface in vocab:
        ta, tn, has = _alpha_num(surface)
        if not has or len(ta) < 3 or not tn:
            continue
        for fc in cands:
            fa, fn, _ = _alpha_num(fc)
            if len(fa) < 3 or fn != tn or fa == ta:
                continue
            if phonetics.soundex(fa) != phonetics.soundex(ta):
                continue
            out.append({"canonical": fc, "surface": surface,
                        "ratio": round(ratio(fa, ta), 3), "why": "version"})
            break
    return out


def cjk_candidates(pairs):
    """把逐字差异聚成中文候选：{转写里的写法 -> 画面上的写法}。

    中文的错法通常是同音字（加奖/嘉奖、巴塞罗大/巴塞罗那），整体句子相似度很高，
    所以用逐字对齐而不是整句相似度。单字差异（「大」→「那」）只展示不采用：
    一个字的替换太容易误伤（「大」几乎每句都有），要改必须至少两个字。
    """
    agg = {}
    for p in pairs:
        for a, b in p.get("diffs") or []:
            a = (a or "").strip()
            b = (b or "").strip()
            if not a or not b or a == b or len(a) > 3 or len(b) > 3:
                continue
            if _trivial(a, b):          # 只差标点/大小写，不是错字
                continue
            key = (a, b)
            cur = agg.get(key)
            if cur:
                cur["hits"] += 1
                cur["times"].append(p["sec"])
            else:
                agg[key] = {"surface": a, "canonical": b, "hits": 1,
                            "times": [p["sec"]], "ratio": round(p.get("similarity") or 0, 3),
                            "why": "char", "kind": "cjk", "applicable": len(a) >= 2}
    return list(agg.values())


def suggest(frame_text, transcript_vocab, threshold=0.8, phonetic_floor=0.6):
    """画面上的拉丁词 -> 转写里的可疑写法。

    transcript_vocab: {小写词: 出现次数}

    两条通道都要，因为语音错误基本是**同音替换**，编辑距离常常够不到：
    - 形状像：相似度 >= threshold
    - 读音像：Soundex 骨架相同，且相似度 >= phonetic_floor
      （Cloud / Claude 相似度只有 0.67，但骨架都是 C430，正是最该改的那种）

    返回 [{"canonical": 画面上的写法, "surface": 转写里的写法, "ratio": 0.86, "why": "shape|sound"}]
    """
    seen = set()
    out = []
    for tok in TOKEN.findall(frame_text or ""):
        clean = tok.strip("._-")
        low = clean.lower()
        if len(low) < 3 or low in STOP or low in seen:
            continue
        seen.add(low)
        if low in transcript_vocab:          # 转写本来就是这个拼写，没什么可改
            continue
        key = phonetics.soundex(low)
        best, best_r, best_why = None, 0.0, None
        for surface in transcript_vocab:
            if surface == low or len(surface) < 3:
                continue
            r = ratio(low, surface)
            same_sound = bool(key) and key == phonetics.soundex(surface)
            if r >= threshold:
                why = "shape"
            elif same_sound and r >= phonetic_floor:
                why = "sound"
            else:
                continue
            if r > best_r:
                best, best_r, best_why = surface, r, why
        if best:
            out.append({"canonical": clean, "surface": best,
                        "ratio": round(best_r, 3), "why": best_why})
    return out


def pick_times(segments, low_conf=None, every=None, times=None, limit=24):
    """挑要抽帧的秒数：--times 显式点 > --every 均匀采样 > 低置信段 > 含拉丁词段；去重、限量。

    --every 是用户明确要的采样节奏，先铺满；剩下的名额才按低置信和拉丁词补。
    """
    picks = []

    def add(t):
        t = round(float(t), 2)
        if all(abs(t - p) > 1.0 for p in picks):
            picks.append(t)

    for t in (times or []):
        add(t)
    if every:
        end = max((float(s.get("end") or 0) for s in segments), default=0.0)
        t = 0.0
        while t <= end and len(picks) < limit:
            add(t)
            t += float(every)
    low_conf = low_conf or set()
    for i, s in enumerate(segments, 1):
        if i in low_conf and len(picks) < limit:
            add(s["start"])
    for s in segments:
        if len(picks) >= limit:
            break
        if latin_tokens(s.get("text") or ""):
            add(s["start"])
            # 标题卡常常在念完之后才出现：只抽念的那一刻会错过「Vibe 知识大赏」这种画面
            add(float(s.get("start") or 0.0) + 2.0)
    return sorted(picks)[:limit]


def extract_frames(video, times, out_dir, quality=3):
    """按秒抽帧，返回 [(秒, 路径)]。失败的时间点直接跳过，不中断。"""
    ffmpeg = which("ffmpeg")
    if not ffmpeg:
        raise DependencyError("没找到 ffmpeg")
    frame_dir = os.path.join(out_dir, "frames")
    os.makedirs(frame_dir, exist_ok=True)
    made = []
    for t in times:
        path = os.path.join(frame_dir, "t%06.1f.jpg" % t)
        if not os.path.exists(path):
            proc = subprocess.run([ffmpeg, "-y", "-v", "error", "-ss", "%.2f" % t, "-i", video,
                                   "-frames:v", "1", "-q:v", str(quality), path],
                                  capture_output=True, text=True)
            if proc.returncode != 0 or not os.path.exists(path):
                continue
        made.append((t, path))
    return made


def _engine():
    """加载 OCR 引擎（可选依赖）。返回 (callable(path)->(文本, 置信度), 名字)。"""
    try:
        from rapidocr_onnxruntime import RapidOCR
    except ImportError as exc:
        raise DependencyError(
            "没有 OCR 引擎：pip install 'vsum-cli[ocr] @ git+https://github.com/"
            "mudwing-chen/vsum'（rapidocr-onnxruntime）。注意 PyPI 上的 vsum "
            "是另一个项目。"
            "装不上也没关系，vsum 的其他功能不依赖它。原始错误：%s" % exc)
    ocr = RapidOCR()

    def read(path):
        result, _ = ocr(path)
        if not result:
            return "", 0.0
        texts = [r[1] for r in result]
        scores = [float(r[2]) for r in result]
        return "\n".join(texts), sum(scores) / len(scores)

    return read, "rapidocr"


def run(path, out_dir=None, every=None, times=None, limit=24, quiet=False):
    """对某个输出目录跑抽帧 OCR。返回结果字典。"""
    from . import pipeline, transcribe

    seg_path = os.path.join(path, "segments.json")
    if not os.path.exists(seg_path):
        raise FileNotFoundError("没有 segments.json：%s" % seg_path)
    with open(seg_path, encoding="utf-8") as fh:
        segments = json.load(fh).get("segments") or []
    if not segments:
        raise ValueError("segments.json 是空的")

    man = {}
    man_path = os.path.join(path, "manifest.json")
    if os.path.exists(man_path):
        with open(man_path, encoding="utf-8") as fh:
            man = json.load(fh)
    info = man.get("input") or {}
    video = None
    if info.get("path"):
        from .lookup import _trusted_input, resolve_input
        # 别人给的产物目录里，manifest.input.path 可以指向任意文件；
        # 目录外只有在 sha256 对得上时才认（不匹配会抛 ValueError -> 退出码 2）
        video = resolve_input(path, info)
        if video:
            video = _trusted_input(path, video, info.get("sha256"))
    if not video or not os.path.exists(video):
        for name in ("video.mp4", "audio.wav"):
            cand = os.path.join(path, name)
            if os.path.exists(cand):
                video = cand
                break
    if not video:
        raise FileNotFoundError("找不到原视频（manifest.input.path / video.mp4 / audio.wav 都没有）")

    out_dir = out_dir or path
    os.makedirs(out_dir, exist_ok=True)

    from . import export as export_mod
    low_conf = export_mod.low_conf_indexes(segments)
    picks = pick_times(segments, low_conf, every=every, times=times, limit=limit)
    if not picks:
        raise ValueError("没有可抽的时间点")
    if not quiet:
        print("抽 %d 帧（低置信 + 含拉丁词 + 采样）" % len(picks))

    frames = extract_frames(video, picks, out_dir)
    if not frames:
        raise InputError("一帧都没抽出来（ffmpeg 失败或时间点越界）")

    read, engine = _engine()

    pairs = []
    for t, frame in frames:
        text, score = read(frame)
        if not text:
            continue
        plain = " ".join(text.split())
        seg, r = best_match(text, segments, t)   # 传原文，best_match 内部逐行比
        if seg is not None and r < 0.6:
            seg = None
        tr_text = (seg or {}).get("text") or ""
        line = best_line(text, tr_text) if seg else ""
        # 拉丁词只看「这几秒说的话」，别看全片词表：标题卡比台词晚一两秒出现
        window = local_vocab(segments, t)
        pairs.append({
            "sec": t,
            "frame": os.path.basename(frame),
            "ocr": plain,
            "score": round(score, 3),
            "match_sec": float(seg["start"]) if seg else None,
            "similarity": round(r, 3) if seg else 0.0,
            "transcript": tr_text,
            "diffs": char_diff(tr_text, line) if (seg and r >= 0.75) else [],
            "suggestions": (suggest(text, window) + near_tokens(text, window)
                            + version_tokens(text, window)),
            # 上下文通道的门槛比逐字差异低：它靠「前后一样」锚定，不靠整句相似度
            "context": context_diffs(tr_text, line) if (seg and r >= 0.5) else [],
        })

    # 同上下文换词：中英都能抓，位置和边界由「前后一样」保证。
    # 先算它，是为了让单词级的拉丁候选给它让位——它带着完整词和空格，
    # 写回正文更合适（「OBS5.5」→「Opus 5.5」而不是「OBS」→「Opus」）。
    ctx_items = context_candidates(pairs)
    ctx_surfaces = {c["surface"].strip().lower() for c in ctx_items}

    cands = {}
    for p in pairs:
        # 拉丁词不需要整句对得上：画面里出现 Vibe、台词里是 Wipe，就是该报的候选。
        # 它靠时间窗锚定，而不是靠整句相似度。
        for c in p["suggestions"]:
            if c["surface"].strip().lower() in ctx_surfaces:
                continue
            key = (c["surface"], c["canonical"].lower())
            item = cands.get(key)
            if item:
                item["hits"] += 1
                item["times"].append(p["sec"])
            else:
                cands[key] = {"surface": c["surface"], "canonical": c["canonical"],
                              "hits": 1, "times": [p["sec"]], "ratio": c["ratio"],
                              "why": c.get("why"), "kind": "latin",
                              # near 只报不改：形状和读音都不像，只有长度和两处差异撑着
                              "applicable": c.get("why") != "near"}

    # 中文：从逐字差异聚合出来，和英文候选并列
    for c in cjk_candidates(pairs):
        key = (c["surface"], c["canonical"])
        item = cands.get(key)
        if item:
            item["hits"] += c["hits"]
            item["times"].extend(c["times"])
        else:
            cands[key] = c

    # 同上下文换词：中英都能抓，位置和边界由「前后一样」保证
    for c in ctx_items:
        key = (c["surface"], c["canonical"])
        item = cands.get(key)
        if item:
            item["hits"] += c["hits"]
            item["times"].extend(c["times"])
            item["applicable"] = item.get("applicable", True) and c["applicable"]
        else:
            cands[key] = c

    doc = {
        "schema": 1,
        "engine": engine,
        "video": os.path.abspath(video),
        "frames": len(frames),
        "ocr_pairs": pairs,
        "candidates": sorted(cands.values(),
                             key=lambda c: (not c.get("applicable", True), -c["hits"], c["surface"])),
    }
    json_path = atomic.write_json(os.path.join(out_dir, "ocr.json"), doc)
    md_path = atomic.write_text(os.path.join(out_dir, "ocr.md"), _report(doc))
    if not quiet:
        print("画面与转写对照 %d 处，候选修正 %d 条 -> %s"
              % (len(pairs), len(doc["candidates"]), json_path))
        print("对照表 -> %s" % md_path)
        if not doc["candidates"]:
            # 0 条不是「没问题」，只是这五条通道都没够到。别让 agent 以为闭环了。
            print("  note: 候选 0 条 ≠ 没有错词。五条通道（形状/读音/逐字/上下文/型号）都只认"
                  "「画面和转写对得上同一句」；下面是人工兜底：")
            print("    1) 打开 ocr.md 的「逐帧对照」，自己比对画面文字和转写")
            print("    2) 写一份词表，再让它改：vsum fix <out> --terms <词表.json> --apply --apply-medium")
            print("    3) 覆盖不到的帧再加抽：vsum ocr <out> --every 15")
    return doc


def _report(doc):
    lines = ["# 抽帧 OCR 对照\n",
             "- 引擎：%s" % doc["engine"],
             "- 帧数：%d" % doc["frames"],
             "- 候选修正：%d" % len(doc["candidates"]), ""]
    if doc["candidates"]:
        lines += ["## 一、可能该改的拼写\n",
                  "| 转写里的写法 | 画面上的写法 | 类型 | 相似度 | 出现 | 时间 |",
                  "|---|---|---|---|---|---|"]
        for c in doc["candidates"]:
            times = ", ".join(mmss(t) for t in c["times"][:3])
            kind = {"latin": "英文", "cjk": "中文"}.get(c.get("kind", "latin"), "同上下文")
            if c.get("applicable") is False:
                kind += "（仅参考，不自动改）"
            lines.append("| %s | %s | %s | %.2f | %d | %s |"
                         % (c["surface"], c["canonical"], kind, c["ratio"], c["hits"], times))
        lines.append("")
        lines.append("> 这些只是候选。`vsum fix out/ --from-ocr out/ocr.json` 会把它们并进本次修正："
                     "同一处在 ≥2 帧都成立才自动改，单次出现的只报不改。")
        lines.append("")
    else:
        lines += ["## 一、候选修正：0 条\n",
                  "> 0 条不等于没有错词：五条通道（形状 / 读音 / 逐字 / 同上下文 / 型号）都要求",
                  "> 「画面和转写对得上同一句」，标题卡和口播错位时就够不到。",
                  "> 兜底：照「逐帧对照」自己比对，写一份词表",
                  "> （`{\"terms\":[{\"canonical\":\"曲线拟合\",\"variants\":[{\"surface\":\"曲线你和\"}]}]}`）",
                  "> 再 `vsum fix out/ --terms 词表.json --apply --apply-medium`。", ""]
    lines += ["## 二、逐帧对照（画面上的拼写是权威的）\n"]
    for p in doc["ocr_pairs"]:
        head = "### %s  `%s`（OCR 置信 %.2f）" % (mmss(p["sec"]), p["frame"], p["score"])
        lines.append(head)
        lines.append("")
        if p.get("match_sec") is not None and p.get("similarity", 0) >= 0.6:
            lines.append("- 对应转写 [%s]（相似 %.2f）：%s"
                         % (mmss(p["match_sec"]), p.get("similarity", 0), p["transcript"]))
        else:
            lines.append("- 对应转写：没找到够像的一段（画面可能是标题卡/信息卡）")
        lines.append("- 画面：%s" % p["ocr"].replace("\n", " / "))
        if p.get("diffs"):
            lines.append("- 逐字差异：%s" % "；".join(
                "「%s」→「%s」" % (a or "∅", b or "∅") for a, b in p["diffs"]))
        if p.get("context"):
            lines.append("- 同上下文差异：%s" % "；".join(
                "「%s」→「%s」" % (a, b) for a, b, _ in p["context"]))
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(prog="vsum ocr",
                                 description="抽帧 OCR：用画面上的拼写核对转写里的专名")
    ap.add_argument("path", help="vsum 的输出目录（要有 segments.json）")
    ap.add_argument("-o", "--out", default=None, help="产物目录，默认与输入相同")
    ap.add_argument("--every", type=float, default=None, help="均匀采样间隔（秒）")
    ap.add_argument("--times", default="", help="指定时间点，逗号分隔（秒）")
    ap.add_argument("--limit", type=int, default=24, help="最多抽几帧，默认 24")
    ap.add_argument("--json", action="store_true", help="stdout 只打一行 ocr.json")
    args = ap.parse_args(argv)
    times = [float(x) for x in re.split(r"[,\s]+", args.times) if x.strip()] if args.times else None

    if args.out:
        from .cli import _report_moved_out, ensure_out_dir

        want = args.out
        args.out, moved = ensure_out_dir(args.out)
        if moved:
            _report_moved_out(want, args.out, moved)

    doc = run(args.path, args.out, args.every, times, args.limit, quiet=args.json)
    if args.json:
        print(json.dumps(doc, ensure_ascii=False))
    return 0
