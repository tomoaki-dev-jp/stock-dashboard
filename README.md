# 株価ダッシュボード完全体

Streamlitで動く株価ダッシュボード。ローソク足・テクニカル指標・自動トレンドライン・支持線/抵抗線・複数銘柄比較・財務指標（ROE/ROA/ROIC）をまとめて確認できます。

## できること
- ローソク足 + 出来高オーバーレイ/別パネル表示
- EMA / ボリンジャーバンド / VWAP
- RSI / MACD / ストキャス / ATR
- 自動トレンドライン（回帰）と支持線/抵抗線（クラスタリング）
- 複数銘柄の比較チャート（正規化表示）
- 財務データからROE/ROA/ROICを算出（Yahoo依存）

## 画面イメージ
Streamlitでタブ分けされた「チャート」「比較」「財務」表示です。

## 必要要件
- Python 3.11+
- pip

## ローカル実行
```bash
pip install -r requirements.txt
streamlit run app.py
```

起動後にブラウザで `http://localhost:8501` を開いてください。

## Dockerで実行
```bash
docker build -t stock-dashboard .
docker run --rm -p 8501:8501 stock-dashboard
```

## Docker Composeで実行
```bash
docker compose up --build
```

## 使い方
1. 左のサイドバーでTicker・期間・足を選択します。
2. 指標や表示オプションを必要に応じてON/OFFします。
3. 「取得して更新」を押すと、各タブに反映されます。

## 注意点
- 株価データはYahoo Financeに依存します。429等で取得できない場合、日足（1d）はStooqに自動フォールバックします。
- 指数/暗号資産/ETFは財務データが取得できないため、ROE/ROA/ROICは表示されません。
- 高頻度の取得はYahoo側制限に引っかかる可能性があります。

