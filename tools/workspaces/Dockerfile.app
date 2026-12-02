FROM ubuntu:24.04
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends \
    python3 python3-dev git ca-certificates tini socat build-essential libegl1 libgl1 libglib2.0-0 libgomp1 \
    libsm6 libxrender1 libxext6 libvulkan1 libglfw3 libosmesa6 ffmpeg \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd -g 65532 tieract && useradd -u 65532 -g 65532 -M tieract
COPY app_entry.py source_contract.py source_migration.py /opt/tieract/
USER 65532:65532
ENTRYPOINT ["/usr/bin/tini", "-g", "--", "/usr/bin/python3", "-I", "/opt/tieract/app_entry.py"]
