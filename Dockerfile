FROM python:3.12-slim
WORKDIR /app
RUN pip install --no-cache-dir "fastapi>=0.110,<0.130" "uvicorn>=0.29,<0.40" "pytest>=7,<10"
RUN useradd --uid 10001 --create-home patchbay && mkdir -p /app/var && chown patchbay /app/var
COPY ticketpilot ./ticketpilot
COPY policy.json review.json ./
COPY issues ./issues
COPY recordings ./recordings
COPY sample_repo ./sample_repo
COPY evals ./evals
ENV PATCHBAY_SERVICE=1 PATCHBAY_DB=/app/var/service.db PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
USER 10001
EXPOSE 8000
CMD ["uvicorn", "ticketpilot.api:app", "--host", "0.0.0.0", "--port", "8000", "--timeout-graceful-shutdown", "20"]
