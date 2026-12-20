"""Replace one verified standard Windows Edit field via WM_SETTEXT. Default is read-only."""
import ctypes
import time

import argparse
import json
import re
import sys
import unicodedata

import win32gui as gui
import win32process

SENSITIVE = re.compile(
    r"账号|帐号|银行账户|动态码|短信码|PIN码|密码|口令|密钥|密保|验证码|授权码|令牌|支付|银行卡|身份证|助记词|私钥|登录|登入|交易|"
    r"passw|passcode|passphrase|secret|api[ _-]?key|private[ _-]?key|token|cvv|credit.card|"
    r"账户|帳號|密碼|安全码|校验码|一次性代码|一次性密码|信用卡|"
    r"one[ _-]?time[ _-]?(?:code|password)|(?:verification|security|auth|access)[ _-]?code|"
    r"account[ _-]?(?:number|no|id|name)|(?:bank|user)[ _-]?account|"
    r"(?<![a-z])(?:otp|pin|login|sign[ _-]?in|2fa|mfa)(?![a-z])", re.I)


def sensitive(text):
    # Win32 '&' marks a mnemonic and can appear inside a sensitive word.
    name = unicodedata.normalize("NFKC", text).replace("&", "")
    return not name.isprintable() or bool(SENSITIVE.search(name))


def require(test, reason):
    if not test:
        raise RuntimeError(reason)


def owned(hwnd, pid):
    return gui.IsWindow(hwnd) and win32process.GetWindowThreadProcessId(hwnd)[1] == pid


def caption(handle):
    # Reject truncated titles and labels instead of trusting a matching prefix.
    buf = ctypes.create_unicode_buffer(4097)
    size = ctypes.windll.user32.GetWindowTextW(ctypes.c_void_p(handle), buf, len(buf))
    require(size < len(buf) - 1, "Window title or control label too long")
    return buf.value


def check(root, pid, title):
    require(all(type(n) is int and 0 < n < 2**32 for n in (root, pid))
            and isinstance(title, str) and title.strip() and not sensitive(title),
            "Invalid or sensitive target")
    require(owned(root, pid) and gui.GetAncestor(root, 2) == root
            and gui.IsWindowVisible(root) and gui.IsWindowEnabled(root)
            and not gui.IsIconic(root) and caption(root) == title,
            "Window changed, hidden, blocked or unavailable")


def send(handle, message, count=0, address=0):
    ok, value = gui.SendMessageTimeout(handle, message, count, address, 3, 700)
    require(ok, "Control timeout")
    return value


def read(handle):
    size = send(handle, 14)
    require(0 <= size <= 65535, "Unsupported field size")
    buffer = ctypes.create_unicode_buffer(size + 1)
    copied = send(handle, 13, len(buffer), ctypes.addressof(buffer))
    require(copied == size and len(buffer.value.encode("utf-16-le")) == size * 2, "Incomplete field read")
    return buffer.value


def bounds(h, root, pid):
    left, top, right, bottom = rect = gui.GetWindowRect(h)
    require(left < right and top < bottom, "Empty control bounds")
    for _ in range(32):
        h = gui.GetParent(h)
        require(owned(h, pid) and gui.IsWindowEnabled(h), "Disabled or changed parent")
        _, _, width, height = gui.GetClientRect(h)
        x, y = gui.ClientToScreen(h, (0, 0))
        require(x <= left and y <= top and right <= x + width and bottom <= y + height,
                "Control outside visible parent bounds")
        if h == root:
            return rect
    raise RuntimeError("Unresolved parent chain")


def aligned(label, edit):
    return 0 <= edit[0] - label[2] <= 320 and label[1] < edit[3] and label[3] > edit[1]


