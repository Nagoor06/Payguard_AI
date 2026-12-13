FROM python:3.12-slim-bookworm AS base
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1
RUN apt-get update && apt-get install -y --no-install-recommends \
    tesseract-ocr tesseract-ocr-eng libgomp1 \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 studio
WORKDIR /srv/payoutlens
COPY requirements.txt .
RUN python -m pip install --no-cache-dir --disable-pip-version-check -r requirements.txt

FROM base AS checks
COPY requirements-test.txt .
RUN python -m pip install --no-cache-dir --disable-pip-version-check -r requirements-test.txt
COPY *.py ./
COPY data ./data
COPY examples ./examples
COPY vendor ./vendor
COPY web ./web
COPY tests ./tests
USER studio
RUN python ci.py && touch /tmp/checks-passed

FROM base AS release
ENV PAYOUT_CONTAINER=1 PORT=10000 PAYOUT_DEMO_ONLY=1 PAYOUT_DB=/tmp/payoutlens/guest.db
COPY --from=checks /tmp/checks-passed /srv/payoutlens/checks-passed
COPY *.py ./
COPY data ./data
COPY examples ./examples
COPY vendor ./vendor
COPY web ./web
USER studio
EXPOSE 10000
CMD ["python","app.py"]
