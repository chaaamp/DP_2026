FROM python:3.11-slim

WORKDIR /app

COPY shared /app/shared
COPY services/gateway/requirements.txt /app/requirements.txt
COPY services/gateway/main.py /app/main.py

RUN pip install --no-cache-dir -r requirements.txt

ENV PYTHONPATH=/app
ENV PYTHONUNBUFFERED=1

EXPOSE 8000

CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
