# syntax=docker/dockerfile:1
# Build from the repository root: docker build -f docs/Dockerfile .
FROM python:3.14-slim-bookworm@sha256:b295aff0442bf828c71e01c8e6f4eab2076635fd84acc31099132efda6baffb7 AS build
WORKDIR /src
COPY openapi.json ./
COPY docs/build.py ./docs/
COPY docs/site ./docs/site
RUN python docs/build.py /out/public

FROM nginxinc/nginx-unprivileged:1.31.7-alpine@sha256:b5047b9b76845eac124358373c6852377c52e4b05834a47647e955dd91cb8f1e
COPY docs/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /out/security-headers.conf /etc/nginx/security-headers.conf
COPY --from=build /out/public /usr/share/nginx/html
USER 101
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=3s --retries=3 CMD ["wget", "-q", "-O", "/dev/null", "http://127.0.0.1:8080/healthz"]
