FROM python:3.11-slim

WORKDIR /app

COPY shared /app/shared
COPY services/banking/requirements.txt /app/requirements.txt
COPY services/banking/main.py /app/main.py

RUN pip install --no-cache-dir -r requirements.txt

ENV PYTHONPATH=/app
ENV PYTHONUNBUFFERED=1

EXPOSE 8002

CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8002"]