def verify(request, expected):
    root, pid, title = request["hwnd"], request["pid"], request["title"]
    h, label = request["edit"], request["label"]
    check(root, pid, title)
    require(type(h) is int and 0 < h < 2**32 and owned(h, pid) and gui.IsChild(root, h)
            and gui.IsWindowVisible(h) and gui.IsWindowEnabled(h)
            and gui.GetClassName(h).lower() == "edit" and ctypes.windll.user32.IsWindowUnicode(h),
            "Not a visible, enabled native Unicode Edit in the specified window")
    require(not gui.GetWindowLong(h, -16) & (0x20 | 0x800 | 0x2000 | 0x18 | 0x4) and not send(h, 0xD2),
            "Password, read-only, multiline or constrained field")
    rect = bounds(h, root, pid)
    parent = gui.GetParent(h)
    labels = []
    edits = []

    def collect(child, _):
        if gui.GetParent(child) == parent and gui.IsWindowVisible(child):
            kind = gui.GetClassName(child).lower()
            if kind == "edit" or kind.startswith("windowsforms10.edit."):
                edits.append((child, gui.GetWindowRect(child)))
            elif kind == "static" and aligned(gui.GetWindowRect(child), rect):
                require(owned(child, pid), "Unexpected label owner")
                text = caption(child).strip().rstrip("：:").strip()
                if text:
                    labels.append((child, text))
        return True

    gui.EnumChildWindows(root, collect, None)
    require(len(labels) == 1 and labels[0][1] == label and not sensitive(label),
            "Missing, changed, ambiguous or sensitive label")
    label_rect = bounds(labels[0][0], root, pid)
    require([child for child, box in edits if aligned(label_rect, box)] == [h],
            "Label must identify exactly one edit")
    require(read(h) == expected, "Field contents do not match")
    check(root, pid, title)
    require(owned(h, pid) and gui.GetParent(h) == parent and gui.GetWindowRect(h) == rect, "Control changed")
    return parent, labels[0][0], gui.GetDlgCtrlID(h), rect, label_rect


def execute(request, args):
    require(set(request) == {"hwnd", "pid", "title", "edit", "label", "expected", "text"},
            "Specify hwnd, pid, title, edit, label, expected and text")
    h, before, after = request["edit"], request["expected"], request["text"]
    require(all(isinstance(s, str) and len(s.encode("utf-16-le")) <= 131070 and s.isprintable()
                for s in (before, after, request["label"])) and request["label"].strip(),
            "Expected single-line literal values and a label")
    identity = verify(request, before)
    units = len(after.encode("utf-16-le")) // 2
    require(units <= send(h, 0xD5), "Control length limit")
    result = dict(ok=True, dry_run=not args.apply, written=False, utf16_units=units)
    if not args.apply or before == after:
        return result
    data = ctypes.create_unicode_buffer(after)
    require(identity == verify(request, before), "Identity changed")
    start = time.perf_counter()
    try:
        require(send(h, 12, 0, ctypes.addressof(data)), "Write rejected")
        applied = time.perf_counter()
        for delay in (0, .05):
            if delay:
                time.sleep(delay)
            require(identity == verify(request, after), "Changed field")
    except Exception:
        return dict(ok=False, state="uncertain", error="Inspect field manually before any retry")
    result.update(written=True, verified_reads=2, send_ms=round((applied - start) * 1000, 3),
                  send_and_verify_ms=round((time.perf_counter() - start) * 1000, 3))
    return result



def unique(entries):
    data = dict(entries)
    require(len(data) == len(entries), "Duplicate request field")
    return data


def run():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--apply", action="store_true", help="Perform a single authorized replacement")
    args = parser.parse_args()
    try:
        data = sys.stdin.buffer.read(1_000_001)
        require(len(data) <= 1_000_000, "Request too large")
        request = json.loads(data.decode("utf-8-sig"), object_pairs_hook=unique)
        result = execute(request, args)
    except RuntimeError as error:
        result = dict(ok=False, error=str(error))
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError, gui.error):
        result = dict(ok=False, error="Invalid request or window unavailable")
    print(json.dumps(result, ensure_ascii=True))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(run())
