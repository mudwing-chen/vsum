#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""skill bundle 自检：frontmatter 合规、链接都能落地、手册里提到的命令真的存在。

skill 是发给别的 agent 读的产物，和 CLI 一样会有「文档漂了」的问题：
命令改名、references 挪位、frontmatter 少了必填字段——这些在 CI 里都该红。
本体是 SKILL.md + references/，所以这里按「bundle」而不是「仓库」检查。
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from vsum import cli  # noqa: E402

FAIL = []


def check(name, cond, detail=""):
    if not cond:
        FAIL.append("%s %s" % (name, detail))


# DSH 的本地 skill 契约（@deepseek-ai/dsh-skill-filesystem）：
# 目录 bundle `<name>/SKILL.md`，YAML frontmatter 里 name/description 必填，
# 可选 whenToUse / metadata / disable-model-invocation / user-invocable，
# name 必须是 kebab-case；其余键属于别的生态，写进来不算「标准」。
REQUIRED = ("name", "description")
OPTIONAL = ("whenToUse", "metadata", "disable-model-invocation", "user-invocable")
KEBAB = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
DESC_MAX = 1024
BODY_MAX = 500


def split_frontmatter(text):
    """返回 (frontmatter 文本, 正文)。格式不对返回 (None, text)。"""
    if not text.startswith("---"):
        return None, text
    end = text.find("\n---", 3)
    if end == -1:
        return None, text
    return text[3:end].strip("\n"), text[end + 4:]


def parse_frontmatter(block):
    """够用就行的 frontmatter 解析：顶层 `key: value` + 一层 `metadata:` 缩进。

    不引 PyYAML：测试要求零第三方依赖，而 frontmatter 只有这几种形状。
    """
    data, current = {}, None
    for raw in block.splitlines():
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        if raw[:1] in (" ", "\t") and current:
            key, _, value = raw.strip().partition(":")
            data[current][key.strip()] = value.strip().strip('"')
            continue
        key, sep, value = raw.partition(":")
        if not sep:
            return None
        key, value = key.strip(), value.strip().strip('"')
        if value:
            data[key] = value
            current = None
        else:
            data[key] = {}
            current = key
    return data


skill_path = os.path.join(ROOT, "SKILL.md")
check("SKILL.md 在 bundle 根上", os.path.isfile(skill_path), skill_path)
text = open(skill_path, encoding="utf-8").read() if os.path.isfile(skill_path) else ""
front, body = split_frontmatter(text)
check("有 frontmatter", front is not None, text[:40])
meta = parse_frontmatter(front or "")
check("frontmatter 能解析", isinstance(meta, dict), front)

if isinstance(meta, dict):
    for key in REQUIRED:
        check("必填 %s" % key, isinstance(meta.get(key), str) and meta[key].strip(), meta.get(key))
    unknown = [k for k in meta if k not in REQUIRED + OPTIONAL]
    check("没有生态外的键", not unknown, unknown)
    name = meta.get("name") or ""
    check("name 是 kebab-case", bool(KEBAB.match(name)), name)
    # 仓库根就是这个 bundle，检出目录叫什么由用户决定（git clone url other）；
    # 「name 与目录同名」只在真的装进 skill 根时才成立，那条在下面按安装路径检查。
    check("name 是发行名", name == "vsum", name)
    desc = meta.get("description") or ""
    check("description 是单行", "\n" not in desc)
    check("description 不超长", len(desc) <= DESC_MAX, len(desc))
    check("description 写了「什么时候用」", "使用" in desc or "use" in desc.lower(), desc)
    check("有 whenToUse", isinstance(meta.get("whenToUse"), str) and meta["whenToUse"].strip(),
          meta.get("whenToUse"))
    md = meta.get("metadata")
    check("metadata 是映射", isinstance(md, dict), md)
    if isinstance(md, dict):
        for key in ("version", "license", "homepage"):
            check("metadata.%s" % key, bool(md.get(key)), md)
        check("metadata.version 与包版本一致",
              md.get("version") == __import__("vsum").__version__,
              (md.get("version"), __import__("vsum").__version__))

check("正文不超长（渐进披露）", len(body.splitlines()) <= BODY_MAX, len(body.splitlines()))
check("正文不是空的", len(body.strip()) > 500, len(body.strip()))

# 相对链接必须落地：skill 会被拷到 ~/.dsh/skills/<name>/，那里没有仓库的 docs/tests
link_re = re.compile(r"\[[^\]]*\]\(([^)]+)\)")
bundle_files = ["SKILL.md"] + [
    os.path.join("references", n) for n in sorted(os.listdir(os.path.join(ROOT, "references")))
    if n.endswith(".md")]
broken = []
for rel in bundle_files:
    src = os.path.join(ROOT, rel)
    if not os.path.isfile(src):
        broken.append("%s（文件不存在）" % rel)
        continue
    for target in link_re.findall(open(src, encoding="utf-8").read()):
        if re.match(r"^[a-z]+://", target) or target.startswith("#"):
            continue
        target = target.split("#")[0]
        if not target:
            continue
        if not os.path.exists(os.path.join(os.path.dirname(src), target)):
            broken.append("%s -> %s" % (rel, target))
check("所有相对链接都落地", not broken, broken)

# 手册里提到的 `vsum <子命令>` 必须真的存在：文档改了命令名而代码没跟上，这里会红
real = set(cli.SUB) | {"transcribe"}
not_commands = {"help", "x", "smoke", "batch", "urls.txt"}
mentioned = set()
for rel in bundle_files:
    src = os.path.join(ROOT, rel)
    if os.path.isfile(src):
        mentioned |= set(re.findall(r"`?vsum ([a-z][a-z-]{2,})", open(src, encoding="utf-8").read()))
bad_cmds = sorted(c for c in mentioned - real - not_commands if not c.startswith("-"))
check("手册里的子命令都存在", not bad_cmds, bad_cmds)
check("手册确实写了子命令", len(mentioned & real) >= 6, sorted(mentioned & real))

# 安装副本（这台机器上才有）：bundle 里不该混进 README、legacy 快照这类非 skill 文件
installed = os.path.expanduser(os.path.join("~", ".dsh", "skills", "vsum"))
if os.path.isdir(installed):
    # 两种装法都合法：拷一份干净的 bundle，或把整个仓库 junction/软链进来（开发用）。
    # 后者里面有 vsum/ tests/ docs/，那是仓库不是 bundle，别拿「只有标准条目」要求它。
    linked = os.path.realpath(installed) == os.path.realpath(ROOT)
    if not linked:
        allowed = {"SKILL.md", "references", "scripts", "assets"}
        check("安装副本只有标准条目", set(os.listdir(installed)) <= allowed,
              sorted(os.listdir(installed)))
    check("安装后 name 与目录同名", meta.get("name") == "vsum", (meta.get("name"), installed))
    check("安装副本的 SKILL.md 与仓库一致",
          open(os.path.join(installed, "SKILL.md"), encoding="utf-8").read() == text, "内容不同")

if FAIL:
    print("FAIL\n" + "\n".join(FAIL))
    sys.exit(1)
print("OK skill")
