# Exposure stage 4: the HTTP service (amendments, withdrawals, late scans,
# known reads, acceptances) and the operations dashboard.
#
# Built with outbound network (pip install); the container itself makes no
# outbound connections at run time. `PORT` selects the listening port and the
# state directory `/data` keeps state across a restart of the container.
# `GET /dashboard` is served by the same process; the page loads nothing from
# another host.

FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PORT=8080 \
    EXPOSURE_DATA_DIR=/data

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
RUN mkdir -p /data

EXPOSE 8080

CMD ["sh", "-c", "exec python -m uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8080}"]
