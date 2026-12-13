FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY ci_engine ./ci_engine
COPY sources ./sources
# Default: the weekly job. The live service runs "python -m ci_engine.server" instead.
CMD ["python", "-m", "ci_engine"]
