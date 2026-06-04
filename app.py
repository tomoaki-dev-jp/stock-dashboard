import streamlit as st
import yfinance as yf
import pandas as pd
import numpy as np
import requests

import plotly.graph_objects as go
from plotly.subplots import make_subplots
from io import StringIO
from ta.momentum import RSIIndicator, StochasticOscillator
from ta.trend import MACD, EMAIndicator
from ta.volatility import BollingerBands, AverageTrueRange
from ta.volume import VolumeWeightedAveragePrice

# ============================================================
# UI
# ============================================================
st.set_page_config(page_title="株価ダッシュボード完全体", layout="wide")
st.title("🧨 株価ダッシュボード完全体（チャート兵器 + 財務ROE/ROA/ROIC）")

with st.sidebar:
    st.header("設定")

    ticker = st.text_input(
        "メインTicker（例: AAPL / 7203.T / ^N225 / ^GSPC / BTC-USD）",
        "AAPL"
    ).strip()

    c1, c2 = st.columns(2)
    with c1:
        period = st.selectbox("期間", ["1mo", "3mo", "6mo", "1y", "2y", "5y", "max"], index=3)
    with c2:
        interval = st.selectbox("足", ["1d", "1h", "30m", "15m", "5m"], index=0)

    st.divider()
    st.subheader("表示（全部盛り）")

    volume_overlay = st.checkbox("出来高をローソク足にオーバーレイ", True)
    show_volume_panel = st.checkbox("出来高パネル（別段）", False)

    show_vwap = st.checkbox("VWAP", True)
    show_ema = st.checkbox("EMA（指数移動平均）", True)
    ema1 = st.number_input("EMA①", min_value=2, max_value=400, value=25)
    ema2 = st.number_input("EMA②", min_value=2, max_value=800, value=75)

    show_bb = st.checkbox("ボリンジャーバンド", True)
    bb_len = st.number_input("BB期間", min_value=5, max_value=200, value=20)
    bb_std = st.number_input("BB偏差", min_value=1.0, max_value=5.0, value=2.0, step=0.1)

    show_trendline = st.checkbox("自動トレンドライン（回帰）", True)
    trend_lookback = st.number_input("トレンドライン lookback 本数", min_value=50, max_value=8000, value=500, step=50)

    show_sr = st.checkbox("自動 支持線/抵抗線（S/R）", True)
    pivot_window = st.number_input("Pivot窓（大きいほど厳選）", min_value=2, max_value=80, value=10)
    sr_levels = st.number_input("S/R レベル数", min_value=1, max_value=20, value=6)
    sr_tolerance_pct = st.number_input("S/R クラスタ許容(%)", min_value=0.1, max_value=8.0, value=1.0, step=0.1)

    st.divider()
    st.subheader("指標")

    show_rsi = st.checkbox("RSI（30/70ライン）", True)
    rsi_len = st.number_input("RSI期間", min_value=2, max_value=100, value=14)

    show_macd = st.checkbox("MACD", True)
    macd_fast = st.number_input("MACD fast", min_value=2, max_value=80, value=12)
    macd_slow = st.number_input("MACD slow", min_value=2, max_value=250, value=26)
    macd_signal = st.number_input("MACD signal", min_value=2, max_value=80, value=9)

    show_stoch = st.checkbox("ストキャス", False)
    stoch_k = st.number_input("Stoch %K", min_value=2, max_value=100, value=14)
    stoch_d = st.number_input("Stoch %D", min_value=2, max_value=50, value=3)

    show_atr = st.checkbox("ATR", False)
    atr_len = st.number_input("ATR期間", min_value=2, max_value=200, value=14)

    st.divider()
    st.subheader("複数銘柄比較")

    compare_enable = st.checkbox("比較チャートを表示", True)
    compare_tickers = st.text_area(
        "比較Tickers（カンマ区切り）",
        "^GSPC, AAPL, BTC-USD",
        height=70
    )
    compare_normalize = st.checkbox("正規化（開始=1.0）", True)

    st.divider()
    st.subheader("重さ対策")

    max_points = st.number_input("最大表示本数（重い時は下げる）", min_value=200, max_value=30000, value=3000, step=100)

    st.caption("※ Yahooが429等で死んだら、日足(1d)はStooqに自動退避（株価だけ）。")
    st.caption("※ 財務はYahoo依存：指数/暗号資産/ETFは財務データ無し。")
    btn = st.button("取得して更新", type="primary")


