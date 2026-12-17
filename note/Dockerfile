# NoteVLM backend(LMS サーバー用、GPU なし)。
# vLLM / Ollama は AI サーバーを HTTP で呼ぶだけなので、CUDA のイメージは不要。
# ビルドの起点(context)は note/ フォルダ。
# Python 3.10 は 2026年10月でサポートが終わったため、3.12 を使う(サポートは 2028年10月まで)。
FROM python:3.12-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

# opencv-python-headless が使う共有ライブラリ
RUN apt-get update \
    && apt-get install -y --no-install-recommends libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

# root では動かさない(コードの実行を許してしまう不具合があっても、被害を小さくする)
RUN useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin app

COPY requirements.txt ./requirements.txt
RUN python -m pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -r requirements.txt

COPY app ./app

# アップロード画像などの置き場。中身は compose のボリュームでつなぐ(空のボリュームには、この持ち主が引き継がれる)。
RUN mkdir -p /app/storage && chown -R app:app /app

USER app

EXPOSE 8003

CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8003"]