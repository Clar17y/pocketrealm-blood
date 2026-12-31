#!/bin/bash
# Fetches the Blood compiler, its packages and the C library for encryption into `deps`, each checked against a fixed
# checksum. Afterwards nothing needs the network any more:
#     bash tools/docker/fetch.sh && docker build -t blood-tools:0.0.28 -f tools/docker/Dockerfile deps
set -euo pipefail
cd "$(dirname "$0")/../.."
VERSION=0.0.28
COMMIT=c3b7430d145ebedb7248e0b92a86780d14c8c211
COMPILER=6722f48ec0407017595c0539682077132385607710f1657e3766884a6483365b
# The same as in the Dockerfile. The package crypto.awslc names it too.
AWSLC=eca8d3abe9fdde789e2a13c6585b7289cbd0a63378c9756216a3efc41cf80597

get() { # ADDRESS FILE CHECKSUM
    [ -f "$2" ] || curl -fL --proto '=https' -o "$2" "$1"
    echo "$3  $2" | sha256sum -c
}

mkdir -p deps/compiler deps/awslc
get "https://github.com/anomalyco/blood/releases/download/v$VERSION/blood-$VERSION-linux-x86_64.tar.gz" \
    "deps/compiler/blood-$VERSION-linux-x86_64.tar.gz" $COMPILER
get "https://anoma.ly/release/awslc/files/$AWSLC/awslc-5.19.0-1-linux-x64.tar.gz" deps/awslc/awslc-5.19.0-1-linux-x64.tar.gz $AWSLC
if [ ! -d deps/compiler/unpacked ]; then
    mkdir deps/compiler/unpacked
    tar -xzf "deps/compiler/blood-$VERSION-linux-x86_64.tar.gz" -C deps/compiler/unpacked
fi
[ -d deps/blood-src ] || git clone -c core.autocrlf=false --depth 1 --branch "v$VERSION" https://github.com/anomalyco/blood deps/blood-src
[ "$(git -C deps/blood-src rev-parse HEAD)" = $COMMIT ] || { echo "deps/blood-src is not at the commit $COMMIT"; exit 1; }
echo 'compiler/*.tar.gz' > deps/.dockerignore
