---
name: vsum
description: 视频/音频 → 可逐秒引用的逐字稿 + 带出处的摘要，专名用画面 OCR 核对。给出本地文件或抖音/B站/YouTube 链接、要转写或提炼要点时使用。Video/audio to a timestamped transcript with per-bullet provenance.
whenToUse: 用户给出视频或音频（本地文件、抖音短链/视频页、B站、YouTube 链接），要求转写、出字幕、总结、提炼要点、问「这句话在第几秒」、把那一段剪出来听，或核对专有名词/产品名/版本号时。
metadata:
  version: "0.6.4"
  license: MIT
  homepage: https://github.com/mudwing-chen/vsum
  install: pip install -e . 或 uv tool install "vsum-cli @ git+https://github.com/mudwing-chen/vsum"
  cli: vsum >= 0.6.2
  platforms: macOS / Linux / Windows
---

# vsum

视频/音频 → **可逐秒引用的逐字稿** + **每条带出处的摘要**。本体是一个 CLI，这个 skill 是它的
agent 手册：怎么跑、先定什么、按什么顺序读、什么算成功、失败了怎么办。

```bash
vsum <文件|链接> -o out/<短名>      # 转写 + 导出 + 抽取式摘要
vsum find out/ "关键词"             # 这句话在第几秒
vsum clip out/ 03:41 -o clip.mp4    # 把那一秒剪出来听
```

范围：转写、字幕、带出处的摘要、专名核对。**不翻译、不做说话人分离、不烧字幕**；
摘要只保证「每条有出处」，不保证「摘得对」——这些别答应用户。

查表去这里：参数/产物/退出码 [references/cli.md](references/cli.md)，平台与风控
[references/platform.md](references/platform.md)，专名与 OCR [references/terms.md](references/terms.md)，
依赖与故障 [references/troubleshoot.md](references/troubleshoot.md)；单个命令 `vsum help <命令>`。

## 0. 开工前：确认是哪个 vsum

```bash
vsum --version      # 要 0.6.2+；没有这个命令或低于 0.6 → 用 python3 -m vsum（Windows: py -3 -m vsum）
vsum doctor         # MISSING 才必须装；warn / extra 是能降级跑的
```

PyPI 上的 `vsum` **是另一个同名项目**（Baire 的 video-summary），装错会得到完全不同的 CLI。
本项目的发布名是 `vsum-cli`，命令仍是 `vsum`；还没发到 PyPI，安装只有两条：
`pip install -e .`，或 `uv tool install "vsum-cli @ git+https://github.com/mudwing-chen/vsum"`。
`vsum doctor` 里没有 `model_cap` / `plan` 行、或 `dist` 行不是 `ok`（正确时显示 `mudwing-chen/vsum（vsum-cli）`），
就是装错了：改用 `python3 -m vsum`，并提醒用户卸掉装错的那个包。

同名 skill 也会撞：本机若还装着别的视频总结 skill（video-summary 之类），触发词都是
「抖音/B站/YouTube + 转写/总结」。一件事只用一个 skill——调 `vsum` 命令的活归这里；
另一套的登录与链接脚本不认这里的参数，别混着用。

## 1. 先定产物落哪

vsum 只写 `-o` 给的目录。**先按建议的位置写，写不了它会自己退回工作区**：

```bash
vsum <文件> -o "D:/vsum/<短名>"     # 建议：先给非系统盘
```

- `-o` 不可写（沙箱只允许写工作区、盘符不存在、目录只读）时，vsum 退到 `./out/<同名>`
  并在 stderr 打 `warn: ... 不可写，产物改落 ...`。**看到这行就把实际目录告诉用户**，
  别换个盘再试——选盘是建议，不是前提，为它重试三次是白花时间。
- 体积不小：10 分钟视频带 `video.mp4` + `audio.wav` 是 200 MB 级，`batch --jobs 2` 能到几个 G。
- 开跑前看 `vsum doctor` 的 `disk` 行：低于 3 GB 就别跑长视频或批量，先问用户换目录或清理。
- 转写完成后 `video.mp4` / `audio.wav` 可以删，`segments.json` 留着就能复用（重跑只重抽音频）——
  空间紧时主动这么建议。

