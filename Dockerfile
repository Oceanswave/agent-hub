FROM python:3.12-slim-bookworm@sha256:632b142d1919e68b62ff253ce73cec78dc0ea7ae7809f096f50e36311ac3d0b2
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HOME=/tmp FASTMCP_ENABLE_RICH_LOGGING=false FASTMCP_SHOW_SERVER_BANNER=false HUB_DATA=/data
WORKDIR /srv
COPY requirements.txt .
RUN python -m pip install --disable-pip-version-check --no-cache-dir --require-hashes --only-binary=:all: -r requirements.txt && mkdir /ipc && chown 10001:10001 /ipc
COPY agenthub/ agenthub/
USER 10001:10001
CMD ["python", "-m", "agenthub", "gateway"]
