# Security and privacy

Run FastDesk as a regular Windows user. Review the local JSON files, scripts and MCP client permissions before use. Restrict it to trusted applications and non-sensitive records. A window title or executable name alone does not establish trust.

- Navigation can trigger application events. A timeout or mismatch can occur after an action. Inspect state before retrying.
- UI text and model responses are untrusted. Verify the target, plan, evidence and units before relying on a result. Distinct windows may share a data source.
- OCR, label alignment and visual hints run locally. Explicit cloud intent parsing sends the instruction to the selected provider. The MCP client receives tool outputs, including evidence, and may have its own network and logging behavior.
- The optional native_challenge.py and grounding.py experiments are for synthetic data only. Cloud planning includes UI labels, OCR text, window titles, draft fields, past actions and verified examples. Only use trusted tools, self-generated rules and private trial folders. A Windows desktop is not an OS security sandbox.
- The separate fieldtest.py and routebench.py experiments download and run third-party portable executables with --run-portable. Review the pinned index, package sources and permitted actions first. Use a disposable non-admin test account or VM with synthetic data and private, fresh output and cache directories. Archive hashes establish identity only. A private desktop and job do not restrict file, registry or network access. Software may retain settings or contact third parties. DeepSeek receives the synthetic goal, filenames, candidate descriptions, control labels, window information, visual coordinates, field values and action feedback. OCR and icon images stay local. Never share raw screenshots, histories, caches or packages.
- Keep secrets outside the repository. Local workflows and learned paths can reveal application details. Inspect staged changes, including tracked JSON files, before committing.
- Keep the stdio transport private. Do not expose the server as a network service or use it with sensitive accounts, payments, trading, production submissions or administrative prompts.

For a security concern, use GitHub private vulnerability reporting if available. Otherwise open a minimal issue requesting a private channel. Do not publish exploit details, API keys, logs or screenshots of real systems.
