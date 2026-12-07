# Linux build of Glide (PyInstaller). glibc 2.36 (Debian 12): runs on Ubuntu 22.04+, Fedora 37+, current Arch.
FROM python:3.13-slim-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends \
        binutils gcc libc6-dev linux-libc-dev libgl1 libegl1 libxkbcommon0 libxkbcommon-x11-0 libfontconfig1 libdbus-1-3 libglib2.0-0 \
        libxcb-cursor0 libxcb-icccm4 libxcb-keysyms1 libxcb-shape0 libxcb-xinerama0 libxcb-randr0 \
        libxcb-render-util0 libxcb-image0 libudev1 \
    && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir hidapi PySide6 evdev pyinstaller
WORKDIR /src
