FROM python:3.11-slim

# コンテナ内の作業ディレクトリ
WORKDIR /app

# 依存を先に入れる（キャッシュ効く）
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# アプリ本体
COPY app.py .

# Streamlitのポート
EXPOSE 8501

# Streamlitをコンテナ内で外部公開できるように
CMD ["streamlit", "run", "app.py", "--server.address=0.0.0.0", "--server.port=8501"]
