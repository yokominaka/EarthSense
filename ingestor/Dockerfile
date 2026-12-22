FROM python:3.12.8-slim

# Install cron so the short-lived ingestor runs on a schedule
RUN apt-get update \
    && apt-get install -y --no-install-recommends cron \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY run_once.py /app/run_once.py
COPY entrypoint.sh /app/entrypoint.sh

# Normalize line endings in case Windows Git checked out CRLF
RUN sed -i 's/\r$//' /app/entrypoint.sh && chmod +x /app/entrypoint.sh

CMD ["/app/entrypoint.sh"]
