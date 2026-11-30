#!/bin/sh
# Pick the server block before nginx starts: HTTPS when TLS_ENABLED=true.
set -eu
if [ "${TLS_ENABLED:-false}" = "true" ]; then
    if [ ! -r /etc/nginx/certs/tls.crt ] || [ ! -r /etc/nginx/certs/tls.key ]; then
        echo "TLS_ENABLED=true but /etc/nginx/certs/tls.crt or tls.key is missing" >&2
        exit 1
    fi
    cp /etc/nginx/pacs/server-https.conf /etc/nginx/conf.d/zz-server.conf
    echo "AI PACS: HTTPS enabled"
else
    cp /etc/nginx/pacs/server-http.conf /etc/nginx/conf.d/zz-server.conf
    echo "AI PACS: plain HTTP (set TLS_ENABLED=true for HTTPS)"
fi
