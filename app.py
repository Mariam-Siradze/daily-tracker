"""Daily tracker dashboard. Run locally with: streamlit run app.py

- Long-range history comes from data/history.csv, saved once a day by fetch.py.
- Live prices for Yahoo symbols (stocks, commodities, currencies, crypto) are fetched
  here every 5 minutes. They power the 1H / 1D / 1W ranges and keep every tile current.
"""
from __future__ import annotations

import datetime as dt
import json
import time
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
import yaml

ROOT = Path(__file__).resolve().parent
CONFIG = ROOT / "indicators.yaml"
HISTORY = ROOT / "data" / "history.csv"
STATUS = ROOT / "data" / "status.json"

st.set_page_config(page_title="Daily tracker", page_icon="📈", layout="wide")

# Chart colors: a colorblind-checked categorical order, stepped separately for light and dark.
PALETTE = {
    "light": ["#257de0", "#f47230", "#00b894", "#f2a600"],
    "dark": ["#338ced", "#e76624", "#00a888", "#d28e05"],
}
CHROME = {
    "light": {"grid": "#e7e7e7", "axis": "#c2c2c2", "surface": "#ffffff"},
    "dark": {"grid": "#303030", "axis": "#474747", "surface": "#0e1117"},
}
INTRADAY = {"1H": pd.Timedelta(hours=1), "1D": pd.Timedelta(days=1), "1W": pd.Timedelta(days=7)}
DAILY = {"1M": 30, "3M": 91, "6M": 182, "YTD": "ytd", "1Y": 365, "5Y": 1826, "Max": None}
RANGE_KEYS = [*INTRADAY, *DAILY]
RANGE_WORDS = {"1H": "1 hour", "1D": "1 day", "1W": "1 week", "1M": "1 month",
               "3M": "3 months", "6M": "6 months", "1Y": "1 year", "5Y": "5 years"}
LIVE_REFRESH = 300  # seconds between live price updates
SESSION_GAP = pd.Timedelta(minutes=90)  # a pause in prices this long means the market was closed
SOURCE_NAMES = {"yahoo": "Yahoo Finance", "fred": "FRED", "gscpi": "NY Fed"}
PLAIN_UNITS = {"index", "rate", "ratio", None}
DIFF_UNITS = {"std devs", "ratio"}
MAX_COMPARE = 4
COLS = 4


# --- loading ----------------------------------------------------------------

def mtime_of(p: Path) -> float:
    return p.stat().st_mtime if p.exists() else 0.0


@st.cache_data(ttl=900)
def load_config(file_mtime: float) -> dict:  # file_mtime: reload when the file changes
    return yaml.safe_load(CONFIG.read_text())


@st.cache_data(ttl=900)
def load_history(file_mtime: float) -> pd.DataFrame:
    if not HISTORY.exists():
        return pd.DataFrame(columns=["date", "id", "value"])
    df = pd.read_csv(HISTORY, parse_dates=["date"])
    return df.dropna(subset=["value"])


@st.cache_data(ttl=900)
def load_status(file_mtime: float) -> dict:
    return json.loads(STATUS.read_text()) if STATUS.exists() else {}


@st.cache_data(ttl=LIVE_REFRESH, show_spinner="Getting latest prices…")
def load_live(symbols: tuple[str, ...]) -> tuple[dict[str, pd.Series], str | None]:
    """5-minute prices for the last 10 days, one request for all symbols.
    Returns ({symbol: prices indexed in UTC}, error message or None)."""
    if not symbols:
        return {}, None
    try:
        import yfinance as yf

        df = yf.download(list(symbols), period="10d", interval="5m", auto_adjust=False,
                         progress=False, threads=True)
        close = df["Close"]
        if isinstance(close, pd.Series):
            close = close.to_frame(symbols[0])
        out: dict[str, pd.Series] = {}
        for sym in symbols:
            if sym not in close.columns:
                continue
            s = close[sym].dropna()
            if s.empty:
                continue
            idx = s.index if s.index.tz is not None else s.index.tz_localize("UTC")
            out[sym] = pd.Series(s.values.astype(float), index=idx.tz_convert("UTC"))
        return out, (None if out else "Yahoo returned no data")
    except Exception as exc:  # noqa: BLE001 - live prices are optional
        msg = str(exc).strip()
        return {}, (msg.splitlines()[0][:200] if msg else type(exc).__name__)