# ============================================================
# Helpers: Stooq symbol mapping
# ============================================================
def to_stooq_symbol(user_ticker: str) -> str:
    t = user_ticker.strip()
    if not t:
        return t

    upper = t.upper()

    # Index mapping (stooq typical)
    if upper in ["^N225", "N225", "NIKKEI225", "NIKKEI 225"]:
        return "^nkx"
    if upper in ["^GSPC", "SP500", "S&P500", "S&P 500"]:
        return "^spx"

    tl = t.lower()

    # already stooq-ish
    if tl.endswith(".us") or tl.endswith(".jp") or tl.startswith("^"):
        return tl

    # JP stock: 7203.T -> 7203.jp
    if upper.endswith(".T"):
        return f"{t[:-2]}.jp".lower()

    # US stock: AAPL -> aapl.us
    if t.isalpha():
        return f"{t.lower()}.us"

    return tl


def normalize_ohlcv(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    if not isinstance(out.index, pd.DatetimeIndex):
        out.index = pd.to_datetime(out.index, errors="coerce")

    rename_map = {}
    for c in out.columns:
        if isinstance(c, str) and c.lower() == "adj close":
            rename_map[c] = "Adj Close"
        elif isinstance(c, str):
            rename_map[c] = c[:1].upper() + c[1:].lower()
    out = out.rename(columns=rename_map)

    required = ["Open", "High", "Low", "Close"]
    for c in required:
        if c not in out.columns:
            raise ValueError(f"OHLC列が不足: {c} が無い")

    out = out.sort_index()
    out = out.dropna(subset=["Close"])
    return out


def clip_points(df: pd.DataFrame, n: int) -> pd.DataFrame:
    if len(df) <= n:
        return df
    return df.tail(n)


# ============================================================
# Fetch: Price (Yahoo no-empty-cache) + Stooq fallback (daily)
# ============================================================
@st.cache_data(ttl=600)
def load_price_yahoo(ticker: str, period: str, interval: str) -> pd.DataFrame:
    df = yf.download(
        ticker,
        period=period,
        interval=interval,
        auto_adjust=False,  # candlestick/indicators want raw OHLC
        progress=False,
        threads=False,
    ).dropna()

    # ★空データはキャッシュしない（空キャッシュ地獄対策）
    if df.empty:
        raise ValueError("Yahoo returned empty data (possibly 429/rate limit).")
    return df


@st.cache_data(ttl=600)
def load_price_stooq_daily(stooq_symbol: str) -> pd.DataFrame:
    url = f"https://stooq.com/q/d/l/?s={stooq_symbol}&i=d"
    try:
        r = requests.get(url, timeout=10)
        if r.status_code != 200 or not r.text or "Date" not in r.text:
            return pd.DataFrame()

        df = pd.read_csv(StringIO(r.text))
        if df.empty or "Date" not in df.columns:
            return pd.DataFrame()

        df["Date"] = pd.to_datetime(df["Date"])
        df = df.set_index("Date").sort_index().dropna()
        return df
    except Exception:
        # DNS/瞬断/SSL/urllib系の変な落ち方を全部吸収してアプリを落とさない
        return pd.DataFrame()



def load_price_with_fallback(ticker: str, period: str, interval: str):
    # 1) Yahoo first
    try:
        df = load_price_yahoo(ticker, period, interval)
        return df, "yfinance", ""
    except Exception as e:
        # 2) fallback only daily
        if interval == "1d":
            stq = to_stooq_symbol(ticker)
            df2 = load_price_stooq_daily(stq)
            if df2 is not None and not df2.empty:
                return df2, "stooq", f"Stooqフォールバック発動（symbol: {stq}）"

        return pd.DataFrame(), "error", f"株価取得失敗（Yahoo→StooqもNG）: {e}"




# ============================================================
# Indicators
# ============================================================
def add_indicators(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()

    # EMA
    if show_ema:
        out[f"EMA{int(ema1)}"] = EMAIndicator(close=out["Close"], window=int(ema1)).ema_indicator()
        out[f"EMA{int(ema2)}"] = EMAIndicator(close=out["Close"], window=int(ema2)).ema_indicator()

    # Bollinger Bands
    if show_bb:
        bb = BollingerBands(close=out["Close"], window=int(bb_len), window_dev=float(bb_std))
        out["BB_MID"] = bb.bollinger_mavg()
        out["BB_UP"] = bb.bollinger_hband()
        out["BB_LOW"] = bb.bollinger_lband()

    # RSI
    if show_rsi:
        out["RSI"] = RSIIndicator(close=out["Close"], window=int(rsi_len)).rsi()

    # MACD
    if show_macd:
        macd = MACD(
            close=out["Close"],
            window_fast=int(macd_fast),
            window_slow=int(macd_slow),
            window_sign=int(macd_signal),
        )
        out["MACD"] = macd.macd()
        out["MACD_SIGNAL"] = macd.macd_signal()
        out["MACD_HIST"] = macd.macd_diff()

    # Stochastic
    if show_stoch:
        stoch = StochasticOscillator(
            high=out["High"],
            low=out["Low"],
            close=out["Close"],
            window=int(stoch_k),
            smooth_window=int(stoch_d),
        )
        out["STOCH_K"] = stoch.stoch()
        out["STOCH_D"] = stoch.stoch_signal()

    # ATR
    if show_atr:
        out["ATR"] = AverageTrueRange(
            high=out["High"],
            low=out["Low"],
            close=out["Close"],
            window=int(atr_len),
        ).average_true_range()

    # VWAP needs Volume
    if show_vwap and "Volume" in out.columns and out["Volume"].fillna(0).sum() > 0:
        vwap = VolumeWeightedAveragePrice(
            high=out["High"],
            low=out["Low"],
            close=out["Close"],
            volume=out["Volume"],
            window=14,
        )
        out["VWAP"] = vwap.volume_weighted_average_price()

    # stats helper
    out["RET"] = out["Close"].pct_change()
    out["CUM"] = (1 + out["RET"].fillna(0)).cumprod()
    out["PEAK"] = out["CUM"].cummax()
    out["DD"] = out["CUM"] / out["PEAK"] - 1.0

    return out


# ============================================================
# Auto Trendline + Support/Resistance
# ============================================================
def compute_trendline(df: pd.DataFrame, lookback: int) -> pd.Series:
    lb = min(int(lookback), len(df))
    sub = df.tail(lb).copy()
    if len(sub) < 2:
        return pd.Series(index=df.index, dtype=float)

    y = sub["Close"].values.astype(float)
    x = np.arange(len(sub), dtype=float)
    a, b = np.polyfit(x, y, 1)
    yhat = a * x + b
    return pd.Series(yhat, index=sub.index)


def pivots(df: pd.DataFrame, w: int):
    w = int(w)
    highs = df["High"].values
    lows = df["Low"].values

    pivot_high = []
    pivot_low = []

    for i in range(w, len(df) - w):
        h = highs[i]
        if h == np.max(highs[i - w:i + w + 1]):
            pivot_high.append(h)
        l = lows[i]
        if l == np.min(lows[i - w:i + w + 1]):
            pivot_low.append(l)

    return np.array(pivot_high, dtype=float), np.array(pivot_low, dtype=float)


def cluster_levels(levels: np.ndarray, tol_pct: float, top_n: int):
    if levels.size == 0:
        return []

    levels = np.sort(levels)
    clusters = []
    cur = [levels[0]]

    for p in levels[1:]:
        base = float(np.mean(cur))
        tol = base * (float(tol_pct) / 100.0)
        if abs(p - base) <= tol:
            cur.append(p)
        else:
            clusters.append(cur)
            cur = [p]
    clusters.append(cur)

    reps = [(float(np.mean(c)), len(c)) for c in clusters]
    reps.sort(key=lambda x: x[1], reverse=True)
    return [r[0] for r in reps[: int(top_n)]]


def compute_sr_levels(df: pd.DataFrame, w: int, tol_pct: float, top_n: int):
    ph, pl = pivots(df, w)
    resist = cluster_levels(ph, tol_pct, top_n)
    support = cluster_levels(pl, tol_pct, top_n)
    return support, resist


# ============================================================
# Chart Builder
# ============================================================
def make_chart(df: pd.DataFrame) -> go.Figure:
    rows = 1
    row_price = 1

    row_volume = None
    if show_volume_panel and "Volume" in df.columns:
        rows += 1
        row_volume = rows

    row_rsi = None
    if show_rsi and "RSI" in df.columns:
        rows += 1
        row_rsi = rows

    row_macd = None
    if show_macd and all(c in df.columns for c in ["MACD", "MACD_SIGNAL", "MACD_HIST"]):
        rows += 1
        row_macd = rows

    row_stoch = None
    if show_stoch and all(c in df.columns for c in ["STOCH_K", "STOCH_D"]):
        rows += 1
        row_stoch = rows

    row_atr = None
    if show_atr and "ATR" in df.columns:
        rows += 1
        row_atr = rows

    specs = [[{"secondary_y": True}]] + [[{"secondary_y": False}]] * (rows - 1)

    fig = make_subplots(
        rows=rows,
        cols=1,
        shared_xaxes=True,
        vertical_spacing=0.03,
        row_heights=[0.55] + [0.12] * (rows - 1),
        specs=specs,
    )

    # Candlestick
    fig.add_trace(
        go.Candlestick(
            x=df.index,
            open=df["Open"], high=df["High"], low=df["Low"], close=df["Close"],
            name="OHLC",
        ),
        row=row_price, col=1, secondary_y=False
    )

    # Volume overlay (secondary y)
    if volume_overlay and "Volume" in df.columns:
        fig.add_trace(
            go.Bar(
                x=df.index,
                y=df["Volume"],
                name="Volume(overlay)",
                opacity=0.25
            ),
            row=row_price, col=1, secondary_y=True
        )
        fig.update_yaxes(title_text="Volume", row=row_price, col=1, secondary_y=True, showgrid=False)

    # EMA
    if show_ema:
        e1 = f"EMA{int(ema1)}"
        e2 = f"EMA{int(ema2)}"
        if e1 in df.columns:
            fig.add_trace(go.Scatter(x=df.index, y=df[e1], name=e1, mode="lines"), row=row_price, col=1, secondary_y=False)
        if e2 in df.columns:
            fig.add_trace(go.Scatter(x=df.index, y=df[e2], name=e2, mode="lines"), row=row_price, col=1, secondary_y=False)

    # BB
    if show_bb and all(c in df.columns for c in ["BB_UP", "BB_MID", "BB_LOW"]):
        fig.add_trace(go.Scatter(x=df.index, y=df["BB_UP"], name="BB_UP", mode="lines"), row=row_price, col=1)
        fig.add_trace(go.Scatter(x=df.index, y=df["BB_MID"], name="BB_MID", mode="lines"), row=row_price, col=1)
        fig.add_trace(go.Scatter(x=df.index, y=df["BB_LOW"], name="BB_LOW", mode="lines"), row=row_price, col=1)

    # VWAP
    if show_vwap and "VWAP" in df.columns:
        fig.add_trace(go.Scatter(x=df.index, y=df["VWAP"], name="VWAP", mode="lines"), row=row_price, col=1)

    # Trendline
    if show_trendline:
        tl = compute_trendline(df, int(trend_lookback))
        if len(tl) > 0:
            fig.add_trace(go.Scatter(x=tl.index, y=tl.values, name="Trendline", mode="lines"), row=row_price, col=1)

    # Support/Resistance
    if show_sr:
        sup, res = compute_sr_levels(df, int(pivot_window), float(sr_tolerance_pct), int(sr_levels))
        for s in sup:
            fig.add_hline(y=s, row=row_price, col=1)
        for r in res:
            fig.add_hline(y=r, row=row_price, col=1)

    fig.update_yaxes(title_text="Price", row=row_price, col=1, secondary_y=False)

    # Volume panel
    if row_volume is not None:
        fig.add_trace(go.Bar(x=df.index, y=df["Volume"], name="Volume"), row=row_volume, col=1)

    # RSI panel
    if row_rsi is not None:
        fig.add_trace(go.Scatter(x=df.index, y=df["RSI"], name="RSI", mode="lines"), row=row_rsi, col=1)
        fig.add_hline(y=70, row=row_rsi, col=1)
        fig.add_hline(y=30, row=row_rsi, col=1)
        fig.update_yaxes(range=[0, 100], row=row_rsi, col=1)

    # MACD panel
    if row_macd is not None:
        fig.add_trace(go.Scatter(x=df.index, y=df["MACD"], name="MACD", mode="lines"), row=row_macd, col=1)
        fig.add_trace(go.Scatter(x=df.index, y=df["MACD_SIGNAL"], name="Signal", mode="lines"), row=row_macd, col=1)
        fig.add_trace(go.Bar(x=df.index, y=df["MACD_HIST"], name="Hist"), row=row_macd, col=1)

    # Stoch panel
    if row_stoch is not None:
        fig.add_trace(go.Scatter(x=df.index, y=df["STOCH_K"], name="Stoch %K", mode="lines"), row=row_stoch, col=1)
        fig.add_trace(go.Scatter(x=df.index, y=df["STOCH_D"], name="Stoch %D", mode="lines"), row=row_stoch, col=1)
        fig.add_hline(y=80, row=row_stoch, col=1)
        fig.add_hline(y=20, row=row_stoch, col=1)

    # ATR panel
    if row_atr is not None:
        fig.add_trace(go.Scatter(x=df.index, y=df["ATR"], name="ATR", mode="lines"), row=row_atr, col=1)

    fig.update_layout(
        height=980,
        margin=dict(l=10, r=10, t=40, b=10),
        xaxis_rangeslider_visible=False,
        title=f"{ticker} / {period} / {interval}",
        legend=dict(orientation="h"),
    )
    return fig


# ============================================================
# Compare Chart
# ============================================================
def parse_compare_list(s: str):
    items = [x.strip() for x in s.split(",")]
    return [x for x in items if x]


def fetch_close_series(tk: str, period_: str, interval_: str):
    # Yahoo first
    try:
        d = load_price_yahoo(tk, period_, interval_)
        if d is not None and not d.empty and "Close" in d.columns:
            return d["Close"].dropna()
    except Exception:
        pass

    if interval_ == "1d":
        stq = to_stooq_symbol(tk)
        if "BTC" not in tk.upper() and "ETH" not in tk.upper():
            d2 = load_price_stooq_daily(stq)
            if d2 is not None and not d2.empty and "Close" in d2.columns:
                return d2["Close"].dropna()

    return pd.Series(dtype=float)




def build_compare_df(tickers_list, period_, interval_, normalize=True):
    series = {}
    for tk in tickers_list:
        s = fetch_close_series(tk, period_, interval_)
        if not s.empty:
            if normalize:
                s = s / s.iloc[0]
            series[tk] = s
    if not series:
        return pd.DataFrame()
    return pd.DataFrame(series).dropna(how="all")


# ============================================================
# Financials (Yahoo only)
# ============================================================
@st.cache_data(ttl=3600)
def load_financials(ticker: str):
    t = yf.Ticker(ticker)
    fin = t.financials
    bs = t.balance_sheet
    cf = t.cashflow
    info = t.info
    return fin, bs, cf, info


def safe_get(df: pd.DataFrame, row_name: str, col):
    try:
        if df is None or df.empty:
            return np.nan
        if row_name not in df.index:
            return np.nan
        v = df.loc[row_name, col]
        if isinstance(v, pd.Series):
            v = v.iloc[0]
        return float(v) if pd.notna(v) else np.nan
    except Exception:
        return np.nan


def compute_ratios(fin: pd.DataFrame, bs: pd.DataFrame) -> pd.DataFrame:
    if fin is None or fin.empty or bs is None or bs.empty:
        return pd.DataFrame()

    cols = [c for c in fin.columns if c in bs.columns]
    cols = cols[:5]  # 直近数年
    tax_rate = 0.21  # ROIC近似（雑固定）
    rows = []

    for col in cols:
        net_income = safe_get(fin, "Net Income", col)
        equity = safe_get(bs, "Total Stockholder Equity", col)
        assets = safe_get(bs, "Total Assets", col)

        ebit = safe_get(fin, "Ebit", col)
        cash = safe_get(bs, "Cash", col)

        total_debt = 0.0
        for name in ["Total Debt", "Long Term Debt", "Short Long Term Debt", "Short Term Debt"]:
            v = safe_get(bs, name, col)
            if not np.isnan(v):
                total_debt += v

        roe = net_income / equity if pd.notna(net_income) and pd.notna(equity) and equity != 0 else np.nan
        roa = net_income / assets if pd.notna(net_income) and pd.notna(assets) and assets != 0 else np.nan

        invested_capital = (total_debt + (equity if pd.notna(equity) else 0.0)) - (cash if pd.notna(cash) else 0.0)
        nopat = ebit * (1 - tax_rate) if pd.notna(ebit) else np.nan
        roic = nopat / invested_capital if pd.notna(nopat) and invested_capital != 0 else np.nan

        rows.append({
            "Period": str(col.date()) if hasattr(col, "date") else str(col),
            "NetIncome": net_income,
            "Equity": equity,
            "Assets": assets,
            "ROE": roe,
            "ROA": roa,
            "ROIC(approx)": roic,
        })

    return pd.DataFrame(rows)


def fmt_percent(x):
    return "-" if pd.isna(x) else f"{x*100:.2f}%"


def fmt_money(x):
    return "-" if pd.isna(x) else f"{x:,.0f}"


# ============================================================
# State / Fetch Trigger
# ============================================================
if "initialized" not in st.session_state:
    st.session_state["initialized"] = True
    st.session_state["df"] = None
    st.session_state["src"] = "-"
    st.session_state["note"] = ""
    st.session_state["cmp"] = None
    st.session_state["fin"] = None
    st.session_state["bs"] = None
    st.session_state["cf"] = None
    st.session_state["info"] = {}
    st.session_state["fund_err"] = ""

if btn:
    # ---- price ----
    df_raw, src, note = load_price_with_fallback(ticker, period, interval)
    st.session_state["src"] = src
    st.session_state["note"] = note

    if df_raw is not None and not df_raw.empty:
        df = normalize_ohlcv(df_raw)
        df = clip_points(df, int(max_points))
        df = add_indicators(df)
        st.session_state["df"] = df
    else:
        st.session_state["df"] = pd.DataFrame()

    # ---- compare ----
    if compare_enable:
        tk_list = parse_compare_list(compare_tickers)
        cmp = build_compare_df(tk_list, period, interval, normalize=compare_normalize)
        st.session_state["cmp"] = cmp
    else:
        st.session_state["cmp"] = None

    # ---- financials ----
    try:
        fin, bs, cf, info = load_financials(ticker)
        st.session_state["fin"] = fin
        st.session_state["bs"] = bs
        st.session_state["cf"] = cf
        st.session_state["info"] = info if isinstance(info, dict) else {}
        st.session_state["fund_err"] = ""
    except Exception as e:
        st.session_state["fund_err"] = str(e)


# ============================================================
# Render (Tabs)
# ============================================================
tab_chart, tab_compare, tab_fund = st.tabs(["📊 チャート兵器", "📌 比較", "🏦 財務（ROE/ROA/ROIC）"])

# ---- Chart tab ----
with tab_chart:
    df = st.session_state.get("df")
    src = st.session_state.get("src", "-")
    note = st.session_state.get("note", "")

    if df is None:
        st.info("左の「取得して更新」を押すと全部乗せ表示するよ😎")
        st.stop()

    if df.empty:
        st.error(f"株価データが空だった🥺 取得元: {src} / {note}")
        st.caption("✅ 対処：時間おいてYahoo429解除 or interval=1dでStooqフォールバック狙う")
        st.stop()

    latest = df.iloc[-1]
    a, b, c, d, e = st.columns(5)
    a.metric("Ticker", ticker)
    b.metric("Close", f"{latest['Close']:.2f}")
    c.metric("Period", period)
    d.metric("Interval", interval)
    e.metric("取得元", src)

    if note:
        st.caption(note)

    st.plotly_chart(make_chart(df), use_container_width=True)

    with st.expander("データ（最新100行）"):
        st.dataframe(df.tail(100), use_container_width=True)


# ---- Compare tab ----
with tab_compare:
    if not compare_enable:
        st.info("サイドバーで「比較チャートを表示」をONにしてね😎")
        st.stop()

    cmp = st.session_state.get("cmp")
    if cmp is None or cmp.empty:
        st.warning("比較データ取れなかった🥺（Yahoo429中だと一部落ちることある）")
        st.caption("✅ 対処：少し待つ / interval=1dにする / 比較銘柄数を減らす")
        st.stop()

    title = "Normalized Close (start=1.0)" if compare_normalize else "Close"
    st.subheader("📌 複数銘柄比較")
    st.line_chart(cmp, height=360)
    st.caption(title)

    with st.expander("比較データ（最新20行）"):
        st.dataframe(cmp.tail(20), use_container_width=True)


# ---- Financial tab ----
with tab_fund:
    st.caption("※ 財務はYahoo(yfinance)依存。指数/暗号資産/ETFは基本的に財務データ無し。")
    err = st.session_state.get("fund_err", "")
    if err:
        st.error(f"財務取得エラー: {err}")

    fin = st.session_state.get("fin")
    bs = st.session_state.get("bs")
    cf = st.session_state.get("cf")
    info = st.session_state.get("info", {}) or {}

    if fin is None or (isinstance(fin, pd.DataFrame) and fin.empty):
        st.info("左の「取得して更新」を押すと財務が出るよ😎（銘柄によっては取れない）")
        st.stop()

    # Company overview
    name = info.get("longName") or info.get("shortName") or "-"
    sector = info.get("sector") or "-"
    industry = info.get("industry") or "-"
    country = info.get("country") or "-"
    st.subheader(f"🏢 {name}")
    st.write(f"Sector: **{sector}** / Industry: **{industry}** / Country: **{country}**")

    ratios = compute_ratios(fin, bs)
    if ratios.empty:
        st.warning("ROE/ROA/ROIC計算できなかった🥺（財務項目名が取れない/空のパターン）")
    else:
        show = ratios.copy()
        show["NetIncome"] = show["NetIncome"].map(fmt_money)
        show["Equity"] = show["Equity"].map(fmt_money)
        show["Assets"] = show["Assets"].map(fmt_money)
        show["ROE"] = show["ROE"].map(fmt_percent)
        show["ROA"] = show["ROA"].map(fmt_percent)
        show["ROIC(approx)"] = show["ROIC(approx)"].map(fmt_percent)

        st.subheader("📌 ROE / ROA / ROIC（近似）")
        st.dataframe(show, use_container_width=True)

        # Plot ratios (%)
        r = ratios.set_index("Period")[["ROE", "ROA", "ROIC(approx)"]].copy()
        fig = go.Figure()
        for col in r.columns:
            fig.add_trace(go.Scatter(x=r.index, y=r[col] * 100, name=col, mode="lines+markers"))
        fig.update_layout(height=320, margin=dict(l=10, r=10, t=30, b=10), yaxis_title="%")
        st.plotly_chart(fig, use_container_width=True)

    with st.expander("📄 財務データ（生）"):
        st.write("損益計算書（financials）")
        st.dataframe(fin, use_container_width=True)
        st.write("貸借対照表（balance_sheet）")
        st.dataframe(bs, use_container_width=True)
        st.write("キャッシュフロー（cashflow）")
        st.dataframe(cf, use_container_width=True)
