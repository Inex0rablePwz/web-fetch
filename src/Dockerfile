FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends curl ca-certificates && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir flask requests readability-lxml markdownify lxml_html_clean
COPY server.py /app/server.py
WORKDIR /app
CMD ["python", "server.py"]
