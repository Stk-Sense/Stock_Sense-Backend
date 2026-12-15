# Build context: repository root (Stock_Sense-Backend)
# One image, two roles: the API by default, and the worker via a command override.
FROM python:3.12-slim AS builder

WORKDIR /build
COPY libs/common-py libs/common-py
COPY libs/engine libs/engine
COPY libs/strategy-dsl libs/strategy-dsl
COPY services/backtest-service/requirements.txt requirements.txt
RUN pip install --no-cache-dir --prefix=/install \
    ./libs/common-py ./libs/engine ./libs/strategy-dsl -r requirements.txt

FROM python:3.12-slim AS runner

WORKDIR /app
# The data store is created here so that whichever service first mounts the shared
# named volume, it comes up owned by appuser and the market data service can write to it.
RUN useradd -m -u 1000 appuser && mkdir -p /app/data_store && chown -R appuser:appuser /app
COPY --from=builder /install /usr/local
COPY services/backtest-service/app /app/app

USER appuser
ENV PYTHONUNBUFFERED=1
EXPOSE 8003
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8003"]
