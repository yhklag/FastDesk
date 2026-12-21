# FastDesk

Windows 桌面自动化工具，支持 MCP 和命令行。用一句中文指定目标，让它在已授权的窗口里找字段、核对记录、计算结果，并返回证据。内置演示使用模拟数据。

FastDesk is a local-first Windows MCP server for verified desktop and browser tasks. It explores accessible tabs and trees, reconciles records across windows and returns the observations behind each result. The bundled demo needs no API key, GPU or language model.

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

向 `fastdesk_task` 提供原句和允许浏览的窗口。下面的程序名和完整标题仅作示例，需要替换成自己已打开、未最小化且标题唯一的非敏感窗口。可用 `pid` 进一步限定进程。在单条记录模式下，每个窗口显示一条记录，字段应当以可访问的静态文本显示，例如“货号：A12”和“库存：43 件”。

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

The task supports read, compare, sum and absolute difference for up to three fields. By default, task hints are process-local. A proposed alias needs two matching examples with different identifiers and values before reuse. A model can still misinterpret a label. Two checks at different times do not guarantee an atomic snapshot.

| Tool | Scope |
| --- | --- |
| `fastdesk_task` | Chinese objective over one or two named windows. Only an explicit 本地库存页 request can use the demo SKU lookup. |
| `fastdesk_review` | Visually verify labelled fields across 1–4 windows. Requires local OCR and explicit permission to capture and navigate. |
| `fastdesk_find` | Search for a heading or label through tabs and tree items without a saved profile. |
| `fastdesk_chart` | Estimate geometry of a single simple line, bar or candle series. No numeric price extraction. |
| `fastdesk_windows` | Read standard Win32 static text. The optional `uia` backend uses a separate agent-desktop installation. |
| `fastdesk_list`, `fastdesk_run` | List and execute reviewed recipes. Pass `expected` to check the final readback. |
| `fastdesk_inspect`, `fastdesk_learn` | Inspect registered targets. Learn a low-risk query or preview after verifying the result. |
| `fastdesk_explore` | Navigate explicitly allowed menus and chart views in `navigation.json`. |
| `fastdesk_warmup` | Preload the optional local Qwen model. |

### 一次查找多个目标

`fastdesk_task` 可接收“依次查找指针、指针选项、滚轮”。在同一窗口查找 2 到 6 项时，FastDesk 共用一个 UI Automation 连接，每次切换后检查控件状态和两次稳定读数。返回的每个结果对应当时所在的页面。任何一步失败都不会标记整项成功。导航只能选择标签页、树节点或展开树，应用可能因选择事件产生副作用。

### 跨软件多行核对

```json
{
  "instruction": "按货号核对库存，只列差额大于3的记录并合计差额",
  "windows": [
    {"app": "Stock.exe", "title": "库存明细"},
    {"app": "Dispatch.exe", "title": "发运明细"}
  ],
  "remember": true
}
```

- 两个窗口各显示一张表，左表包含原句里的两列。用唯一标识关联行，逐行计算绝对差，筛选后再汇总。支持“大于”和“至少”，条件中的数值与读数使用同一单位。仅接受 1 到 128 行、2 到 32 列。可用“按货号（对应物料号）核对库存（对应库存量）”手动指定右表列名。
- 通过 Windows UI Automation 读取可访问网格或带表头的制表符文本。没有可读表格时，尝试一个可见的原生多行编辑器。编辑器回退会在本地读取整个短文档，最多 32,768 个 UTF-16 代码单元。请只选择可完整展示的非敏感测试表。界面只暴露部分行时，工具无法判断源文件是否还有更多记录。
- 本地模型可以对齐表头。自动推断的列需要至少两行不同数值吻合，且两边标识集合完全相同。重复或缺失标识、混合单位、读数变化均会停止。结果中的 `evidence` 会向调用方返回两列原始记录。模型可能匹配错列，请复核 `steps` 中的 `align`。
- 可选 `remember: true` 允许 `fastdesk_task` 和 `fastdesk_find` 读写跨会话提示。文件 `learned/experience/hints-v1.json` 最多保留 128 组导航和列名对应关系的 SHA-256 指纹。指纹可能被猜测，不能当作加密。移除此文件可清空这部分经验。默认关闭。自定义目录可设置 `FASTDESK_MEMORY_DIR`。程序不会按旧坐标盲点，也不会保存表格行或窗口标题到该文件。

For reconciliation, specify a unique key, a numeric field and an optional threshold. The two windows are read concurrently and checked twice. Only matching key sets can produce a total. Stored hints are optional and portable across applications. Free-form reconciliation uses local Qwen and checks the requested fields, comparison and total against the original text. It supports a limited set of Chinese conditions.

### 跨窗口视觉核对

`fastdesk_review` 只在明确调用时截取指定窗口的客户区。先安装 `requirements-vision.txt`。该工具用本地规则拆解中文指令，不向模型发送截图。举例时假设窗口中有一行 `Batch: 642 | Status: Approved | Amount: 126`，三个字段也可以分别出现在图片的三行里。

```json
{
  "instruction": "各找一条 Batch=642 且 Status=Approved 的记录，读取 Amount，合计并标出超过 130 的窗口",
  "windows": [
    {"app": "Reader.exe", "title": "入库单"},
    {"app": "Catalog.exe", "title": "发运单"}
  ],
  "remember": false
}
```

- 替换为自己信任的 1 到 4 个窗口，建议附加进程号 `pid`。使用前确认选中标签页或目录项不会触发业务操作。该工具可能改变焦点、选中项和应用的历史记录。
- 限一至两个相等条件、一个不含单位的数值字段。可合计、求差（最大值减最小值），可标出超过或至少达到阈值的窗口。每个窗口取搜索顺序中第一条通过验证的记录。若有多条符合条件，经验可能改变命中顺序。请用足以定位记录的条件。
- 控件树提供候选和位置。支持一组 2 到 12 个带共同前缀的编号项，或紧贴可见图片或文档上方的标签页。点击前检查目标文字和控件快照，切换后检查选中项和内容。界面变化、遮挡或证据冲突可能阻止操作。只向目标窗口发送选择所需的鼠标消息，不提供任意坐标输入。
- `remember` 默认关闭。开启后仅在完整任务成功时保存应用与字段组合、目标名称的哈希提示。提示只调整顺序。用新画面复核读数，编辑区还要与控件值一致。检查 `sources[].steps` 中的 `hint`、`decision` 和 `mismatch`。结果中的 `flagged` 从 1 开始计数。
- `restore=verified` 表示已回到起始选中项且查询字段相符。`content_verified` 仅表示复原了起始字段值，原来没有明确选中项。并非所有应用状态都可恢复。只在 `status=computed` 时使用汇总，阻断时可能返回部分证据。请自行确认文档版本和来源。两次 OCR 可能产生相同错误，多个窗口的读数也非同一时刻取得。

## 跨软件编辑和导出

`deliver` 在 Windows 临时桌面处理一份小型 UTF-8 CSV。它只接受明确指定的新输出目录。此功能通过本地命令行调用，不把任意文件写入权限开放给 MCP。仅用于非敏感的本地测试数据。

```powershell
& $py -m pip install -r requirements-delivery.txt
& $py -m playwright install chromium --only-shell
& $py -B -X utf8 delivery_acceptance.py .\trial
& $py -B -X utf8 fastdesk.py deliver .\trial\orders.csv .\new-output '交付一份整理好的 CSV 和题为《到货核对》的 Word 报告及其 PDF 版。每个编号以版本最高的记录为准，只保留状态为已验收的行，金额为数量乘以单价，按金额降序排列，报告含明细、按品名分组的小计和金额合计。'
```

运行前需准备本地 Ollama 和已下载的 `qwen3-vl:8b`，确保可信的 `ollama.exe`、`sqlite3.exe` 与 `pandoc.exe` 在 PATH 内。编辑器需要 Python 自带的 IDLE/Tk 和 JupyterLab 4。PDF 另需支持 `KWPS.Application` 的 WPS 文字及 PyMuPDF。完整验收会多次启动真实软件，使用新建目录，保留测试输入、输出和 `results.json`。安装和使用第三方软件时请遵守各自的授权条款。

- 模型根据目标和列名决定字段、筛选条件、计算、汇总和输出，再单独提出操作顺序。执行器检查每个操作的依赖和交付物集合。只接受内置操作，不执行模型提供的代码或命令。
- SQLite 命令行在内存里选最新版本、筛选和排序。Python 独立复算每一行。编辑阶段在临时文件上探测 JupyterLab 可见编辑区和菜单，或使用实际 IDLE 编辑器的控件树和保存命令。读回不符时换一份草稿和另一个编辑器，保留已校验的数据。
- Pandoc 转换已保存的草稿。需要 PDF 时，通过 WPS 的自动化接口对临时 Word 表格排版、保存、导出。逐字段检查 Word 或 HTML，检查 PDF 每页是否有文本及合并后的文字。PDF 文本匹配无法证明版面完美。所有文件通过检查后才发布目录。
- 相同任务和列结构可在同一工作进程中复用计划，仍然重新计算数据。CLI 的 `--remember` 可单独授权跨进程保存扩展名与编辑器选择的哈希提示，不保存表格和指令。默认关闭。
- 限制为 4 到 10 列、1 到 500 行、最多 64 KiB。字段名和内容使用简单中英文和数字。数值为最多 8 位的非负整数。按一个键取最高版本后匹配一个条件，可派生一个乘积，按一列数值排序，可按一列分组，输出明细和合计。需要明确写出列名、标题、排序方向与 Word 或 HTML 格式。CSV 为可选输出，PDF 需与 Word 同时请求。重复版本、缺失值、无匹配记录均阻断。复杂条件可能被误解，请复核返回的计划和文件。
- 临时桌面隔离窗口，不隔离用户账户。WPS 使用独立 COM 实例，可能保留本地缓存、作者信息或最近使用记录。请勿输入凭证、运行不可信程序或使用敏感文档。

