FROM docker.io/library/python:3.13-alpine3.23@sha256:bf88c40985006a79ca25458159a4da1dffc457f9ae234e948b2d6df56ca5ebd2 AS builder
WORKDIR /build
COPY requirements.txt .
RUN pip install --no-cache-dir --no-deps --only-binary=:all: --target=/deps -r requirements.txt

FROM docker.io/library/python:3.13-alpine@sha256:b47659d21a60135f52f162f9a9234784dcef99bdbaf6cd57c8486bfd0eddb29d
RUN python -m pip uninstall -y pip && rm -rf /usr/local/lib/python3.13/ensurepip
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/app/deps
WORKDIR /app
COPY --from=builder /deps ./deps
COPY server.py .
USER 1001
EXPOSE 8090
CMD ["python", "server.py"]
