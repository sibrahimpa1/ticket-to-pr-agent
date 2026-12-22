FROM python:3.12-slim
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends patch && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir "fastapi<0.130" "uvicorn<0.40" pytest
RUN useradd -m patchbay
COPY ticketpilot ./ticketpilot
COPY policy.json ./
COPY issues ./issues
COPY recordings ./recordings
COPY sample_repo ./sample_repo
COPY evals ./evals
ENV PATCHBAY_SERVICE=1 PATCHBAY_DB=/app/var/service.db
RUN mkdir -p /app/var && chown patchbay /app/var
USER patchbay
EXPOSE 8000
CMD ["uvicorn", "ticketpilot.api:app", "--host", "0.0.0.0", "--port", "8000"]
