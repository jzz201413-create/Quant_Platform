"""Train multiple reusable Qlib-style models from a frozen single-factor study."""
from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime, timezone
from importlib.metadata import version
import hashlib
import json
import os
from pathlib import Path
import tempfile
import time
import sys

import joblib
import numpy as np
import pandas as pd

from .evaluate import daily_metrics, summarize
from .model_data import SPLITS, load_study, prepare_data, sha256_file
from .models import DEFAULT_MODELS, MODEL_SPECS, feature_importance, make_model


@contextmanager
def _local_qlib_recorder(root):
    """Use Qlib's native LGB recorder isolated to local temporary storage."""
    import qlib
    from qlib.workflow import R

    # MLflow 3.x requires explicitly enabling its legacy local FileStore.
    # This recorder is ephemeral and never transmits research data.
    old = os.environ.get("MLFLOW_ALLOW_FILE_STORE")
    os.environ["MLFLOW_ALLOW_FILE_STORE"] = "true"
    # Qlib 0.9.7 strips the leading slash for its local file lock.
    # A relative file URI keeps the lock and MLflow artifacts inside the same temp directory.
    uri = "file:" + os.path.relpath(Path(root)/"qlib-recorder",Path.cwd())
    try:
        qlib.init(provider_uri=str(root), kernels=1,
                  exp_manager={"class":"MLflowExpManager","module_path":"qlib.workflow.expm",
                               "kwargs":{"uri":uri,"default_exp_name":"quant_factor_models"}})
        with R.start(experiment_name="quant_factor_models", uri=uri):
            yield
    finally:
        if old is None:
            os.environ.pop("MLFLOW_ALLOW_FILE_STORE", None)
        else:
            os.environ["MLFLOW_ALLOW_FILE_STORE"] = old


def _evaluate_model(name, scores, labels, split, min_assets):
    y = labels.loc[labels.split.eq(split),"label"]
    pairs = y.to_frame("label").join(scores.rename(name), how="left")
    daily = daily_metrics(pairs, [name], min_assets)
    daily["split"] = split
    aggregate = summarize(daily, split).rename(columns={"factor":"model"})
    observed = pairs.dropna()
    error = observed[name]-observed.label
    centered = observed.label-observed.label.mean()
    sst = float((centered**2).sum())
    aggregate["n_observations"] = len(observed)
    aggregate["rmse"] = float(np.sqrt((error**2).mean()))
    aggregate["mae"] = float(error.abs().mean())
    aggregate["r2"] = 1-float((error**2).sum())/sst if sst > 0 else np.nan
    return daily.rename(columns={"factor":"model"}), aggregate