def theme_mode() -> str:
    try:
        return "dark" if st.context.theme.type == "dark" else "light"
    except Exception:  # older Streamlit: no theme info
        return "light"


def user_tz() -> ZoneInfo:
    try:
        return ZoneInfo(st.context.timezone or "UTC")
    except Exception:
        return ZoneInfo("UTC")


# --- formatting -------------------------------------------------------------

def fmt_value(v: float, ind: dict) -> str:
    d = int(ind.get("decimals", 2))
    unit = ind.get("unit")
    num = f"{abs(v):,.{d}f}"
    sign = "-" if v < 0 else ""
    if unit == "$":
        return f"{sign}${num}"
    if unit and unit.startswith("$/"):
        return f"{sign}${num}/{unit[2:]}"
    if unit == "%":
        return f"{sign}{num}%"
    if unit in PLAIN_UNITS:
        return f"{sign}{num}"
    return f"{sign}{num} {unit}"


def plotly_affixes(ind: dict) -> tuple[str, str, str]:
    """(prefix, number format, suffix) for axis ticks and hover text."""
    d = int(ind.get("decimals", 2))
    unit = ind.get("unit")
    if unit == "$":
        return "$", f",.{d}f", ""
    if unit and unit.startswith("$/"):
        return "$", f",.{d}f", f"/{unit[2:]}"
    if unit == "%":
        return "", f",.{d}f", "%"
    if unit in PLAIN_UNITS:
        return "", f",.{d}f", ""
    return "", f",.{d}f", f" {unit}"


def is_monthly(s: pd.Series) -> bool:
    if len(s) < 3:
        return False
    return s.index.to_series().diff().tail(12).median() > pd.Timedelta(days=25)


def date_label(ts: pd.Timestamp, monthly: bool) -> str:
    return ts.strftime("%b %Y") if monthly else f"{ts:%b} {ts.day}, {ts.year}"


def time_label(ts: pd.Timestamp, tz: ZoneInfo) -> str:
    local = ts.tz_convert(tz)
    clock = local.strftime("%I:%M %p").lstrip("0")
    if local.date() == pd.Timestamp.now(tz=tz).date():
        return clock
    return f"{local:%b} {local.day}, {clock}"


def range_start(key: str, today: pd.Timestamp, first: pd.Timestamp) -> pd.Timestamp:
    if key in INTRADAY:
        return today - INTRADAY[key]
    spec = DAILY[key]
    if spec is None:
        return first
    if spec == "ytd":
        return pd.Timestamp(today.year, 1, 1)
    return today - pd.Timedelta(days=spec)


def window(s: pd.Series, start: pd.Timestamp) -> pd.Series:
    """Points in the range, plus the last point before it (so a monthly series in a
    short range still has a starting value)."""
    before = s[s.index < start]
    inside = s[s.index >= start]
    return pd.concat([before.tail(1), inside]) if not before.empty else inside


def intraday_window(s: pd.Series, key: str) -> tuple[pd.Series, float | None]:
    """Live prices in the range, and the price to compare against.

    Ranges end at the latest price, so after the market closes "1H" shows the last
    hour of trading. "1D" for a market with opening hours means today's session
    against the previous close; for 24-hour markets (crypto, currencies) it is the
    last 24 hours."""
    last_ts = s.index[-1]
    if key == "1D":
        recent = s[s.index > last_ts - pd.Timedelta(hours=30)]
        gaps = recent.index.to_series().diff()
        opens = gaps[gaps > SESSION_GAP].index
        if len(opens):
            before = s[s.index < opens[-1]]
            return s[s.index >= opens[-1]], (float(before.iloc[-1]) if len(before) else None)
    start = last_ts - INTRADAY[key]
    before = s[s.index <= start]
    return s[s.index > start], (float(before.iloc[-1]) if len(before) else None)


def with_breaks(s: pd.Series) -> pd.Series:
    """Blank points where the market was closed, so chart lines don't draw a fake move
    across nights and weekends."""
    gaps = (s.index.to_series().diff() > SESSION_GAP).values
    if not gaps.any():
        return s
    blanks = pd.Series(float("nan"), index=s.index[gaps] - pd.Timedelta(minutes=1))
    return pd.concat([s, blanks]).sort_index()


