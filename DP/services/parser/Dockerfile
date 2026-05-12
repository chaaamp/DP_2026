FROM python:3.11-slim

WORKDIR /app

COPY shared /app/shared
COPY services/parser/requirements.txt /app/requirements.txt
COPY services/parser/main.py /app/main.py
COPY services/parser/myfin_parser.py /app/myfin_parser.py
COPY services/parser/promotions_parser.py /app/promotions_parser.py

RUN pip install --no-cache-dir -r requirements.txt

ENV PYTHONPATH=/app
ENV PYTHONUNBUFFERED=1

EXPOSE 8004

CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8004"]
