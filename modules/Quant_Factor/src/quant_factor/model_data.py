"""Checked single-factor artifact contract and train-only transformations."""
from dataclasses import dataclass
from pathlib import Path
import hashlib
import json

import numpy as np
import pandas as pd

SPLITS = ("train", "valid", "test")


def sha256_file(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024*1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def split_mask(index, segment):
    dates = index.get_level_values("datetime")
    return (dates >= pd.Timestamp(segment[0])) & (dates <= pd.Timestamp(segment[1]))


def _validate_index(df, name):
    if not isinstance(df.index, pd.MultiIndex) or df.index.names != ["datetime", "instrument"]:
        raise ValueError(f"{name}: expected (datetime, instrument) MultiIndex")
    if df.index.has_duplicates or not pd.api.types.is_datetime64_any_dtype(df.index.get_level_values("datetime")):
        raise ValueError(f"{name}: duplicate or invalid timestamps")


def load_study(study):
    """Verify the upstream manifest and selected-factor data before using labels."""
    study = Path(study).resolve()
    manifest_path = study / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("schema_version") != 1 or manifest.get("selection_split") != "train":
        raise ValueError("Expected a train-selected Quant_Factor v1 study")
    for name in ("factors.parquet", "labels_research_only.parquet", "selected.csv"):
        if sha256_file(study/name) != manifest["checksums"].get(name):
            raise ValueError(f"Upstream checksum mismatch: {name}")
    factors = pd.read_parquet(study/"factors.parquet").sort_index()
    labels = pd.read_parquet(study/"labels_research_only.parquet").sort_index()
    selected = pd.read_csv(study/"selected.csv")
    if selected.empty or not len(factors.columns):
        raise ValueError("No train-selected factors; inspect the single-factor study first")
    if not factors.columns.is_unique or list(factors.columns) != selected.factor.tolist():
        raise ValueError("Factor matrix differs from frozen upstream selection")
    if "label" in factors.columns or list(labels.columns) != ["label","split"]:
        raise ValueError("Unexpected feature/label contract")
    _validate_index(factors, "factors")
    _validate_index(labels, "labels")
    if not labels.index.isin(factors.index).all():
        raise ValueError("Missing feature observations for upstream labels")
    segments = manifest["config"]["segments"]
    if set(segments) != set(SPLITS):
        raise ValueError("Missing chronological segments")
    prev = None
    for split in SPLITS:
        start, end = map(pd.Timestamp, segments[split])
        if start > end or (prev is not None and start <= prev):
            raise ValueError("Overlapping or unordered segments")
        prev = end
        rows = labels.loc[labels.split == split]
        if rows.empty or not split_mask(rows.index, segments[split]).all():
            raise ValueError(f"Invalid labels for {split}")
    if not labels.split.isin(SPLITS).all():
        raise ValueError("Unknown label segment")
    numeric = factors.apply(pd.to_numeric, errors="raise").replace([np.inf,-np.inf], np.nan)
    labels["label"] = pd.to_numeric(labels.label, errors="raise").replace([np.inf,-np.inf], np.nan)
    return numeric, labels, segments, manifest, sha256_file(manifest_path)


@dataclass(frozen=True)
class TrainTransform:
    columns: tuple[str, ...]
    medians: dict[str, float]
    means: dict[str, float]
    scales: dict[str, float]
    dropped: tuple[str, ...]

    @classmethod
    def fit(cls, train):
        medians = train.median()
        filled = train.fillna(medians)
        means, scales = filled.mean(), filled.std(ddof=0)
        cols = [c for c in train if np.isfinite(medians[c]) and np.isfinite(scales[c]) and scales[c] > 1e-12]
        if not cols:
            raise ValueError("All training factors are missing or constant")
        return cls(tuple(cols), medians[cols].to_dict(), means[cols].to_dict(),
                   scales[cols].to_dict(), tuple(c for c in train if c not in cols))

    def apply(self, features):
        usable = features.loc[:,list(self.columns)]
        # A row with no observed selected feature must not become a synthetic score.
        observed = usable.notna().any(axis=1)
        filled = usable.loc[observed].fillna(pd.Series(self.medians))
        return (filled - pd.Series(self.means)) / pd.Series(self.scales)


def make_qdataset(features, segments, labels=None):
    """Use public Qlib DataHandlerLP + DatasetH on prepared Pandas data."""
    from qlib.data.dataset import DatasetH
    from qlib.data.dataset.handler import DataHandlerLP

    blocks = {"feature": features}
    if labels is not None:
        blocks["label"] = labels.to_frame("label")
    frame = pd.concat(blocks, axis=1).sort_index()
    return DatasetH(DataHandlerLP.from_df(frame), segments=segments)


def prepare_data(factors, labels, segments):
    """Keep holdout out of the fitting dataset, even from its feature rows."""
    train_labels = labels.loc[labels.split.eq("train"),"label"].dropna()
    train = factors.loc[train_labels.index]
    train = train.loc[train.notna().any(axis=1)]
    if len(train) < 3:
        raise ValueError("Insufficient labeled training observations")
    transform = TrainTransform.fit(train)
    transformed = transform.apply(factors)
    fit_labels = labels.loc[labels.split.isin(("train","valid")), "label"].dropna()
    fit_features = transformed.loc[transformed.index.intersection(fit_labels.index)]
    fit_labels = fit_labels.reindex(fit_features.index)
    for split in ("train", "valid"):
        if split_mask(fit_features.index, segments[split]).sum() < 3:
            raise ValueError(f"Insufficient labeled {split} observations")
    fit_dataset = make_qdataset(fit_features, {k: segments[k] for k in ("train","valid")},fit_labels)
    inference_parts = [transformed.loc[split_mask(transformed.index, segments[k])] for k in SPLITS]
    if any(part.empty for part in inference_parts):
        raise ValueError("A prediction split has no usable features")
    inference = pd.concat(inference_parts).sort_index()
    inference_dataset = make_qdataset(inference, segments)
    return fit_dataset, inference_dataset, transform
