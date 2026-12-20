"""Describe a single Windows window and its native controls without clicking or reading edits."""
import ctypes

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


def menu_items(menu):
    details = []
    read = ctypes.windll.user32.GetMenuStringW
    seen = set()

    def scan(handle, parent, depth):
        if not handle:
            return
        require(depth <= 8 and handle not in seen, "Complex or recursive menu")
        seen.add(handle)
        size = gui.GetMenuItemCount(handle)
        require(0 <= size <= 256 - len(details), "Invalid or oversized menu")
        for i in range(size):
            require(len(details) < 256, "Oversized menu")
            buf = ctypes.create_unicode_buffer(256)
            length = read(ctypes.c_void_p(handle), i, buf, len(buf), 0x400)
            label = buf.value.split("\t")[0].replace("&", "").strip()
            safe = label if length < 255 and not sensitive(label) else "[hidden]"
            state = gui.GetMenuState(handle, i, 0x400)
            path = [*parent, i]
            details.append(dict(path=path, label=safe, enabled=not bool(state & 3)))
            scan(gui.GetSubMenu(handle, i), path, depth + 1)
    scan(menu, [], 0)
    return details


def execute(request, args):
    require(set(request) == {"pid", "title"}, "Specify pid and exact title")
    pid, title = request["pid"], request["title"]
    roots = []

    def candidate(hwnd, _):
        if owned(hwnd, pid) and gui.IsWindowVisible(hwnd) and caption(hwnd) == title:
            roots.append(hwnd)
        return True

    gui.EnumWindows(candidate, None)
    require(len(roots) == 1, "Missing or ambiguous target")
    root = roots[0]
    check(root, pid, title)
    controls = []

    def collect(child, _):
        if not owned(child, pid) or not gui.IsWindowVisible(child):
            return True
        require(len(controls) < 500, "Too many controls")
        cls = gui.GetClassName(child)
        kind = cls.lower()
        if kind.startswith("windowsforms10."):
            kind = kind.split(".")[1]
        row = dict(hwnd=child, parent=gui.GetParent(child), kind=cls, rect=gui.GetWindowRect(child),
                   enabled=bool(gui.IsWindowEnabled(child)))
        if kind == "edit":
            style = gui.GetWindowLong(child, -16)
            row.update(password_style=bool(style & 32), read_only=bool(style & 2048))
        if args.labels and kind in ("button", "static"):
            raw = caption(child)
            text = raw.strip() if raw.isprintable() else ""
            if kind == "static":
                text = re.split(r"[:：=]", text, maxsplit=1)[0].strip()
            if text and len(text) <= 64 and not sensitive(text):
                row["label"] = text
        controls.append(row)
        return True

    gui.EnumChildWindows(root, collect, None)
    menu = gui.GetMenu(root)
    menus = menu_items(menu) if args.labels else None
    check(root, pid, title)
    require(all(owned(c["hwnd"], pid) and gui.IsChild(root, c["hwnd"]) for c in controls),
            "Control changed during inspection")
    return dict(ok=True, pid=pid, hwnd=root, kind=gui.GetClassName(root), controls=controls,
                native_menu=bool(menu), menus=menus)



def unique(entries):
    data = dict(entries)
    require(len(data) == len(entries), "Duplicate request field")
    return data


def run():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--labels", action="store_true", help="Include labels and static native menu entries")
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
