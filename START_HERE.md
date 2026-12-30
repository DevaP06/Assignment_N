# MockFlow · coding agent brief

Read MockFlow-PRD.md in full, inspect the workspace and respect existing project conventions. Build an original local application. The accompanying JSON, prompts and evaluation data are specifications and test inputs, not an implemented app.

Implement milestones M0 through M5 in order. Start with a working vertical slice and keep it runnable. Use the provided JSON examples as test fixtures. Never hardcode their resource names into the engine. Complete the actual Nugen adapter, support live inference, and test it against simulated responses even if credentials are missing. Never manufacture evidence of a live call. Use only explicitly approved account credits. Do not auto-run alignment, deployment or evaluation on startup. No uploads or external writes during automated tests.

After each milestone run its checks, fix regressions and update STATUS.md with evidence. Proceed without waiting for approval for normal local edits. If time is short cut optional UI, exports and external integrations in that order. Preserve the state engine, validation, usable playground and Nugen integration. Never trade correctness for extra features.

Finish with exact Windows PowerShell startup instructions, the tests run and their results, one reproducible demo sequence, known limitations and which Nugen steps actually ran. Keep the API key server-side. Do not copy another repo's code, branding or UI.

Files
- MockFlow-PRD.md — scope, schema, milestones, validation, demo and acceptance criteria.
- examples/*.json — two human-authored sample blueprints for offline use.
- nugen/system-prompt.txt — starter system prompt for inference.
- nugen/blueprint-guide.txt — optional original alignment knowledge document. Review before any upload.
- evaluation/cases.json — local held-out evaluation data. Keep separate from prompts and alignment knowledge.
- evaluation/README.md — scoring instructions. This file format is local to MockFlow.
