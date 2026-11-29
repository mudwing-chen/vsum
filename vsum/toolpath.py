# -*- coding: utf-8 -*-
"""定位外部可执行文件。

`shutil.which()` 在 Windows 上会把当前目录前置到 PATH：在「别人给的、或下载来的」
项目目录里运行 vsum 时，同目录投放的 ffmpeg.exe / nvidia-smi.exe 会被优先执行。
统一走这里，PATH 里的空项与 "." 一律剔除，只认 PATH 上的绝对目录。

注意 CPython 3.12.10 起 `shutil.which` 自己又会把 "." 插回 path 最前面
（`_win_path_needs_curdir`），传什么 path 都挡不住；所以这里不再调它，
自己按 PATHEXT 扫，只接受绝对目录下的绝对路径。
"""

import os


def search_path():
    raw = (os.environ.get("PATH") or "").split(os.pathsep)
    keep = [p for p in raw if p.strip() and p.strip() not in (".", "..")]
    return os.pathsep.join(keep)


def _extensions(cmd):
    if os.name != "nt":
        return [""]
    if os.path.splitext(cmd)[1]:
        return [""]
    pathext = (os.environ.get("PATHEXT") or ".EXE;.BAT;.CMD").split(os.pathsep)
    return [e for e in pathext if e]


def which(cmd):
    """返回可执行文件的路径，找不到返回 None。带分隔符的参数按路径处理。"""
    if os.path.sep in cmd or (os.path.altsep and os.path.altsep in cmd):
        return os.path.abspath(cmd) if os.path.isfile(cmd) else None
    exts = _extensions(cmd)
    for folder in search_path().split(os.pathsep):
        if not folder or not os.path.isabs(folder):
            continue
        for ext in exts:
            cand = os.path.join(folder, cmd + ext)
            if os.path.isfile(cand) and os.access(cand, os.X_OK):
                return os.path.abspath(cand)
    return None
