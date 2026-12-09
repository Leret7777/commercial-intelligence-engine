FROM python:3.12-slim
WORKDIR /app
COPY ci_engine ./ci_engine
COPY sources ./sources
ENTRYPOINT ["python", "-m", "ci_engine"]
