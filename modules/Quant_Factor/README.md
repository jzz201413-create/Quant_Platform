# Quant_Factor

Qlib-based factor mining, evaluation and research artifact management. The factor layer of a modular quant research stack:

**Quant_Data → Quant_Factor → Quant_Strategy**

This first implementation is based on the research workflow in [AShare_Multifactor_Research](https://github.com/jzz201413-create/AShare_Multifactor_Research/tree/2bd0e5b67e594250215a71e6601f6d05bd92fb19/experiment/alpha158_analysis/Factor_Analysis). It replaces a single experiment's hard-coded Windows paths with a reusable Linux/Python package. It does not modify the original repository.

## Single-factor features (v0.3.0)

- Use Microsoft [Qlib](https://github.com/microsoft/qlib)'s public Alpha158 definitions, Qlib expression engine, local binary provider and daily IC/RankIC evaluator.
- Deterministically mine additional momentum, reversal, volatility, relative volume and range candidates over configured windows (178 candidates by default: Alpha158 + 20). This is a transparent rule-based candidate search, not symbolic/AI-generated alpha discovery.
- Compute Pearson IC, Spearman RankIC, ICIR and RankICIR (unannualized), positive IC and RankIC frequency, pairwise valid counts, coverage.
- Chronological train/validation/test splits; labels use next-session entry by default, matching the original project's close-to-close expression. Purge each split's final sessions if the forward label crosses its boundary.
- Select factors by absolute training RankIC and train-only coverage/days, remove redundant rank exposures, and freeze direction and selection before reporting validation/test results.
- Write machine-readable artifacts and checksums; provide a label-free Parquet feature contract for downstream strategy models.

## Linux quick start

Requires Python 3.12 and a local Qlib provider, including `$open`, `$high`, `$low`, `$close`, `$volume` for OHLCV factors. Full Alpha158 additionally requires `$vwap`. Quant_Data's current native converter does not export VWAP, so the engine automatically excludes VWAP0 (177 usable candidates with otherwise complete data); it does not fabricate VWAP. Candidates referencing fields not present across all local provider instruments are explicitly recorded as unavailable. Use adjusted prices/volume consistently.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev]'
pytest -q
quant-factor catalog
cp configs/example.json config.local.json
# Edit provider_uri, data_version, universe and dates
quant-factor mine --config config.local.json --output runs/first-study
```

Alternatively, use `configs/quant_data.example.json` to read the `qlib_parameters.json` emitted by Quant_Data. Six-digit Quant_Data instrument identifiers are mapped to the exchange-prefixed IDs used by its Qlib converter. The explicit JSON settings override imported settings. Use an immutable Quant_Data artifact identifier for `data_version`. Relative provider paths are resolved against the study config's directory; move or override old Windows paths for Linux. Neither live market data nor credentials are bundled.

## Outputs

| File | Contract |
|---|---|
| catalog.csv | name, Qlib expression, family, availability, missing fields |
| daily_metrics.parquet | split, date, factor, Pearson IC, RankIC, valid count and coverage denominator |
| summary.csv | split-level evaluation of all candidates |
| single_factor_report.csv | side-by-side train/validation/test IC, RankIC, ICIR, coverage, sorted only by training absolute RankIC |
| selected.csv | train-only selection and frozen direction |
| factors.parquet | sorted unique (datetime, instrument) index; selected factor columns oriented by training sign; no forward label |
| labels_research_only.parquet | separately stored forward returns on purged evaluation dates, split label |
| manifest.json | parameters, candidate expressions, software versions, data artifact ID, output checksums |

The run refuses to overwrite existing outputs. No label is used for feature calculation. Training selection is independent of validation/test returns; do not choose a new factor set based on the holdout report. The feature matrix covers the entire configured period, including training, and downstream users must preserve the chronological split rather than randomly sampling rows.

See [Linux validation](docs/VALIDATION.md) for the tested integration scope.

## Multi-factor modeling

After reviewing `single_factor_report.csv`, use the frozen, train-selected factors to train and compare models on the same dataset. The modeling stage is deliberately separate from mining.

| Model | Family | Implementation |
|---|---|---|
| OLS, Ridge, Lasso, NNLS | Linear | Qlib `LinearModel` |
| ElasticNet | Regularized linear | sklearn estimator through Qlib Model adapter |
| Random Forest | Nonlinear tree ensemble | sklearn estimator through Qlib Model adapter |
| LightGBM | Gradient boosting | Qlib `LGBModel` |
| XGBoost | Gradient boosting | Qlib `XGBModel` fit, with best-validation-iteration prediction |

```bash
quant-factor models
quant-factor model --study runs/first-study --output runs/first-models --threads 4
# Or only a subset:
quant-factor model --study runs/first-study --output runs/ridge-rf --models ridge,random_forest
# Adjust allowlisted model hyperparameters:
quant-factor model --study runs/first-study --output runs/tuned --params configs/model_params.example.json
```

The second command verifies upstream checksums and uses Qlib's public `DataHandlerLP` and `DatasetH`. Training-only median filling and standardization are frozen for every model; completely missing or constant training factors are dropped. The fit dataset does not contain test rows at all. LightGBM and XGBoost may use validation labels only for early stopping and score using the best iteration. No validation/test data is added to training. Predict all usable features in each split, including test-tail dates lacking forward labels; score metrics only where a purged label is observed.

Results:

| Model output | Content |
|---|---|
| model_comparison.csv | side-by-side split IC/RankIC, ICIR/RankICIR, RMSE/MAE/R², coverage |
| model_metrics.csv | model/split summary with sample counts |
| daily_model_metrics.parquet | daily IC/RankIC and valid counts |
| predictions.parquet | label-free date/instrument predictions from all models |
| test_predictions.parquet | label-free test-only prediction matrix for Quant_Strategy |
| feature_importance.csv | signed linear coefficients or tree gain/impurity importance (not directly comparable across types) |
| preprocessing.json | train-only transformation parameters |
| models/*.joblib | fitted model objects; load only from a trusted run |
| learning_curves.json | LightGBM/XGBoost train and validation loss |
| manifest.json | model parameters, versions, upstream run ID and file checksums |

Default CPU presets are research baselines, not claims of optimal hyperparameters. XGBoost uses the smaller CPU distribution on Linux x86-64. Native Qlib LightGBM uses a temporary local MLflow recorder. Optional Qlib deep learning models are not included in this release. Validation reporting is for exploration; repeated model tuning against one test period invalidates that period as a genuine holdout. No portfolio simulation or automated trading is performed.

## Fundamental data and mixed factor studies (v0.3.0)

Optional native Qlib PIT financial fields can be enabled in the study JSON using
`fundamental_fields`. The local data pilot uses Quant_Data's format adapters,
Qlib's official PIT converter, and MIT-licensed FinanceToolkit ratio modules.
The same train-only evaluation and eight-model workflow works for fundamental
and price/volume factors together. See [fundamental data integration](docs/FUNDAMENTALS.md)
and [example configuration](configs/fundamental.example.json). No financial data is bundled.

## Research constraints

- The instrument universe must be point-in-time accurate; a current constituent list does not correct survivorship bias. A named Qlib universe can preserve membership intervals if the provider is built that way. The Quant_Data exporter may supply a static list; treat it as such.
- The provider's historical OHLCV and adjustments must be as-of appropriate. Fundamental PIT support is available, but data with complete historical revision histories must be verified independently.
- Daily cross-sectional rank correlations are diagnostic, not returns or evidence of tradability. Multiple testing, trading costs, turnover, execution, stability across regimes, and genuinely fresh out-of-sample validation are required before deployment.
- The synthetic Qlib integration test verifies the workflow, not a profitable strategy. No live-data results are claimed.
- For larger studies the initial implementation materializes a full factor panel; batch extraction, persistence, and more advanced factor mining are future work.

## Roadmap

1. Point-in-time universe, data and artifact contracts.
2. More factor families; trained-only robustness checks, regime stability, multiple-testing controls, factor registry.
3. Batch / incremental factor computation and DuckDB metadata.
4. Validate multi-factor models against fresh data, equal-weight baselines and walk-forward evaluation; hand versioned predictions to Quant_Strategy for portfolio and transaction-cost-aware backtests.

This is research software, not financial advice.

## 本地研究控制台 / Dashboard (Linux)

```bash
pip install -e ".[dev]"
quant-factor dashboard --run-root ./runs --port 8766
```

Open **http://127.0.0.1:8766** locally (or forward the loopback port over an
existing trusted SSH tunnel). The Chinese dark-theme console follows Quant_Data:
research overview, factor mining, multi-factor training, CSV metrics/report
preview (including IC/RankIC and feature importance), version metadata, and
persistent job logs. The default output root is `./runs`; choose a different
run-root if existing factor and model runs live as direct children of that
folder. For a fresh run, enter the absolute Qlib provider path from Quant_Data
and data version/segments, or import an expanded JSON config in the browser.
A frozen factor run with selected factors can be passed to model training.

The HTTP server listens only on IPv4 loopback, validates the local host and
same-origin writes, queues one isolated research process at a time, and never
loads saved model pickle files or serves arbitrary local files. Study and model
artifacts stay under the selected run-root. A successful job outputs the path
to its versioned artifacts; the complete model-run folder (including its checksummed artifacts and
`manifest.json`) can be used directly by Quant_strategy. Keep the server
private; it is not an authenticated internet service. Stop with Ctrl+C;
interrupted jobs are recorded and not silently re-run. MLflow telemetry is
disabled. No desktop shortcut is installed.
