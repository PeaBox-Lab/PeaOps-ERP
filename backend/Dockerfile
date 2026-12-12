
FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7 AS runtime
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
