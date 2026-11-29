# -*- coding: utf-8 -*-
"""vsum find / vsum clip：把「可引用」变成能摸到的东西。

find：在 segments.json 里全文搜索，命中项直接给 [mm:ss]。
clip：按时间点把原视频那一段剪出来（默认前后各留 1.5 秒）。

这两个命令是 vsum 和「一个总结工具」的分界线：总结工具给你结论，
这两个给你「他到底在哪一秒说的、原话是什么、点开就能听」。
"""
import argparse
import json
import os
import re
import subprocess
import sys

from . import manifest as manifest_mod
from .textnorm import safe_term
from .timefmt import mmss
from .toolpath import which


FIXED = "segments.fixed.json"


def segments_path(path, raw=False):
    """目录 → 该读哪个 segments 文件。返回 (文件路径, 目录)。

    默认读 `segments.fixed.json`（`vsum fix --apply` 的产物），因为**那才是改过词之后的
    真相**：按 §5 修过词，摘要里的「曲线拟合」在原稿里是「曲线你和」，再拿原稿自检
    必然假报警。要查未经修改的原稿，显式传 raw=True（CLI: --raw）。
    """
    if os.path.isdir(path):
        base = path
        fixed = os.path.join(path, FIXED)
        if not raw and os.path.exists(fixed):
            return fixed, base
        return os.path.join(path, "segments.json"), base
    return path, os.path.dirname(os.path.abspath(path))


def load_segments(path, raw=False):
    """接受目录或 segments.json 路径。返回 (segments, 所在目录)。"""
    seg_path, base = segments_path(path, raw=raw)
    if not os.path.exists(seg_path):
        raise FileNotFoundError("没有 segments.json：%s" % seg_path)
    with open(seg_path, encoding="utf-8") as fh:
        data = json.load(fh)
    segs = data.get("segments") or []
    if not segs:
        raise ValueError("segments.json 是空的")
    return segs, base


_PLAIN = re.compile(r"^\d+(?:\.\d+)?$")
_MMSS = re.compile(r"^(\d+):(\d{1,2}(?:\.\d+)?)$")
_HMS = re.compile(r"^(\d+):(\d{1,2}):(\d{1,2}(?:\.\d+)?)$")


def parse_time(text):
    """'03:41' / '3:41.5' / '221.5' / '1:02:03' -> 秒。

    mm:ss 的秒和 h:mm:ss 的分钟、秒都必须落在 0–59；负数和畸形输入一律拒绝，
    免得 '1:75' 被悄悄当成 135 秒。
    """
    text = str(text).strip()
    if not text:
        raise ValueError("空的 time")
    if _PLAIN.match(text):
        return float(text)
    m = _MMSS.match(text)
    if m:
        seconds = float(m.group(2))
        if seconds >= 60:
            raise ValueError("秒必须小于 60：%s" % text)
        return int(m.group(1)) * 60 + seconds
    m = _HMS.match(text)
    if m:
        minutes = int(m.group(2))
        seconds = float(m.group(3))
        if minutes >= 60 or seconds >= 60:
            raise ValueError("分钟和秒都必须小于 60：%s" % text)
        return int(m.group(1)) * 3600 + minutes * 60 + seconds
    raise ValueError("时间格式不对：%s（用 mm:ss 或秒数）" % text)


def search(segments, terms, limit=20):
    """所有词都要命中（AND），大小写不敏感。返回按时间排序的命中。"""
    needles = [t.lower() for t in terms if t.strip()]
    if not needles:
        return []
    hits = []
    for i, s in enumerate(segments):
        text = s.get("text") or ""
        low = text.lower()
        if all(n in low for n in needles):
            hits.append({"index": i, "start": s["start"], "end": s["end"], "text": text})
    return hits[:limit]


def find_main(argv=None):
    ap = argparse.ArgumentParser(prog="vsum find",
                                 description="在逐字稿里搜索，命中项带 [mm:ss]")
    ap.add_argument("path", help="输出目录，或某个 segments.json")
    ap.add_argument("query", nargs="+", help="一个或多个词（全部命中才算）")
    ap.add_argument("--limit", type=int, default=20, help="最多显示几条命中，默认 20")
    ap.add_argument("--context", type=int, default=0,
                    help="每个命中再带上前后各 N 段，方便看上下文")
    ap.add_argument("--raw", action="store_true",
                    help="搜未经修改的 segments.json（默认优先用 fix 产出的 segments.fixed.json）")
    ap.add_argument("--json", action="store_true", help="stdout 只打一行 JSON")
    args = ap.parse_args(argv)

    seg_path, base = segments_path(args.path, raw=args.raw)
    segments, base = load_segments(seg_path)
    hits = search(segments, args.query, args.limit)
    name = os.path.basename(seg_path)
    if args.json:
        print(json.dumps({"query": args.query, "dir": os.path.abspath(base),
                          "segments": name, "hits": hits}, ensure_ascii=False))
        return 0 if hits else 1
    if not hits:
        print("没找到：%s（搜的是 %s）" % (" ".join(args.query), name), file=sys.stderr)
        if not args.raw and os.path.isdir(args.path) and name != FIXED:
            print("  提示：改过词的话搜的是修正稿；要查原稿加 --raw", file=sys.stderr)
        return 1
    print("%d 处命中（%s，搜的是 %s）" % (len(hits), " ".join(args.query), name))
    seen = set()
    for h in hits:
        idx = h["index"]
        rng = range(max(0, idx - args.context), min(len(segments), idx + args.context + 1))
        for j in rng:
            if j in seen:
                continue
            seen.add(j)
            s = segments[j]
            mark = ">" if j == idx else " "
            print("%s [%s] %s" % (mark, mmss(s["start"]), safe_term(s.get("text")).strip()))
        if args.context:
            print("")
    print("")
    print("剪出来听：vsum clip %s %s -o clip.mp4" % (base, mmss(hits[0]["start"])))
    return 0


