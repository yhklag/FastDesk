"""Compare visible fields for one record in two native Windows applications."""
import ctypes
from decimal import Decimal, localcontext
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


def snapshot(target, keys):
    require(set(target) == {"hwnd", "pid", "title"}, "Specify hwnd, pid and title for each source")
    root, pid, title = target["hwnd"], target["pid"], target["title"]
    check(root, pid, title)
    labels = []

    def collect(child, _):
        if owned(child, pid) and gui.IsWindowVisible(child):
            kind = gui.GetClassName(child).lower()
            if kind == "static" or kind.startswith("windowsforms10.static."):
                require(len(labels) < 500, "Too many labels")
                labels.append((child, gui.GetParent(child), caption(child)))
        return True

    gui.EnumChildWindows(root, collect, None)
    fields = {}
    for child, parent, text in labels:
        for line in text.splitlines():
            pair = re.split(r"[:：=]", line.strip(), maxsplit=1)
            if len(pair) == 2 and (name := pair[0].strip()) in keys:
                value = pair[1].strip()
                require(name not in fields and 1 <= len(value) <= 256 and not sensitive(value),
                        "Duplicate, empty, sensitive or long field")
                fields[name] = (child, value, parent)
    check(root, pid, title)
    require(fields.keys() == keys, "Missing visible field or unsupported control")
    require(len({item[2] for item in fields.values()}) == 1, "Fields belong to different containers")
    require(all(owned(child, pid) and gui.IsChild(root, child) and gui.IsWindowVisible(child)
                and gui.GetParent(child) == parent and owned(parent, pid)
                for child, _, parent in fields.values()), "Record controls changed")
    return fields


def execute(request, _):
    require(set(request) == {"left", "right", "key", "fields"}, "Invalid request shape")
    left, right = request["left"], request["right"]
    require(left["hwnd"] != right["hwnd"], "Distinct windows required")
    fields = request["fields"]
    require(isinstance(fields, list) and 1 <= len(fields) <= 32, "Expected 1 to 32 fields")
    pairs = [request["key"], *fields]
    for pair in pairs:
        require(isinstance(pair, list) and len(pair) == 2 and all(
            isinstance(k, str) and 1 <= len(k) <= 64 and k == k.strip() and k.isprintable()
            and not sensitive(k) for k in pair), "Invalid or sensitive field name")
    lk, rk = (set(names) for names in zip(*pairs))
    require(len(lk) == len(rk) == len(pairs), "Field reused")
    a, b = snapshot(left, lk), snapshot(right, rk)
    time.sleep(.06)
    require(b == snapshot(right, rk) and a == snapshot(left, lk), "Records changed while reading")
    ka, kb = pairs[0]
    require(a[ka][1] == b[kb][1], "Record identifiers differ")
    result = []
    for x, y in fields:
        u, v = a[x][1], b[y][1]
        line = dict(fields=[x, y], left=u, right=v, equal=u == v)
        if all(re.fullmatch(r"[+-]?[0-9]{1,24}(?:[.][0-9]{1,12})?", n) for n in (u, v)):
            with localcontext() as ctx:
                ctx.prec = 40
                line["left_minus_right"] = format(Decimal(u) - Decimal(v), "f")
        result.append(line)
    return dict(ok=all(r["equal"] for r in result), same_record=True, results=result)



def unique(entries):
    data = dict(entries)
    require(len(data) == len(entries), "Duplicate request field")
    return data


def run():
    parser = argparse.ArgumentParser(description=__doc__)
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
