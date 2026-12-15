# Build context: repository root (Stock_Sense-Backend)
FROM python:3.12-slim AS builder

WORKDIR /build
COPY libs/common-py libs/common-py
COPY libs/engine libs/engine
COPY libs/strategy-dsl libs/strategy-dsl
COPY services/strategy-service/requirements.txt requirements.txt
RUN pip install --no-cache-dir --prefix=/install \
    ./libs/common-py ./libs/engine ./libs/strategy-dsl -r requirements.txt

FROM python:3.12-slim AS runner

WORKDIR /app
RUN useradd -m -u 1000 appuser && chown appuser:appuser /app
COPY --from=builder /install /usr/local
COPY services/strategy-service/app /app/app

USER appuser
ENV PYTHONUNBUFFERED=1
EXPOSE 8002
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8002"]
