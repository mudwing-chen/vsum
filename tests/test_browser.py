#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""浏览器层纯函数回归：profile 解析、平台路径、参数校验。不装 selenium、不起浏览器。"""
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
from vsum import browser  # noqa: E402

FAIL = []
N = [0]


def check(name, cond, detail=""):
    N[0] += 1
    if not cond:
        FAIL.append("%s %s" % (name, detail))


check("默认 profile 指向平台默认目录",
      browser.profile_dir() == os.path.abspath(browser.default_profile()), browser.profile_dir())
if sys.platform != "win32":
    check("非 Windows 默认 profile 在 ~/.cache/vsum/chrome",
          browser.default_profile() == os.path.join(os.path.expanduser("~"), ".cache", "vsum", "chrome"))

old = os.environ.get("VSUM_BROWSER_PROFILE")
try:
    # profile_dir 返回 abspath(expanduser(...))，断言也得先规范化：
    # 直接比 expanduser 的原始串在 Windows 上会因为 "C:\a/b" 和 "C:\a\b" 而假红。
    os.environ["VSUM_BROWSER_PROFILE"] = "~/tmp/vsum-profile"
    want = os.path.abspath(os.path.expanduser("~/tmp/vsum-profile"))
    check("VSUM_BROWSER_PROFILE 生效", browser.profile_dir() == want, browser.profile_dir())
    want2 = os.path.abspath("/tmp/absolute-p")
    check("--profile 优先级最高", browser.profile_dir("/tmp/absolute-p") == want2, browser.profile_dir("/tmp/absolute-p"))
finally:
    if old is None:
        os.environ.pop("VSUM_BROWSER_PROFILE", None)
    else:
        os.environ["VSUM_BROWSER_PROFILE"] = old

win_p = browser.default_profile({"LOCALAPPDATA": r"C:\LOCAL"}, "Windows")
check("Windows 默认 profile 用 LOCALAPPDATA",
      win_p == os.path.join(r"C:\LOCAL", "vsum", "chrome"), win_p)
fallback = browser.default_profile({}, "Windows")
check("LOCALAPPDATA 缺失时退 AppData/Local",
      fallback.endswith(os.path.join("vsum", "chrome")) and "AppData" in fallback, fallback)

fake_env = {"ProgramFiles": r"C:\PF", "ProgramFiles(x86)": r"C:\PF86", "LOCALAPPDATA": r"C:\LOCAL"}
win = browser.windows_candidates(fake_env)
check("Windows 三个根 × 两个浏览器 = 6 条", len(win) == 6, len(win))
check("Windows chrome 路径", ("chrome", os.path.join(r"C:\PF", "Google", "Chrome", "Application", "chrome.exe")) in win)
check("Windows edge 路径", ("edge", os.path.join(r"C:\LOCAL", "Microsoft", "Edge", "Application", "msedge.exe")) in win)
check("Windows 候选不含 None", all(p for _, p in win))
check("空 env 不炸", browser.windows_candidates({}) == [])

mac = browser.candidates("Darwin")
check("macOS 候选里有 Edge", any(k == "edge" and "Microsoft Edge" in p for k, p in mac), mac)
check("macOS Chrome 在前", mac[0][0] == "chrome", mac[0])
check("Linux 候选非空", len(browser.candidates("Linux")) >= 3)

tmp = tempfile.mkdtemp(prefix="vsum-browser-")
try:
    pf = os.path.join(tmp, "PF")
    os.makedirs(os.path.join(pf, "Microsoft", "Edge", "Application"))
    edge_exe = os.path.join(pf, "Microsoft", "Edge", "Application", "msedge.exe")
    open(edge_exe, "w").close()
    check("find_binary 找到 Edge", browser.find_binary("edge", "Windows", {"ProgramFiles": pf}) == edge_exe)
    check("find_binary 找不到 chrome 返回 None",
          browser.find_binary("chrome", "Windows", {"ProgramFiles": pf}) in (None, shutil.which("chrome")))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

try:
    browser.open_browser("opera")
    check("非法浏览器名报 BrowserError", False)
except browser.BrowserError as exc:
    check("非法浏览器名报 BrowserError", "opera" in str(exc), str(exc))
except ImportError:
    check("非法浏览器名先校验再 import selenium", False, "ImportError 先发生了")


