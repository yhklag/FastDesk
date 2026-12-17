# FastDesk

Windows 桌面自动化工具，支持 MCP 和命令行。用一句中文指定目标，让它在已授权的窗口里找字段、核对记录、计算结果，并返回证据。内置演示使用模拟数据。

FastDesk is a local-first Windows MCP server for verified desktop and browser tasks. It explores accessible tabs and trees, checks one record per window and returns the observations behind each result. The bundled demo needs no API key, GPU or language model.

[快速开始 / Quick start](#quick-start) · [MCP](#mcp) · [测试 / Tests](#tests) · [贡献 / Contributing](CONTRIBUTING.md) · [安全 / Security](SECURITY.md) · [MIT](LICENSE)

## Quick start

在 Windows x64 的 PowerShell 里运行。推荐 Python 3.13，以下命令使用独立虚拟环境。首次安装需要联网下载依赖和 Chromium。

```powershell
git clone https://github.com/yhklag/FastDesk.git
cd FastDesk
py -3.13 -m venv .venv
$py = ".\.venv\Scripts\python.exe"
& $py -m pip install -r requirements.txt
& $py -m playwright install chromium --only-shell
& $py -B -X utf8 fastdesk.py demo
```

The demo opens a local web page in headless Chromium and checks three readbacks. Expect two queries for `SKU-073 · 库存 43 件` and a preview labelled `杭州仓 · 12 件 · 未提交`. The same browser is reused. No account or external business service is involved.

## MCP

将下面的示例合并到支持 stdio 的 MCP 客户端配置中。两处路径均替换为实际仓库位置。启动服务用 `fastdesk.py serve`。在客户端里先调用 `fastdesk_list` 查看可用工作流。

```json
{
  "mcpServers": {
    "fastdesk": {
      "command": "C:/src/FastDesk/.venv/Scripts/python.exe",
      "args": ["-B", "-X", "utf8", "C:/src/FastDesk/fastdesk.py", "serve"]
    }
  }
}
```

Try `fastdesk_run` with the bundled synthetic inventory page.

```json
{"name":"stock","inputs":{"sku":"SKU-073"},"expected":"SKU-073 · 库存 43 件"}
```

### 一句话核对两个窗口

向 `fastdesk_task` 提供原句和允许浏览的窗口。下面的程序名和完整标题仅作示例，需要替换成自己已打开、未最小化且标题唯一的非敏感窗口。可用 `pid` 进一步限定进程。每个窗口支持一条记录，字段应当以可访问的静态文本显示，例如“货号：A12”和“库存：43 件”。

```json
{
  "instruction": "先确认货号一致，再核对库存",
  "windows": [
    {"app": "Stock.exe", "title": "库存卡片"},
    {"app": "Dispatch.exe", "title": "发运记录"}
  ]
}
```

1. 解析任务，先尝试已验证的计划和简短指令，如“读取库存”“合计件数”“先确认货号一致，再核对库存”。其他问法可由模型解析。
2. 在目标窗口中搜索可访问的标签页和树，优先尝试曾成功的路径。每次仍检查当前控件和窗口身份。
3. 重新读回两个来源，检查标识、字段与单位。示例中两边若分别为 43 件和 8 件，返回 `different`。货号不同、读数缺失或来源变化时会停止。
4. 检查 `plan`、`steps` 和 `evidence`。返回的 `model_calls`、`plan_basis` 和 `elapsed_ms` 可用于分析耗时。不能只看最后一个布尔值。

The task supports read, compare, sum and absolute difference for up to three fields. Verified routes and aliases are process-local. A proposed alias needs two matching examples with different identifiers and values before reuse. A model can still misinterpret a label. Two checks at different times do not guarantee an atomic snapshot.

| Tool | Scope |
| --- | --- |
| `fastdesk_task` | Chinese objective over one or two named windows. Only an explicit 本地库存页 request can use the demo SKU lookup. |
| `fastdesk_find` | Search for a heading or label through tabs and tree items without a saved profile. |
| `fastdesk_chart` | Estimate geometry of a single simple line, bar or candle series. No numeric price extraction. |
| `fastdesk_windows` | Read standard Win32 static text. The optional `uia` backend uses a separate agent-desktop installation. |
| `fastdesk_list`, `fastdesk_run` | List and execute reviewed recipes. Pass `expected` to check the final readback. |
| `fastdesk_inspect`, `fastdesk_learn` | Inspect registered targets. Learn a low-risk query or preview after verifying the result. |
| `fastdesk_explore` | Navigate explicitly allowed menus and chart views in `navigation.json`. |
| `fastdesk_warmup` | Preload the optional local Qwen model. |

## Models and OCR

- **默认本地**。短指令和精确字段名可以直接匹配。自由表达、未知表头对齐或视觉建议需要在 PATH 中安装 Ollama 并准备 `ollama pull qwen3-vl:8b`。若模型目录自定义，请把 `OLLAMA_MODELS` 传给 MCP 服务。FastDesk 按需启动独立的本地服务。
- **可选云端**。在服务进程中设置 `FASTDESK_PROVIDER=deepseek` 与 `DEEPSEEK_API_KEY`，或 `FASTDESK_PROVIDER=openai` 与 `OPENAI_API_KEY`。服务仅向选定的云端模型发送未命中本地规则或缓存的任务原句和固定解析提示。原句可能包含隐私，调用可能产生费用。云端失败会停止。恢复本地使用 `FASTDESK_PROVIDER=local`。
- **Local processing**. Field alignment and visual hints stay local even if cloud parsing is enabled. When a field requires semantic matching, local Qwen is still needed. The provider adapters target DeepSeek Flash and GPT-4.1 mini. The server does not load a key file. Keep keys out of the repository.
- **OCR and charts**. Run `& $py -m pip install -r requirements-vision.txt`. Standard installations use CPU OCR. Set `FASTDESK_OCR=cpu` to force it. A separately configured CUDA 12 runtime is optional.

## Tests

Windows UI tests need a signed-in desktop, .NET Framework 4.x with the x64 C# compiler and WPF assemblies, and Chinese fonts. The headless web demo above does not require these desktop fixtures.

```powershell
& $py -m pip install -r requirements-test.txt
& $py -X utf8 -B -m unittest discover -q
& $py -X utf8 -B scout_acceptance.py
# Optional full natural-language test with local Qwen installed
& $py -X utf8 -B task_acceptance.py
```

Run desktop tests one at a time. Keep the foreground stable while running unittest. The two acceptance scripts above create temporary Windows desktops for synthetic WinForms, Qt and Matplotlib tests. The task script also checks browser handoff, mismatched IDs, placeholder values and reuse on changed data. It forces local inference. Normal MCP use runs on the server's current desktop.

## Boundaries

仅在可信、非敏感的程序上使用。切换标签或树节点可能触发软件事件。工作流会执行输入和点击，失败时可能已经发生操作，请核实现场后再决定是否重试。`learned/` 可能保存已核验的菜单路径或工作流，默认被 Git 忽略。MCP 客户端会收到工具返回的原始证据，需自行确认客户端的隐私设置。

This is an experimental tool for bounded tasks. It does not automate arbitrary software, join multi-row tables, convert units or establish business correctness. Avoid real submissions, trading, payments, credentials and sensitive personal data. See [SECURITY.md](SECURITY.md).

## Contributing

[Open an issue](https://github.com/yhklag/FastDesk/issues) with a small synthetic example or send a focused pull request. See [CONTRIBUTING.md](CONTRIBUTING.md). 欢迎贡献陌生界面样例、中文任务测试和可复现的性能对照。
