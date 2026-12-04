# Streamlit dashboard image.
# Data and model output are NOT baked into the image; mount them at runtime:
#   docker run --rm -p 8501:8501 \
#     -v "$PWD/data:/app/data:ro" \
#     -v "$PWD/artifacts/forecasting:/app/artifacts/forecasting:ro" \
#     nyc-taxi-dashboard
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    DASHBOARD_DATA_DIR=/app/data \
    DASHBOARD_FORECAST_DIR=/app/artifacts/forecasting \
    STREAMLIT_BROWSER_GATHER_USAGE_STATS=false

WORKDIR /app

COPY requirements-dashboard.txt .
RUN pip install -r requirements-dashboard.txt

# Only the code the dashboard needs. The assistant module is read-only.
# The dashboard calls its offline query API. No API key is required for
# that path. A live OpenAI call is optional and is not the image default.
COPY src/dashboard ./src/dashboard
COPY src/assistant ./src/assistant

RUN useradd --create-home appuser \
    && mkdir -p /app/data /app/artifacts/forecasting \
    && chown -R appuser /app/data /app/artifacts
USER appuser

EXPOSE 8501

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8501/_stcore/health')" || exit 1

CMD ["streamlit", "run", "src/dashboard/app.py", \
     "--server.address=0.0.0.0", "--server.port=8501", "--server.headless=true"]
