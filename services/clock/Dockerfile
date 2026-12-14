FROM docker.io/library/node:24-alpine3.23@sha256:5628fc5dfc8988bba1d56977ef27a39c4d42e3f33f6cf59c207e19e1379c8b35 AS builder
WORKDIR /app
COPY package*.json ./
RUN npm ci --omit=dev --ignore-scripts --no-audit --no-fund

FROM docker.io/library/node:24-alpine@sha256:0b019592717d952c939500c73f855a8441f7b6d0b9ad4b4cdcaf086c7de477c4
# The service only uses node. Package managers are needed in the builder.
RUN rm -rf /usr/local/lib/node_modules /opt/yarn-* && \
    rm -f /usr/local/bin/npm /usr/local/bin/npx /usr/local/bin/corepack /usr/local/bin/yarn /usr/local/bin/yarnpkg
WORKDIR /app
COPY --from=builder /app/node_modules ./node_modules
COPY server.js ./
USER 1001
EXPOSE 8080
CMD ["node", "server.js"]