## 2. 主路径

```bash
vsum <文件> -o out/<名>/        # 本地文件
vsum "<链接>" -o out/<名>/      # 抖音/B站/YouTube，需要 [browser,yt]
```

`<名>` 用内容相关的英文或拼音，别用中文长标题（路径、日志、跨平台都更省事）。

**无声、纯音乐、全程没人说话的素材不要跑**：VAD 会把整段过滤掉，结果是 0 段 + 退出 4。
先确认有音轨；没有就直接告诉用户这件事做不了（要字幕只能人工听写）。

`--summary llm` 会把逐字稿发出去：只在用户明确同意用外部模型时才加，并且 `--llm-url`
必须是 https 或本机 http（vsum 会拒绝其它目标与跨主机重定向）。key 用环境变量
`VSUM_LLM_KEY`，不要写进命令行。

### 2.1 抖音链接

```bash
vsum fetch "v.douyin.com/UIknNpXybIU/" -o out/x     # 不带 https:// 也认（分享文本里就是这样）
vsum "<整段分享文本>" -o out/x                        # 整段粘也行：vsum 会先抠出链接
```

抖音分享按钮给的是「一串统计数字 + 标题 + 话题标签 + 短链 + 一句引导语」，用户会整段粘过来。
`vsum fetch` 和 `vsum` 都会先把里面的 http(s) 链接抠出来再认平台，不需要你手工截。
`--dry-run` 会把这行打印成 `计划：… （浏览器 auto，id 7710625362497096960）`；没有 id 时打印
`没认出 id（原因）`——这是判断短链还通不通的最快办法。

短链的路径是三跳：`v.douyin.com/xxx` →（302）`iesdouyin.com/share/video/<id>` →
`www.douyin.com/video/<id>`。**id 只在第二跳之后才出现**，所以「没认出视频 id」几乎总是第一跳没成功，
不是链接给错了。两种失败分开报，两张不同的修法：

| 报错 | 含义 | 怎么办 |
|---|---|---|
| `短链没跳成功，拿不到视频 id：…（<原因>）` | 网络 / 代理 / 防火墙拦了 302 | 先确认这台机器能打开 `douyin.com`；不行就让用户给完整的 `www.douyin.com/video/<id>`，或把视频下到本地走 `vsum <文件>` |
| `这个链接里没有视频 id` | 跳成功，但落地页不带 id | 让用户把**分享文本整段**粘过来（里面带短链），或直接给完整链接 |

浏览器起不来是另一类：默认 profile 目录建不了时 vsum 会自动换到 `%TEMP%\vsum-chrome` 并打
`warn: … 不可写，登录态改存 …`；三个候选都不行才报 `建不了可写的浏览器 profile 目录`，
这时用 `--profile <可写目录>`（例如产物目录下的 `.browser-profile`）。

**`vsum login douyin` 不是默认第一步**：多数视频不登录也能取 detail。只在真的撞上风控
（`detail 接口没给 aweme_detail`、下载 403、页面只加载静态资源、反复重试仍空）时才停下来请用户扫码：

```bash
vsum login douyin            # 会打开可见的 Chrome/Edge 窗口等扫码，默认 300 秒超时
```

- 这一步 agent 做不了：**停下来请用户扫码**，说清会弹一个窗口、扫完窗口自己关、超时会退出。
- 扫码失败、超时或一直风控：请用户把手上的视频下到本地，然后走 `vsum <文件>`。
  不要连续重试——风控越试越久。

## 3. 收尾判据

1. 退出码 0。非 0 按 [references/cli.md](references/cli.md) 的码表处置，别猜（2 输入错、3 缺依赖、
   4 转写/抓取失败、5 评测或 batch 有失败项、130 中断）。
