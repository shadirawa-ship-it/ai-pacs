FROM node:22-alpine AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY . .
RUN npm run build

# Unprivileged nginx: runs as uid 101, listens on 8080 (HTTP) / 8443 (HTTPS)
FROM nginxinc/nginx-unprivileged:1.29-alpine
USER root
# Pick up Alpine security fixes released after the base image was built; curl is unused
# hadolint ignore=DL3018
RUN apk upgrade --no-cache && (apk del --no-cache curl || true) \
    && rm -f /etc/nginx/conf.d/default.conf \
    && mkdir -p /etc/nginx/certs \
    && chown -R nginx:nginx /etc/nginx/conf.d
COPY nginx/http.conf.template /etc/nginx/templates/http.conf.template
COPY nginx/pacs/ /etc/nginx/pacs/
COPY --chmod=0755 nginx/pacs/10-pacs-tls.sh /docker-entrypoint.d/10-pacs-tls.sh
COPY --from=build /app/dist /usr/share/nginx/html
USER 101
ENV NGINX_ENVSUBST_FILTER=ORTHANC_
EXPOSE 8080 8443
HEALTHCHECK --interval=30s --timeout=3s CMD wget -q -O /dev/null http://127.0.0.1:8080/healthz || exit 1