def with_live(daily: pd.Series | None, live: pd.Series | None) -> pd.Series | None:
    """Daily history with today's point set to the latest live price."""
    if live is None or live.empty:
        return daily
    day = live.index[-1].tz_convert("UTC").normalize().tz_localize(None)
    if daily is None or daily.empty:
        return pd.Series([float(live.iloc[-1])], index=[day])
    if day < daily.index[-1]:
        return daily
    out = daily.copy()
    out.loc[day] = float(live.iloc[-1])
    return out.sort_index()


def range_phrase(range_key: str, start: pd.Timestamp) -> str:
    if range_key == "YTD":
        return "this year"
    if range_key == "Max":
        return f"since {start:%b %Y}"
    return f"over {RANGE_WORDS[range_key]}"


def change_text(first: float, last: float, ind: dict, when: str) -> str:
    unit = ind.get("unit")
    if unit == "%":  # rates: change in percentage points
        return f"{last - first:+.2f} pts {when}"
    # Prices in any currency, indexes and FX rates: % change. Scores and ratios: plain difference.
    if unit in DIFF_UNITS or first <= 0 or last <= 0:
        d = max(int(ind.get("decimals", 2)), 2)
        suffix = "" if unit in PLAIN_UNITS else f" {unit}"
        return f"{last - first:+,.{d}f}{suffix} {when}"
    pct = (last / first - 1) * 100
    return f"{pct:+.{2 if abs(pct) < 1 else 1}f}% {when}"  # small moves get 2 decimals


# --- page -------------------------------------------------------------------

st.title("Daily tracker")