2. `out/result.json` 存在且 `ok: true`，`counts.segments > 0`。
3. `warnings` 非空就转述给用户：下载复用、导出修正、LLM 退避都会记在这里。
4. `counts.low_conf` 与 `transcript.md` 里的 `⚠` 同源、条数一致；不一致说明产物被改过。
5. 来源自检：从摘要里挑一条要点，`vsum find out/ "<要点文本>"` 必须命中。
   要点是原文子串，命中失败就是产物或摘要有一边不对。
   **`find` 默认读 `segments.fixed.json`**（§5 改词的产物）：改过词之后，拿原稿自检必然假报警
   （原稿是「曲线你和」，摘要是「曲线拟合」）。输出第一行会写清搜的是哪个文件；要查原稿加 `--raw`。
6. 顺序：**先 §5 改词，再回来看 §3**。§3.5 的判据和 §5 的改词是同一份真相的两个视角，
   反过来做就会自己跟自己打架。

## 4. 读什么、怎么读

先看 `result.json`（判据都在这），再决定读不读 `summary.md`。

**`summary.md` 只有在四条都满足时才当第一读物**：概览要点 ≥3 条、`summary.fragments == 0`、
`summary.dropped ≤ 1`、`summary.punctuation ≥ 0.3`（这四个数都在 `result.json` 里，别自己数）。
任一条不满足就跳过它，直接读 `transcript.md` 自己写（见 §6），并把跳过原因告诉用户。

`summary.fragments` 数的是**悬空半句**：以逗号 / 顿号 / `的` / `随着` / `在于` 这类词收尾的要点。
它字数够、也带时间戳，但不是一句话——只数长度会放行「随着OBS5.5的发布,」这种开头就断的句子。

`summary.punctuation` 是**带句末标点的段占比**。实测一集物理课整篇 0.0：转写没有标点，
抽取式摘要只能切出「2M下降 HM上升H」这种板书碎片（这类内容现在只进「关键数字」，
不进概览，但整份摘要仍然偏碎）。数低不代表转写坏了，只代表**摘要别当第一读物**。

- `transcript.md`：结论以它为准。每段一行，`[mm:ss]` 是引用锚点（满一小时 `[H:MM:SS]`）；
  `⚠` 是低置信段（全片 `avg_logprob` 最低的一批，约 10%，同分整组进或整组不进），引用前先核对。
- `segments.json` 的 `temperature` 非 0 表示这段走了温度回退，比前一段更不可靠。
- 定位原文不用翻文件：`vsum find out/ "关键词" --context 1`（没命中退出 1），
  `vsum clip out/ 03:41 -o clip.mp4` 把那一秒前后剪出来听。
- 引用只写 `[mm:ss]`，不要写「第 N 段」——异常 cue 被修正后段号与字幕条目号会错开。

## 5. 专有名词与 OCR

转写对插件名、包名、人名、版本号几乎必错，换大模型也不解决。**画面上出现的拼写是权威的**：

```bash
pip install 'vsum[ocr] @ git+https://github.com/mudwing-chen/vsum'   # 一次性
vsum ocr out/                        # 抽低置信帧 + OCR，出 ocr.md / ocr.json
vsum ocr out/ --every 30             # 扫标题卡/信息卡
vsum fix out/ --from-ocr out/ocr.json --apply                   # 只写 high
vsum fix out/ --from-ocr out/ocr.json --apply --apply-medium    # 连 medium 一起写
vsum fix out/ --from-ocr out/ocr.json --terms 词表.json --apply --apply-medium  # 两批规则一起给
vsum export --segments out/ -o out2/                            # 导出改过词的字幕（--raw 要原稿）
```

**规则要一次给全。** `fix` 每次都从原稿重算，只带一批规则重跑会把上一批的改动覆盖掉——
它会告警「这一轮会丢掉上一轮已经做过的 N 处修正」，但那意味着文件已经被覆盖了。
手写词表补的那几条和 OCR 候选要写在同一条命令里。

