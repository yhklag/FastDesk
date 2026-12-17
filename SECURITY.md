# Security and privacy

Run FastDesk as a regular Windows user. Review the local JSON files, scripts and MCP client permissions before use. Restrict it to trusted applications and non-sensitive records. A window title or executable name alone does not establish trust.

- Navigation can trigger application events. A timeout or mismatch can occur after an action. Inspect state before retrying.
- UI text and model responses are untrusted. Verify the target, plan, evidence and units before relying on a result. Distinct windows may share a data source.
- OCR, label alignment and visual hints run locally. Explicit cloud intent parsing sends the instruction to the selected provider. The MCP client receives tool outputs, including evidence, and may have its own network and logging behavior.
- The optional native_challenge.py and grounding.py experiments are for synthetic data only. Cloud planning includes UI labels, OCR text, window titles, draft fields, past actions and verified examples. Only use trusted tools, self-generated rules and private trial folders. A Windows desktop is not an OS security sandbox.
- Keep secrets outside the repository. Local workflows and learned paths can reveal application details. Inspect staged changes, including tracked JSON files, before committing.
- Keep the stdio transport private. Do not expose the server as a network service or use it with sensitive accounts, payments, trading, production submissions or administrative prompts.

For a security concern, use GitHub private vulnerability reporting if available. Otherwise open a minimal issue requesting a private channel. Do not publish exploit details, API keys, logs or screenshots of real systems.
