# 平台链接：抖音 / B站 / YouTube

> `SKILL.md` 只留入口。这里是浏览器的真实行为、失败分诊和降级顺序。所有命令都是 `vsum` 子命令，跨平台一致。

## 0. 最快的路

```bash
vsum "<链接>" -o out/<短名>              # 抓取 + 转写 + 摘要，一条命令
vsum "<链接>" -o out/<短名> --fetch-only  # 只抓视频
vsum fetch "<链接>" -o out/<短名>          # 同上，只下载
```

`<短名>` 用内容相关的英文或拼音，别用中文长标题（路径、日志、跨平台都更省事）。

## 1. 浏览器

`--browser` 的取值与真实顺序：

| 值 | 行为 |
|---|---|
| `auto`（默认） | 先找 Chrome，没有再找 Edge；都不在就交给 selenium-manager 下 driver |
| `chrome` / `edge` | 强制该家族；找不到直接报错 |
| `safari` | 只在 macOS，且必须显式指定；没有无头模式 |

抓抖音默认起**可见**窗口：无头更容易被风控。`--headless` 是可选加速，失败了就去掉。

独立 profile 目录（默认 `~/.cache/vsum/chrome`，Windows 为 `%LOCALAPPDATA%\vsum\chrome`）。
这个目录建不了时（沙箱只放行工作区、`%LOCALAPPDATA%` 只读），`vsum` 会自己依次退到
`%TEMP%\vsum-chrome` 和当前目录下的 `.vsum-profile`，并打一行
`warn: … 不可写，登录态改存 …`；三个都不行才报 `建不了可写的浏览器 profile 目录`：

```bash
vsum login douyin                          # 扫码一次，cookie 落进 profile
vsum "https://v.douyin.com/xxx/" -o out/x  # 之后直接抓
vsum login douyin --profile /tmp/p --timeout 120
```

`login` 每 3 秒查一次 `sessionid` / `sessionid_ss`，默认等 300 秒；成功就打印 profile 路径并关闭浏览器（cookie 落盘）。
`VSUM_BROWSER_PROFILE` 可以指定默认 profile，`--profile` 覆盖它。

### Windows 真机实测（2026-11-22，Edge 158 + selenium 4.53）

一条 `v.sum` 短链从零到 `video.mp4` 走通，但中间踩了四道坎，都和环境有关，不是代码逻辑：