`ocr.md` 两节：**候选修正**（画面上拼写 vs 转写，带相似度与时间）和**逐帧对照**。
候选有五条通道：形状、读音（Soundex）、逐字差异（中文同音字）、**同上下文换词**
（前后一样、中间不同：`Web知识大赏`→`Vibe 知识大赏`、`OBS5.5`→`Opus 5.5`）。
数字对不上、词数对不上、单字差异一律只报不改（`applicable: false`）。
字幕与语音常差一句，所以对照按「时间窗里最像的那段」配，不是「包含这一秒的那段」。
`medium` 默认只报不改，置信度是人工标签不是概率。`fix` 零命中时既不写也不删
`corrections.json`（它可能是用户的输入）。

**候选 0 条 ≠ 没有错词。** 五条通道都要求「画面和转写对得上同一句」，标题卡和口播错位时就够不到。
真撞上 0 条时 `vsum ocr` 会直接打印兜底三步，照做，**不要跳过这一步就交**：

1. 打开 `ocr.md` 的「逐帧对照」，自己比对画面文字和口播
2. 写一份词表：`{"terms":[{"canonical":"曲线拟合","variants":[{"surface":"曲线你和"}]}]}`
3. `vsum fix out/ --terms 词表.json --apply --apply-medium`

OCR 给的是候选，判断在人。真实一轮的实测：7 帧、画面真值抓得很准、候选 0 条，
最后靠手写词表补了 14 处——这正是为什么 0 条必须当成「还没查」而不是「查完了」。

另一条真实边界：**烧在画面上的字幕常常是改写，不是逐字稿**（这集实测：画面「压杠全开，在环顶
也掉不下来？」/ 台词「可物理说 按设计速度 压杠全开 人也掉不下来」，相似度不到 0.6，配不上）。
配不上时不会产生候选，但「逐帧对照」里照样有那一屏——所以读对照表这一步不能省。

改完词还有两个只读命令可用：`vsum audit out/`（词表命中体检）和 `vsum mine out/`（挖词表外
的同音变体，只报不改）。细节与词表结构见 [references/terms.md](references/terms.md)。

## 6. 重写摘要

要重写就写**新文件 `summary.agent.md`**，别覆盖 `summary.md`——那份过了回查门（要点必须是原文
子串），是唯一能对账的版本；覆盖掉就再也没法验了，交付时把两份都留给用户。要点**保留每条的 `[mm:ss]`**：

1. 一句话摘要
2. 故事线 / 论证结构
3. 最动人的细节 / 关键数据
4. 主题
5. 转写不确定处（标「未能核实」，不要硬编）

用户只要要点时省略第 3 节。

## 7. 批量与只抓取

```bash
vsum batch urls.txt -o out/batch     # 一行一条；也收 index.json
vsum batch urls.txt -o out/batch --jobs 2 --devices cuda:0,cuda:1
vsum fetch "<链接>" -o out/x         # 只下载，不转写
```

`batch` 默认串行；`--jobs N` 每条一个子进程，`--devices` 分卡（串行也认第一个）。
已有 `ok` 的 `result.json` 就跳过，失败不中断（退出码 5），汇总在 `batch.json`
（`counts` 的五项与 `items` 对得上）。并行失败的子进程日志在 `<out>/.logs/`，
条目 `error` 里给了路径——先看日志再重跑；同一链接连续失败两次就停手。
`fetch` 重跑会复用已下好的视频（`play.json` 的 `source_url` 对得上且文件够大），要重下加 `--force`。

## 8. 失败对照

