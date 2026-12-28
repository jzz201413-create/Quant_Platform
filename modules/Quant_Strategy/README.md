# Quant_strategy

Independent strategy research layer for **Quant_Data → Quant_Factor → Quant_strategy**.
This project consumes verified, label-free Quant_Factor predictions and actual
Quant_Data daily market bars. It extends the user's earlier
[AShare_Multifactor_Research](https://github.com/jzz201413-create/AShare_Multifactor_Research)
close-to-close portfolio and cost experiments into a reusable, validation-selected
workflow with a local Chinese research dashboard.

**Research only.** The engine may find no qualified strategy. Historical positive
results are not promises of future profitability; no brokerage connection, live
orders, or automated trading is included.

## Features (v0.1.0)

- Top-K long-only portfolio construction: equal, rank-linear or positive-score
  weighting; configurable rank retention buffer, rebalancing frequency,
  score cutoff and per-security target weight cap.
- Qlib model scores from Quant_Factor, including native model manifest checksums
  and verified chronological segments. Fit and preprocessing remain upstream.
- Signal at session T, simulated execution at **T+1 close**, consistent with the
  original research's label `Ref($close,-2)/Ref($close,-1)-1`. New holdings
  only earn returns from the following session. Independent validation/test
  segments start with cash and attempt liquidation on the final close.
- Self-financing cash/position reconciliation, QFQ mark-to-market with stale
  mark recovery, Raw-price lot-equivalent sizing, per-order costs, two-way
  turnover and conservative missing/limit-lock/participation checks.
- Validate all requested model/portfolio parameter combinations; apply risk,
  coverage, positive absolute return, optional benchmark excess, and stressed
  costs gates. Select by **validation Sharpe then net return**. Freeze the
  selected policy before evaluating the held-out test once. If no validation
  policy qualifies, do not evaluate test.
- AI evidence: per-name gross PnL/cost contributions, period/regime summaries,
  cost sensitivity, moving-block excess-return confidence interval, model
  importance and IC diagnostics, reproducible config and checksum manifest,
  explicit analysis instructions.
- Local visual console: same dark sidebar style as Quant_Data. Configure,
  start background experiments, inspect runs, charts and download AI evidence.

## Linux setup and UI

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e '.[dev]'
pytest -q
quant-strategy dashboard --root runs --port 8767
```

Open **http://127.0.0.1:8767** in a browser on that machine (use a trusted local
SSH tunnel if running on a VM). The dashboard binds localhost only and does not
connect to any external service or broker. It keeps jobs and their input
configurations under `runs/.dashboard_jobs`; completed experiment directories
are listed automatically. Interruptions are marked rather than silently rerun.
Desktop shortcuts and the unified Quant_Platform launcher are deferred.

## Command-line research

1. Produce the Quant_Factor model artifact with `quant-factor model` on a
   strictly time-separated factor study. Use its `predictions.parquet` and
   `test_predictions.parquet` via the verified manifest.
2. Prepare **matching** Quant_Data Raw and QFQ per-instrument Parquet OHLCV bars,
   exchange trading calendar, and preferably an aligned benchmark close file.
   Input Raw and QFQ must declare the correct adjustment tags.
3. Copy `configs/example.json` to a private config, edit paths and grid.

```bash
quant-strategy research --config config.local.json --output runs/research-001
```

The runner refuses to overwrite a prior run. Default cost assumptions (not a
broker quote): commission 3 bps/side, RMB 5 minimum, transfer 0.1 bps/side,
stamp duty 5 bps on sales from 2023-08-28 (10 bps before), and 10 bps
simulated slippage/side. These are configurable. For example, see
[Ministry of Finance stamp-duty reduction](https://www.mof.gov.cn/jrttts/202308/t20230828_3904235.htm),
[ChinaClear fee schedule](https://www.chinaclear.cn/zdjs/editor_file/20220701154723234.pdf),
and [SSE trading rules](https://www.sse.com.cn/lawandrules/sselawsrules2025/stocks/exchange/c/c_20260424_10816482.shtml).
Market rules, security type/exemptions and account rates vary.

## Output contract

| Output | Meaning |
|---|---|
| validation_comparison.csv | all candidate policies and validation-only results/rejection reasons |
| validation_cost_stress.csv | stress tests of validation qualifiers checked in predeclared rank order |
| frozen_policy.json | parameters frozen before test (only if validation qualified) |
| validation_selected/ and test_selected/ | daily returns/cash/turnover, trade log, holdings, PnL and monthly attribution |
| test_cost_sensitivity.csv | frozen test strategy under zero, base and stressed transaction costs |
| strategy_candidate.json | only generated if frozen policy passes the chosen historical gates, not an investment recommendation |
| ai_evidence.json | evidence, validation/test distinction, benchmark, risk, costs, selected upstream model diagnostics |
| analysis_prompt.md | Chinese prompt for AI to explain evidence and propose independent follow-up tests |
| manifest.json | upstream model and market byte checksums, config, source/software versions, output checksums |

## Research limitations

The simulator tracks self-financing monetary positions using adjusted marks,
with raw prices for lot-equivalent trade estimates. Corporate actions, exact
share ledgers, auction volume, official individual-security limit prices,
delisting recoveries, and market impact are **not** reconstructed; the
flat-bar price-limit filter is a conservative heuristic. Actual exchange lot
rules vary by board; 100 is the ordinary-lot research preset. Missing prices
are treated as stale marks and recorded, and blocked holdings consume real
simulated cash capacity. Target weight limits can drift after market moves
or blocked trades; observed exposure is logged. Use point-in-time
universe membership, exchange-grade execution and security metadata before
any real investment use. An omitted benchmark uses a clearly marked gross
equal-weight supplied-universe reference, not an official market index.

A single test period is not proof of a generalizable strategy. The block
bootstrap interval is descriptive and conditional on the policy selected;
perform genuinely fresh walk-forward research and account for multiple tests.

## Validation

See [validation report](docs/VALIDATION.md). The private six-stock pilot tested
real A-share data, but no frozen policy qualified as a positive absolute-return
strategy in its test split. That is a valid research result, not a bug.