def run_models(study, output, names=DEFAULT_MODELS, seed=42, threads=1, min_assets=5, overrides=None):
    """Fit on train, allow native boosting early stop on valid, report held-out test."""
    output = Path(output).resolve()
    if output.exists():
        raise FileExistsError(f"Refusing to overwrite model run: {output}")
    names = tuple(names)
    if not names or len(set(names)) != len(names) or set(names)-set(DEFAULT_MODELS):
        raise ValueError("Model names must be unique members of the model catalog")
    if type(threads) is not int or threads < 1 or type(seed) is not int or not 0 <= seed < 2**32 or type(min_assets) is not int or min_assets < 3:
        raise ValueError("Invalid seed, thread count or minimum assets")
    overrides = overrides or {}
    if set(overrides)-set(names):
        raise ValueError("Overrides reference an unrequested model")
    factors, labels, segments, upstream, manifest_checksum = load_study(study)
    fit_data, infer_data, transform = prepare_data(factors, labels, segments)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".model-run-",dir=output.parent) as temp:
        root = Path(temp)
        models_dir = root/"models"
        models_dir.mkdir()
        all_scores, daily_rows, metrics, importances, model_parameters, durations, curves = {}, [], [], [], {}, {}, {}
        boosting_rounds = {}
        for index, name in enumerate(names, 1):
            print(f"[model] {index}/{len(names)} Training and evaluating {name}", file=sys.stderr, flush=True)
            model, params = make_model(name, seed, threads, overrides.get(name))
            model_parameters[name] = params
            started = time.perf_counter()
            if name == "lightgbm":
                # Recorder files contain no external network URI; the scratch recorder is discarded.
                with tempfile.TemporaryDirectory(prefix="qlib-fit-") as qlib_dir:
                    with _local_qlib_recorder(qlib_dir):
                        history = {}
                        model.fit(fit_data, evals_result=history, verbose_eval=0)
                    curves[name] = history
                boosting_rounds[name] = int(model.model.best_iteration or model.model.current_iteration())
            elif name == "xgboost":
                history = {}
                model.fit(fit_data, num_boost_round=params["num_boost_round"],
                          early_stopping_rounds=params["early_stopping_rounds"], verbose_eval=False,
                          evals_result=history)
                curves[name] = history
                boosting_rounds[name] = int(model.model.best_iteration)+1
            else:
                model.fit(fit_data)
            durations[name] = time.perf_counter()-started
            split_scores = []
            for split in SPLITS:
                scores = model.predict(infer_data, segment=split)
                expected_index = infer_data.prepare(split, col_set="feature").index
                if not isinstance(scores,pd.Series) or not scores.index.equals(expected_index) or not np.isfinite(scores).all():
                    raise ValueError(f"{name}: invalid prediction index or nonfinite scores for {split}")
                split_scores.append(scores.rename(name))
                daily, aggregate = _evaluate_model(name, scores, labels, split, min_assets)
                daily_rows.append(daily)
                metrics.append(aggregate)
            all_scores[name] = pd.concat(split_scores).sort_index()
            importance = feature_importance(model, list(transform.columns))
            if importance is not None:
                importances.append(importance.assign(model=name))
            # Loading joblib artifacts is safe only when generated by a trusted local run.
            joblib.dump(model,models_dir/f"{name}.joblib",compress=3)
        scores = pd.DataFrame(all_scores).sort_index()
        scores.to_parquet(root/"predictions.parquet")
        mask = scores.index.get_level_values("datetime").to_series(index=scores.index).between(
            pd.Timestamp(segments["test"][0]),pd.Timestamp(segments["test"][1]))
        scores.loc[mask].to_parquet(root/"test_predictions.parquet")
        pd.concat(daily_rows,ignore_index=True).to_parquet(root/"daily_model_metrics.parquet",index=False)
        summary = pd.concat(metrics,ignore_index=True)
        family = {spec.name:spec.family for spec in MODEL_SPECS}
        summary["family"] = summary.model.map(family)
        summary.to_csv(root/"model_metrics.csv",index=False)
        report = summary.pivot(index="model",columns="split",values=["ic","rank_ic","icir","rank_icir","rmse","mae","r2","coverage"])
        report.columns = [f"{segment}_{metric}" for metric,segment in report.columns]
        # Validation ranking is exploratory; no automatic selection or test-based model selection.
        report.sort_values("valid_rank_ic",ascending=False,kind="stable").to_csv(root/"model_comparison.csv")
        if importances:
            pd.concat(importances,ignore_index=True).to_csv(root/"feature_importance.csv",index=False)
        (root/"preprocessing.json").write_text(json.dumps(asdict(transform),indent=2),encoding="utf-8")
        (root/"learning_curves.json").write_text(json.dumps(curves,indent=2),encoding="utf-8")
        identity = {"upstream_run_id":upstream["run_id"],"upstream_manifest_sha256":manifest_checksum,
                    "data_version":upstream["config"]["data_version"],"segments":segments,
                    "label_expression":upstream["label_expression"],"label_offset":upstream["label_offset"],
                    "model_parameters":model_parameters,"model_registry":[asdict(spec) for spec in MODEL_SPECS if spec.name in names],"seed":seed,"threads":threads,"min_assets":min_assets,
                    "source_hashes":{p.name:sha256_file(p) for p in Path(__file__).parent.glob("*.py")},
                    "dependencies":{pkg:version(pkg) for pkg in ("quant-factor","pyqlib","numpy","pandas","scikit-learn","lightgbm","joblib","pyarrow","mlflow")}}
        if "xgboost" in names:
            import xgboost
            identity["dependencies"]["xgboost"] = xgboost.__version__
        run_id = hashlib.sha256(json.dumps(identity,sort_keys=True).encode()).hexdigest()
        checksums = {str(p.relative_to(root)):sha256_file(p) for p in root.rglob("*") if p.is_file()}
        manifest = {**identity,"schema_version":1,"artifact_type":"multifactor_model_run","run_id":run_id,
                    "created_at":datetime.now(timezone.utc).isoformat(),"training_split":"train","early_stop_split":"valid",
                    "test_used_in_fit":False,"preprocessing_fit_split":"train","durations_seconds":durations,
                    "boosting_rounds":boosting_rounds,"model_count":len(names),"feature_count":len(transform.columns),"prediction_rows":len(scores),
                    "checksums":checksums,"warning":"Research only; no investment performance claims."}
        (root/"manifest.json").write_text(json.dumps(manifest,indent=2),encoding="utf-8")
        os.rename(root,output)
    return manifest
