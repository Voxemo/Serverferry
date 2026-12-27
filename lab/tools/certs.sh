#!/bin/sh
# Lab CA, registry certificate and htpasswd file. The CA is kept once created.
set -eu
cd /certs
if [ ! -s registry.crt ]; then
    openssl req -x509 -newkey rsa:2048 -nodes -days 3650 -subj "/CN=Serverferry Lab CA" \
        -addext "basicConstraints=critical,CA:TRUE" -addext "keyUsage=critical,keyCertSign,cRLSign" \
        -keyout ca.key -out ca.crt
    openssl req -newkey rsa:2048 -nodes -subj "/CN=registry.lab.test" \
        -keyout registry.key -out registry.csr
    printf 'subjectAltName=DNS:registry.lab.test\nextendedKeyUsage=serverAuth\nbasicConstraints=CA:FALSE\n' > ext
    openssl x509 -req -in registry.csr -CA ca.crt -CAkey ca.key -CAcreateserial \
        -days 3650 -extfile ext -out registry.crt
    rm -f registry.csr ext
fi
# The registry re-reads this file when it changes.
htpasswd -Bbc htpasswd "$LAB_REGISTRY_USER" "$LAB_REGISTRY_PASSWORD"
