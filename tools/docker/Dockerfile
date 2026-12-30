# The Blood compiler with its packages. Build it with the folder `deps` as context, see README.md.
FROM swift:6.2-noble
ENV BLOOD_CC=clang BLOOD_CPU=x86-64-v3 PATH=/opt/blood:$PATH BLOOD_PKG_OFFICIAL_REPO=/opt/blood-src
COPY compiler/unpacked /opt/blood
COPY blood-src /opt/blood-src
COPY awslc /opt/awslc
RUN chmod +x /opt/blood/blood /opt/blood/blood-dev && git config --system --add safe.directory '*' && blood --version
WORKDIR /work
