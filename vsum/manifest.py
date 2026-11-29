# -*- coding: utf-8 -*-
"""manifest.json：可复现与可评测的地基。

记录输入/音频的 sha256、完整解码参数、词表 sha256、产物清单与警告。
同一 manifest 的 decode 参数重跑，段数与文本应一致（时间戳 ±0.1s）。
"""
import hashlib
import json
import os

from . import __version__, atomic

SCHEMA = 1


def _display(path, out_dir):
    """产物目录内的路径记文件名；目录外的记绝对路径。

    目录外只记相对路径会变成「相对谁？」：命令行给的是 `out/clip.mp4`，写进 manifest 后
    `vsum ocr` 会把它当成「产物目录里的 clip.mp4」，找不到就默默退到 audio.wav，
    最后报「一帧都没抽出来」——错在记录，报在抽帧。
    """
    try:
        if os.path.commonpath([os.path.abspath(path), os.path.abspath(out_dir)]) == \
                os.path.abspath(out_dir):
            return os.path.basename(path)
    except (ValueError, OSError):
        pass
    return os.path.abspath(path)


def sha256_file(path, chunk=1 << 20):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(chunk), b""):
            h.update(block)
    return h.hexdigest()


def build(input_path, audio_path, decode, segments, outputs, warnings,
          terms_path=None, mode="verbatim", duration=None, version=None, source_url=None,
          summary=None, export=None):
    terms = {"pack": None, "path": None, "sha256": None}
    if terms_path:
        terms = {"pack": os.path.basename(terms_path), "path": terms_path,
                 "sha256": sha256_file(terms_path)}
    return {
        "schema": SCHEMA,
        "vsum_version": version or __version__,
        "mode": mode,
        # 路径不写绝对路径：manifest 是要发给别人复现的，别顺手把本机用户名带出去
        "input": {"path": _display(input_path, audio_path), "sha256": sha256_file(input_path),
                  "duration": duration, "url": source_url},
        "audio": {"path": _display(audio_path, audio_path), "sha256": sha256_file(audio_path),
                  "sample_rate": 16000},
        "decode": decode,
        "terms": terms,
        "counts": {"segments": len(segments), "chars": sum(len(s["text"]) for s in segments)},
        "summary": summary or {"mode": "none", "bullets": 0, "dropped": 0},
        "warnings": warnings,
        # warnings 是给人读的句子（和 result.json 同一份）；逐条明细放这里，
        # eval 要靠它数「有几条 cue 被修正过」。
        "export": export or {},
        "outputs": {k: os.path.basename(v) for k, v in outputs.items()},
    }


def write(man, path):
    # 产物要能被别的进程安全读到：先写临时文件再原子替换
    return atomic.write_json(path, man)


def read(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)