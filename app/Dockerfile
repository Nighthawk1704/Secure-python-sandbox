FROM python:3.12-slim
WORKDIR /app

# Copy the official docker CLI binary (the docker.io apt package no longer
# bundles a usable CLI on modern Debian). We only need the client, not engine.
COPY --from=docker:cli /usr/local/bin/docker /usr/local/bin/docker

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
