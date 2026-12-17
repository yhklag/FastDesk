"""Check menu discovery, readback and local suggestion latency through the project MCP."""
import asyncio
import time

import win32gui as gui

import demo
import explore
from acceptance import demo_client


async def verify():
    profile = explore.profile("reports")
    if profile["app"] != demo.APP or profile["title"] != "FastDesk Reports":
        raise RuntimeError("Demo binding changed")
    samples = []
    async with demo_client() as call:
        async def timed(tool, **params):
            start = time.perf_counter()
            data = await call(tool, **params)
            elapsed = round((time.perf_counter() - start) * 1000, 2)
            samples.append({"tool": tool, "params": params, "ms": elapsed,
                            "result": data.get("suggestion", data)})
            return data, elapsed

        print("1  仅用控件文字选择表单，计时含 MCP 往返")
        for _ in range(3):
            for goal, action in [("查询商品库存", "查询"), ("生成调拨草稿预览", "生成预览")]:
                data, elapsed = await timed("inspect", target="inventory", goal=goal)
                hint = data["suggestion"]
                if hint["button"] != action or hint["source"] != "controls":
                    raise RuntimeError("Unexpected form choice")
                print(f"   {goal} → {action}  {elapsed:.2f} ms")

        print("2  查找报表、回放、更换菜单和图表位置后再查")
        for version, view, value, mode in [
                ("v1", "近七日", "43", None), ("v1", "近一月", "127", "replay"),
                ("v2", "近七日", "68", "replanned"), ("v2", "近一月", "127", "replay")]:
            with demo.windows("reports", version) as proc:
                window = await demo.lookup_ready(proc, profile["title"])
                fg = gui.GetForegroundWindow()
                data, elapsed = await timed("explore", target="reports", goal=view, expected=value)
                samples[-1]["version"] = version
                if (fg == window.hwnd or fg != gui.GetForegroundWindow() or
                        (mode and data["mode"] != mode) or data["status"] != "verified" or
                        data["reads"] != [value] or data["actions"].count(view) != 1 or
                        data["actions"].count("关闭提示") != 1):
                    raise RuntimeError("Navigation or foreground check failed")
                print(f"   {version}  {data['mode']}  {' → '.join(data['actions'])}")
                print(f"       {data['metric']} {value}  {elapsed:.2f} ms")

        print("3  单列本地视觉模型预热耗时，再测未包含按钮原文的目标")
        _, elapsed = await timed("warmup")
        print(f"   预热  {elapsed:.2f} ms")
        for goal, action in [("查看一件商品还有多少", "查询"), ("查看转仓草稿", "生成预览")]:
            data, elapsed = await timed("inspect", target="inventory", goal=goal)
            hint = data["suggestion"]
            if hint["source"] != "vision" or hint["button"] != action:
                raise RuntimeError("Unexpected visual choice")
            print(f"   {goal} → {action}  {elapsed:.2f} ms")
    print("验收通过 · 均为模拟数据 · 未控制现有业务窗口")
    return samples


if __name__ == "__main__":
    asyncio.run(verify())
