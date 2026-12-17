# Daily tracker

A free dashboard of stocks, markets, commodities, currencies, interest rates and supply chain
indicators. History is saved every day; prices refresh live every 5 minutes.

- **`indicators.yaml`** is the list of what gets tracked. This is the file you edit.
- **`app.py`** is the dashboard, hosted for free on Streamlit Community Cloud. While it's open
  it fetches live 5-minute prices from Yahoo, for the 1H, 1D and 1W ranges.
- **`fetch.py`** downloads the daily history into `data/history.csv`.
- **GitHub Actions** (`.github/workflows/daily.yml`) runs `fetch.py` every day at 22:30 UTC
  and saves the result back to the repo.

No API keys needed. Sources: Yahoo Finance (stocks, commodities, currencies, crypto),
FRED from the St. Louis Fed (rates, inflation, jobs, freight, prices), and the NY Fed
Global Supply Chain Pressure Index.

### Time ranges
- **1H, 1D, 1W** use live 5-minute prices. Ranges end at the latest price, so after the
  market closes, 1H shows the last hour of trading. **1D** for stocks means today's session
  against the previous close; for crypto and currencies, which trade around the clock, it is
  the last 24 hours (other sites sometimes measure from midnight, so numbers can differ).
- **1M to Max** use the saved daily history, with today's point updated to the live price.
- Rates, inflation and other FRED / NY Fed data only come out daily, weekly or monthly. In
  1H and 1D their tiles show the change from the reading before.

## Set it up (about 10 minutes, one time)

### 1. Put the files on GitHub
1. Sign in to [github.com](https://github.com) (free account) and click **New repository**.
   Name it e.g. `daily-tracker`. Public or private both work.
2. On the new repo's page click **uploading an existing file**, then drag in **all** files and
   folders from this folder, including the `.github` and `data` folders, and click **Commit changes**.

   Or, with git installed:
   ```bash
   git init && git add . && git commit -m "Daily tracker" && git branch -M main
   git remote add origin https://github.com/YOUR-NAME/daily-tracker.git && git push -u origin main
   ```

### 2. Turn on the daily update
1. In the repo, open the **Actions** tab. If asked, click **I understand my workflows, go ahead and enable them**.
2. Click **Daily data update** → **Run workflow** → **Run workflow**. It takes a few minutes.
   A green check means it worked. It will now run by itself every day.

If the run fails at "Save data to the repo" with a permission error: **Settings → Actions →
General → Workflow permissions → Read and write permissions → Save**, then run it again.

### 3. Put the dashboard online
1. Go to [share.streamlit.io](https://share.streamlit.io) and sign in with GitHub.
2. Click **Create app** and pick:
   - Repository: `YOUR-NAME/daily-tracker`
   - Branch: `main`
   - Main file path: `app.py`
3. Click **Deploy**. After a minute or two you get a link like `https://your-app.streamlit.app`.
   Bookmark it. The dashboard picks up new data whenever the daily job saves it.

A free Streamlit app goes to sleep after a while without visitors; opening the link and
clicking the wake-up button brings it back in under a minute.

## Change what's tracked

Edit `indicators.yaml` (on GitHub: open the file → pencil icon → **Commit changes**).
The comments at the top explain each field. Examples:

```yaml
# A stock, ETF, currency pair or crypto from finance.yahoo.com
- {id: ko, name: "Coca-Cola", category: Stocks, source: yahoo, symbol: KO, unit: "$", good_when: up}
# A stock listed outside the US: use its Yahoo symbol and its currency
- {id: siemens, name: "Siemens", category: Stocks, source: yahoo, symbol: SIE.DE, unit: EUR, good_when: up}

# Any of the 800,000+ series on fred.stlouisfed.org (the ID is at the end of the page URL)
- {id: mortgage30, name: "30-year mortgage rate", category: "Money & rates", source: fred, series: MORTGAGE30US, unit: "%"}
```

New Yahoo items show live prices right away; their full history arrives with the next daily
run (or run **Daily data update** by hand). If you point an existing `id` at a different
symbol or series, give it a new `id` too, so old and new data don't mix. To add a new
dashboard section, add its name under `categories`.

## Run it on your own computer (optional)

```bash
pip install -r requirements.txt
python fetch.py
streamlit run app.py
```

## Good to know

- **Monthly data:** inflation, unemployment, freight, producer prices and the supply chain
  index only change when the source publishes a new monthly reading. Each tile shows the
  date of its latest reading.
- **Yahoo Finance** has no official free API. The `yfinance` library works well but can
  break or get rate-limited for a while. When a source fails, the dashboard keeps showing the
  last saved data and marks the tile with ⚠. **Data status** at the bottom lists what failed.
  If live prices fail, the top of the page says so and the tiles fall back to end-of-day data.
- **Delays:** US stock prices are usually a minute or two old; futures (oil, gold) and
  European markets can lag up to ~15 minutes. Each tile shows the time of its latest price.
- **No upkeep needed**, but if GitHub ever emails that the scheduled workflow was disabled
  (it does that for repos with no activity for 60 days), re-enable it in the **Actions** tab.
- **Cost:** $0. A daily run takes a few minutes, well within GitHub's free 2,000 minutes a
  month for private repos (public repos are unlimited). Streamlit Community Cloud is free.
- This is a tracking tool, not financial advice.
