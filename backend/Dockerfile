FROM python:3.13-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 DJANGO_SETTINGS_MODULE=runtime
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && pip check
COPY *.py cases.json review.json ./
COPY api/__init__.py api/apps.py api/models.py ./api/
COPY api/migrations ./api/migrations
USER 10001
EXPOSE 8000
CMD ["uvicorn","main:app","--host","0.0.0.0","--port","8000","--no-access-log","--no-proxy-headers","--limit-concurrency","64"]
