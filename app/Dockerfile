# IBM Plex fonts (SIL Open Font License) for the screen saver, same as EngBook.
FROM node:22-alpine AS fonts
WORKDIR /v
RUN mkdir -p /out; \
    for p in @ibm/plex-sans @ibm/plex-mono; do \
      d=$(echo $p | tr '/@' '__'); mkdir -p $d; ( cd $d && npm pack $p --silent >/dev/null && tar xzf *.tgz ) || echo "WARN: $p not fetched"; \
    done; \
    for n in IBMPlexSans-SemiBold IBMPlexMono-Medium; do \
      f=$(find . -name "$n.woff2" | grep -v -i 'split\|subset' | head -1); \
      [ -n "$f" ] && cp "$f" /out/ || echo "WARN: font $n not found (system font used instead)"; \
    done; \
    lic=$(find . -iname 'LICENSE*' -path '*plex*' | head -1); [ -n "$lic" ] && cp "$lic" /out/LICENSE.txt || true

FROM python:3.12-slim
# CD import: read discs, make FLAC files and tag them, read track lists from photos.
RUN apt-get update && apt-get install -y --no-install-recommends cdparanoia flac tesseract-ocr && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY app/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app/dashboard ./dashboard
COPY app/static ./static
COPY --from=fonts /out ./static/fonts
COPY VERSION ./VERSION
ENV DASHBOARD_DATA=/data DASHBOARD_MUSIC=/music PYTHONUNBUFFERED=1
VOLUME ["/data", "/music"]
CMD ["uvicorn", "dashboard.main:app", "--host", "0.0.0.0", "--port", "8080", "--proxy-headers"]