The [integration test](delivery_acceptance.py) uses actual IDLE (Tk), JupyterLab (web), SQLite and Pandoc command-line programs and WPS Writer via COM. The model gets the goal and column names. The test oracle stays outside the planner. It changes the inputs under a cached plan, changes the schema and requested outputs, deliberately damages one saved draft, and checks that duplicate revisions produce no output. Its three interleaved warm pairs measure the combined effect of plan and editor preference reuse. Worker startup, teardown and fixture generation are excluded. The cold run includes model loading and application startup. Its scope is limited to predefined capabilities and application adapters.

## 多轨工程、音频与跨领域实测

### 给出自己的双文件目标

在隔离的 Windows 测试环境里准备两份无敏感信息的小样本。需要 Python 3.13、项目依赖、Ollama 和本机 qwen3-vl:8b 模型，7z 格式还需安装 7-Zip。先阅读 [安全说明](SECURITY.md)。规划和独立规则提取会把目标和小文件全文交给 DeepSeek，可能产生费用。使用环境变量提供密钥。请勿把密钥放入项目、命令行参数或日志。

```powershell
$env:DEEPSEEK_API_KEY = [System.Net.NetworkCredential]::new('', (Read-Host 'DeepSeek API key' -AsSecureString)).Password
$goal = '交付在册成员表 people.csv 和活动安排 slots.txt。只保留状态 ACTIVE 的成员和属于这些成员的场次，保留两份表头和字段原顺序。'
python -B stagebench.py lab-cache run-1 --goal $goal --inputs people.csv slots.txt
python -B stagebench.py lab-cache run-1 --goal $goal --inputs people.csv slots.txt --prepare-portable
python -B stagebench.py lab-cache run-1 --goal $goal --inputs people.csv slots.txt --run-portable
Remove-Item Env:DEEPSEEK_API_KEY
```

第一条 Python 命令只请求软件提名。第二条可下载并校验多轮候选。第三条会启动缓存里的第三方软件，请在执行前检查整个缓存。每次运行选一个不存在的输出目录。在新目录中查看 `delivery`、`summary.json` 和 `trace.json`。比较速度时可以给第三条加 `--mode serial`。在核对成功后，可以在下一次运行加 `--learn-from run-1`，仍需重新提供目标与输入。

### 三个独立的 Windows 技能

每个技能目录都可以单独复制到 Codex 的技能目录。各自包含用法和脚本，依赖 Windows、Python 3.12+ 和 pywin32，无需 FastDesk 主程序或模型密钥。请在指定窗口使用，下面的例子需要替换为实际的目标。

| 入口 | 可以交给它的请求 | 边界 |
|---|---|---|
| [fastdesk-inspect](skills/fastdesk-inspect/SKILL.md) | 只读列出指定进程的“材料登记”窗口有哪些可用输入框 | 默认只读控件结构，不读编辑框内容 |
| [fastdesk-reconcile](skills/fastdesk-reconcile/SKILL.md) | 按单号核对两个记录窗口里的应付与实付，报出差额 | 只读单条记录，标识不一致时拒绝比较 |
| [fastdesk-input](skills/fastdesk-input/SKILL.md) | 已确认“备注”当前为“待核”，替换成“已核”并回读 | 只支持有唯一相邻标签的标准 Unicode Edit。默认预检，明确授权写入才用 `--apply`，不点提交 |

自绘画布、浏览器页面与未暴露标准控件的界面可能无法识别。不要在敏感、自动提交或自动付款字段使用输入技能。部分软件会在文字变化时立即保存。

### 本地视觉和交付验收

研究引擎可以根据可见菜单重新导入，检查文档内容与保存后的磁盘副本。对于私有媒体库，加载路径、控件状态、波形可编辑和文件导出需要分别核实。部分 16 位 PCM 任务可能经无损像素编码、桌面编辑器旋转和逐样本复核完成。此类结果只说明音频文件已按目标变换，不能用来证明在音频工作站里编辑过轨道。GUI-Actor 可在一个任务内复用已加载的模型，候选坐标仍需独立定位证据。

程序以本机 Windows 的进程、窗口、控件和成品回读为依据。支持从一行明确的工具栏文字发现成对的旋转或翻转控件。模型仅建议区域。候选需要与独立识别出的标签和当前控件位置相符，执行后对比目标预览与导出文件。存在方向歧义或不能确认工作副本时，操作可能中止。对输入只有打开能力的编辑器，系统可以试用文件拖入并核实导入后的目录和文件名。

