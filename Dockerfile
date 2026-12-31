# syntax=docker/dockerfile:1

# Two images. Both download what they need, and each download is checked against a fixed checksum.
# The server alone, for a host, see HOSTING.md:
#     docker build -t realm-blood .
# The Blood compiler with its packages, see README.md:
#     docker build -t blood-tools:0.0.28 --target tools .

# The C library for encryption. The package `crypto.awslc` names this checksum too.
ARG AWSLC=eca8d3abe9fdde789e2a13c6585b7289cbd0a63378c9756216a3efc41cf80597

FROM scratch AS downloads
ARG AWSLC
ADD --checksum=sha256:6722f48ec0407017595c0539682077132385607710f1657e3766884a6483365b \
    https://github.com/anomalyco/blood/releases/download/v0.0.28/blood-0.0.28-linux-x86_64.tar.gz /blood.tar.gz
ADD --checksum=sha256:$AWSLC https://anoma.ly/release/awslc/files/$AWSLC/awslc-5.19.0-1-linux-x64.tar.gz /awslc.tar.gz
ADD --keep-git-dir=true --checksum=c3b7430d145ebedb7248e0b92a86780d14c8c211 \
    https://github.com/anomalyco/blood.git#v0.0.28 /blood-src

FROM swift:6.2-noble AS tools
ENV BLOOD_CC=clang BLOOD_CPU=x86-64-v3 PATH=/opt/blood:$PATH BLOOD_PKG_OFFICIAL_REPO=/opt/blood-src
COPY --from=downloads /blood-src /opt/blood-src
# The compiler looks in its cache for the C library before it downloads it. So it needs no network later.
ARG AWSLC
RUN --mount=from=downloads,target=/downloads set -e; \
    library=/root/.cache/blood/v1/pkgs/native/$AWSLC; mkdir -p /opt/blood $library; \
    tar -xzf /downloads/blood.tar.gz -C /opt/blood; \
    tar -xzf /downloads/awslc.tar.gz -C $library --strip-components=1; echo $AWSLC > $library/.archive-sha256; \
    git config --system --add safe.directory '*'; blood --version
WORKDIR /work

FROM tools AS build
COPY server/package.blood server/package.lock ./
COPY server/src src
# Nearly every host has a processor with AVX2. For one without it add `--build-arg CPU=generic`.
ARG CPU=x86-64-v3
RUN BLOOD_CPU=$CPU blood build realm.main --release -o /realm
RUN mkdir /licences && cp /opt/blood-src/LICENSE /licences/blood && cp /usr/share/doc/libc6/copyright /licences/libc6 && \
    cp /root/.cache/blood/v1/pkgs/native/*/licenses/* /licences

FROM scratch
# The program needs the C library and nothing else. `nsswitch.conf` tells that library to ask a name server.
COPY --from=build /usr/lib/x86_64-linux-gnu/ld-linux-x86-64.so.2 /lib64/
COPY --from=build /usr/lib/x86_64-linux-gnu/libc.so.6 /usr/lib/x86_64-linux-gnu/libm.so.6 /lib/x86_64-linux-gnu/
COPY --from=build /etc/nsswitch.conf /etc/
COPY --from=build /etc/ssl/certs/ca-certificates.crt /etc/ssl/certs/
COPY --from=build /licences /licences
COPY LICENSE THIRD_PARTY.md /licences/
COPY --from=build /realm /
USER 65532:65532
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s CMD ["/realm", "health"]
ENTRYPOINT ["/realm"]
