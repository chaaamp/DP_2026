FROM python:3.11-slim

WORKDIR /app

COPY shared /app/shared
COPY services/telegram_bot/requirements.txt /app/requirements.txt
COPY services/telegram_bot/main.py /app/main.py

RUN pip install --no-cache-dir -r requirements.txt

ENV PYTHONPATH=/app
ENV PYTHONUNBUFFERED=1

CMD ["python", "main.py"]
