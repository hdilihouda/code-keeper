FROM python:3.12-slim-trixie AS builder

RUN python -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH

WORKDIR /app
COPY src/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt


FROM python:3.12-slim-trixie

# Debian security updates published after the base image was built (Trivy in
# the pipeline blocks images with fixable HIGH/CRITICAL vulnerabilities).
RUN apt-get update \
    && apt-get upgrade -y --no-install-recommends \
    && rm -rf /var/lib/apt/lists/*

RUN useradd --create-home appuser

# billing-app logs with print(): unbuffered, orders show up in the logs at once.
ENV PATH=/opt/venv/bin:$PATH \
    PYTHONUNBUFFERED=1
WORKDIR /app

COPY --from=builder /opt/venv /opt/venv
COPY src/app ./app
COPY src/server.py .

USER appuser

EXPOSE 8080

HEALTHCHECK --interval=5s --timeout=5s --start-period=15s --retries=10 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/health', timeout=3)" || exit 1

CMD ["python", "server.py"]
