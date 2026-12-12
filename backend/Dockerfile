
FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN addgroup --system peaops && adduser --system --ingroup peaops peaops
WORKDIR /app
COPY requirements.runtime.lock .
RUN pip install --no-cache-dir --require-hashes -r requirements.runtime.lock
COPY alembic.ini .
COPY alembic ./alembic
COPY app ./app
COPY scripts_bootstrap_admin.py .
RUN chown -R peaops:peaops /app
USER peaops
EXPOSE 8000
CMD ["uvicorn","app.main:app","--host","0.0.0.0","--port","8000"]
