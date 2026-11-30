#!/usr/bin/env bash
# Create a private test CA plus certificates for HTTPS, DICOM TLS and one example
# modality client. For production use certificates from your organization's PKI
# (or a public CA for the web name) and keep private keys off shared storage.
#
#   ./scripts/gen-certs.sh pacs.hospital.local [extra-name-or-ip ...]
set -euo pipefail
NAME="${1:-localhost}"; shift || true
OUT="$(cd "$(dirname "$0")/.." && pwd)/deploy/certs"
DAYS="${CERT_DAYS:-825}"
mkdir -p "$OUT/web" "$OUT/dicom" "$OUT/clients"
umask 077

SAN="DNS:$NAME,DNS:localhost,IP:127.0.0.1"
for extra in "$@"; do
  if [[ "$extra" =~ ^[0-9.]+$ ]]; then SAN="$SAN,IP:$extra"; else SAN="$SAN,DNS:$extra"; fi
done

if [ ! -f "$OUT/ca.key" ]; then
  openssl req -x509 -newkey rsa:4096 -sha256 -days 3650 -nodes \
    -keyout "$OUT/ca.key" -out "$OUT/ca.crt" -subj "/CN=AI PACS Test CA" \
    -addext "basicConstraints=critical,CA:TRUE" -addext "keyUsage=critical,keyCertSign,cRLSign"
fi

issue() {  # issue <dir> <cn> <eku> <san>
  local dir="$1" cn="$2" eku="$3" san="$4"
  openssl req -newkey rsa:3072 -sha256 -nodes -keyout "$dir/tls.key" -out "$dir/tls.csr" -subj "/CN=$cn"
  openssl x509 -req -in "$dir/tls.csr" -CA "$OUT/ca.crt" -CAkey "$OUT/ca.key" -CAcreateserial \
    -days "$DAYS" -sha256 -out "$dir/tls.crt" -extfile <(printf "subjectAltName=%s\nextendedKeyUsage=%s\nkeyUsage=critical,digitalSignature,keyEncipherment\nbasicConstraints=CA:FALSE\n" "$san" "$eku")
  rm -f "$dir/tls.csr"
}

issue "$OUT/web" "$NAME" "serverAuth" "$SAN"
issue "$OUT/dicom" "$NAME" "serverAuth,clientAuth" "$SAN"
cp "$OUT/ca.crt" "$OUT/dicom/ca.crt"
mkdir -p "$OUT/clients/example-modality"
issue "$OUT/clients/example-modality" "EXAMPLE_MODALITY" "clientAuth" "DNS:example-modality"

# The web container runs as uid/gid 101 (nginx) and must read its key; Orthanc reads as root.
chmod 755 "$OUT" "$OUT/web" "$OUT/dicom"
chmod 644 "$OUT"/web/tls.crt "$OUT"/dicom/tls.crt "$OUT"/dicom/ca.crt "$OUT/ca.crt"
chmod 600 "$OUT"/dicom/tls.key
if chgrp 101 "$OUT/web/tls.key" 2>/dev/null; then chmod 640 "$OUT/web/tls.key"; else chmod 644 "$OUT/web/tls.key"; fi
echo "Certificates written to $OUT (CA private key: $OUT/ca.key - keep it offline)"
