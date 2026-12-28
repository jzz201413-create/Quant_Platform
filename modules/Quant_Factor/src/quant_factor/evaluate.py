"""Daily per-factor IC/RankIC and leakage-aware split evaluation."""
import numpy as np
import pandas as pd


def eligible_dates(calendar, start, end, label_offset):
    """Require the complete label interval to end within the same segment."""
    cal = pd.DatetimeIndex(calendar).sort_values().unique()
    if label_offset < 1:
        raise ValueError("Positive label offset required")
    if len(cal) <= label_offset:
        return cal[:0]
    left, right = cal[:-label_offset], cal[label_offset:]
    return left[(left >= pd.Timestamp(start)) & (right <= pd.Timestamp(end))]


def daily_metrics(panel, factor_names, min_assets):
    """Use Qlib's calc_ic on explicitly pairwise-cleaned observations."""
    from qlib.contrib.eva.alpha import calc_ic

    rows = []
    for name in factor_names:
        frame = panel[[name, "label"]].replace([np.inf, -np.inf], np.nan)
        size = frame["label"].notna().groupby(level="datetime").sum()
        valid = frame.dropna()
        n = valid.groupby(level="datetime").size().reindex(size.index, fill_value=0)
        # Qlib/Pandas may return tiny floating point correlations for constant arrays.
        # Their correlations are undefined; explicitly filter zero-variation dates.
        variation = valid.groupby(level="datetime").nunique()
        good = n[n >= min_assets].index.intersection(
            variation[(variation[name] > 1) & (variation["label"] > 1)].index)

        valid = valid.loc[valid.index.get_level_values("datetime").isin(good)]
        if valid.empty:
            ic = ric = pd.Series(dtype=float)
        else:
            ic, ric = calc_ic(valid[name], valid["label"], date_col="datetime", dropna=False)
        daily = pd.DataFrame({"ic": ic.reindex(size.index), "rank_ic": ric.reindex(size.index), "n": n,
                              "eligible_n": size, "feature_n": frame[name].notna().groupby(level="datetime").sum(),
                              "universe_n": frame.groupby(level="datetime").size()})
        daily["factor"] = name
        rows.append(daily.reset_index().rename(columns={"index":"datetime"}))
    return pd.concat(rows, ignore_index=True)


def summarize(daily, split):
    rows = []
    for name, g in daily.groupby("factor", sort=True):
        ic, ric = g.ic.dropna(), g.rank_ic.dropna()
        sd = ric.std(ddof=1)
        ic_sd = ic.std(ddof=1)
        eligible = g.eligible_n.sum()
        rows.append(dict(factor=name, split=split, days=len(g), valid_days=len(ric),
                         ic=ic.mean(), rank_ic=ric.mean(), ic_std=ic_sd, rank_ic_std=sd,
                         icir=ic.mean()/ic_sd if pd.notna(ic_sd) and ic_sd > 0 else np.nan,
                         rank_icir=ric.mean()/sd if pd.notna(sd) and sd > 0 else np.nan,
                         positive_ic_rate=(ic>0).mean() if len(ic) else np.nan,
                         positive_rank_ic_rate=(ric>0).mean() if len(ric) else np.nan,
                         coverage=g.n.sum()/eligible if eligible else np.nan,
                         feature_coverage=g.feature_n.sum()/g.universe_n.sum() if g.universe_n.sum() else np.nan))
    return pd.DataFrame(rows)


def select_factors(summary, train, config):
    """Select by train-only absolute RankIC; screen redundant rank exposures."""
    eligible = summary[(summary.valid_days >= config.min_days) &
                       (summary.coverage >= config.min_coverage) &
                       summary.rank_ic.notna()].copy()
    eligible["score"] = eligible.rank_ic.abs()
    eligible = eligible.sort_values(["score", "factor"], ascending=[False, True])
    if eligible.empty:
        return pd.DataFrame(columns=["factor","direction","train_rank_ic","max_abs_rank_corr"])
    ranks = train[eligible.factor.tolist()].groupby(level="datetime").rank(pct=True)
    correlations = ranks.corr(min_periods=config.min_assets * config.min_days).abs()
    selected = []
    for row in eligible.itertuples():
        overlap = [correlations.loc[row.factor, x["factor"]] for x in selected]
        if overlap and (any(pd.isna(x) for x in overlap) or max(overlap) >= config.max_correlation):
            continue
        selected.append(dict(factor=row.factor, direction=1 if row.rank_ic >= 0 else -1,
                             train_rank_ic=row.rank_ic, max_abs_rank_corr=max(overlap, default=0)))
        if len(selected) == config.top_k:
            break
    return pd.DataFrame(selected)
