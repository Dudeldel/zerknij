# Inno Setup 6 under Wine, headless, for `build.py` (Windows installer, plan I0 / LB4).
# The build context holds only the Inno Setup installer, checked by build.py against its pinned
# SHA-256 before `docker build`. The Wine prefix belongs to root: run the container as root.
FROM debian:trixie-slim@sha256:f6b08b09a05725f9431502d3b5714f5c4576e82c1a84fa1debe0c24a7e0c3ec4
ENV DEBIAN_FRONTEND=noninteractive WINEDEBUG=-all WINEPREFIX=/opt/wine WINEARCH=win32
RUN dpkg --add-architecture i386 \
 && apt-get update \
 && apt-get install -y --no-install-recommends wine wine32 xvfb xauth ca-certificates \
 && rm -rf /var/lib/apt/lists/*
COPY innosetup-6.7.4.exe /tmp/innosetup.exe
RUN xvfb-run -a wineboot -i 2>/dev/null; \
    xvfb-run -a wine /tmp/innosetup.exe /VERYSILENT /SUPPRESSMSGBOXES /NORESTART /SP- \
 && wineserver -w; rm /tmp/innosetup.exe; \
    test -f "/opt/wine/drive_c/Program Files/Inno Setup 6/ISCC.exe"
ENV ISCC="/opt/wine/drive_c/Program Files/Inno Setup 6/ISCC.exe"
WORKDIR /work
