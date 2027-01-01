# Готовый образ даёт только ffmpeg и sanjuuni: его Python 3.10 слишком стар для нового yt-dlp.
FROM ghcr.io/cc-youcube/youcube:latest AS media

FROM python:3.12-alpine3.23

# deno нужен yt-dlp для YouTube
RUN apk add --no-cache deno patch libgcc libstdc++ libgomp expat pcre2

COPY --from=media /usr/local/bin/ffmpeg /usr/local/bin/ffprobe /usr/local/bin/sanjuuni /usr/local/bin/
COPY --from=media /usr/local/lib /opt/media/lib
COPY --from=media /usr/lib/libPoco*.so* /usr/lib/

# Чтобы обновить yt-dlp, поменяйте версию здесь
RUN pip install --no-cache-dir "yt-dlp[default]==2026.12.12" "sanic~=25.3.0" "spotipy~=2.25.1"

WORKDIR /opt/server
COPY video-fps.patch /tmp/
COPY update.lua youcube.lua youcubeapi.lua LICENSE.txt ./client/
COPY yc_live.py tv.html ./
ADD https://github.com/CC-YouCube/server/archive/0bfbd3f4dc5398b39b306711f9c40692ede227f5.tar.gz /tmp/server.tar.gz
RUN tar -xzf /tmp/server.tar.gz -C /tmp \
    && patch -d /tmp/server-* -p1 < /tmp/video-fps.patch \
    && cp /tmp/server-*/src/youcube/*.py . \
    && rm -rf /tmp/server* /tmp/video-fps.patch \
    && chown -R 1000:1000 /opt/server

ENV HOST=0.0.0.0 \
    NO_FAST=True \
    DISABLE_OPENCL=True \
    LD_LIBRARY_PATH=/opt/media/lib \
    XDG_CACHE_HOME=/opt/server/.yt-dlp-cache

USER 1000:1000

ENTRYPOINT ["python", "youcube.py"]