| 症状 | 处置 |
|---|---|
| `warn: … 不可写，产物改落 …` | `-o` 写不了，vsum 已退回工作区；把实际目录告诉用户，别再换盘重试 |
| `短链没跳成功，拿不到视频 id` | 网络/代理拦了 302；确认能开 `douyin.com`，或让用户给完整链接 / 本地文件 |
| `这个链接里没有视频 id` | 链接不是视频页；让用户粘整段分享文本 |
| `建不了可写的浏览器 profile 目录` / `cannot create default profile directory` | 三个默认目录都不可写；加 `--profile <可写目录>`（换目录要重新扫码） |
| `doctor` 报 ffmpeg `MISSING` | 装 ffmpeg 并放进 PATH；抽音频要用 |
| 链接连续失败 / 风控 | 请用户重新扫码登录；还不行改用本地文件 |
| 模型下载失败 | `set HF_ENDPOINT=https://hf-mirror.com`，或 `--model <本地模型目录>` |
| 显存不足 | 自动降档（batch 减半 → compute → 模型 → CPU，最多 3 次，记在 `decode.fallbacks`）；仍失败再手动降 `--model` 或设 `WHISPER_COMPUTE=int8` |
| 字幕条目少于段数 | 正常：空文本 / 负时间 / 零时长被修正，逐条记在 `manifest.export.invalid_cues` |
| `ffmpeg 抽不出音频` | 退出 2，不是缺依赖：输入文件损坏或不是音视频 |
| `UnicodeDecodeError: 'gbk' codec ...` | 解析 vsum 输出时没按 UTF-8 解码（管道输出是 UTF-8）；读子进程输出要显式 `encoding="utf-8"`，或设 `VSUM_IO_ENCODING=gbk` |
| `没有识别到任何语音` | 退出 4：静音/纯音乐，或 VAD 太严；`--vad-threshold` 或 `--no-vad` 再试 |
| `find` 没命中但摘要里明明有 | 改过词之后搜的是 `segments.fixed.json`；要查原稿加 `--raw`（顺序：先 §5 改词，再 §3.5 自检） |
| `GPU 探测失败（…）：卡在但用不了` | `nvidia-smi` 报错（权限/驱动），不是没有卡；修驱动，或接受 CPU（约慢一个数量级） |
| `模型加载失败 … Could not determine home directory` | 这个进程没有 `HOME`/`USERPROFILE`（cron、服务账号常见）：设 `HF_HOME`，或 `--model <本地模型目录>` |
| 第二次 `fix` 之后上一轮的改动没了 | 规则没带全；`--from-ocr` 与 `--terms` 写在同一条命令里 |

## 9. 这个 skill 还灵不灵：三条命令自检

换过机器、升过版本、或上一次跑得很怪时，先跑这三条，别带着怀疑往下做：

```bash
vsum --version                       # 期望 vsum 0.6.2+
vsum doctor                          # 期望没有 MISSING；device / model / ffmpeg 三行是关键
vsum find <任意产物目录> "关键词"      # 期望退出 0 或 1（1 只是没命中），不能是 2/3
```

端到端只在上面的结果异常时才做，用一段 30–60 秒的真实人声（有字幕/信息卡的更好）：

```bash
ffmpeg -y -v error -ss 60 -t 40 -i <原视频> -c copy /tmp/clip.mp4
vsum /tmp/clip.mp4 -o out/smoke --model small
```

期望四件事同时成立，缺一条就说明这条链路坏了：

| 看什么 | 期望 |
|---|---|
| 退出码 | 0 |
| `out/smoke/result.json` | `ok: true`，`counts.segments > 0`，`summary.fragments` 是数字 |
| `out/smoke/transcript.md` | 每行以 `[mm:ss]` 开头、中文可读；**标点不一定有**（看素材，见 §4 的 `punctuation`） |
| `vsum ocr out/smoke --times 24` | 出 `ocr.md`；候选 0 条也算通过（会打印兜底三步） |

抓取那条链单独验（需要网络和浏览器）：`vsum fetch "v.douyin.com/<任意有效短链>" -o out/p --dry-run`
应该打印出 aweme id。

## 文件地图

| 路径 | 内容 |
|---|---|
| `SKILL.md` | 本手册：判据、顺序、失败出口 |
| `references/cli.md` | 参数表、环境变量、产物、退出码 |
| `references/platform.md` | 浏览器与平台抓取、风控、批量 |
| `references/terms.md` | 抽帧核查、五条通道、词表、`vsum fix` |
| `references/troubleshoot.md` | 依赖、故障对照、macOS 注意 |

`vsum` 本体（`vsum/` 包、`tests/`、`docs/`）在仓库 https://github.com/mudwing-chen/vsum ，
本 skill 只带操作手册；命令本身由 `vsum --version` 那条检查确认存在。
