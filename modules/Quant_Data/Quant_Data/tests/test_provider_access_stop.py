"""Synthetic access-denial regressions; no external network."""
from datetime import date

import sys
import pytest
import requests

import collector
from providers.exceptions import ProviderAccessDeniedError
from source_management.models import SourceRuntimePolicy
from source_management.runtime import apply_runtime_policy
from execution.recovery import RetryPolicy


def refusal(status):
    response = requests.Response()
    response.status_code = status
    return requests.HTTPError(f"status {status}", response=response)


@pytest.mark.parametrize("status", [401, 403, 429])
def test_managed_stops_access_denial(monkeypatch, status):
    calls = []
    class Fake:
        def fetch(self):
            calls.append(1)
            raise refusal(status)
    monkeypatch.setattr("source_management.runtime.time.sleep", lambda _: None)
    f = apply_runtime_policy(Fake(), SourceRuntimePolicy(max_retries=3, retry_backoff_seconds=0), source_id="test")
    with pytest.raises(ProviderAccessDeniedError):
        f.fetch()
    assert len(calls) == 1


@pytest.mark.parametrize("status", [401, 403, 429])
def test_legacy_retry_stops_access_denial(monkeypatch, status):
    calls = []
    def fetch(*args):
        calls.append(args)
        raise refusal(status)
    monkeypatch.setattr(collector, "fetch_stock_daily", fetch)
    monkeypatch.setattr(collector.config, "MAX_RETRIES", 3)
    monkeypatch.setattr(collector.time, "sleep", lambda _: None)
    with pytest.raises(ProviderAccessDeniedError):
        collector.fetch_with_retry("000001", "20200101", "20200102", "raw")
    assert len(calls) == 1


def test_dashboard_batch_does_not_advance_after_access_denial(monkeypatch):
    calls = []
    def one(stock, *args, **kwargs):
        calls.append(stock["symbol"])
        raise refusal(429)
    monkeypatch.setattr(collector, "collect_one_stock", one)
    monkeypatch.setattr(collector, "load_stock_metadata", lambda: {})
    monkeypatch.setattr(collector.config, "ensure_project_directories", lambda: None)
    monkeypatch.setattr(collector.config, "get_adjustment_paths", lambda _: (None, None, None))
    monkeypatch.setattr(collector, "write_csv_log", lambda *a: None)
    monkeypatch.setattr(collector, "write_ingestion_log", lambda *a: None)
    with pytest.raises(ProviderAccessDeniedError):
        collector.collect_stocks([{"symbol":"000001"},{"symbol":"000002"}],date(2020,1,1),date(2020,1,2),"raw")
    assert calls == ["000001"]


def test_stage_retry_never_retries_access_denial():
    assert not RetryPolicy(max_retries=3).allows(refusal(429), 1)


def test_transient_transport_still_retries(monkeypatch):
    calls=[]
    def fetch(*args):
        calls.append(args)
        if len(calls)<2: raise OSError("temporary")
        return "ok"
    monkeypatch.setattr(collector, "fetch_stock_daily", fetch)
    monkeypatch.setattr(collector.config, "MAX_RETRIES", 2)
    monkeypatch.setattr(collector.time, "sleep", lambda _: None)
    assert collector.fetch_with_retry("000001","20200101","20200102","raw") == "ok"
    assert len(calls)==2


def test_wrapped_and_explicit_denial_not_message_matching():
    from providers.exceptions import ProviderAccessDeniedError, access_denied_status
    try:
        try:
            raise refusal(429)
        except requests.HTTPError as exc:
            raise RuntimeError("wrapped") from exc
    except RuntimeError as exc:
        assert access_denied_status(exc) == 429
    assert access_denied_status(ProviderAccessDeniedError(403)) == 403
    assert access_denied_status(OSError("text 429 only")) is None
    assert access_denied_status(refusal(503)) is None


def test_managed_inside_collector_only_one_vendor_call(monkeypatch):
    calls=[]
    class Fake:
        def fetch_daily(self, **kwargs):
            calls.append(kwargs)
            raise refusal(429)
    f=apply_runtime_policy(Fake(),SourceRuntimePolicy(max_retries=3,retry_backoff_seconds=0),source_id="test")
    monkeypatch.setattr(collector,"_market_provider",f)
    monkeypatch.setattr(collector.config,"get_adjustment_paths",lambda _: (None,None,None))
    monkeypatch.setattr(collector.config,"MAX_RETRIES",3)
    monkeypatch.setattr(collector.time,"sleep",lambda _: None)
    from providers.exceptions import ProviderAccessDeniedError
    with pytest.raises(ProviderAccessDeniedError):
        collector.fetch_with_retry("000001","20200101","20200102","raw")
    assert len(calls)==1

def test_cli_stops_batch_after_denial(monkeypatch):
    calls=[]
    def one(stock,*args,**kwargs):
        calls.append(stock["symbol"])
        raise refusal(403)
    monkeypatch.setattr(sys,"argv",["collector.py","--limit","0","--delay","0"])
    monkeypatch.setattr("builtins.input",lambda _: "1")
    monkeypatch.setattr(collector.universe,"select_universe_interactive",lambda: [{"symbol":"000001"},{"symbol":"000002"}])
    monkeypatch.setattr(collector,"load_stock_metadata",lambda: {})
    monkeypatch.setattr(collector,"get_research_dates",lambda: (date(2020,1,1),date(2020,1,2)))
    monkeypatch.setattr(collector.config,"ensure_project_directories",lambda: None)
    monkeypatch.setattr(collector.config,"get_adjustment_paths",lambda _: (None,None,None))
    monkeypatch.setattr(collector,"collect_one_stock",one)
    monkeypatch.setattr(collector,"write_csv_log",lambda *a: None)
    monkeypatch.setattr(collector,"write_ingestion_log",lambda *a: None)
    from providers.exceptions import ProviderAccessDeniedError
    with pytest.raises(ProviderAccessDeniedError):
        collector.main()
    assert calls==["000001"]
