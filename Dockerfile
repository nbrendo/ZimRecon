FROM python:3.11-slim-bookworm
ARG WITH_SPARK=0
RUN if [ "$WITH_SPARK" = "1" ]; then apt-get update && apt-get install -y --no-install-recommends openjdk-17-jre-headless && rm -rf /var/lib/apt/lists/*; fi
WORKDIR /app
COPY requirements.txt requirements-spark.txt ./
RUN pip install --no-cache-dir -r "$([ "$WITH_SPARK" = "1" ] && echo requirements-spark.txt || echo requirements.txt)"
COPY . .
RUN useradd --create-home app && mkdir -p data && chown -R app data
USER app
CMD ["uvicorn", "zimrecon.api:app", "--host", "0.0.0.0", "--port", "8000"]
