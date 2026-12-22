FROM python:3.12.8-slim

WORKDIR /app
COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY regions.py /app/regions.py
COPY cleaner.py /app/cleaner.py
COPY usgs_parser.py /app/usgs_parser.py
COPY eonet_parser.py /app/eonet_parser.py
COPY csv_parser.py /app/csv_parser.py
COPY main.py /app/main.py

EXPOSE 8001
CMD ["python", "-u", "/app/main.py"]
