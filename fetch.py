#!/usr/bin/env python3
"""Download every indicator in indicators.yaml and add it to data/history.csv.

GitHub Actions runs this once a day (.github/workflows/daily.yml). You can also run
it yourself: `python fetch.py`.

- A new indicator gets its full history (from `start` in indicators.yaml).
- After that, each run re-downloads only the last ~400 days, so recent revisions are
  picked up while older history stays as saved.
- One source failing never stops the others; data/status.json records what happened.
"""
from __future__ import annotations

import datetime as dt
import io
import json
import os
import sys
import time
from pathlib import Path

import pandas as pd
import requests
import yaml

ROOT = Path(__file__).resolve().parent
CONFIG = ROOT / "indicators.yaml"
DATA_DIR = ROOT / "data"
HISTORY = DATA_DIR / "history.csv"
STATUS = DATA_DIR / "status.json"

REFRESH_DAYS = 400
HTTP_HEADERS = {"User-Agent": "daily-tracker/1.0 (+https://github.com)"}
FRED_CSV = "https://fred.stlouisfed.org/graph/fredgraph.csv"
# NY Fed's chart data. Despite the .xlsx name it is served as CSV: one column per
# monthly release; the last column is the newest full history.
GSCPI_CSV = "https://www.newyorkfed.org/medialibrary/research/interactives/data/gscpi/gscpi_interactive_data.xlsx"


def with_retries(fn, *args, tries: int = 3, wait: float = 5.0):
    for attempt in range(1, tries + 1):
        try:
            return fn(*args)
        except Exception:  # noqa: BLE001 - any failure is worth one more try
            if attempt == tries:
                raise
            time.sleep(wait * attempt)


def http_get(url: str, params: dict | None = None) -> str:
    r = requests.get(url, params=params, headers=HTTP_HEADERS, timeout=60)
    r.raise_for_status()
    return r.text


# --- sources ----------------------------------------------------------------

def fetch_fred(ind: dict, start: str) -> pd.Series:
    params = {"id": ind["series"], "cosd": start}
    if ind.get("transform") == "yoy":
        params["transformation"] = "pc1"  # FRED computes % change from a year ago
    text = with_retries(http_get, FRED_CSV, params)
    df = pd.read_csv(io.StringIO(text))
    if df.shape[1] < 2:
        raise ValueError(f"unexpected FRED reply for {ind['series']}")
    values = pd.to_numeric(df.iloc[:, 1], errors="coerce")
    return pd.Series(values.values, index=pd.to_datetime(df.iloc[:, 0])).dropna()


def fetch_gscpi(ind: dict, start: str) -> pd.Series:
    text = with_retries(http_get, GSCPI_CSV)
    df = pd.read_csv(io.StringIO(text), na_values=["#N/A"])
    dates = pd.to_datetime(df.iloc[:, 0], format="%d-%b-%y")
    values = pd.to_numeric(df.iloc[:, -1], errors="coerce")
    s = pd.Series(values.values, index=dates.dt.to_period("M").dt.to_timestamp()).dropna()
    return s[s.index >= pd.Timestamp(start)]


def fetch_yahoo_batch(inds: list[dict], start: str) -> dict[str, pd.Series | Exception]:
    """One request for all Yahoo symbols (gentler on Yahoo's rate limits)."""
    import yfinance as yf

    symbols = sorted({i["symbol"] for i in inds})

    def download():
        df = yf.download(symbols, start=start, interval="1d", auto_adjust=False,
                         progress=False, threads=True)
        if df is None or df.empty:
            raise RuntimeError("Yahoo returned no data (possibly rate-limited)")
        return df

    try:
        df = with_retries(download, tries=3, wait=20)
    except Exception as exc:  # noqa: BLE001
        return {i["id"]: exc for i in inds}

    close = df["Close"]
    if isinstance(close, pd.Series):
        close = close.to_frame(symbols[0])
    out: dict[str, pd.Series | Exception] = {}
    for ind in inds:
        sym = ind["symbol"]
        s = close[sym].dropna() if sym in close.columns else pd.Series(dtype=float)
        out[ind["id"]] = s if not s.empty else ValueError(f"no data for symbol {sym}")
    return out


