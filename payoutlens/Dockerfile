FROM python:3.12-slim-bookworm
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 \
    PAYOUT_CONTAINER=1 PORT=10000 PAYOUT_DEMO_ONLY=1 PAYOUT_DB=/tmp/payoutlens/guest.db
RUN apt-get update && apt-get install -y --no-install-recommends \
    tesseract-ocr tesseract-ocr-eng libgomp1 \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 studio
WORKDIR /srv/payoutlens
COPY requirements.txt .
RUN python -m pip install --no-cache-dir --disable-pip-version-check -r requirements.txt
COPY *.py ./
COPY data ./data
COPY examples ./examples
COPY vendor ./vendor
COPY web ./web
USER studio
EXPOSE 10000
CMD ["python","app.py"]
