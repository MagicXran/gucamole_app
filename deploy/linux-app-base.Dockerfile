ARG BASE_IMAGE=debian:bookworm-slim
FROM ${BASE_IMAGE}

ENV DEBIAN_FRONTEND=noninteractive \
    DISPLAY=:99 \
    APPIMAGE_EXTRACT_AND_RUN=1

RUN if [ -f /etc/apt/sources.list.d/debian.sources ]; then \
        sed -i 's|http://deb.debian.org|https://mirrors.tuna.tsinghua.edu.cn|g' /etc/apt/sources.list.d/debian.sources; \
    elif [ -f /etc/apt/sources.list ]; then \
        sed -i 's|http://deb.debian.org|https://mirrors.tuna.tsinghua.edu.cn|g' /etc/apt/sources.list; \
    fi \
    && apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates \
        curl \
        xvfb \
        openbox \
        x11vnc \
        xterm \
        openssh-server \
        libgl1 \
        libglib2.0-0 \
        libgomp1 \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir -p /run/sshd /etc/ssh /workspace /output /app_pkg \
    && ssh-keygen -A \
    && (id -u simuser >/dev/null 2>&1 || useradd -m -u 10001 -s /bin/bash simuser) \
    && chown -R simuser:simuser /workspace /output

COPY deploy/linux-app-entrypoint.sh /usr/local/bin/linux-app-entrypoint.sh
RUN chmod 0755 /usr/local/bin/linux-app-entrypoint.sh

WORKDIR /workspace
EXPOSE 5900 2222
ENTRYPOINT ["/usr/local/bin/linux-app-entrypoint.sh"]