# --- main -------------------------------------------------------------------

def load_history() -> pd.DataFrame:
    if HISTORY.exists():
        return pd.read_csv(HISTORY, dtype={"date": str, "id": str, "value": float})
    return pd.DataFrame(columns=["date", "id", "value"])


def start_for(ind_id: str, known: set[str], first_start: str) -> str:
    if ind_id in known:
        return (dt.date.today() - dt.timedelta(days=REFRESH_DAYS)).isoformat()
    return first_start


def main() -> int:
    cfg = yaml.safe_load(CONFIG.read_text())
    indicators: list[dict] = cfg["indicators"]
    first_start = str(cfg.get("start", "2016-01-01"))

    ids = [i["id"] for i in indicators]
    if len(ids) != len(set(ids)):
        dupes = sorted({x for x in ids if ids.count(x) > 1})
        print(f"error: duplicate ids in indicators.yaml: {dupes}", file=sys.stderr)
        return 1

    history = load_history()
    known = set(history["id"].unique())
    results: dict[str, pd.Series | Exception] = {}

    yahoo = [i for i in indicators if i["source"] == "yahoo"]
    if yahoo:
        start = min(start_for(i["id"], known, first_start) for i in yahoo)
        results.update(fetch_yahoo_batch(yahoo, start))

    fetchers = {"fred": fetch_fred, "gscpi": fetch_gscpi}
    for ind in indicators:
        if ind["source"] == "yahoo":
            continue
        fn = fetchers.get(ind["source"])
        if fn is None:
            results[ind["id"]] = ValueError(f"unknown source '{ind['source']}'")
            continue
        try:
            results[ind["id"]] = fn(ind, start_for(ind["id"], known, first_start))
        except Exception as exc:  # noqa: BLE001
            results[ind["id"]] = exc

    frames, status = [], {}
    for ind in indicators:
        res = results.get(ind["id"])
        if isinstance(res, pd.Series) and not res.empty:
            frames.append(pd.DataFrame({
                "date": res.index.strftime("%Y-%m-%d"),
                "id": ind["id"],
                "value": res.values.astype(float),
            }))
            status[ind["id"]] = {"ok": True, "last_date": res.index.max().strftime("%Y-%m-%d"),
                                 "rows_fetched": int(res.size)}
            print(f"  ok    {ind['id']:<10} {res.size:>5} rows, latest {res.index.max():%Y-%m-%d}")
        else:
            msg = str(res) if res is not None else "not fetched"
            msg = msg.strip().splitlines()[0][:200] if msg.strip() else type(res).__name__
            status[ind["id"]] = {"ok": False, "error": msg}
            print(f"  FAIL  {ind['id']:<10} {msg}", file=sys.stderr)

    if frames:
        parts = ([history] if not history.empty else []) + frames
        combined = pd.concat(parts, ignore_index=True)
        combined = (combined.drop_duplicates(["date", "id"], keep="last")
                    .sort_values(["id", "date"], kind="stable"))
        DATA_DIR.mkdir(exist_ok=True)
        # 7 significant digits keeps the file stable between runs (small daily diffs).
        tmp = HISTORY.with_suffix(".csv.tmp")
        combined.to_csv(tmp, index=False, float_format="%.7g")
        os.replace(tmp, HISTORY)  # swap in whole, so the dashboard never reads half a file

    STATUS.parent.mkdir(exist_ok=True)
    tmp = STATUS.with_suffix(".json.tmp")
    tmp.write_text(json.dumps({
        "updated_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "indicators": status,
    }, indent=2) + "\n")
    os.replace(tmp, STATUS)

    ok = sum(1 for s in status.values() if s["ok"])
    print(f"{ok}/{len(status)} indicators updated")
    return 0 if ok else 1  # fail the run only if nothing worked


if __name__ == "__main__":
    sys.exit(main())
