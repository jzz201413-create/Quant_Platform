import json
from pathlib import Path
import subprocess
import sys

import numpy as np
import pandas as pd
import pytest

from quant_factor.catalog import build_catalog
from quant_factor.config import RunConfig
from quant_factor.fundamentals import extract,make_events
from quant_factor.provider import resolve_catalog,load_panel
from quant_factor.pipeline import run
from quant_factor._vendor.financetoolkit import profitability_model


def test_statement_dates_and_quarantine(tmp_path):
    raw=tmp_path/"raw";raw.mkdir()
    base={"SECURITY_CODE":"600519","REPORT_DATE":"2023-03-31","NOTICE_DATE":"2023-04-15",
          "UPDATE_DATE":"2023-05-02","CURRENCY":"CNY","TOTAL_ASSETS":50,"TOTAL_LIABILITIES":20}
    doc={"symbol":"SH600519","table":"balance","retrieved_at":"2024-01-01T00:00:00+00:00",
         "rows":[base,{**base,"REPORT_DATE":"2023-06-30","UPDATE_DATE":None}]}
    (raw/"balance.json").write_text(json.dumps(doc))
    frame,rejected,duplicates=extract(tmp_path)
    assert len(frame)==1 and duplicates==0
    assert frame.available_date.iloc[0]==pd.Timestamp("2023-05-03")
    assert rejected[0]["reason"]=="missing_notice_or_update"
    factors=make_events(frame)
    ratio=factors.loc[factors.field.eq("fund_debt_assets")].iloc[0]
    assert ratio.value==.4 and ratio.date=="2023-05-03"


def test_ttm_ratio_uses_latest_input_availability():
    rows=[]
    def row(statement,period,date,**values):
        rows.append(dict(instrument="SH600519",statement=statement,report_period=pd.Timestamp(period),
                         available_date=pd.Timestamp(date),**values))
    row("balance","2022-03-31","2022-05-03",assets=100,parent_equity=40,equity=50)
    row("balance","2023-03-31","2023-04-30",assets=140,parent_equity=60,equity=70)
    row("income","2022-03-31","2022-05-01",revenue=20,cogs=10,net_profit=5,parent_profit=4)
    row("income","2022-12-31","2023-06-01",revenue=100,cogs=55,net_profit=22,parent_profit=20)
    row("income","2023-03-31","2023-05-01",revenue=30,cogs=15,net_profit=8,parent_profit=6)
    frame=pd.DataFrame(rows)
    events=make_events(frame)
    quarter=events[events.period==202301].set_index("field")
    # TTM parent profit 6 + 20 - 4; average parent equity (40+60)/2.
    assert quarter.loc["fund_roe_ttm_avg","value"]==pytest.approx(
        profitability_model.get_return_on_equity(22,50))
    assert quarter.loc["fund_roe_ttm_avg","date"]=="2023-06-01"
    assert quarter.loc["fund_gross_margin_ttm","value"]==pytest.approx(
        profitability_model.get_gross_margin(110,60))
    assert quarter.loc["fund_gross_margin_ttm","date"]=="2023-06-01"
    assert quarter.loc["fund_revenue_yoy","date"]=="2023-05-01"


def test_native_qlib_pit_combined_catalog(tmp_path):
    from test_research import make_provider
    provider=tmp_path/"provider";dates=make_provider(provider)
    csvs=tmp_path/"pit";csvs.mkdir()
    symbols=[f"SH{600000+i}" for i in range(12)]
    for j,symbol in enumerate(symbols):
        pd.DataFrame({"date":[dates[5].strftime("%Y-%m-%d"),dates[8].strftime("%Y-%m-%d"),
                                    dates[70].strftime("%Y-%m-%d")],
                      "period":[202204,202204,202301],"field":"fund_roe",
                      "value":[j+1,j+1.5,j+2]}).to_csv(csvs/f"{symbol}.csv",index=False)
    converter=Path(__file__).resolve().parents[1]/"scripts/fundamentals/upstream/dump_pit.py"
    subprocess.run([sys.executable,str(converter),"dump",f"--csv_path={csvs}",f"--qlib_dir={provider}",
                    "--max_workers=1","--interval=quarterly","--overwrite=True"],check=True,capture_output=True)
    flags=("fund_roe_q","fund_unavailable_q")
    cfg=RunConfig(provider,"all",{"train":(str(dates[0].date()),str(dates[79].date())),
      "valid":(str(dates[80].date()),str(dates[109].date())),"test":(str(dates[110].date()),str(dates[139].date()))},
      "synthetic",alpha158=False,windows=(5,),fundamental_fields=flags,min_assets=5,min_days=10)
    requested=build_catalog(False,(5,),flags)
    active,excluded=resolve_catalog(provider,requested)
    assert excluded=={"PIT_FUND_UNAVAILABLE_Q":["PIT:fund_unavailable_q"]}
    panel,_=load_panel(cfg,active)
    feature=panel.xs(symbols[0],level="instrument")["PIT_FUND_ROE_Q"]
    assert pd.isna(feature.loc[dates[4]])
    assert feature.loc[dates[5]]==1
    assert feature.loc[dates[7]]==1
    assert feature.loc[dates[8]]==1.5
    assert feature.loc[dates[70]]==2
    result=run(cfg,tmp_path/"study")
    assert result["candidate_count"]==6 and result["fundamental_candidate_count"]==1
    assert "PIT_FUND_ROE_Q" in pd.read_csv(tmp_path/"study"/"summary.csv").factor.tolist()
    with pytest.raises(ValueError):
        build_catalog(False,(),("bad field",))
