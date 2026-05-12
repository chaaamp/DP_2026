FROM python:3.11-slim

WORKDIR /app

COPY shared /app/shared
COPY services/assistant/requirements.txt /app/requirements.txt
COPY services/assistant/main.py /app/main.py
COPY services/assistant/intent_classifier.py /app/intent_classifier.py
COPY services/assistant/rag.py /app/rag.py

RUN pip install --no-cache-dir -r requirements.txt

ENV PYTHONPATH=/app
ENV PYTHONUNBUFFERED=1

VOLUME ["/models"]
EXPOSE 8003

CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8003"]