- 默认 `FASTDESK_LOCAL_VISION=1`。设为 `0` 关闭研究执行器的视觉大模型路径，保留 OCR、控件树和像素比较。日志 `local_vision` 表示开关，`grounding` 和 `local_views` 表示实际返回的位置和分类，`vision_unavailable` 表示降级。
- `FASTDESK_LOCAL_BACKEND=cpu` 使用本地 Windows Ollama 随附的 llama-server 和已经安装的 Qwen3-VL 8B。也可以试用 `vulkan` 或 `cuda`。GPU 可用性和速度取决于驱动、内存和运行时，建议先验证。图像推理走本地，文字规划仍可能向外部服务提交目标、文件片段和界面文字。
- 可选的 `gui-actor` 定位后端使用 [GUI-Actor 2B](https://huggingface.co/microsoft/GUI-Actor-2B-Qwen2-VL) 的本地模型目录。单独准备 Python 环境和 torch、transformers 5、accelerate、safetensors、Pillow。只在 CPU 推理时建议使用 CPU 版 torch 和配套 torchvision。部分 CUDA 版即使指定 CPU，库初始化仍可能访问显卡驱动。将 `FASTDESK_ACTOR_PYTHON` 指向该环境的 python.exe，`FASTDESK_ACTOR_MODEL` 指向本地模型目录，`FASTDESK_ACTOR_DEVICE` 默认 cpu。程序校验固定权重摘要，不执行模型仓库中的远程代码。此路径只替换定位，分类仍依赖本地 Qwen3-VL。
- 对部分 16 位 PCM 时间倒放任务，在缺少原生音频变换时，可以把样本编码为临时图像，在图像编辑器中完成空间变换，然后还原音频并逐样本核验。这条带 `pcm_raster` 标记的路径由引擎与原生软件协作完成。

[fastdesk-audit 技能](skills/fastdesk-audit/SKILL.md) 可以单独使用。Python 3.12 或更新版本可直接运行下面两种只读检查。第一种核对两个平面目录的文件名和字节，第二种核对已有实验回执与磁盘。缺件、内容不符或未完成均返回非零状态。独立评分的规则仍需结合目标审查。

~~~powershell
python -B skills/fastdesk-audit/scripts/audit.py compare ./delivery ./expected
python -B skills/fastdesk-audit/scripts/audit.py runs ./experiment
~~~

编辑器绑定和部分输入有独立限时。UI Automation 查询或命令失去响应时会终止本轮的控件桥，后续观察可重建连接。只有在确定命令尚未发出时才会重新定位并重试。原生字幕以编号、时间码和正文组成的完整记录参与筛选。遇到音频编辑器的 16 位导出量化误差时，程序可分离样本字节并添加间隔编码，通过界面执行变换，再解码并核对每个样本。中间预览、输入和导入线索不会单独算作交付成功。

此入口支持两个不同文件名、每个都需要改动的副本。可验证范围包括保留或重排 UTF-8 整行、字段相同并用空行分开的键值条目，单帧 BMP、PNG 或 TIFF 的有限无损变换，以及下文所述的 PCM WAV 操作。文本限制为 2 至 80 行、至多 8192 字节，图片最多 1200 万像素。引擎尝试探测原生控件的选区并回读，标题不足时可比对图像特征与颜色。程序不支持特定操作时可能撤销或更换编辑器。自定义任务的 `passed` 表示满足模型提取的规则。若要报告准确率，请另备独立于模型的评分器，核对两份文件及原件。

对列数固定的小表，可以在最终目标中要求新增或替换一列计算值，例如“末列新增 amount，等于件数乘以单价，保留两位小数，按 amount 降序”。每份表最多计算一列，支持两个原字段或一个原字段与一个常数之间的一次四则运算。表头、分隔符、舍入方式及排序结果需要单独抽查。模型提取条件有误时，内部检查也可能通过。

没有可回读的标准控件时，实验会核对私有桌面的进程、文件名、焦点与副本，再观察全选后的变化，尝试输入短文本并连续回读保存结果。选区变化只说明窗口有响应。若普通回车导致隔行多出一行，可改试另一种换行方式。对画布，检查旋转或镜像前后的预期方向，按画面边缘和分区颜色补充局部特征匹配。缺少完整边界或有对称图案时仍可能无法判断。

### 文件导入与弹窗恢复

保存后如果主窗口暂时不可用，引擎会核对磁盘上的内容、提示框的所属窗口和文件名。仅当提示明确表示已保存且只有确认操作时才继续，随后再次检查原编辑器和文件。历史中出现过无效快捷键或保存后失去窗口时，可以转而查找当前可验证的菜单或工具栏。历史记录只影响尝试方式，不能替代本次验收。

对于部分自绘菜单，引擎会比较操作前的窗口截图与保存时的菜单区域。若窗口和区域像素未变，两次文字识别对标题及相邻菜单的判断吻合，就采用本次识别的位置。证据不足时仍可向本地视觉模型请求定位建议，建议必须得到当前界面支持。对明确已保存的弹窗，只有在重新核对所属窗口、内容、界面签名和唯一可用按钮后，才允许在该窗口内直接确认。单行菜单可用文字行中心校正纵向偏差。另一些原生多文档画布可通过活动子窗口、菜单可用状态、撤销状态及尺寸变化判断编辑是否生效，最终逐像素核对文件。对 16 位 PCM 采样的无损转换若遇到文件占用，仅在确认本次隔离进程与未变更的工作副本后尝试释放并重新校验。

双应用实验会保留导入前的窗口类别、控件计数和提交状态。对于 WAV，若本机 PATH 中已有同目录的 ffmpeg.exe 和 ffprobe.exe，可在工作进程的搜索路径中使用该目录。没有自动安装。文件选择器的回执仍需要和当前界面的文件、队列或媒体属性对应。实际操作仅限隔离工作副本。

支持读取部分原生弹出菜单的层级与可用状态，在当前窗口核对选中项后执行。两次回到相同菜单和未改变的原画布可触发重新选型。图层编辑器中的图片导出需要核对格式、尺寸、预览及文件像素。已有编辑器在相近格式上的成功记录可以影响排序，结果仍逐件检查。若推理草案失败，只有独立规则覆盖全部文件时才可继续。

部分 16 位 PCM 任务允许通过通用桌面应用协作。数值编辑器可对抽出的采样数据作有符号乘法。时间倒序可把各声道分别编码成无损像素平面，由图像编辑器旋转后还原采样顺序。每一步须保留应用反馈并核对产物，最后核验声道、采样参数和全部样本。此类交付只能证明跨应用编辑能力，不能证明已掌握音频工作站的轨道操作。

实验引擎会在当前窗口的控件和菜单里寻找导入、编辑与保存入口。文件选择器提交前再次核对所属窗口、控件和路径。已收到提交回执后，等待窗口恢复并检查实际内容。单个编辑器失败时可根据未找到导入入口、缓冲区已改但未保存等原因重排剩余候选。任务内最多回看 16 步，结合亮度缩略图、菜单名称和操作反馈，尝试尚未探索的同级选项。跨任务经验仅保留汇总证据和受限规则。

能读回原文的部分 Scintilla 文档窗格支持切换可写状态，替换短小的 ASCII 结果，核对缓冲区并连续两次检查磁盘内容。带有明确旋转、翻转面板的画布会核对预览和输出像素。部分多轨编辑器可以通过轨道名、位置、时长和采样率绑定片段。若软件将编辑结果渲染为 32 位浮点 WAV，只有全部样本精确落在原 16 位 PCM 网格上时才允许无损回封，再逐样本复核。此路径不等于已验证软件自己的最终导出对话框。无法唯一定位控件或确认产物时，任务可能失败。

打开双声道项目时，可用导入回执、单片段时间范围和左右两路波形包络共同核对输入。若界面已经提示导入成功，等待画布重绘，避免重复插入。对有明确声道路由控件的项目，引擎会在当前菜单查找交换、反相或矩阵操作，核对操作反馈，再验证导出文件。发现项目采样率不同时，只在工作副本上试用项目时钟，导出后恢复原采样率，逐样本核对。支持范围限于能提供这些证据的界面和短 PCM 素材，不能从文件名或时长单独推断成功。

画布编辑会根据可用的旋转和翻转命令重新计算方向，逐步比较预测画面与当前预览。遇到格式框和另存框时，复查所属窗口和路径，等编码器释放文件再核验像素。跨程序经验只改变试探优先级。例如，预览正确却无法保存时，后续可优先探查有成品导出入口的程序。多次启动失败后，将根据近期试探耗时给实际编辑与验收预留时间。

编辑窗口暂时被遮挡时，保留原始文本与验算结果。核对弹窗退出、正文窗口归属、文件名和副本后才继续写入。遇到持续阻塞、许可提示或无效界面，会停止当前尝试或重新选择软件。失败记录可改变下一次选区快捷键、文件选择方式和重新选型时提供给规划器的证据。换行丢失但拼接后文字完全相同，可尝试放慢行间输入。无法确认写回时不计完成。

部分程序不会打开启动参数中的媒体文件。引擎可从真实菜单或按钮寻找本地打开入口，只向归属明确的文件选择框输入交付副本路径，再检查路径回读、窗口内容或画面。路径已填入不等于导入成功。对部分彩色全幅波形，可比较画面轮廓与 16 位单声道音频的正向及倒序包络。波形只提供方向线索，最终仍按文件样本验收。

双文件测试在展开发行包时会检查常见独立下载器文件名。发现此类组件会拒绝启动并保留原因。这只是有限筛查，不能拦截内嵌更新功能或阻断网络。第三方软件可能弹出系统权限提示，私有桌面无法替代隔离测试机。请勿授权额外系统权限。

### 从失败中恢复

双文件实验可以从窗口顶部找回被启动页挡住的文档标签，只有文件归属和当前活动窗口都能复核时才继续。部分程序会把结构化文本显示为只读表格。遇到这种情况，FastDesk 可让同一款程序重新打开原始字节完全一致的临时纯文本副本，先试插入和撤销，再核对正文、两次读盘结果和保存文件摘要，合格后按原名交付。临时副本位于本轮工作区。布局按键路径只适用有明确路径绑定和选区反馈的小型可打印 ASCII 文本。选中区域或画面变化本身不能证明已保存。

画布上的局部弹出菜单可以暂时遮住已验证的预览。引擎会保留先前方向供导航使用，随后重新匹配画面并按实际交付文件校验。点击嵌入式窗口必须验证桌面、作业、进程来源和窗口链。找不到可靠输入目标时会停止当前尝试。经验文件可以记录已验证的输入方式和曾经失败的环节。只有任务实际通过才提炼成功规则。陌生程序的支持程度仍取决于可观察、可控制的界面和可验证的输出格式。

### 跨次学习和媒体检查

画布已提供编辑后坐标和颜色时，保存后还会在同一活动文档上复查这些位置，并独立检查成品像素和文件稳定性。短暂丢失读数只触发有限重读。出现冲突需要两次连续吻合，持续冲突或活动子窗口改变会停止本项操作。此时工作副本可能已有正确内容，保留文件供核验，不重新派发保存、不用原件覆盖。未经确认的保存不能作为成功经验。

编辑后，FastDesk 会结合实际视图和预计改变的像素，在已观察区域之外最多再取六点。对相同编辑器、版本和文件格式，只根据通过验收的观察次数轮换候选区域，每次按当前图片和窗口重新计算。最多轮换四组。取样不保证整幅图像正确，保存后的完整内容检查仍然保留。

新增采样暂时无响应时，可以原位重读一次。如果此前有确认的读数缺失记录，可以再多读一次。颜色冲突须原位核对和异位交叉检查，持续冲突阻止保存。跨次记忆只保留计数，不保存像素、坐标或文件内容。启用跨次学习后写入的新计数可能无法被旧版识别，回退前应保留兼容的历史副本。

画布有标准状态栏反馈时，FastDesk 先用四点测量窗口与文档坐标之间的关系，再依据输入图像、预计变化和采样点的分布补充选点。编辑后重新测量当前视图，按预期变换追踪这些像素的位置和颜色。非整数缩放可能产生舍入误差，每点至多校正一次，前后读数都要核对。只有两阶段均无缩放且三个不同颜色的点精确对应，才可依此省去额外标题推理。局部采样不能排除其他区域的错误，完整文件仍需独立验收。

独立条件核验遇到响应中断时，允许重新请求一次结构化判断。丢弃不完整回复，重新检查完整结果，不重放桌面操作。

在隔离桌面中，若活动画布截图没有内容，FastDesk 可尝试从标准状态栏读取位置和像素颜色。只向已核实归属的文档子窗口发送不按键的悬停消息，不移动系统光标。引擎检查四个点的空间关系，核对编辑前后的颜色是否与输入和目标分别吻合。发生冲突时需在相同位置和另一组位置复核，不会重新执行编辑。局部取样不能代表完整预览，成品仍须通过全图验证。坐标和颜色仅用于本地操作证据，不写入跨任务经验。

当编辑器在保存时替换文件，拒读期间两次观察到同卷、单链接且身份稳定的新文件，时间和大小也符合预期时，首次尝试可延长等待。元数据只决定继续观察，延长后仍须确认文件身份、窗口、内容及两次稳定读取。

保存文档后，FastDesk 会核对工作副本、窗口和来源，并要求间隔读取的两份内容一致。只在读取目标副本时遇到访问拒绝，才重新开始这对读取。不会因拒读重发保存命令或重复确认已处理的弹窗。若到达拒读上限，保留任务失败和写入状态未知的记录，不据此认定编辑器不支持该格式。

启用本地学习后，同一编辑器版本与文件扩展名有可验证的拒读记录时，允许后续尝试多等待几次。学习仅保留计数，不保存路径、正文或异常内容，成功写入仍需独立确认。

通过菜单打开工作副本后，FastDesk 会在同一次请求中等待文件选择器就绪。输入路径前后重新核实进程、窗口归属、字段、打开按钮和文件身份。若一直未出现对话框，且从未填写路径，原进程已退出、两个副本仍与原摘要一致时，可在新隔离目录里重新探索一次。遇到多个弹窗、控件被替换或提交状态不明时，不会向旧窗口重发命令。

若活动画布无法呈现内容，但编辑前后尺寸一致，标题上有清晰的短标记插入且其余字形精确匹配，可以省去一次额外的视觉推理。实际变换仍需依靠保存像素、状态变化和两次一致的读回结果确认。

对于有唯一活动子文档的原生图像编辑器，FastDesk 会在操作前、操作后和保存后核对同一窗口。若已经识别出原图，操作后仍是旧图或无法确认目标，就暂停这次保存。画布始终空白时，独立检查窗口标题、修改标记、撤销状态和落盘像素。标题变化不能证明图像内容正确。

允许本地视觉模型时，程序可让它从标题局部辨认未保存标记。读数冲突时重新观察。只有标记消失、文件双读与独立验收均通过才会学习这一经验。再次遇到同版本、同格式的编辑器，可在窗口证据齐备时省去模型调用。经验库只增加计数，不保存截图、文件名或坐标。

音频操作借助临时图像保存时，FastDesk 核对音频源、临时源图和编辑器保存的文件摘要。逐样本验收后固定候选内容。如果隔离副本被本次启动的读者占用，确认进程后可释放一次，复核所有摘要再重试替换。最终读回交付文件，发现变化就拒绝登记成功。这个能力限于可无损表示的采样变换，尚不能证明会操作多轨时间线。

辅助画布首次观察时，若唯一活动文档、菜单命令和源副本都匹配，保留窗口截图与控件检查，省去标题和工具栏的重复 OCR。命令失效时恢复完整观察。截图摘要只记录画面，文件身份和编辑效果须另行验证。

并行导入时，FastDesk 可在等待窗口稳定期间识别标题区的图像副本。准备使用结果时重新核对进程、窗口、标题、尺寸和像素。标签位置改变时放弃旧坐标，同样不能据此认定文件未打开。

在任务已经完成规划、打开路径与源内容已核实的情况下，首次观察若能从唯一的焦点编辑框读出全文，且界面中有明确的文件菜单、全选和保存控件，就保留截图、控件和观测记录，省去两次重复 OCR。弹窗、分栏、表格、恢复操作及证据不全的窗口沿用原有观察。写入与保存仍须逐项核验。

对于有明确全选控件、可核对整段选区且没有单独编辑框句柄的多行文档，隔离桌面可以先验证头尾和全文，再定向输入。写入首字符后先检查原内容是否已被完整替换，随后在换行、制表符和分段时复查。窗口、焦点、缓冲区或工作副本失配就中止，不向不明目标重发文字。保存后仍须复核磁盘和缓冲区。

缺少相应能力时保留原有的 UI Automation 值写入。已记录的选区输入失败只影响相同软件、版本和文件格式的下次选择。

对于已经独立验收且有完整回执的文档缓冲区、原生画布和无损采样载体，经验提炼直接在本地按程序版本与格式累计核验结果。复用时仍按当前目标重新计算，在当前窗口核对操作。已回滚的工作副本不会作为成功证据，图片编辑器处理采样载体也不会被记成掌握音频撤销。

其他缺少结构化回执的编辑仍可能使用在线模型提炼和审核抽象经验。目标解析和操作规划也可能调用在线服务。旧经验文件中的历史规则不会自动清除。要单独对照新版本，请指定新的经验文件路径。

在双文件实验命令中加 `--memory-file` 并每次指定新的输出目录，可以在退出 Python 后继续使用同一份本地经验。例子沿用上面的无敏感信息样本和已审核的软件缓存。在同一个 PowerShell 会话中设置密钥，使用完毕后清除。

```powershell
$env:DEEPSEEK_API_KEY = [System.Net.NetworkCredential]::new('', (Read-Host 'DeepSeek API key' -AsSecureString)).Password
$memory = Join-Path $env:LOCALAPPDATA 'FastDesk\history\paired.json'
python -B stagebench.py lab-cache run-2 --goal $goal --inputs people.csv slots.txt --run-portable --memory-file $memory
python -B stagebench.py lab-cache run-3 --goal $goal --inputs people.csv slots.txt --run-portable --memory-file $memory
Remove-Item Env:DEEPSEEK_API_KEY
```

`--memory-file` 默认关闭。文件记录每个程序版本和扩展名下的绑定、失败、成功写回及未知统计。通过验收后再提取抽象经验，最多保留 24 条。相近格式可以借用有折扣的历史得分，程序版本变化后不沿用该版本的能力分。失败按格式、绑定、选区、效果、写回等原因累计计数，影响同一版本的候选排序。短文本还会记录已验证的换行方式，不保存错误原文。失败降低优先级，备选仍可再次参与。请为每个并发调用提供独立文件，同时写入同一份经验可能丢失更新。

准备阶段在程序样本中查找可能的编辑和保存功能。缓存中的 `signals.json` 只为候选排序提供线索，每次实际启动仍会核对发行包。遇到“不支持格式”或“只读”等标题会改试其他程序。可回读的标准文本控件会先尝试插入空格并撤销，核对原文与磁盘副本。没有相应证据时记录为未知。

图像操作会根据当前窗口的命令和工具栏寻找可行变换，结合局部画面变化和控件增减判断是否继续。中间预览可供纠错，交付仍须检查保存后的像素。针对受支持的条件分支，验算器可比较多份媒体的尺寸和已选记录。实际输入和程序选型仍可能出错，建议查看 `trace.json` 中的 `attempts`、`runs`、`views` 和 `steps`。

遇到只返回极少颜色的占位截图，实验引擎会检查当前窗口里可调用的按钮。它逐级探索画布菜单，检查修改标志及撤销与保存控件，再将中间变换写到隔离副本并逐像素读回。缺少这些证据的窗口可能无法继续。每个中间状态都要额外写盘，务必使用副本。

[音频操作](soundaction.py) 会把全选、变换和保存分开。每次变换都要检查新的具名撤销记录，部分倒放可从波形确认。匿名菜单和没有可读反馈的自绘界面仍可能失败。启用本地经验时，已核验的控件和变换方式可影响其他程序的排序。失败时在 `runs` 中记录重新排序的依据。不同程序会提供不同的反馈，迁移效果需要实测。

窗口状态由画面摘要、所属进程和窗口、视图与控件共同标记。原始截图使用 `frame_key` 查找。跨程序重试时，前一个应用里同名按钮的无效记录不直接应用于新窗口。对已验证图像，若原地保存出现格式选项，必须重新核对被阻塞的主窗口、弹窗归属、格式和确认控件。拒绝路径输入或覆盖确认，完成后仍以保存文件为准。

当保存框仅提供与目标不兼容的文件类型时，FastDesk 可以撤回并从当前界面寻找导出或保存副本的入口。对有归属的浮动工具栏，会核对主窗口、画布内容、菜单和保存状态。控件桥可读下拉框当前值、展开状态及选中项。特定窗口的识别仍依赖它提供的文字、菜单与图像证据。

计算表达式用 `{"field":2}` 引用原第二列，用 `{"literal":"7"}` 表示常数。越界字段需要重新核对原目标。编辑器的菜单、保存和上下文命令仅用于安排尝试顺序。只有找到当前窗口中的控件、核对修改结果并验证磁盘文件后，才把这次编辑记为成功。

部分图像界面会把文件信息面板放在画布前方。引擎可按窗口归属重定位底层文档，核对变换方向、导出对话框和无损选项。若保存框遮住画布，还需在关窗后复核预览。可访问性树缺失、重绘、缩放及未支持的标签仍可能阻止操作。

当立体声编辑器能互换声道但缺少整段倒放时，引擎还可搜索跨软件组合。每个 16 位样本按原顺序放入一个 RGB 像素，允许两端对称补齐。图像编辑器将临时 PNG 旋转半周，像素行列同时反向，对交错样本等价于时间和声道同时反向。配合音频编辑器的声道互换可以只改变时间方向。封装和还原在本地进行，图像和音频编辑分别由软件界面执行。中转上限为 200 万个样本，需验证各步输出及原规格下的全部样本。临时副本含完整原始信号，请只使用非敏感测试资料。

对于能识别参数和效果的音频界面，执行器会从可验证命令中搜索替代操作。以双声道 PCM 为例，将交错的原始样本按单声道解释并在编辑器里倒放，就会同时颠倒时间和声道顺序。再结合一次双声道倒放，可以只交换左右声道。工作副本调整帧布局时不改变样本字节，每次实际编辑都经软件界面完成，逐步核对选项、波形样本和交付格式。暂限受支持的 PCM 布局与可读窗口。

FastDesk 会从候选包里的菜单与编辑能力线索调整尝试顺序，仍需在运行时核对文档、控件和交付。若顶层菜单第一次点击只关闭了另一层菜单，可以在菜单状态变化后重试一次。画布已验证而保存又弹出文件选择器时，可在校验窗口归属和原图后把成品暂存到空目录，核对像素后再更新工作副本。

涉及表格、图像或音频的条件先按来源检查。模型把音频当成表格等规则错误会带着字段信息返回一次修正机会，重试丢失已识别的条件会停止。部分编辑器能提供选区、处理、保存等活动记录，FastDesk 会检查新追加的回执并在交付前复核样本。

菜单展开时，FastDesk 会从新出现的命令、列间位置和触发项识别当前子菜单，再按目标找旋转、翻转或匹配扩展名的导出命令。重复路径可以给规划器提供未试同级项的编号，所有动作仍需核对当前界面。

对具有可读格式、选区和原生菜单的音频窗口，引擎按当前菜单树寻找效果，并核对选区、撤销项与最终样本。若命令尚未提交时菜单消失，可以在复核文档后重取菜单一次。检测到符合条件的双向量化噪声时，允许以 24 位工作副本重试，验收仍要求原位深下每个样本完全一致。这些能力依赖可观察的窗口与菜单，并不覆盖所有桌面软件。

首次选择媒体编辑器时，若本地资源同时包含编辑和保存线索，会将该候选提前。线索只影响排序。对唯一绑定到工作副本的画布，FastDesk 可以结合角度框、成对弧形图标、全选和透明选区开关尝试旋转。选区与整图分别寻找导出入口，格式和路径都确认后才提交，再读回全部像素。只支持有足够证据的控件组合。

对于有完整时长、采样率和选区读数的音频菜单，工具会根据当前可见的分组查找效果，逐步核对撤销项。对于明确要求把新列插在某一原列前后或相邻两列之间的表格，会从原始要求另行提取位置并复核落盘表头。自然语言覆盖有限，不能据此推断任意语义都能自动验证。

多文件任务会分别记住通过验证的交付物。再次选型时，同版本、同格式的成功记录在截断候选列表前参与排序。换用其他软件时，只把已验证的菜单与画布交互方式作为寻找同类控件的线索，重新确认目标和结果。反复无效的点击会促使引擎换程序，新绑定或已验证的编辑进度可以获得有限的额外步骤。

引擎可以在图像变换弹出菜单中沿用上一步已核对的方向，返回画布后重新检查预览。对自绘音频窗口，可从多声道波形推断时间方向。当界面声明快捷键入口并能读取选区、历史及对应的组合键时，引擎会在当前窗口重新查找倒放、极性和导出功能。波形不能证明极性或保存成功。对能明确确认唯一轨道、选区、效果回执及隔离导出路径的界面，会逐样本核验导出。只对一个声道反相时，可从通过整轨反相验证的音频中保留目标声道，并逐字节复制其余原声道，随后再检查最终文件。

如果软件将 16 位音频输出为 24 位，只允许每个采样点相对 16 位网格误差最多一个 24 位量化单位。恢复位深后每个采样值都必须与原任务的独立计算严格一致。若本机 GPU 推理初始化不稳定，可在本轮 PowerShell 会话设置 `$env:FASTDESK_OCR='cpu'` 再运行。

遇到工程文件和交付格式不一致时，引擎会查找原生导出入口。只有目标预览、对话框归属、临时路径回读和导出像素均符合要求才会替换交付副本。对于有选择框遮挡的画布，先解除遮挡并重新观测。无法验证时保留失败信息。

音频还可结合唯一片段、名称和时长确认导入。发现工程时钟不一致时，仅对可逐样本验证的反相、倒序或声道交换，在工作副本重标采样率并重新载入。程序完成变换和无增益、无抖动导出后还原原采样率，独立验证全部样本。该路径限于能明确识别相应菜单、状态反馈及导出选项的单片段立体声工程。只在验证通过后按软件版本记住工程时钟，启动失败会影响下次候选顺序。

部分程序在弹出菜单中提供效果和具名撤销记录。发现 16 位 PCM 存在稀疏的单个量化单位误差时，可从原样本生成 24 位工作副本并让编辑器重新执行。仅在每个样本的低字节都为零时才无损转回，之后逐样本验收。位深转换不执行目标编辑。若启用经验文件，已验证的程序版本可沿用这一精度选择。两个文本编辑器也可以根据可撤销试写及选区反馈重新分工。该实验不会为未验证的软件承诺成功率。

音频验证覆盖限长的未压缩 PCM WAV，支持按帧倒序、立体声交换和符号反转。最多 52 MiB，1 至 32 声道，8、16、24 或 32 位整数。逐样本检查只说明编辑结果符合条件。具体软件能否打开、操作和原格式提交需另测。所有自定义目标仍需恰好两个不同文件名的输入。

`stagebench.py --prepare-portable` 现在最多提名三轮。遇到不合格的包或可用候选不足，会从其余目录补选，并输出每轮提名和校验记录。ZIP 文件在实际选型前还会读取入口的 Windows PE 子系统标记。启动后若绑定失败、选项用尽或写入校验失败，可以回到剩余候选重新选型。7z 入口在解压后检查。这些检查不能判断应用是否可信或是否真正支持所需编辑。

[proof.py](proof.py) 使用独立的模型请求，从目标和原始数据提取可计算的验收条件。它不接收动作计划和标准答案。本地处理字段比较、十进制四则运算、时刻、跨文件匹配、集合包含及单列排序。支持的单帧无损图片可以按原图核对旋转、镜像和灰度像素。执行器在编辑前记录规则与初始计划的分歧，在落盘后检查实际行或像素。模型仍可能漏读或误译条件，无法表达的目标可能没有规则覆盖。发布基准成绩时应另外检查输出，并保留失败样本。


桌面实验会在选型前检查缓存包的体积和 ZIP 目录，启动前核对完整哈希及 Windows 图形程序入口。在新建的交付副本上，绑定失败、反复出现相同状态或文本回读不符时，可以切换备选程序。程序尝试、失败原因和耗时见轨迹中的 `attempts`、`runs` 和 `timeline`。通用图形编辑仍需独立的内容验收。

对支持的 UTF-8 小文本，规划器可以根据跨文件目标选择保留的原行。行数最多 80，文件最多 8192 字节。原文可能完整发送给模型。机械执行只操作绑定窗口，优先用可回读控件，再试键盘选择和原文重输。每次保存后读取交付副本核对行序。发现文件确实改错且撤销后核对恢复原行，才记作 `verified_undo`。退出本次进程并从未改动的输入恢复副本另记 `reset_copy`。两者都不能证明目标已完成。只用非敏感、可丢弃样本，并单独验收最终文件。

严格评测时冻结源码、候选包、历史排除集合和评分规则。保留提名下载失败、启动失败和超时。报告第一次尝试、整题成功率和包含失败的总耗时，另列准备成本。内置历史表仅用于缩小默认目录。显式提供的补充目录可重新引入历史软件，显式排除名单仍优先。扩充软件池或重复原题的结果不能推算新软件盲测成绩。

[ensemble.py](ensemble.py) 负责从目标、已授权的输入名和候选目录选择程序。它结合本地视觉模型、控件树、光学文字识别和局部像素变化，滚动查看相邻区域，核对点击前后的选中边框。模型推理可以与另一个窗口的输入交叠。两个窗口的输入始终顺序执行。默认 MCP 工具链不变。

[stagebench.py](stagebench.py) 单独出题、准备素材和验收文件。引擎没有拿到目标答案、测试编号或预写动作表。任务编号只供测试器选择夹具和评分器。多轨工程使用 [MLT XML](https://www.mltframework.org/docs/mltxml/) 和 [Shotcut 工程属性](https://shotcut.org/notes/mltxml-annotations/)，因此输入格式会影响软件选择和编辑能力。源视频取自 [ImageIO](https://imageio.readthedocs.io/en/stable/user_guide/standardimages.html)，公开录音取自 [librosa 示例库](https://librosa.org/doc/latest/recordings.html)。仓库不分发这些素材或第三方程序。

仅在一次性 Windows x64 测试环境运行，先读 [安全说明](SECURITY.md)。要求 Python 3.13、.NET Framework 4.x、可信的 7z.exe、本地 Ollama 及 qwen3-vl:8b 模型。通过环境变量设置 DEEPSEEK_API_KEY。只使用本程序新生成的测试目录。准备命令根据模型提名下载校验值固定的便携版，运行命令只从缓存里选择。两者均会调用付费模型。去掉两个操作开关可以只看提名。运行前审核来源和软件条款，缓存中的任何合格包都可能被启动。

```powershell
python -m pip install -r requirements-vision.txt soundfile mido pymupdf
python -B stagebench.py lab-cache trial-a --task 0 --prepare-portable
python -B stagebench.py lab-cache trial-a --task 0 --run-portable --mode parallel --seed 5
python -B stagebench.py lab-cache trial-c --task 2 --exclude-trial trial-a --prepare-portable
python -B stagebench.py lab-cache trial-c --task 2 --exclude-trial trial-a --learn-from trial-a --run-portable --seed 7
```

题目 0 检查视频片段、轨道、起点、媒体引用和整段音频的倒序误差。题目 1 检查 MIDI 乐器声部和经过效果处理的录音。题目 2 检查舞台提示次序和另一文档的条件编辑。程序可能停在许可页、打不开工程或无法操作自绘控件。只把两个文件都通过检查的任务计为成功。经验仅来自已验收、写入且未出错的文件。相同目标和候选目录下，允许重新匹配成功时的菜单文字。换任务后可以参考提炼的经验。经验证的选行方法只对新界面的唯一行值提出选择建议，重新读取行号和选区反馈，禁止沿用旧坐标。引用经验不保证提速，输出始终需要独立核验。

题目 3 要求报名表和压缩包的内容一致，同时核对表头、行顺序和保留条目的字节。题目 4 根据矢量图内的标牌编辑分镜清单，并对图形做水平镜像，使用 PyMuPDF 复核渲染结果。测试夹具为程序生成的公开格式示例。模型能读到界面标签、识别结果、网格与局部变化。对于小型可打印文本还可读取原始预览。SVG 源码不作为这道题的文本预览。

对网格，执行器从分隔线、数字行号和文字列推断相对位置，检查右侧笔迹与相邻行的对应关系。目标行高亮后才交给模型判断下一步。表格快捷键操作后，比较原行与下方行的像素，判断内容上移还是仅被清空。空白、重复行、最后一行和低对比度画布仍可能无法确认。音乐实验只按音符和录音验收，编辑器可能同时清掉目标轨名及音色设置。请保留原件。

可选 `--catalog reviewed.json` 用于补充审核过的便携发行包元数据。提名、准备和执行时均使用同一份 JSON。对象的键是小写包名，值含 `desc`、`exe`、`url`、`version`、`digest`，分别为描述、单个 EXE 文件名、HTTPS 下载链接、版本号与完整 SHA-256 小写十六进制校验值。新增条目只供选择，不指定使用哪款软件。核实发布者、来源与校验值，避免把模型返回的 URL 直接拿来运行。补充条目不会覆盖已有候选。选择失败的程序可在下一轮通过 `--exclude-trial` 排除，切勿把人工筛选或已缓存条件下的成绩当作全自动首次发现的成绩。

比较时固定缓存、题目和种子，换用全新输出目录，交叉切换 `--mode serial` 与 `--mode parallel`，以及是否提供 `--learn-from`。保持 `--exclude-trial` 一致。每次从历史轨迹提炼经验可能略有差异。严格对照可直接向 `stagebench.trial` 传入同一份 `ensemble.learn` 结果。串行模式顺序启动程序、识别窗口、规划并执行。两种模式都可并行预热模型和编译控件桥。日志 `trace.json` 中的 `total_ms` 包括私有模型服务和程序启动、探索、编辑和停止模型服务。`summary.json` 中的 `wall_ms` 还计入桌面创建、评分和回收。都不计首次下载、夹具生成和历史经验提炼。

## 摄影图层和逐帧动画实验

[studio.py](studio.py) 接收最终目标、两份交付副本、候选目录和可选经验。[canvasbench.py](canvasbench.py) 负责出题与验收。题目一要求两张照片之间的方向和明暗关系决定图层及校样的编辑结果。题目二排除首题实际使用的程序，要求动画与海报按对方的画面方向完成编辑。每次新建私有桌面，使用公开照片和实拍视频的不同取样。仅建议在一次性 Windows 测试环境运行，先读 [安全说明](SECURITY.md)。

- 按描述和压缩包大小选择便携版原生程序。候选限于固定目录的创作软件和带校验值的便携 ZIP。一个安装包条目另有校验值固定的官方 ZIP。第一次准备缓存会访问网络，之后以现有缓存为候选池。
- 记录每次编辑前后的画面和特征。利用局部纹理、亮度、宽高和变换相关性判断条件与变化。通过控件树、传统辅助功能接口、原生菜单和文字识别找控件。自绘菜单按可用项的屏幕矩形核对文字和高亮位置。工具栏移动、窗口切换和错误子菜单都有受限的重定位或回退逻辑。
- 只提取整题验收成功的操作。换软件时重新选程序和控件。对曾引用的经验，另验实际视觉变化是否同类。普通内容变化不算迁移。程序使用并发启动，界面输入始终排队执行。串行和并行的差别在于是否让模型请求与菜单探索或另一窗口的操作重叠。
- 这是独立实验，未接管默认 MCP。它能探索受限界面，尚不具备开放场景语义理解、任意多轨剪辑或任意应用控制能力。可见画面与实际文件可能不同，必须检查输出。程序、素材和模型选择变化都会影响复现。

在 Windows x64 上准备 Python 3.13、.NET Framework 4.x 与环境变量 `DEEPSEEK_API_KEY`。下列命令将启动第三方软件并调用付费模型。

```powershell
python -m pip install -r requirements-vision.txt scikit-image==0.25.2
$env:FASTDESK_PROVIDER = "deepseek"
python -B canvasbench.py autolab-studio-run autolab-studio-cache --seed 0 --run-portable
```

成功走完共 13 次。首次自适应执行后，换软件首做、原题换素材、换软件后再换素材各做四次。每组交叉比较有无经验及串并行。没有通过验收的经验来源时中止后续对照。检查 `results.json` 和每次的 `trace.json` 中的输入摘要、版本、实际经验、步骤及错误。图层与各帧像素须完全一致，逐帧时长也须保留。灰度照片须三通道一致，平均绝对误差小于 3。

`total_ms` 从选型到本地文件验收，不计下载、准备题目和回收桌面。`wall_ms` 另计桌面与素材准备及回收。`overlap_ms` 为模型请求与界面探索或输入的重叠时间，`cross_ms` 仅计不同窗口的控件规划与输入重叠。两项都含等待时间。`verified` 需要匹配前后视觉变换且整题通过，须再区分来源和目标是否为不同软件。

## 跨软件素材编辑实验

[relay.py](relay.py) 根据最终目标、两份合成交付副本和可选的成功经验决定软件与操作。[relaybench.py](relaybench.py) 单独出题并从磁盘验收音频采样、图像方向和像素。只在一次性 Windows 测试环境运行。它会下载并启动第三方程序、调用付费模型，务必先读 [安全说明](SECURITY.md)。

- 从固定版本的 Scoop Extras 目录筛选候选。模型根据描述提名，排除过去用过的应用。对已缓存的提名按模型排名、压缩包大小和界面依赖估计探索成本，优先使用缓存。不同程序并行启动，按进程和文件名判断是否已打开素材。
- 记录原始窗口和每次编辑后的可见画面、轮廓、色块重心与强度分布，按内容摘要复用同一画面的特征。模型推理时，界面线程可以查找菜单或执行另一窗口的操作。涉及原始方向时，在本地对匹配的色块做几何配准，根据结果重新测量和纠偏。
- 只从整题验收通过的运行提取经验。相同版本的菜单提示仍须在实际点击时核对。换程序时，先独立判断目标效果，再尝试把成功经验绑定到新菜单，并核对前后变化。不会跨程序重放旧坐标或命令编号。
- 目前限于两份测试素材、受限的编辑菜单及可识别的保存弹窗。高对比色块和轮廓是主要视觉线索。自然照片、缩放、复杂轨道和自绘画布可能难以处理。这是实验入口，未改变默认 MCP 行为。

在 Windows x64 准备 Python 3.13、.NET Framework 4.x 和环境变量 `DEEPSEEK_API_KEY`，使用私有缓存和新的结果目录。

```powershell
python -m pip install -r requirements-vision.txt
$env:FASTDESK_PROVIDER = "deepseek"
python -B relaybench.py autolab-edit-run autolab-edit-cache --seed 739446 --pairs 2 --run-portable
```

每组七次。首题联动编辑音频和封面，次题排除首题所用程序，按两张原图的关系修改交付件。复跑更换素材，与无经验组共用同一输入种子。两组调换对照顺序。检查 `results.json`、各次 `trace.json`、成品与原图。比较前先核对实际软件版本、输入和经验是否命中。模型选择可能变化，缓存缺失时下载可能超过 210 秒的单次限时。

`total_ms` 包括选型、启动、观察、编辑和验收。另看 `wall_ms` 了解私有桌面的创建与清理开销。`overlap_ms` 记录规划请求与菜单探索或命令派发的重叠区间，`cross_input_ms` 只计跨窗口的模型请求与命令派发重叠。两者包含网络等待或控件查询，均不能直接折算为提速。`transfer` 只统计来源程序不同、成功匹配视觉变换的编辑步骤。

## 长表与多页桌面实验

[horizon.py](horizon.py) 是独立实验入口的执行引擎。[horizonbench.py](horizonbench.py) 只把最终目标、素材目录、软件目录缓存、排除名单和可选的成功经验交给它。出题、验收和执行分开。仅使用合成资料，先读 [安全说明](SECURITY.md)。实验会下载和运行第三方程序，调用付费云端推理。

- 从固定版本的 Scoop Extras 目录筛选合格的 ZIP。根据目标和描述提名候选，优先尝试已有缓存的候选。检查摘要，在新 Windows 桌面运行。窗口与输入未能绑定时尝试下一候选。
- 每次获取文档区画面和实时 UI Automation 信息。DeepSeek 选择要继续查看的窗口及动作。用本地 RapidOCR 识别重复的表格单元，用本机 Qwen3-VL 复核易混字符或图文。滚动前后比较画面、累计行号和状态栏总数。多页取证检查视觉页眉、界面页码和互异画面。
- 允许模型探索实时提供的视图与导航命令，按反馈换动作。编辑、另存和确认沿用受限的桌面动作。通过成品验收后，下一次可按界面语义重新匹配。换软件后重新发现候选并尝试迁移菜单和文件名操作。
- 适用范围仍有限。密集表格需要清楚的字形和有序行号，页码验证依赖可识别的页眉和控件。只支持选定的文本后缀、有限的视图操作及可验证的保存窗口。页眉读错、合并单元格、复杂非标准弹窗和不稳定程序都有可能失败。此实验没有接管日常桌面或默认 MCP 流程。

在一次性 Windows x64 测试环境准备 Python 3.13、.NET Framework 4.x、Ollama 和 `qwen3-vl:8b`，通过环境变量设置 `DEEPSEEK_API_KEY`。使用单独的私有缓存和不存在的结果目录。

```powershell
python -m pip install -r requirements-vision.txt
$env:FASTDESK_PROVIDER = "deepseek"
python -B horizonbench.py horizon-run horizon-cache --seed 842603 --pairs 2 --run-portable
```

每组七次。首题从长日志和人员对照表生成交接单。第二题排除首题所用软件，从多页图形标记和价目表生成补货单。两组交替有无经验的先后顺序。对照时请核对实际软件版本、输入和经验匹配次数，检查 `trace.json`、成品和 `results.json`。`total_ms` 包括选型、加载、读图、决策、操作及验收，`wall_ms` 还包括桌面和进程组的创建及清理。未缓存的软件包下载可能超过单次 210 秒限时。固定种子能复现素材内容，无法固定模型选择、软件状态与运行时间。

## 跨软件文档与视觉语义实验

[deskbench.py](deskbench.py) 生成测试资料，独立验收磁盘成品。[seek.py](seek.py) 收到自然语言目标、素材目录、软件包缓存和可选的排除名单与已验证经验。执行器收不到题号、标准答案、软件名要求或操作步骤。只用合成资料，先读 [安全说明](SECURITY.md)。该实验会下载和运行第三方软件，并使用付费云端推理。

- 在固定版本的 Scoop Extras 清单中筛选便携程序。排除前期实验软件，模型为每份输入提名候选。优先使用缓存包，并按模型次序、体积和可能的界面框架评估启动成本。ZIP 包摘要与清单相符才解压，版本化文件名必须唯一。新实验允许最大 128 MiB 压缩包，分段下载仅在服务器支持时启用。
- 在新 Windows 桌面上并行启动程序。原生消息和 UI Automation 负责文档、表格、菜单、另存为和导出。原生菜单可直接按实时层级派发命令，自绘菜单则按控件位置展开。没有可读文本的窗口交给本机 Qwen3-VL 识别。DeepSeek 负责选择程序、规划和核对内容。首次生成的两份正文不一致时，依据窗口数据再裁决。
- 程序只保存到实验目录中指定的新文件名。成品验收通过后，下一次可按当前界面重新匹配曾成功的控件。换软件时重新选择并生成内容，尝试复用已验证的菜单语义及对话框操作。不会复用旧数据或绝对坐标。
- 操作范围限于允许的文档控件、少量中英文菜单和标准保存对话框。大文档、滚动区、语义相似物、不可见字段、非标准弹窗、软件包可用性和模型误判都可能影响结果。不能用于生产数据或真实业务提交。

在 Windows x64、Python 3.13 和 .NET Framework 4.x 环境中准备本机 Ollama 及 `qwen3-vl:8b`，通过环境变量设置 `DEEPSEEK_API_KEY`。请使用可丢弃的测试账户或虚拟机，专用私有缓存及不存在的结果目录。

```powershell
python -m pip install -r requirements-vision.txt scikit-image==0.25.2
$env:FASTDESK_PROVIDER = "deepseek"
python -B deskbench.py desk-run desk-cache --seed 671263 --pairs 2 --run-portable
```

每组七次。第一题从字幕轨和人员表生成带 BOM 的 UTF-8 清单和 HTML，换数据后比较有无经验。第二题排除首题软件，从 PDF 照片与价目表生成认领清单，分别比较跨任务旧例与无经验、换数据后本题经验与无经验。两组交替先后顺序。每次都新建窗口，软件包缓存跨次保留。首次下载可能超过单次 210 秒限时。检查 `trace.json` 的实际软件、复用动作、失败和成品。只有软件和输入一致，且经验确实生效，才能直接比较同一环境下的迁移收益。`results.json` 中的 `total_ms` 包含选型、启动、识别、模型、编辑和成品核验，`wall_ms` 另含测试环境创建和清理。

## 纹理画布与跨窗口视觉实验

[实验入口](routebench.py) 在临时 Windows 桌面上运行。会下载并启动第三方程序，向 DeepSeek 发送测试目标、候选描述、结构化视觉信息及操作反馈。仅在隔离测试账户或虚拟机中使用合成素材。先读 [安全说明](SECURITY.md)。

- 出题器使用 scikit-image 自带的砾石纹理和火箭照片生成带彩色标记的输入，用咖啡和硬币照片出不带色标的灰度题，另生成 PDF 或 JPEG 参考卡。执行器只收到目标、素材目录、已验证的经验和排除名单。它不能读取评分器的坐标和标准答案。题目包括路线标注、竖版重排、现场照片复核及两处局部图匹配。输出必须由真实软件保存。
- [发现模块](discovery.py) 从固定的 Scoop Extras 公开目录筛选，排除历史测试软件。模型按目标对每份输入的候选排序并判断可编辑素材，已下载的软件包优先，组内遵循模型排名。已缓存的程序没有可用窗口时，允许在操作前重新启动一次。启动失败或画面无法核对时，可尝试后续候选。启动器允许跳过可选的新手引导、确认当前语言。程序可能保存设置。
- [视觉模块](scene.py) 从窗口图像提取有色标记，以点对估计缩放和位移，用输入图片的缩略图复核画布。PDF 的色标和照片只从渲染后的窗口读取。无色标时可用 SIFT 特征和 RANSAC 定位多个局部匹配，再投影到校验过的画布上。结合 UI Automation、图标形状及本地 Qwen3-VL 识别未命名工具。窗口绘制请求失败时不截取前台桌面。
- [规划与反馈](surface.py) 从可见操作生成计划并复核。在翻转和旋转操作可用时，可推演各点的位置变化，并让模型从可达的布局中选择。只有验收通过的经验才能重用。同目标按当前图例、控件含义和缩放重绑定，换目标时只提供旧例子并重新规划。模型和视觉判断仍可能出错。
- [原生输入](direct.py) 向验证后的目标窗口发送鼠标消息。快速模式适合能按端点画线的工具，不能保证自由画笔也能插值。实验比较每段只发一次拖动移动与每隔约四像素发一次移动，分开记录发送时间与整体时间。

使用 Windows x64、Python 3.13、.NET Framework 4.x、Ollama 及本地 `qwen3-vl:8b`，将 `DEEPSEEK_API_KEY` 放在进程环境中。使用新输出目录和自己控制的空缓存。云端推理可能收费。第一次下载较慢，单次试验有 165 秒时限，超时按失败计。运行前确认磁盘空间和网络条件。

```powershell
python -m pip install -r requirements-vision.txt scikit-image==0.25.2
$env:FASTDESK_PROVIDER = "deepseek"
python -B routebench.py field-runs field-cache --pairs 2 --seed 870229 --run-portable
```

每组 10 次。首次清空经验，换数据复测和密集输入对照共用首次经验，另有同素材无经验对照。改题测试要求重排方向。换软件时排除本组首次选中的两个程序，比较有无前例，再换数据复测。对照按组交替先后。最后两题用无标记灰度照片和局部图，复测改变图片和目标方向。只学会选择软件时仍需重新规划。用 `results.json` 和逐次 `trace.json` 核对实际程序、原料和计划。时间单位为毫秒。总任务耗时含启动、选型、操作和成品验收，墙钟时间另含创建与清理。不能把纯消息发送速度当作整题速度。该实验覆盖有可区分色标或有可匹配纹理的图片、有限的工具和固定输入种类。原始证据只留在本机。

## 自主发现和启动桌面软件

这是一个单独运行的 Windows 实验。只使用无敏感信息的临时测试账户或虚拟机。先阅读 [安全说明](SECURITY.md)。实验会联网下载和启动第三方程序，使用已配置的 DeepSeek API，可能产生费用。应用和模型都可能出错。

- [出题与验收](fieldtest.py) 创建合成图片和短草稿，按目标独立检查像素、线条连通性、文本内容、编码及原稿。验收器保存答案，执行器只收到最终目标、素材目录和允许复用的经验。测试中没有预开应用、指定候选赢家或提供点击顺序。
- [软件发现](discovery.py) 从 [Scoop Extras 固定快照](https://github.com/ScoopInstaller/Extras/tree/1b0e9501732e1fb92f364fa2218a6d6d1bdd41e9/bucket) 中筛选便携编辑类软件，排除历史测试名单和本轮指定排除项。由模型给候选排序，启动失败可尝试下一项。只接受符合条件的 GitHub 发布 ZIP，核对清单摘要和软件包 SHA-256。不运行清单脚本或安装程序。发布方、清单内容及二进制仍需使用者信任。
- [操作规划](wander.py) 将新启动进程的菜单、控件、画布锚点和反馈交给模型。云端超时、返回无效 JSON 或遇到服务端 5xx 时，会尝试由本地 Qwen3-VL 补这次决策。只提供有限的本地编辑动作。[窗口观测与操作](roam.py) 读取实际菜单树并派发菜单命令，使用 UI Automation、窗口消息、本地 OCR 与原生编辑控件。画布操作仅覆盖可分割的白底彩色图案和有限图像变换。[图标识别](visualtools.py) 对带绘图分组的图标调用本地 Qwen3-VL，结合控件位置和颜色采样。连续移动被忽略时，铅笔可在有落点证据后尝试逐点补画。
- 只在验收通过后学习。换数据重新定位坐标和绑定字段。目标或结构改变时重新规划，可按控件含义重用匹配的弹窗操作。跨软件迁移仍主要是同类弹窗和字段引用，两个编辑器也可能共享底层控件。实验没有覆盖任意软件、复杂照片或任意业务规则。

### 复现实验

需要 Windows x64、Python 3.13、.NET Framework 4.x、Ollama 和本机已下载的 `qwen3-vl:8b`。先在进程环境中配置 `DEEPSEEK_API_KEY`。使用自己创建的空目录，禁止使用他人的缓存。输出目录必须是新路径。

```powershell
python -m pip install -r requirements-vision.txt
$env:FASTDESK_PROVIDER = "deepseek"
python -B fieldtest.py field-runs field-cache --pairs 2 --seed 95173 --run-portable
```

每组重建九次临时桌面。首次无经验，复测更换批号、点位和随机数量，并与同输入无经验对照交替执行。另测新目标，排除首组软件后测旋转、复测、同数据无经验对照，以及跨软件连线与复测。若首次失败，后续不使用该条经验。每组独立学习，组间共享已校验的软件包缓存。

查看 `results.json` 和每次的 `trace.json`。计时 `total_ms` 覆盖发现、缺包下载、启动、规划、操作、验收，`wall_ms` 另含创建桌面、准备素材和清理。操作规划次数不含发现请求与本地图标识别。请同时报告失败、网络波动和缓存条件。原始目录中的窗口截图和控件信息请留在本机。

## 原生桌面自主操作实验

这是独立的 Windows 实验入口。[出题与评分](native_challenge.py) 在临时桌面上用虚构的仓库、翻译草稿和文本文件启动 Gitk、Qt Linguist、Notepad4。只允许写两个测试草稿。界面观测和反馈由 [panels.py](panels.py) 与 [Panel.cs](Panel.cs) 提供。[规划器](freeplan.py) 根据目标、可见控件和本地 OCR 结果生成动作，不接收应用操作脚本或标准答案。程序启动参数和评分器知道软件和文件类型。

- 每题重开三款程序，首次清空操作经验。复测更换数据，另跑同输入、无经验对照。按组交替先后次序。计时含识别、模型延迟、纠错、真实编辑和核验。准备样本和启动程序另记为 `launch_ms`。本地 OCR 引擎可能跨组预热。
- [规则学习](grounding.py) 只从验收通过的操作记录归纳字段计算。SQL 投影只在有指令预算和只读授权限制的内存库中执行。目标和控件结构必须匹配，并须重新计算本次数据。重放原样本不能证明新样本会正确，独立评分仍会执行。
- 范围限于合成数据、已启动窗口和有限动作，包括控件选择、填写、受限按钮、调整视图。视觉用于补足自绘内容，写入依赖控件或原生编辑器接口。不会自由探索系统菜单、安装软件或操作真实项目。一次独立干扰测试会故意将首个写入值改成 REVIEW。
- 只在可信测试账户使用。临时桌面与进程组不隔离磁盘、网络或应用设置。选择云模型时会向服务商发送目标、测试窗口标题、OCR 文字、控件标签、字段值及操作反馈。截图本地保存。生成规则还会发送已成功任务中的合成数据和预期写入值。不要使用私人文件，不加载他人提供的配置、记录或规则。测试日志、学习结果及第三方软件不得加入提交。

### 复现原生桌面实验

使用 Windows x64、Python 3.13、.NET Framework 4.x、Git for Windows（含 Gitk 和 wish）、含 Windows 平台插件的 Qt Linguist 6 及 [Notepad4 英文便携版](https://github.com/zufuliu/notepad4/releases/tag/v26.12r6496)。在仓库之外建立一个工作目录并准备 tools.json。下例路径需替换成自己核验过的安装位置。

```json
{"git":"C:/Program Files/Git","qt":"C:/lab/qt/bin/linguist.exe","editor":"C:/lab/editor/Notepad4.exe"}
```

```powershell
& $py -m pip install -r requirements-vision.txt
$lab = Join-Path $env:TEMP ("native-test-" + [guid]::NewGuid())
New-Item -ItemType Directory -Path $lab | Out-Null
$tools = 'C:/lab/tools.json'
# 默认使用本地 Ollama 与 qwen3-vl:8b。只有选择云端实验时才启用下一行，密钥从安全的进程环境注入。
# $env:FASTDESK_PROVIDER = 'deepseek'
& $py -B -X utf8 native_challenge.py "$lab/paired" $tools 3 26412
# 规则归纳使用 DeepSeek。下列步骤只适用于明确选择该服务并配置 DEEPSEEK_API_KEY 的用户。
if ($env:FASTDESK_PROVIDER -eq 'deepseek') {
    & $py -B -X utf8 grounding.py "$lab/paired" "$lab/rules"
    & $py -B -X utf8 native_challenge.py "$lab/transfer" $tools 3 42871 "$lab/rules"
    $env:FASTDESK_PROVIDER = 'local'
    & $py -B -X utf8 native_challenge.py "$lab/local" $tools 6 42871 "$lab/rules"
}
```

传入规则目录且使用本地模式时，只运行复测与干扰，不做云端对照。若规则不匹配，本地模式可能调用本地模型。查看 results.json 和分组 log.json 中的 passed、audit、local_plan、model_plans 及逐步记录，退出码不代表每题成功。模型输出、站点响应和本机环境会影响结果。持续集成只执行单元测试与已有演示。

## 陌生软件黑箱实验

[实验入口](unknown_acceptance.py) 使用临时 Chromium 浏览器环境和可信的本地命令行程序。应用名单、测试数据和评分器在执行引擎之外。启动时需要联网加载网页，使用真实网页代码，站点可用性和页面改版会影响结果。仅运行内置合成测试，切勿替换为敏感数据。

```powershell
# 在已安装 FastDesk 依赖的 Windows 环境中运行。将两个路径改为本机可信安装位置。
$gitBin = Join-Path $env:ProgramFiles 'Git\usr\bin'
$xz = (Get-Command xz.exe).Source
& $py -B -X utf8 unknown_acceptance.py .\blind-run --git-bin $gitBin --xz $xz --pairs 6
& $py -B -X utf8 unknown_acceptance.py .\spare-run --git-bin $gitBin --xz $xz --pairs 6 --replay .\blind-run
```

需要已安装的 Ollama、本地 `qwen3-vl:8b`、Playwright Chromium、Git for Windows 的工具目录和 XZ。使用新输出目录。运行前检查应用名单及可执行文件来源，不要传入不可信的工具路径。站点由第三方维护。浏览器使用新配置，禁止服务工作线程、WebSocket 和下载。初次加载只放行同源页面、脚本与样式的 GET 请求，随后切断页面网络再输入合成样本。浏览器隔离不能替代系统沙箱。

- [通用输入输出](lab_ports.py) 支持单个可编辑文本框、只读结果框、有限的本地文本处理按钮和不带参数的标准输入过滤器。按钮文字仅用于安全筛选及重新定位。没有针对具体网站的选择器和点击脚本。
- [搜索引擎](blackbox.py) 只接收目标属性、输入字节和匿名操作。先用两种带不同标识的探针观察操作效果，再按尚未满足的条件搜索真实输出。搜索器了解大小写、集合、顺序、JSON、压缩格式和校验值的语义。它不会把模型建议当作 shell 命令执行。
- 目标要求同时交付 TXT、JSON 字符串数组、压缩后的原始 JSON 和压缩包的 SHA256。每一步都检查编号是否被丢弃或伪造。评分器另行从原始输入计算预期清单，检查顺序、前导零、重复项策略、逐字节解压结果及摘要。试验限定每次搜索 60 次候选操作，探针另外计数。
- 每组先清空经验。复测改用无交集的新编号。对照用相同的复测输入和已打开的页面，清空经验，交替执行次序。另一次替换两个应用。经验文件只保存操作标识哈希、已测效果以及状态与选择的对应关系。结果日志含网站、按钮名称、耗时和失败尝试。
- `--replay` 单独运行备用工具实验。主动撤下一个软件，重用换软件阶段的输入，允许引擎在缺少所需能力时自行探测备用清单。结果不能回填第一次失败的分数。

The benchmark exercises actual third-party web applications and local executables using synthetic IDs. The main timing includes goal parsing, probes, planning, execution, file writes and checks. Browser launch and initial page loading are reported separately in `launch_ms`. The model process stays available across cases. This is a constrained transformation search, with no claim of general GUI mastery. Exclude run folders from commits.

## Models and OCR

- **默认本地**。短指令和精确字段名可以直接匹配。自由表达、未知表头对齐或视觉建议需要在 PATH 中安装 Ollama 并准备 `ollama pull qwen3-vl:8b`。若模型目录自定义，请把 `OLLAMA_MODELS` 传给 MCP 服务。FastDesk 按需启动独立的本地服务。
- **可选云端**。在服务进程中设置 `FASTDESK_PROVIDER=deepseek` 与 `DEEPSEEK_API_KEY`，或 `FASTDESK_PROVIDER=openai` 与 `OPENAI_API_KEY`。单条记录模式可向选定的云端模型发送未命中本地规则或缓存的任务原句和固定解析提示。跨表任务的意图解析和表头对齐均留在本地。原句可能包含隐私，调用可能产生费用。云端失败会停止。恢复本地使用 `FASTDESK_PROVIDER=local`。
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

### Optional real-app integration test

Run `& $py -X utf8 -B real_acceptance.py` on a Simplified Chinese Windows desktop with Chinese 7-Zip File Manager, Chrome, VS Code, Notepad++ and local Qwen installed. The first three programs must be registered in Windows App Paths. Notepad++ is expected under Program Files. Check which executables those paths point to before running. The script creates an isolated desktop, a sample ZIP, three temporary text documents and disposable browser/editor profiles. It launches installed applications, which may have their own network and recent-file behavior. It opens Mouse Properties and Region without applying changes. Only use trusted installations.

The script compares three separate searches with one batch using the same tabs. The first round includes probe compilation. It also restarts the MCP server between applications, changes the row and column order and verifies that new values drive the result. The fixtures expect totals of 20 for differences above 3, 23 for differences of at least 3, and 7 and 14 on the revised documents. Timing excludes launching target applications. The code is in [real_acceptance.py](real_acceptance.py).

### Visual review integration test

Install the vision dependencies and set `QT_BIN` to a trusted Qt directory containing `assistant.exe`, `designer.exe`, `linguist.exe` and `qhelpgenerator.exe`. The default is `Library/bin` under the Python base prefix. Run `& $py -X utf8 -B visual_acceptance.py`. Tested on a 1920 × 1080 Windows desktop with Arial Bold. Display scaling, panel layouts and OCR can affect results.

[visual_acceptance.py](visual_acceptance.py) creates temporary Qt Help, Designer and translation documents. It launches the actual applications on a private desktop. They may retain preferences, caches or recent files. The server receives an instruction and window identities. No page routes, source records or expected amounts are passed as tool arguments. This is an integration test on synthetic data in three applications using a common toolkit.

The test compares warmed searches with and without hints, then restarts the service and changes the batch, record positions and amounts. Former hits become draft records. It checks each extracted field, the totals (423 and 434), threshold flags and return to starting content. A missing target must block aggregation and leave the hints file unchanged. Timings include the MCP call, navigation, checks and return to starting content. They exclude application and server startup.

## Boundaries

仅在可信、非敏感的程序上使用。切换标签或树节点可能触发软件事件。工作流会执行输入和点击，失败时可能已经发生操作，请核实现场后再决定是否重试。`learned/` 可能保存已核验的菜单路径或工作流，默认被 Git 忽略。MCP 客户端会收到工具返回的原始证据，需自行确认客户端的隐私设置。

This is an experimental tool for bounded tasks. It does not automate arbitrary software, read arbitrary spreadsheets, convert units or establish business correctness. Avoid real submissions, trading, payments, credentials and sensitive personal data. See [SECURITY.md](SECURITY.md).

## Contributing

[Open an issue](https://github.com/yhklag/FastDesk/issues) with a small synthetic example or send a focused pull request. See [CONTRIBUTING.md](CONTRIBUTING.md). 欢迎贡献陌生界面样例、中文任务测试和可复现的性能对照。
