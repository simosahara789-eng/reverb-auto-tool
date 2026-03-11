FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt
RUN python -m playwright install --with-deps chromium

COPY . .

CMD sh -c "streamlit run app.py --server.address=0.0.0.0 --server.port=${PORT:-8501}"
