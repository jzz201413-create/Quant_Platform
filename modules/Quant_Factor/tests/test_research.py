from pathlib import Path
import json
import numpy as np
import pandas as pd
import pytest
from quant_factor.catalog import build_catalog
from quant_factor.config import RunConfig, load_config
from quant_factor.evaluate import daily_metrics, eligible_dates, summarize, select_factors


def test_catalog():
    catalog = build_catalog()
    assert len(catalog) == 178
    assert len({x.name for x in catalog}) == 178
    assert sum(x.family == "alpha158" for x in catalog) == 158
    assert build_catalog(False, (5,5)) == build_catalog(False, (5,))
    with pytest.raises(ValueError):
        build_catalog(False, (-5,))


def test_calendar_purge():
    cal = pd.bdate_range("2024-01-01", periods=10)
    dates = eligible_dates(cal, cal[1], cal[6], 2)
    assert list(dates) == list(cal[1:5])


def config(tmp_path, **kwargs):
    return RunConfig(tmp_path, "all", {"train":("2024-01-01","2024-01-31"),
        "valid":("2024-02-01","2024-02-29"),"test":("2024-03-01","2024-03-31")},
        "synthetic", min_assets=3, min_days=2, **kwargs)


def test_split_rejects_overlap(tmp_path):
    with pytest.raises(ValueError):
        RunConfig(tmp_path, "all", {"train":("2024-01-01","2024-01-31"),
        "valid":("2024-01-31","2024-02-29"),"test":("2024-03-01","2024-03-31")},"synthetic")


def test_ic_pairwise_and_selection(tmp_path):
    idx = pd.MultiIndex.from_product([pd.bdate_range("2024-01-01",periods=4), list("ABCDE")],
                                    names=["datetime","instrument"])
    x = np.tile(np.arange(5.),4)
    panel = pd.DataFrame({"a":x, "duplicate":2*x, "opposite":-x, "constant":1., "label":x},index=idx)
    panel.iloc[0,0] = np.nan
    daily = daily_metrics(panel, ["a","duplicate","opposite","constant"],3)
    assert (daily[daily.factor=="a"].rank_ic - 1).abs().max()<1e-12
    assert daily[daily.factor=="a"].n.tolist()==[4,5,5,5]
    assert daily[daily.factor=="constant"].ic.isna().all()
    assert (daily[daily.factor=="opposite"].rank_ic + 1).abs().max()<1e-12
    summary = summarize(daily,"train")
    selected=select_factors(summary,panel,config(tmp_path))
    assert list(selected.factor)==["a"]
    assert selected.direction.iloc[0]==1
    assert (summary.loc[summary.factor=="a","coverage"].iloc[0] == .95)


def test_quant_data_config(tmp_path):
    exported = {"qlib_init":{"provider_uri":"provider","region":"cn"},
                "dataset":{"segments":{"train":["2020-01-01","2020-02-01"],
                "valid":["2020-02-02","2020-03-01"],"test":["2020-03-02","2020-04-01"]},
                "instruments":["600000","000001","430001","SH600001"]}}
    (tmp_path/"export.json").write_text(json.dumps(exported))
    (tmp_path/"config.json").write_text(json.dumps({"quant_data_config":"export.json","data_version":"abc"}))
    cfg=load_config(tmp_path/"config.json")
    assert cfg.provider_uri==tmp_path/"provider"
    assert cfg.instruments==["SH600000","SZ000001","BJ430001","SH600001"]
    assert cfg.label_expression=="Ref($close,-2)/Ref($close,-1)-1"


def make_provider(path: Path):
    """Generate synthetic deterministic OHLCV in Qlib's local binary layout."""
    dates = pd.bdate_range("2023-01-02",periods=140)
    (path/"calendars").mkdir(parents=True)
    (path/"instruments").mkdir()
    (path/"calendars/day.txt").write_text("\n".join(d.strftime("%Y-%m-%d") for d in dates)+"\n")
    lines = []
    rng = np.random.default_rng(389)
    for k in range(12):
        ticker = f"SH{600000+k}"
        lines.append(f"{ticker}\t{dates[0]:%Y-%m-%d}\t{dates[-1]:%Y-%m-%d}")
        directory = path/"features"/ticker.lower()
        directory.mkdir(parents=True)
        close = (10+k)*np.exp(np.cumsum(rng.normal(.0003,.02,len(dates))))
        o = close * (1+rng.normal(0,.003,len(dates)))
        fields= {"close":close,"open":o,"high":np.maximum(o,close)*1.01,
                 "low":np.minimum(o,close)*.99,"volume":rng.integers(100,10000,len(dates)),
                 "vwap":(o+close)/2,"factor":np.ones(len(dates))}
        for name,values in fields.items():
            np.r_[0,values].astype("<f4").tofile(directory/f"{name}.day.bin")
    (path/"instruments/all.txt").write_text("\n".join(lines)+"\n")
    return dates


def test_real_qlib_pipeline(tmp_path):
    from quant_factor.pipeline import run
    from quant_factor.provider import load_panel
    dates = make_provider(tmp_path/"provider")
    segments = {k:(str(dates[a].date()),str(dates[b].date())) for k,a,b in
                [("train",0,79),("valid",80,109),("test",110,139)]}
    # Quant_Data does not currently export VWAP: prove unsupported Alpha158 field is excluded.
    for path in (tmp_path/"provider"/"features").glob("*/vwap.day.bin"):
        path.unlink()
    cfg=RunConfig(tmp_path/"provider","all",segments,"synthetic-389",
                   min_assets=5,min_days=10,top_k=5,windows=(5,),alpha158=True)
    result=run(cfg,tmp_path/"run")
    assert result["requested_candidate_count"]==163
    assert result["candidate_count"]==162
    assert result["excluded_factors"]=={"VWAP0":["vwap"]}
    assert 0 < result["selected_count"] <= 5
    root=tmp_path/"run"
    factors=pd.read_parquet(root/"factors.parquet")
    labels=pd.read_parquet(root/"labels_research_only.parquet")
    assert "label" not in factors.columns and "label" in labels.columns
    assert factors.index.names==["datetime","instrument"]
    for split,(start,end) in segments.items():
        observed=labels.loc[labels.split==split].index.get_level_values("datetime").unique()
        assert observed.max() <= eligible_dates(dates,start,end,2).max()
    assert set(result["checksums"])=={p.name for p in root.iterdir() if p.name!="manifest.json"}
    with pytest.raises(FileExistsError):
        run(cfg,root)
