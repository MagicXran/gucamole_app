FROM debian:bookworm-slim

ENV DEBIAN_FRONTEND=noninteractive \
    DISPLAY=:99 \
    APPIMAGE_EXTRACT_AND_RUN=1

RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    curl \
    xvfb \
    openbox \
    x11vnc \
    libgl1 \
    libglib2.0-0 \
    libxkbcommon-x11-0 \
    libqt5widgets5 \
    libqt5gui5 \
    libqt5core5a \
    libgomp1 \
    && rm -rf /var/lib/apt/lists/*

RUN useradd -m -u 10001 -s /bin/bash simuser

COPY deploy/linux-app-entrypoint.sh /usr/local/bin/linux-app-entrypoint.sh
RUN chmod 0755 /usr/local/bin/linux-app-entrypoint.sh

USER simuser
WORKDIR /workspace
EXPOSE 5900
ENTRYPOINT ["/usr/local/bin/linux-app-entrypoint.sh"]
