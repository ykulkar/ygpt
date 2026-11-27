FROM python:3.12-slim
RUN pip install --no-cache-dir fastapi==0.115.* "uvicorn[standard]==0.32.*" python-multipart httpx pillow pillow-heif
COPY app /app
RUN python /app/make_icons.py
WORKDIR /app
CMD ["uvicorn", "main:app", "--host", "127.0.0.1", "--port", "3020", "--proxy-headers", "--forwarded-allow-ips=127.0.0.1"]