def _trusted_input(base, cand, want_sha):
    """manifest 里的输入路径能不能用：在产物目录内，或 sha256 和 manifest 对得上。

    产物目录是「别人给的目录」时，manifest.json 里的路径就是不可信输入——指向
    `~/.ssh/id_rsa` 也会被当成视频送进 ffmpeg。目录内的相对名照旧可用；
    目录外只有在内容确实等于 manifest 记的 sha256 时才认。
    """
    if not cand or not os.path.isfile(cand):
        return None
    try:
        real = os.path.realpath(cand)
        root = os.path.realpath(base)
        inside = real == root or os.path.commonpath([real, root]) == root
    except (OSError, ValueError):
        inside = False
    if inside:
        return cand
    if want_sha and manifest_mod.sha256_file(cand) == want_sha:
        return cand
    raise ValueError("manifest 里的输入路径不在产物目录内，也不匹配 sha256：%s" % cand)


def resolve_input(base, info):
    """把 manifest.input.path 还原成一个真实存在的路径。

    三种可能都有：产物目录里的文件名（新 manifest）、绝对路径、以及旧版留下的
    「相对的原始输入路径」。只按「相对产物目录」解释会把后两种指错地方，
    找不到就悄悄退到 audio.wav——抽帧报「一帧都没抽出来」、剪片剪出无声文件。
    """
    raw = (info or {}).get("path")
    if not raw:
        return None
    cands = [raw]
    if not os.path.isabs(raw):
        cands.append(os.path.join(base, raw))
        cands.append(os.path.join(base, os.path.basename(raw)))
        cands.append(os.path.abspath(raw))
    for cand in cands:
        if os.path.isfile(cand):
            # 一律回绝对路径：调用方要拿它写进日志、显示给用户，相对路径会因为
            # 之后的工作目录变化指到别处
            return os.path.abspath(cand)
    return None


def _source_media(base):
    """找原视频：manifest 记的输入优先，其次 video.mp4 / audio.wav。"""
    man_path = os.path.join(base, "manifest.json")
    if os.path.exists(man_path):
        try:
            with open(man_path, encoding="utf-8") as fh:
                man = json.load(fh)
            info = man.get("input") or {}
            cand = resolve_input(base, info)
            trusted = _trusted_input(base, cand, info.get("sha256"))
            if trusted:
                return trusted, "manifest"
        except (OSError, ValueError):
            raise
    for name, why in (("video.mp4", "video.mp4"), ("audio.wav", "audio.wav")):
        p = os.path.join(base, name)
        if os.path.exists(p):
            return p, why
    return None, None


def clip_main(argv=None):
    ap = argparse.ArgumentParser(prog="vsum clip",
                                 description="按时间点把原视频剪出来（找不到视频就剪音频）")
    ap.add_argument("path", help="输出目录，或某个 segments.json")
    ap.add_argument("time", help="时间点：mm:ss 或秒数")
    ap.add_argument("-o", "--out", required=True, help="输出文件，如 clip.mp4")
    ap.add_argument("--pad", type=float, default=1.5, help="前后各留几秒，默认 1.5")
    ap.add_argument("--duration", type=float, default=None, help="固定时长，覆盖自动边界")
    args = ap.parse_args(argv)

    segments, base = load_segments(args.path)
    try:
        at = parse_time(args.time)
    except ValueError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2
    seg = None
    for s in segments:
        if float(s["start"]) <= at <= float(s["end"]):
            seg = s
            break
    if seg is None:
        nxt = min(segments, key=lambda s: abs(float(s["start"]) - at))
        if abs(float(nxt["start"]) - at) > 3:
            print("error: %s 不在任何一段里（最近的一段在 %s）"
                  % (mmss(at), mmss(nxt["start"])), file=sys.stderr)
            return 2
        seg = nxt

    start = max(0.0, float(seg["start"]) - args.pad)
    if args.duration:
        end = start + args.duration
    else:
        end = float(seg["end"]) + args.pad

    src, why = _source_media(base)
    if not src:
        print("error: 这个目录里没有原视频/音频（只在 manifest、video.mp4、audio.wav 里找）",
              file=sys.stderr)
        return 4
    ffmpeg = which("ffmpeg")
    if not ffmpeg:
        print("error: 没找到 ffmpeg", file=sys.stderr)
        return 3

    out_ext = os.path.splitext(args.out)[1].lower()
    audio_only = out_ext in (".wav", ".mp3", ".m4a", ".aac", ".flac")
    cmd = [ffmpeg, "-y", "-v", "error", "-ss", "%.3f" % start, "-to", "%.3f" % end, "-i", src]
    if audio_only:
        cmd += ["-vn"]
    else:
        cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-c:a", "aac", "-b:a", "128k"]
    cmd.append(args.out)
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0 or not os.path.exists(args.out):
        print("error: ffmpeg 剪切失败：%s" % (proc.stderr.strip()[:300] or "exit %d" % proc.returncode),
              file=sys.stderr)
        return 4

    print("片段 %s – %s（%s）-> %s" % (mmss(start), mmss(end), why, args.out))
    print("原话 [%s] %s" % (mmss(seg["start"]), safe_term(seg.get("text")).strip()))
    return 0
