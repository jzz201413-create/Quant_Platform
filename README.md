# Quant Platform Local

**MIT · Local-first AI quantitative research · Linux / WSL**

Three complete modules, one integrated workspace and a locally connected Codex research assistant. No remote plugin backend or rented server is required for the local software. Codex model access and usage are governed by the user's signed-in ChatGPT/Codex account and supported plan; the application does not require its own model API key.

[简体中文快速开始](#中文快速开始) · [Standalone Codex Skill branch](https://github.com/jzz201413-create/Quant_Platform_Local/tree/skill)

## One workspace, two entry points

- **main**: unified Data, Factor/Model, Strategy, and Codex desktop-style local dashboard.
- **skill**: reusable local Codex Skill and explicit stdio MCP installer for use from Codex directly.
- Both include the same software modules, not Git submodules. Edit a component and run the integrated workflow; the engine records the actual source fingerprints with each run.

    Data (collect / standardize / convert)
            ↓
    Factor (PIT fundamentals / IC / multi-factor ML)
            ↓
    Strategy (portfolio / costs / validation / backtest)
            ↓
    Quant Platform (one local workspace + research evidence + Codex)

## Quick start (Linux or WSL)

Install Git, Python 3.12 and the [official Codex CLI](https://developers.openai.com/codex/). Run in the same Linux environment for both Codex and Quant Platform.

    git clone https://github.com/jzz201413-create/Quant_Platform_Local.git
    cd Quant_Platform_Local
    python3.12 scripts/bootstrap.py

Sign in once using the official CLI in the dedicated Quant Platform Codex home. Your regular Codex configuration is not changed. Follow the official login instructions; never enter account credentials into the Quant Platform panel.

    install -d -m 700 "$HOME/.quant-platform" "$HOME/.quant-platform/codex-home"
    CODEX_HOME="$HOME/.quant-platform/codex-home" codex login
    .venv/bin/quant-platform dashboard

Open **http://127.0.0.1:8760/**. Data, Factors, Strategy and Codex are tabs inside the same local page. The Codex panel calls the local Codex App Server using documented stdio RPC. By default Codex has scoped read-only research tools. If you explicitly want AI-assisted draft ingestion and local research computation, launch:

    .venv/bin/quant-platform dashboard --codex-write

The app restricts Codex's tools, does not authorize arbitrary shell commands or external data connectors, and requires explicit manual sealing of immutable datasets in the Data tab. Keep web access local. Use the synthetic demonstration option for trying a full workflow before supplying licensed data. You can independently start a registered profile in the dashboard.

To use the quantitative workspace without Codex:

    .venv/bin/quant-platform dashboard --no-codex

Existing legacy module dashboards are optional compatibility utilities; they are not needed for the unified workflow.

## 中文快速开始

1. 在 Linux 虚拟机或 WSL 内克隆仓库并执行上方 bootstrap。
2. 用官方 Codex CLI 在软件独立的本地 Codex Home 中登录你的 ChatGPT 账号，再打开统一工作台。
3. Data 页面管理研究配置、数据集及人工封存；Factor/Model 查看 IC 与模型结果；Strategy 查看验证和回测；Codex 页面可使用自然语言查询研究结果。
4. 需要 AI 建立数据草稿、注册配置和发起研究时显式使用 --codex-write。AI 不能自动绕过封存确认，不能真实下单，不能保证收益。
5. 想从 Codex 本身而非软件面板入口使用时，切换到 skill 分支并运行其安装器。

## Data and research boundary

The engine supports Shanghai/Shenzhen A-share daily raw and QFQ data plus optional quarterly point-in-time fundamental observations, an explicit trading calendar, and a benchmark. Other formats/markets can be stored as numeric observations, but are not automatically backtested under A-share rules. The pipeline supports factor evaluation and multi-factor models, cost-aware historical strategy validation, source/version tracking and rejected outcomes. Data is not bundled; source rights and historical revisions need independent review. No live quote service, broker integration, personalized recommendations or guaranteed returns.

## Engineering

Source code is vendored from original public repositories at baseline versions recorded by modules.lock.json. Each component installs to its separate virtual environment. Change code inside modules in this repository; all components share a single workspace/launcher, and the source fingerprint changes with edits. Workspaces, raw data, credentials and model outputs are excluded from source control.

    .venv/bin/python -m pytest -q

The main branch is a locally validated beta; actual signed-in Codex inference requires the user's authorized account. Windows-native backend execution is not validated. Use Linux/WSL. The project is not a hosted ChatGPT marketplace plugin.

MIT license for original software. Upstream Qlib and FinanceToolkit notices are preserved. Market data rights and third-party dependency licenses are separate.

## 市场专家（合成课堂）

新增本地市场专家菜单：两个声明式配置、证据卡、同输入参数对照及独立教学入口。仅合成研究，真实数据与执行保持关闭。详见 [市场专家使用说明](docs/market_expert.md)。
