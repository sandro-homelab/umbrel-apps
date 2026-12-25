FROM python:3.13-slim@sha256:8ecf205d1da0963036b80808e1d91b2a92c6eb305ecf9e663b5b4934e33d0f1f
# Chromium prints the PDFs, Tesseract reads nutrition labels.
RUN apt-get update \
 && apt-get install -y --no-install-recommends chromium tesseract-ocr fonts-liberation fonts-dejavu-core \
 && rm -rf /var/lib/apt/lists/* \
 && pip install --no-cache-dir pillow==13.0.0
WORKDIR /app
COPY *.py index.html ./
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUTF8=1 HOME=/tmp OMP_THREAD_LIMIT=2 \
    MEAL_PLANNER_DATA=/data MEAL_PLANNER_VAULT=/vault MEAL_PLANNER_PORT=5002 BIND=0.0.0.0 CHROME=/usr/bin/chromium
USER 1000:1000
CMD ["python3", "server.py"]
