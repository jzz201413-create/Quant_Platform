# Local release verification — v0.3.0 beta 1
2026-12-28, Linux Python 3.12.

This public source distribution includes Data, Factor and Strategy as local source code in the same repository, with MIT licensing and preserved third-party notices. No original market datasets, private account data, credentials, model weights or private ChatGPT review drafts are distributed.

- Main and Skill branches: 50 automated platform tests pass on each branch.
- Main: official locally installed Codex App Server initialization (no inference), mocked JSON-RPC streamed events/turn/cancel and approval rejection, bounded read + opt-in additive write MCP tools, separate Codex Home, unified local dashboard API including explicit irreversible dataset seal confirmation, JS syntax.
- Main: a real local HTTP MCP session prepared/wrote 4,800 labeled synthetic raw/QFQ bars and 400 synthetic benchmark observations, registered a study, called asynchronous orchestration, and verified 4 complete stages and 256 strategy combinations. The seeded test criteria failed as expected; it demonstrates functionality, not market profitability.
- Skill: standard Codex CLI registered the scoped stdio MCP using a disposable Codex home; the skill validator accepted SKILL.md. Repeated install detected unchanged configuration. Launched the exact registered stdio command and executed a real synthetic four-stage workflow, 256 candidate combinations, with failed test criteria correctly reported.
- Module source fingerprints change if the editable source changes, ignoring local runtime/dataset output. Workflow aborts if source changes during a run.
- The actual user's Linux VM/Windows device is not connected, so no installation on that computer was performed here. Full model inference needs the user's actual signed-in, entitled Codex account. Visual browser acceptance could not run because a local Chromium binary was unavailable; dashboard API, JavaScript syntax, and simulated widget/bridge protocol tests are not a claim of inspected live browser rendering.
- This is not a ChatGPT directory publication or a production remote trading service.

Do not expose the unauthenticated local MCP/dashboard endpoints on the public network. Only run user-approved research; synthetic results never imply real investment returns.