| 症状 | 原因 | 处置 |
|---|---|---|
| `Cache folder (C:\Users\...\.cache\selenium) cannot be created: 拒绝访问` | 该目录当前账户建不了 | `set SE_CACHE_PATH=<可写目录>` |
| `Unable to obtain driver for MicrosoftEdge` | selenium-manager 的下载/解压被挡 | 手动下 `https://msedgedriver.microsoft.com/<Edge版本>/edgedriver_win64.zip`，解压出的 `msedgedriver.exe` 放进 `%SE_CACHE_PATH%\msedgedriver\win64\<版本>\` 或加进 PATH |
| `cannot create default profile directory` | 默认 profile 目录不可写 | 0.6.2 起自动换到 `%TEMP%\vsum-chrome`（看 warn 行）；仍失败用 `--profile <可写目录>` |
| `cannot create temp dir for unpacking extensions` | `%TEMP%` 不可写 | 把 `TEMP`/`TMP` 指向可写目录 |
| `tab crashed` | 渲染进程在受限账户/无 GPU 环境里挂掉 | `--headless` 加 `VSUM_BROWSER_ARGS="--no-sandbox,--disable-gpu,--disable-software-rasterizer"` |

`VSUM_BROWSER_ARGS` 用逗号或空格分隔，追加到浏览器启动参数；这类环境问题不该由 vsum 猜。

两条要自己留意的边界：

- **手工投放的 driver 无签名校验**：上面那条「下 `msedgedriver.exe` 放进缓存目录」等于让 vsum
  执行你放进去的二进制。只从 `msedgedriver.microsoft.com` / `chromedriver.chromium.org`
  这类官方来源取，并核对版本号；selenium-manager 自己的下载是另一套机制，这里不校验它。
- **`VSUM_BROWSER_ARGS` 能注入任意启动参数**：它是你自己的环境变量，别在共享/CI 环境里由别人设
  （`--user-data-dir`、`--proxy-server` 都能被它改掉）。

实测通过的命令（这一串能跑就说明链路是好的）：

```powershell
set SE_CACHE_PATH=D:\tmp\se
set TEMP=D:\tmp\temp & set TMP=D:\tmp\temp
set VSUM_BROWSER_ARGS=--no-sandbox,--disable-gpu
vsum fetch "https://v.douyin.com/xxxx/" -o out/x --browser edge --profile D:\tmp\edge-profile --headless
```


## 2. 抖音：走页面接口，不走 yt-dlp

yt-dlp 对抖音已经失效（403 / `Fresh cookies needed`），别在它上面花时间。`vsum` 的路径是：

1. 短链解析 → `www.douyin.com/video/<id>`
2. 浏览器打开视频页，读页面数据里的 `play_addr`（带 Referer 与 Chrome UA 下载）
3. 下载完写 `play.json`（解析结果、字节数、ffprobe 时长、warnings）

### 2.1 短链的三跳（「没认出视频 id」几乎都出在第一跳）

```
v.douyin.com/xxx
  └─302→ www.iesdouyin.com/share/video/<id>/?region=...   ← id 从这里开始才有
          └─→ www.douyin.com/video/<id>
```

两条硬要求，缺一条就跳不过去：

- **补 scheme**：分享文本里粘出来的是 `v.douyin.com/xxx`，没有 `https://`。urllib 会报
  `unknown url type`，而旧版 `resolve_redirect` 把异常吞了，最后报成「没认出视频 id」——
  错在解析、报在识别（`vsum fetch` 现在会自己补 `https://`）。
- **`iesdouyin.com` 要在页面白名单里**：它和 `douyin.com` 是同家的，但不在「直链下载白名单」里。
  跳转白名单（`PAGE_HOSTS`）比下载白名单（`DOWNLOAD_HOSTS`）宽一档，就是为了这一跳；
  下载仍然只认 `douyinvod.com` / `bytecdn.cn` 这些媒体域。

所以「拿不到 id」分两种，报错文案也分成两种（`fetch._no_id_error`）：

| 报错 | 真实含义 | 处置 |
|---|---|---|
| `短链没跳成功，拿不到视频 id：…（<原因>）` | 302 没发生：代理 / DNS / 防火墙 / 离线 | 先确认能开 `douyin.com`；不行让用户给完整 `www.douyin.com/video/<id>`，或下成本地文件 |
| `这个链接里没有视频 id` | 跳成功，但落地页不带 id | 让用户把分享文本整段粘过来，或给完整链接 |

地址栏里没有 id 时还会再读一遍首屏 HTML（`aweme_id` / `itemId` / `/share/video/<id>`），
因为跳转被拦时落地页往往把 id 放在页面数据里。

### 2.2 登录不是第一步

多数视频不登录也能取 detail，所以 `vsum login douyin` 只在**真的撞上风控**时才需要：
`detail 接口没给 aweme_detail`、`play_addr` 下载 403、页面只加载静态资源不再发媒体请求。
先直接抓，失败了再请用户扫码。

细节接口和下载各重试一次。接口报的时长与文件实测差超过 1 秒时只记 warning（文件已经落盘，继续用），不中断。

下载先写 `video.mp4.part`，校验不是 HTML 页面、体积不小于 64 KB 之后才原子改名成 `video.mp4`；失败只删临时文件，**上一次下好的视频原样留着**。同一链接在同一个目录里重跑会直接复用已有的视频（`play.json` 的 `source_url` 对得上、文件够大就算可复用），要重下加 `--force`。

