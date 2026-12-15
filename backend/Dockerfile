
FROM python:3.15-slim@sha256:b70a7fb3e60ceaf202ec9643be7d05cfddd334840ec58c54cda64242d743e41d AS runtime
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
