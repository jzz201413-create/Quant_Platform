"""Run, version, and export research artifacts for downstream Quant_Strategy."""
from dataclasses import asdict
from datetime import datetime, timezone
from importlib.metadata import version
from pathlib import Path
import hashlib
import json
import os
import tempfile
import sys
import pandas as pd
from .catalog import build_catalog
from .evaluate import daily_metrics, summarize, eligible_dates, select_factors
from .provider import load_panel, resolve_catalog


def run(config, output: Path):
    output = Path(output).resolve()
    if output.exists():
        raise FileExistsError(f"Refusing to overwrite run: {output}")
    requested = build_catalog(config.alpha158, config.windows, config.fundamental_fields)
    factors, excluded = resolve_catalog(config.provider_uri, requested)
    print(f'[mine] Loading {len(factors)} supported factors', file=sys.stderr, flush=True)
    panel, calendar = load_panel(config, factors)
    names = [f.name for f in factors]
    metrics, summaries, subsets = [], [], {}
    for split in ("train", "valid", "test"):
        dates = eligible_dates(calendar, *config.segments[split], config.label_offset)
        subset = panel.loc[panel.index.get_level_values("datetime").isin(dates)]
        if subset.empty:
            raise ValueError(f"No eligible observations in {split}")
        subsets[split] = subset
        print(f"[mine] Evaluating {split} ({len(dates)} sessions)", file=sys.stderr, flush=True)
        daily = daily_metrics(subset, names, config.min_assets)
        daily["split"] = split
        metrics.append(daily)
        summaries.append(summarize(daily, split))
    summary = pd.concat(summaries, ignore_index=True)
    print("[mine] Selecting on train only; writing artifacts", file=sys.stderr, flush=True)
    selected = select_factors(summaries[0], subsets["train"], config)
    selected_names = selected.factor.tolist()
    # No forward label included in the downstream feature artifact.
    matrix = panel[selected_names].copy()
    for row in selected.itertuples():
        matrix[row.factor] *= row.direction
    params = asdict(config)
    params["provider_uri"] = str(config.provider_uri)
    catalog = [{**asdict(f), "available": f.name not in excluded,
                "missing_fields": ",".join(excluded.get(f.name, []))} for f in requested]
    sources = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
               for p in Path(__file__).parent.glob("*.py")}
    identity = {"config":params,"catalog":catalog,"version":version("quant-factor"),
                "qlib":version("pyqlib"),"source_hashes":sources,
                "dependencies":{"numpy":version("numpy"),"pandas":version("pandas"),
                                "pyarrow":version("pyarrow")}}
    run_id = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".factor-run-", dir=output.parent) as temp:
        target = Path(temp)
        pd.DataFrame(catalog).to_csv(target/"catalog.csv", index=False)
        pd.concat(metrics, ignore_index=True).to_parquet(target/"daily_metrics.parquet", index=False)
        summary.to_csv(target/"summary.csv", index=False)
        report = summary.pivot(index="factor", columns="split",
                               values=["ic","rank_ic","icir","rank_icir","valid_days","coverage"])
        report.columns = [f"{segment}_{metric}" for metric, segment in report.columns]
        report["train_abs_rank_ic"] = report["train_rank_ic"].abs()
        report = report.sort_values("train_abs_rank_ic", ascending=False, kind="stable")
        report.to_csv(target/"single_factor_report.csv")
        selected.to_csv(target/"selected.csv", index=False)
        matrix.to_parquet(target/"factors.parquet")
        pd.concat([v[["label"]].assign(split=k) for k,v in subsets.items()]).to_parquet(target/"labels_research_only.parquet")
        checksums = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in target.iterdir()}
        manifest = {**identity, "schema_version":1, "run_id":run_id,
                    "created_at":datetime.now(timezone.utc).isoformat(), "label_expression":config.label_expression,
                    "selection_split":"train","label_offset":config.label_offset,"candidate_count":len(factors),
                    "requested_candidate_count":len(requested),"excluded_factors":excluded,
                    "fundamental_candidate_count":sum(f.family=="fundamental" for f in factors),
                    "selected_count":len(selected),"rows":len(matrix),"checksums":checksums,
                    "data_version_note":"Caller-supplied immutable Quant_Data artifact identifier; not independently verified."}
        (target/"manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        os.rename(target, output)
    return manifest