失败时按这个顺序降级：

1. `vsum login douyin` 重新扫码 → 重试
2. 去掉 `--headless`（本来就是默认可见）
3. 换 `--browser edge` / `--browser chrome`
4. 请用户直接给本地文件——**不要连点重试**，风控窗口只会越拉越长

## 3. B站 / YouTube：yt-dlp

```bash
pip install '.[yt]'
vsum "https://www.bilibili.com/video/BV..." -o out/bili
vsum "https://www.youtube.com/watch?v=..." -o out/yt
```

格式固定为「不超过 1080p 的最佳视频 + 最佳音频，合并成 mp4」。需要登录才能看的视频，用 yt-dlp 自己的 `--cookies-from-browser` 先下好，再喂本地文件。

YouTube 从机房/代理 IP 常触发机器人检查（`The page needs to be reloaded`）；换网络或直接用本地文件。

## 4. 批量

```bash
vsum batch urls.txt -o out/batch
vsum batch index.json -o out/batch --json
```

- 清单：`urls.txt` 一行一条（`#` 开头为注释），或 `index.json` 的 `{"items":[{"href":...}]}`
- 目录名：`douyin-<awemeId>` / `bilibili-BV<id>` / `youtube-<id>`；认不出平台时 `other-<sha1(url)[:10]>`
- 已有 `ok: true` 的 `result.json` 且没给 `--force` → 跳过
- 默认串行；`--jobs N` 每条一个子进程并行（CUDA context 是进程级的，所以不下线程池）；
  `--devices cuda:0,cuda:1` 给并行进程分卡，串行时也认第一个
- 单项失败不中断，最后写 `batch.json`（原子替换）；`counts` 从 `items` 重算，
  含 `pending` / `interrupted`，有失败则退出码 5
- 并行子进程的日志在 `<out>/.logs/<序号>-<目录名>.log`：成功即删，失败保留并在条目的
  `error` 里给出路径；失败的目标目录由子进程自己建，不会留空壳
- 中途 Ctrl-C 或 kill：已完成的目录不会重转（复用条件见 README「已知限制」）

## 5. 失败分诊

| 症状 | 处置 |
|---|---|
| `不认识的链接` | 只支持抖音 / B站 / YouTube；其它平台先手动下好再喂文件 |
| `短链没跳成功，拿不到视频 id` | 302 被拦（代理/DNS/防火墙）；确认能开 douyin.com，或换完整链接/本地文件 |
| `这个链接里没有视频 id` | 链接不是视频页；让用户粘整段分享文本 |
| `建不了可写的浏览器 profile 目录` | 三个候选目录都不可写；`--profile <可写目录>`（换目录要重新扫码） |
| `play_addr` 下载 403 | 直链有时效；重跑一次，仍失败就重新解析 |
| `扫码超时` | 窗口里登录后重跑 `vsum login douyin`；或加 `--timeout` |
| Safari 起不来 | Safari → 设置 → 高级 → 显示开发菜单 → 允许远程自动化 |
| Edge/Chrome 找不到 | `vsum doctor` 看 `browser` 行；装浏览器或 `--browser` 指定另一个 |
| 抓完视频但转写失败 | 抓取和转写是两段；先 `--fetch-only` 确认视频在，再查 ffmpeg / av |
| 时长为 null | 缺 ffprobe；不影响转写，只是 manifest 里没时长 |

## 6. macOS 专属

- Safari 需要「允许远程自动化」，否则 `vsum --browser safari` 报权限错误
- Chrome 首次被 selenium 驱动时会弹「允许控制」提示，点允许即可；独立 profile 不会污染日常浏览器
- macOS arm64 + Python 3.9 装依赖会退到旧版 onnxruntime / av / tokenizers；用 `uv venv --python 3.12` 更稳，`vsum doctor` 会提示这一条
