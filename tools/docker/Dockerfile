# The Blood compiler with its packages. Build it with the folder `deps` as context, see README.md.
FROM swift:6.2-noble
ENV BLOOD_CC=clang BLOOD_CPU=x86-64-v3 PATH=/opt/blood:$PATH BLOOD_PKG_OFFICIAL_REPO=/opt/blood-src
COPY compiler/unpacked /opt/blood
COPY blood-src /opt/blood-src
COPY awslc /opt/awslc
RUN chmod +x /opt/blood/blood /opt/blood/blood-dev && git config --system --add safe.directory '*' && blood --version
# The compiler looks here before it downloads the native library of `tls.awslc` and `crypto.awslc`. So it needs no network.
ARG AWSLC=eca8d3abe9fdde789e2a13c6585b7289cbd0a63378c9756216a3efc41cf80597
RUN set -e; place=/root/.cache/blood/v1/pkgs/native/$AWSLC; archive=/opt/awslc/awslc-5.19.0-1-linux-x64.tar.gz; \
    echo "$AWSLC  $archive" | sha256sum -c; mkdir -p $place; tar -xzf $archive -C $place --strip-components=1; \
    echo $AWSLC > $place/.archive-sha256; ls -a $place
WORKDIR /work