# 等扫码期间要能被 Ctrl-C 打断，而且不能漏掉 Chrome/chromedriver。
# KeyboardInterrupt 是 BaseException，`except Exception: close(driver)` 接不住它。
class _FakeDriver:
    def __init__(self, cookies=None, get_error=None):
        self.quit_called = False
        self.page_timeout = None
        self._cookies = cookies or []
        self._get_error = get_error

    def set_page_load_timeout(self, sec):
        self.page_timeout = sec

    def get(self, url):
        if self._get_error is not None:
            raise self._get_error

    def get_cookies(self):
        return list(self._cookies)

    def quit(self):
        self.quit_called = True


class _CtrlCDriver(_FakeDriver):
    """等到第一次轮询就按下 Ctrl-C。"""

    def get_cookies(self):
        raise KeyboardInterrupt()


class TimeoutException(Exception):
    """名字和 selenium 的一致就够了：browser.is_timeout 按类名判定。"""


_orig_open = browser.open_browser
try:
    ctrl_c = _CtrlCDriver()
    browser.open_browser = lambda **kw: (ctrl_c, "chrome")
    try:
        browser.login_douyin(timeout=5)
        check("Ctrl-C 不该被吞掉", False)
    except KeyboardInterrupt:
        check("Ctrl-C 继续往上抛", True)
    check("Ctrl-C 之后 driver 被关掉", ctrl_c.quit_called)
    check("登录前设了页面加载超时", ctrl_c.page_timeout == 40, ctrl_c.page_timeout)

    timed_out = _FakeDriver(get_error=TimeoutException("timeout: 页面 40 秒没加载"))
    browser.open_browser = lambda **kw: (timed_out, "chrome")
    try:
        browser.login_douyin(profile="/tmp/vsum-login-p", timeout=5)
        check("页面加载超时要报 BrowserError", False)
    except browser.BrowserError as exc:
        msg = str(exc)
        check("页面加载超时报 BrowserError 且不是 selenium 异常", True)
        check("超时提示提到 profile", "profile" in msg, msg)
        check("超时提示提到没加载出来", "没加载出来" in msg or "页面没打开" in msg, msg)
    check("超时之后 driver 被关掉", timed_out.quit_called)

    ok_driver = _FakeDriver(cookies=[{"name": "sessionid"}, {"name": "ttwid"}])
    browser.open_browser = lambda **kw: (ok_driver, "chrome")
    got_driver, got_kind = browser.login_douyin(timeout=1)
    check("扫码成功返回 driver", got_driver is ok_driver and got_kind == "chrome", got_kind)
    check("成功时不关浏览器（留给调用方）", not ok_driver.quit_called)
    browser.close(got_driver)
    check("close() 关掉 driver", ok_driver.quit_called)

    deadline_driver = _FakeDriver()          # 一直没登录 -> 扫码超时
    browser.open_browser = lambda **kw: (deadline_driver, "chrome")
    try:
        browser.login_douyin(timeout=0)
        check("扫码超时要报 BrowserError", False)
    except browser.BrowserError as exc:
        check("扫码超时要报 BrowserError", "超时" in str(exc), str(exc))
    check("扫码超时也关掉 driver", deadline_driver.quit_called)
finally:
    browser.open_browser = _orig_open

check("is_timeout 认 TimeoutException", browser.is_timeout(TimeoutException("x")))
check("is_timeout 不认别的异常", not browser.is_timeout(OSError("x")))
check("close(None) 不炸", browser.close(None) is None)


class _DeadDriver:
    def quit(self):
        raise RuntimeError("session deleted because of page crash")


check("close() 容忍已死的 driver", browser.close(_DeadDriver()) is None)

if FAIL:
    for f in FAIL:
        print("FAIL " + f)
    sys.exit(1)
print("OK browser (%d checks)" % N[0])


# selenium-manager 默认会往 plausible.io 报统计，和「默认不上传」直接冲突，
# 而且它失败时会把 Error sending stats to Plausible 混进 vsum 的输出。
import os as _os  # noqa: E402

_orig = browser._selenium
_os.environ.pop("SE_AVOID_STATS", None)


def _boom():
    raise browser.BrowserError("stop here")


try:
    browser._selenium = _boom
    try:
        browser.open_browser()
    except browser.BrowserError:
        pass
    check("启动浏览器前关掉 selenium 统计",
          _os.environ.get("SE_AVOID_STATS") == "1", _os.environ.get("SE_AVOID_STATS"))
finally:
    browser._selenium = _orig
