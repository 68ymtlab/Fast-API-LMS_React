# NoteVLM backend(LMS サーバー用、GPU なし)。
# vLLM / Ollama は AI サーバーを HTTP で呼ぶだけなので、CUDA のイメージは不要。
# ビルドの起点(context)は note/ フォルダ。
FROM python:3.10-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

# opencv-python-headless が使う共有ライブラリ
RUN apt-get update \
    && apt-get install -y --no-install-recommends libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app

# アップロード画像などの置き場。中身は compose のボリュームでつなぐ。
RUN mkdir -p /app/storage

EXPOSE 8003

CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8003"]