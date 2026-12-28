# Quant Platform — Codex Skill branch

MIT · local-only · Linux / WSL Python 3.12

This is the Skill entry point for Quant Platform. All three modules are included in this repository:

- modules/Quant_Data: data collection and conversion
- modules/Quant_Factor: Qlib factors, fundamental PIT analysis, model training
- modules/Quant_Strategy: portfolio construction, validation and backtest
- src/quant_platform: the shared research engine and local MCP server

No remote plugin backend, own model API key, or server rental is needed for the *local MCP connection*. Codex itself still needs a supported signed-in account and model usage entitlement.

## Installation

On Linux (or WSL where Codex and the project run in the same Linux environment):
    git clone -b skill https://github.com/jzz201413-create/Quant_Platform_Local.git
    cd Quant_Platform_Local
    python3.12 scripts/bootstrap.py
    python3.12 scripts/install_codex_skill.py --enable-research

If you only want query access, omit --enable-research. If a different existing skill or MCP entry is found, installer stops instead of silently replacing it. To explicitly replace it, review the conflict and use --replace. The installer places the skill inside the current CODEX_HOME/skills (default ~/.codex/skills) and registers quant-platform via the official Codex CLI, using a local stdio MCP process.

Restart Codex or start a new Codex session. Type:
    $quant-platform-research 请用已注册的数据研究盈利能力因子和样本外表现

If you do not have any registered data:
    $quant-platform-research 先创建一个明确标记的合成示例，不要开始回测。

Then request a run explicitly. The tool checks data schemas, freezes snapshots, registers profiles, starts local research, and returns traceable diagnostics. It cannot fetch arbitrary URLs, invent real data, place orders, or promise returns.

## Verification
    .venv/bin/python -m pytest -q
    codex mcp get quant-platform --json

The main branch has the full integrated local software entry point. This branch keeps the same research engine but is organized for invoking from Codex. Windows-native execution is not validated; use an Ubuntu VM or WSL, install Codex in that same environment, and use its supported official login flow.

## License
MIT for original software code. The upstream third-party license notices remain in modules. No historical vendor datasets, API credentials, user data, or private market tests are included or relicensed.
