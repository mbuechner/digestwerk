FROM docker.io/library/python:3.15-alpine3.23@sha256:32f06114a111c2467804d06194c5584f16804a78cfaf427fb1fcbb0b3391d0f1 AS builder
WORKDIR /build
COPY requirements.txt .
RUN pip install --no-cache-dir --no-deps --only-binary=:all: --target=/deps -r requirements.txt

FROM docker.io/library/python:3.15-alpine@sha256:f45f653bdb4fe612ace86462b88f185fbcd54d2a000bff80be87fc09e1605732
RUN python -m pip uninstall -y pip && rm -rf /usr/local/lib/python3.13/ensurepip
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/app/deps
WORKDIR /app
COPY --from=builder /deps ./deps
COPY server.py .
USER 1001
EXPOSE 8090
CMD ["python", "server.py"]