@st.fragment(run_every=LIVE_REFRESH)
def dashboard() -> None:
    config = load_config(mtime_of(CONFIG))
    history = load_history(mtime_of(HISTORY))
    status = load_status(mtime_of(STATUS))
    mode, tz = theme_mode(), user_tz()
    colors, chrome = PALETTE[mode], CHROME[mode]

    indicators: list[dict] = config["indicators"]
    categories: list[str] = config.get("categories") or sorted({i["category"] for i in indicators})
    by_id = {i["id"]: i for i in indicators}
    series = {k: g.set_index("date")["value"].sort_index() for k, g in history.groupby("id")}
    ind_status = status.get("indicators", {})

    if history.empty:
        st.info("No data yet. The first data download hasn't run: on GitHub open **Actions → "
                "Daily data update → Run workflow**, or run `python fetch.py` yourself. "
                "This page checks again every 20 seconds.")
        time.sleep(20)
        st.rerun()

    yahoo_syms = tuple(sorted({i["symbol"] for i in indicators if i["source"] == "yahoo"}))
    live_prices, live_error = load_live(yahoo_syms)

    # Header: when the data is from.
    updated = status.get("updated_at", "")
    if updated:
        u = pd.Timestamp(updated)
        updated_txt = f"{date_label(u.tz_convert(tz), False)}, {time_label(u, tz)}"
    else:
        updated_txt = "never"
    parts = [f"Daily history saved {updated_txt}"]
    if live_prices:
        parts.append(f"live prices refresh every {LIVE_REFRESH // 60} minutes")
    elif yahoo_syms:
        parts.append("⚠ live prices unavailable right now, showing end-of-day data")
    parts.append(f"times in {tz.key}")
    failed = [i["name"] for i in indicators if ind_status.get(i["id"], {}).get("ok") is False]
    if failed:
        parts.append(f"⚠ {len(failed)} indicator(s) failed to update (see Data status)")
    st.caption(" · ".join(parts))

    # Filters: scope everything below them.
    range_key = st.segmented_control("Time range", RANGE_KEYS, default="1Y", key="range") or "1Y"
    shown_cats = st.pills("Sections", categories, selection_mode="multi",
                          default=categories, key="cats") or categories

    today = pd.Timestamp(dt.date.today())
    start = range_start(range_key, today, history["date"].min())

    def view(ind: dict) -> dict | None:
        """Values to show for one indicator in the selected range."""
        live = live_prices.get(ind.get("symbol", "")) if ind["source"] == "yahoo" else None
        daily = with_live(series.get(ind["id"]), live)
        if daily is None or daily.empty:
            return None
        has_live = live is not None and len(live) >= 2
        latest = (time_label(live.index[-1], tz) if has_live
                  else date_label(daily.index[-1], is_monthly(daily)))

        if range_key in INTRADAY and has_live:
            w, base = intraday_window(live, range_key)
            w = pd.Series(w.values, index=w.index.tz_convert(tz).tz_localize(None))
            return dict(window=w, base=base, last=float(live.iloc[-1]),
                        when=f"over {RANGE_WORDS[range_key]}", latest=latest, intraday=True)

        last = float(daily.iloc[-1])
        w = window(daily, start) if range_key not in ("1H", "1D") else daily.iloc[0:0]
        if len(w) >= 2:
            return dict(window=w, base=float(w.iloc[0]), last=last,
                        when=range_phrase(range_key, w.index[0]), latest=latest, intraday=False)
        # Too few readings in the range (e.g. 1D for a monthly series): compare with the one before.
        if len(daily) >= 2:
            prev_label = date_label(daily.index[-2], is_monthly(daily))
            return dict(window=daily.iloc[0:0], base=float(daily.iloc[-2]), last=last,
                        when=f"vs {prev_label}", latest=latest, intraday=False)
        return dict(window=daily.iloc[0:0], base=None, last=last, when="", latest=latest,
                    intraday=False)

    views = {i["id"]: view(i) for i in indicators}

    # --- stat tiles -------------------------------------------------------------
    for cat in shown_cats:
        cat_inds = [i for i in indicators if i["category"] == cat]
        if not cat_inds:
            continue
        st.subheader(cat)
        for row_start in range(0, len(cat_inds), COLS):
            cols = st.columns(COLS)
            for col, ind in zip(cols, cat_inds[row_start:row_start + COLS]):
                with col, st.container(border=True):
                    v = views[ind["id"]]
                    stat = ind_status.get(ind["id"], {})
                    if v is None:
                        st.metric(ind["name"], "—")
                        st.caption(f"⚠ No data yet · {stat.get('error', 'waiting for first update')}")
                        continue
                    st.metric(
                        ind["name"],
                        fmt_value(v["last"], ind),
                        delta=(change_text(v["base"], v["last"], ind, v["when"])
                               if v["base"] is not None else None),
                        delta_color={"up": "normal", "down": "inverse"}.get(ind.get("good_when"), "off"),
                        chart_data=v["window"].round(6).tolist() if len(v["window"]) >= 3 else None,
                        chart_type="line",
                    )
                    note = f"Latest: {v['latest']} · {SOURCE_NAMES.get(ind['source'], ind['source'])}"
                    if stat.get("ok") is False:
                        note = f"⚠ Daily update failed · {note}"
                    st.caption(note)

    # --- compare chart ------------------------------------------------------------
    st.subheader("Compare over time")
    options = [i["id"] for i in indicators if i["category"] in shown_cats and views.get(i["id"])]
    defaults = [x for x in ("sp500", "gold", "wti") if x in options][:MAX_COMPARE]

    c1, c2 = st.columns([5, 2])
    with c1:
        picked = st.multiselect("Indicators (up to 4)", options, default=defaults,
                                format_func=lambda k: by_id[k]["name"],
                                max_selections=MAX_COMPARE, key="picked")
    with c2:
        show_as = st.segmented_control("Show as", ["% change", "Actual values"],
                                       default="% change", key="view") or "% change"

    # Colors follow the indicator, not its position: removing one never repaints the others.
    slots: dict[str, int] = st.session_state.setdefault("slots", {})
    for k in list(slots):
        if k not in picked:
            del slots[k]
    for k in picked:
        if k not in slots:
            slots[k] = min(set(range(MAX_COMPARE)) - set(slots.values()))

    any_intraday = any(views[k]["intraday"] for k in picked)

    def base_layout(fig: go.Figure, height: int, legend: bool) -> go.Figure:
        fig.update_layout(
            height=height, margin=dict(l=8, r=8, t=8 if not legend else 36, b=8),
            hovermode="x unified", showlegend=legend,
            legend=dict(orientation="h", yanchor="bottom", y=1.02, x=0, title_text=""),
            paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
        )
        fig.update_xaxes(showgrid=False, showline=True, linecolor=chrome["axis"], linewidth=1,
                         showspikes=True, spikemode="across", spikethickness=1,
                         spikecolor=chrome["axis"], spikedash="solid",
                         hoverformat="%b %d, %H:%M" if any_intraday else "%b %d, %Y")
        fig.update_yaxes(showgrid=True, gridcolor=chrome["grid"], gridwidth=1, zeroline=False)
        return fig

    def add_line(fig: go.Figure, s: pd.Series, name: str, color: str, hover: str) -> None:
        fig.add_trace(go.Scatter(x=s.index, y=s.values, mode="lines", name=name,
                                 line=dict(width=2, color=color, shape="linear"),
                                 hovertemplate=hover + f"<extra>{name}</extra>"))
        fig.add_trace(go.Scatter(x=[s.index[-1]], y=[s.iloc[-1]], mode="markers",
                                 marker=dict(size=9, color=color,
                                             line=dict(width=2, color=chrome["surface"])),
                                 showlegend=False, hoverinfo="skip"))

    table = pd.DataFrame()
    too_few = [by_id[k]["name"] for k in picked if len(views[k]["window"]) < 2]
    chartable = [k for k in picked if len(views[k]["window"]) >= 2]
    if not picked:
        st.caption("Pick one or more indicators above to chart them.")
    elif show_as == "% change":
        skipped = []
        fig = go.Figure()
        for k in chartable:
            v = views[k]
            if by_id[k].get("unit") == "%" or v["base"] is None or v["base"] <= 0:
                skipped.append(by_id[k]["name"])
                continue
            pct = (v["window"] / v["base"] - 1) * 100
            add_line(fig, with_breaks(pct) if v["intraday"] else pct, by_id[k]["name"],
                     colors[slots[k]], "%{y:+.2f}%")
            table = table.join(pct.round(3).rename(by_id[k]["name"] + " (% change)"), how="outer")
        if fig.data:
            fig.add_hline(y=0, line_width=1, line_color=chrome["axis"])
            fig.update_yaxes(ticksuffix="%")
            st.plotly_chart(base_layout(fig, 420, legend=len(fig.data) > 2))
            st.caption("Each line shows % change over the selected range, so things with "
                       "different units can share one chart. In 1D, markets with opening hours "
                       "are measured from the previous close.")
        if skipped:
            st.caption("Not shown in % change view (rates, percentages, or values that cross zero): "
                       + ", ".join(skipped) + ". Switch to **Actual values** to see them.")
    else:
        grid = st.columns(2 if len(chartable) > 1 else 1)
        for n, k in enumerate(chartable):
            ind, v = by_id[k], views[k]
            prefix, numfmt, suffix = plotly_affixes(ind)
            fig = go.Figure()
            add_line(fig, with_breaks(v["window"]) if v["intraday"] else v["window"], ind["name"],
                     colors[slots[k]], f"{prefix}%{{y:{numfmt}}}{suffix}")
            fig.update_yaxes(tickprefix=prefix, ticksuffix=suffix)
            with grid[n % len(grid)]:
                st.markdown(f"**{ind['name']}** · latest {fmt_value(v['last'], ind)}")
                st.plotly_chart(base_layout(fig, 280, legend=False))
            table = table.join(v["window"].rename(ind["name"]), how="outer")
    if picked and too_few:
        st.caption("No readings in this range for: " + ", ".join(too_few)
                   + ". They only update daily or monthly; pick a longer range to chart them.")

    if not table.empty:
        with st.expander("Table view"):
            t = table.sort_index(ascending=False)
            t.index = t.index.strftime("%Y-%m-%d %H:%M" if any_intraday else "%Y-%m-%d")
            st.dataframe(t)

    # --- data status --------------------------------------------------------------
    with st.expander("Data status"):
        if live_prices:
            st.caption(f"✓ Live prices: {len(live_prices)} of {len(yahoo_syms)} Yahoo symbols.")
        elif yahoo_syms:
            st.caption(f"⚠ Live prices failed: {live_error}. Tiles show end-of-day data instead.")
        rows = []
        for ind in indicators:
            s = series.get(ind["id"])
            stat = ind_status.get(ind["id"], {})
            ok = stat.get("ok")
            rows.append({
                "Indicator": ind["name"],
                "Source": SOURCE_NAMES.get(ind["source"], ind["source"]),
                "Latest saved": s.index[-1].strftime("%Y-%m-%d") if s is not None and len(s) else "—",
                "Daily update": "✓ OK" if ok else ("⚠ Failed: " + stat.get("error", "") if ok is False
                                                   else "— not run yet"),
            })
        st.dataframe(pd.DataFrame(rows), hide_index=True)
        st.caption("Monthly and weekly series (inflation, jobs, freight, supply chain index) "
                   "only change when the source publishes a new reading, so the 1H and 1D "
                   "ranges show their change from the reading before.")


dashboard()

st.caption("Data: Yahoo Finance (unofficial, prices may be delayed up to ~15 minutes), "
           "FRED / St. Louis Fed, NY Fed Global Supply Chain Pressure Index. "
           "For tracking only, not financial advice.")
