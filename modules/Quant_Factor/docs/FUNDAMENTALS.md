# Basic financial statement factors (v0.3.0)

Quant_Factor now supports mixed price/volume and fundamental candidates with
the same train-only selection, comparison, and eight-model pipeline. Financial
events use Qlib's native quarterly/annual **point-in-time (PIT)** database,
accessed with Qlib expressions such as `P($$fund_roe_ttm_avg_q)`. No financial
report values or market data are committed to this repository.

## Reuse existing open-source components

- Qlib's [PIT database](https://qlib.readthedocs.io/en/stable/advanced/PIT.html) and
  [official v0.9.7 dump_pit.py](https://github.com/microsoft/qlib/blob/v0.9.7/scripts/dump_pit.py)
  provide date-indexed financial storage, reading and resampling.
- Qlib's [official BaoStock PIT collector](https://github.com/microsoft/qlib/tree/v0.9.7/scripts/data_collector/pit)
  is an alternative financial input for ROE, profit growth and earnings
  announcements/forecasts. Its source is narrower than full statements; verify
  data quality and never treat an imputed report deadline as an actual
  publication date.
- [FinanceToolkit](https://github.com/JerBouma/FinanceToolkit) is a mature MIT
  financial analysis toolkit. Rather than recreate profitability/liquidity
  formulas, this package imports two unmodified FinanceToolkit ratio modules
  from upstream commit `98a105e7c7fc27e7cb2f205cdfe39634da008350`. Source,
  attribution and license are in `src/quant_factor/_vendor/financetoolkit`.
  We implement only data normalization, cumulative-to-TTM conversion,
  availability propagation and missing-value checks specific to this dataset.
- [OpenBB](https://docs.openbb.co/odp/v4/python/reference/equity/fundamental)
  provides standardized financial data and ratio endpoints across vendors,
  useful for future multi-market source adapters. [QuantConnect LEAN's
  fundamentals](https://www.quantconnect.com/docs/v2/writing-algorithms/securities/asset-classes/us-equity/corporate-fundamentals)
  are a useful architecture reference, but the referenced Morningstar dataset
  is licensed US equity data, not a plug-and-play free A-share data source.

## Data acquisition and accuracy

The local pilot uses publicly accessible Eastmoney financial statement
endpoints via AKShare's public HTTP adapter and Quant_Data's Tencent/AKShare
market provider. Each raw JSON bundle records source URL, requested periods,
retrieval time and errors. Normalize financial statements into per-instrument
Parquet, export CSV/Parquet using Quant_Data's existing target adapters,
convert actual QFQ OHLCV through Quant_Data's Qlib target adapter, and
convert financial events into Qlib PIT using the official script.

For broader A-share research, use BaoStock/Qlib collector as a cross-check;
[Tushare's balance sheet](https://tushare.pro/document/2?doc_id=36) exposes
announcement dates and original/adjusted report types (access requirements
depend on endpoint); [CNINFO](https://www.cninfo.com.cn/) is the official
filing archive suitable for authentic announcement and correction histories.
No API key, licensed data subscription or source credential is bundled.

**Critical:** Eastmoney's current responses give latest vendor versions,
not a complete PIT archive. To avoid backdating a revised value to the
initial filing, the converter uses the later of actual notice/update date
plus one calendar day; a derived feature is dated only when all inputs
are available. This is conservative but is not proof of historical
availability. Rows missing either date or valid currency are quarantined.
For publication-quality research, obtain the original reports and all
amendments, historical universe membership and market capitalization.
The pilot is not a tradable strategy.

## The factor catalog

19 financial candidates in the provided pilot:
- Profitability: ROE/ROA on end-of-period assets/equity (legacy pilot)
  and FinanceToolkit average-balance equivalents; gross, operating, and net margins.
- Cash-flow quality: operating cash flow/revenue and income quality, FCF/assets,
  FCF/revenue, accruals/assets, cash ROA on average assets.
- Leverage and liquidity: total liabilities/assets, liabilities/equity,
  FinanceToolkit current ratio.
- Growth: same-period YoY growth in revenue, parent net profit and assets
  (only positive baseline denominators).

TTM flows from cumulative reports are current YTD + prior FY - prior same
quarter YTD (FY directly for year-end). Average assets/equity are the
current and prior-year same-quarter balances. All dependencies' dates
propagate to each factor's effective date. Market valuation ratios such
as P/E or P/B require a separate reliable historical market cap/shares
series and are not fabricated from adjusted prices.

## Linux local pipeline

Install Quant_Factor on Linux alongside Quant_Data and its own environment.
Run from their common parent directory. Use an empty separate study directory;
all collected source/converted data should remain local, not be added to Git.
MLflow telemetry is disabled for Quant_Factor, and boosting uses its local recorder.

```bash
export QDATA="$PWD/Quant_Data/Quant_Data"
export QFACTOR="$PWD/Quant_Factor"
export STUDY="$PWD/real_fundamental_pilot"
export MLFLOW_DISABLE_TELEMETRY=true
PYTHONPATH="$QDATA" "$QDATA/.venv/bin/python" "$QFACTOR/scripts/fundamentals/collect.py" --output "$STUDY"
PYTHONPATH="$QDATA:$QFACTOR/src" "$QDATA/.venv/bin/python" "$QFACTOR/scripts/fundamentals/convert.py" --source "$STUDY" --output "$STUDY/converted"
"$QFACTOR/.venv/bin/python" "$QFACTOR/scripts/fundamentals/upstream/dump_pit.py" dump --csv_path="$STUDY/converted/factor_events_csv" --qlib_dir="$STUDY/converted/qlib_provider" --max_workers=2 --interval=quarterly --overwrite=True
"$QFACTOR/.venv/bin/python" "$QFACTOR/scripts/fundamentals/analyze.py" --converted "$STUDY/converted" --output "$STUDY/analysis"
```

Then copy `configs/fundamental.example.json` to a private study config,
set provider URI and dates, and run the ordinary commands. Only the
explicit `fundamental_fields` list is added; older configs are unchanged.
The _q/_a suffix indicates quarterly/annual native PIT storage. Missing
PIT fields are explicitly excluded; partially covered instruments remain
missing and are counted in coverage.

```bash
quant-factor mine --config config.local.json --output runs/combined
quant-factor model --study runs/combined --output runs/combined-models
```

The combined selection is learned from train only. The strategy layer
receives label-free test prediction datasets.

## Local validation

2026-12-28: six nonrepresentative A-share companies, 342 real report
records (2022Q1–2026Q3), 7247 real daily QFQ rows, 1842 financial
factor events, 19 fundamentals. Actual combined study tested 19 PIT
fundamentals and ten price/volume candidates, selected 12 on the
training segment (nine fundamentals, three L1 candidates), then all
eight models trained and emitted predictions. The coverage threshold
was lowered for this tiny exploratory pilot to 0.15. These data and
results are deliberately not published in this repository. The run
validates the machinery, not investment efficacy.

The synthetic automated PIT test covers a revision to an earlier report
and checks that its new value is invisible before the specified date.
