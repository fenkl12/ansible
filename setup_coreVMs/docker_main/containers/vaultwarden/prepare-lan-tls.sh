#!/usr/bin/env bash
set -euo pipefail
umask 077

tls_directory=${1:?Usage: bash prepare-lan-tls.sh /path/to/vaultwarden/tls}
server_ip=10.0.10.30
mkdir -p -- "$tls_directory"
tls_directory=$(cd -- "$tls_directory" && pwd)
ca="$tls_directory/ca"
server="$tls_directory/server"

exec 9>"$tls_directory/.lock"
flock 9
staging=$(mktemp -d "$tls_directory/.staging.XXXXXXXX")
trap 'rm -rf -- "$staging"' EXIT

if [[ ! -d "$ca" ]]; then
  mkdir "$staging/ca"
  openssl req -x509 -newkey rsa:3072 -noenc -sha256 -days 3650 \
    -subj '/CN=Vaultwarden LAN CA' \
    -addext 'basicConstraints=critical,CA:TRUE,pathlen:0' \
    -addext 'keyUsage=critical,keyCertSign,cRLSign' \
    -keyout "$staging/ca/ca.key" -out "$staging/ca/ca.crt"
  mv -T -- "$staging/ca" "$ca"
fi

if [[ -s "$server/key.pem" ]] &&
  openssl x509 -in "$server/cert.pem" -noout -checkend 2592000 >/dev/null 2>&1 &&
  openssl verify -CAfile "$ca/ca.crt" -verify_ip "$server_ip" -purpose sslserver "$server/cert.pem" >/dev/null 2>&1 &&
  cmp -s <(openssl x509 -in "$server/cert.pem" -noout -pubkey) \
    <(openssl pkey -in "$server/key.pem" -pubout); then
  printf '%s\n' "$ca/ca.crt"
  exit 0
fi

cat > "$staging/extensions" <<EOF
basicConstraints=critical,CA:FALSE
keyUsage=critical,digitalSignature,keyEncipherment
extendedKeyUsage=serverAuth
subjectAltName=IP:$server_ip
EOF
openssl req -new -newkey rsa:2048 -noenc -sha256 -subj "/CN=$server_ip" \
  -keyout "$staging/key.pem" -out "$staging/server.csr"
openssl x509 -req -in "$staging/server.csr" -CA "$ca/ca.crt" -CAkey "$ca/ca.key" \
  -set_serial "0x$(openssl rand -hex 16)" -sha256 -days 365 \
  -extfile "$staging/extensions" -out "$staging/cert.pem"
openssl verify -CAfile "$ca/ca.crt" -verify_ip "$server_ip" -purpose sslserver \
  "$staging/cert.pem" >&2
mkdir -p -- "$server"
mv -f -- "$staging/key.pem" "$staging/cert.pem" "$server/"
printf '%s\n' "$ca/ca.crt"
