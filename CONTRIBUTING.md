# Contributing to FastDesk

English and Chinese issues and pull requests are welcome. 欢迎中文或英文反馈。

## Reproduce a failure

Use a synthetic record. Include the Windows and Python versions, the UI toolkit, the exact goal and the expected and observed result. Replace any real identifiers. Keep screenshots, credentials, live window dumps and customer data out of issues and commits.

## Submit a change

1. Fork the project and make a small, focused branch.
2. Reproduce the problem with a test. For a new navigation path, test a stale view, an ambiguous control and an unsafe control.
3. Follow the [setup and test steps](README.md#tests). The Windows workflow covers the core planner and headless demo. State which desktop checks you ran locally.
4. Explain what the change can read, click, store or send. Include the exact workload for timing claims. Separate cold starts from repeat runs and count failed attempts.

Useful contributions include unfamiliar UI layouts, Chinese paraphrases with explicit expected plans, tests for ambiguous table rows and separate timings for discovery and verification. Avoid disabling identity checks or expanding permitted actions as a shortcut.

By submitting code, you agree to contribute it under the project's [MIT license](LICENSE).
