FROM python:3.12-slim
RUN pip install --no-cache-dir requests==2.32.3 google-auth==2.36.0 tzdata && useradd -u 10001 -M copilot
WORKDIR /app
COPY copilot.py places_override.json ./
COPY sim/ ./sim/
USER 10001
ENV DATA_DIR=/data SECRETS_DIR=/secrets PYTHONUNBUFFERED=1
CMD ["python", "copilot.py", "run"]
