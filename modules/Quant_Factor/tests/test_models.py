import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from quant_factor.model_data import SPLITS, TrainTransform, load_study, prepare_data, sha256_file
from quant_factor.model_pipeline import run_models
from quant_factor.models import DEFAULT_MODELS, make_model


def synthetic_study(path: Path, change_test_labels=False):
    """Controlled synthetic study; no market data and no performance claims."""
    path.mkdir()
    dates = pd.bdate_range("2024-01-01", periods=36)
    index = pd.MultiIndex.from_product([dates,[f"SH60000{i}" for i in range(10)]],
                                       names=["datetime","instrument"])
    rng = np.random.default_rng(319)
    matrix = pd.DataFrame(rng.normal(size=(len(index),3)),index=index,columns=["MOM","VOL","REV"])
    labels = (.004*matrix.MOM - .003*matrix.VOL + .001*matrix.REV**2
              + rng.normal(scale=.004,size=len(index))).rename("label")
    segments = {}
    pieces = []
    for k,split in enumerate(SPLITS):
        start,end = dates[k*12],dates[k*12+11]
        segments[split] = [str(start.date()),str(end.date())]
        # Match the upstream t+2 label purge; preserve inference dates at the tail.
        piece = labels.loc[(index.get_level_values("datetime")>=start)&
                           (index.get_level_values("datetime")<=dates[k*12+9])].to_frame()
        if split == "test" and change_test_labels:
            piece["label"] *= -21
        pieces.append(piece.assign(split=split))
    # An outlier only in held-out test should not affect train transformation.
    matrix.loc[dates[-1],"MOM"] = 1e6
    matrix.loc[(dates[0],"SH600000"),"MOM"] = np.nan
    matrix.loc[(dates[-1],"SH600000"),:] = np.nan
    matrix.to_parquet(path/"factors.parquet")
    pd.concat(pieces).to_parquet(path/"labels_research_only.parquet")
    pd.DataFrame({"factor":matrix.columns,"direction":1}).to_csv(path/"selected.csv",index=False)
    manifest = {"schema_version":1,"selection_split":"train","run_id":"synthetic",
                "label_expression":"Ref($close,-2)/Ref($close,-1)-1","label_offset":2,
                "config":{"segments":segments,"data_version":"synthetic-v1"},
                "checksums":{p.name:sha256_file(p) for p in path.iterdir()}}
    (path/"manifest.json").write_text(json.dumps(manifest))
    return dates


def test_transform_train_only():
    frame = pd.DataFrame({"a":[1.,2.,3.],"constant":[5.,5.,5.],"missing":[np.nan]*3})
    transf = TrainTransform.fit(frame)
    assert transf.columns == ("a",)
    assert transf.medians["a"] == 2.
    assert set(transf.dropped)=={"constant","missing"}
    # Missing whole row isn't fabricated; held-out outlier can't refit medians or scale.
    result = transf.apply(pd.DataFrame({"a":[1000000.,np.nan],"constant":[5.,5.],"missing":[np.nan]*2}))
    assert len(result)==1 and result.a.iloc[0]>1000
    assert transf.means["a"]==2.


def test_verified_input_and_fit_dataset_has_no_test(tmp_path):
    study=tmp_path/"study"
    synthetic_study(study)
    factors,labels,segments,_,_=load_study(study)
    fit_data,infer_data,transform=prepare_data(factors,labels,segments)
    assert set(fit_data.segments)=={"train","valid"}
    assert set(infer_data.segments)==set(SPLITS)
    assert transform.means["MOM"] < 10
    train=fit_data.prepare("train",col_set=["feature","label"])
    assert train.index.get_level_values("datetime").max()<=pd.Timestamp(segments["train"][1])
    assert "label" not in infer_data.prepare("test",col_set="feature")
    assert np.isfinite(train["feature"]).all().all()
    with (study/"selected.csv").open("a") as handle:
        handle.write("tampered\n")
    with pytest.raises(ValueError,match="checksum"):
        load_study(study)


def test_model_registry_rejects_overrides():
    with pytest.raises(ValueError):
        make_model("unknown")
    with pytest.raises(ValueError,match="Unsupported"):
        make_model("ridge",overrides={"include_valid":True})
    with pytest.raises(ValueError,match="Unsupported"):
        make_model("random_forest",overrides={"random_state":1})


def test_all_models_pipeline_and_holdout_scores(tmp_path):
    study=tmp_path/"study"
    dates=synthetic_study(study)
    run=tmp_path/"models"
    result=run_models(study,run,threads=1,overrides={
        "random_forest":{"n_estimators":8,"min_samples_leaf":3},
        "lightgbm":{"num_boost_round":12,"early_stopping_rounds":3,"min_data_in_leaf":3},
        "xgboost":{"num_boost_round":12,"early_stopping_rounds":3}})
    assert result["model_count"]==len(DEFAULT_MODELS)==8
    assert result["test_used_in_fit"] is False
    metrics=pd.read_csv(run/"model_metrics.csv")
    assert len(metrics)==len(DEFAULT_MODELS)*3
    assert (metrics.n_observations>0).all()
    scores=pd.read_parquet(run/"test_predictions.parquet")
    assert list(scores.columns)==list(DEFAULT_MODELS)
    assert scores.index.get_level_values("datetime").max()==dates[-1]
    assert (dates[-1],"SH600000") not in scores.index
    assert np.isfinite(scores).all().all()
    assert len(list((run/"models").glob("*.joblib")))==8
    import joblib
    factors,labels,segments,_,_=load_study(study)
    _,inference,_=prepare_data(factors,labels,segments)
    for name in DEFAULT_MODELS:
        model=joblib.load(run/"models"/f"{name}.joblib")
        restored=model.predict(inference,segment="test")
        np.testing.assert_allclose(restored.to_numpy(),scores[name].to_numpy(),rtol=1e-12,atol=1e-12)
    assert 0 < result["boosting_rounds"]["xgboost"] <= 12
    assert 0 < result["boosting_rounds"]["lightgbm"] <= 12
    assert all(sha256_file(run/n)==digest for n,digest in result["checksums"].items())
    assert "lightgbm" in json.loads((run/"learning_curves.json").read_text())
    assert "xgboost" in json.loads((run/"learning_curves.json").read_text())
    with pytest.raises(FileExistsError):
        run_models(study, run)


def test_test_labels_cannot_change_predictions(tmp_path):
    a,b=tmp_path/"a",tmp_path/"b"
    synthetic_study(a)
    synthetic_study(b,change_test_labels=True)
    # Same factors and train/valid labels; arbitrarily different test labels.
    x,y=tmp_path/"x",tmp_path/"y"
    names=("ridge","random_forest","xgboost")
    override={"random_forest":{"n_estimators":8},"xgboost":{"num_boost_round":12,"early_stopping_rounds":3}}
    run_models(a,x,names=names,overrides=override)
    run_models(b,y,names=names,overrides=override)
    left=pd.read_parquet(x/"test_predictions.parquet")
    right=pd.read_parquet(y/"test_predictions.parquet")
    pd.testing.assert_frame_equal(left,right,check_exact=True)
    assert not pd.read_csv(x/"model_metrics.csv").equals(pd.read_csv(y/"model_metrics.csv"))
