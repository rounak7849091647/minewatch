# MineWatch — live server.
#
# Two stages so the image does not carry Node. The frontend is a static bundle
# once built; the runtime is Python serving it alongside the API.
FROM node:20-slim AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web/ ./
RUN npm run build

FROM python:3.11-slim
WORKDIR /app

# Shapely ships manylinux wheels with GEOS bundled, so no apt packages and no
# build toolchain are needed. Keeping it that way is why the image is small.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY api/ ./api/
COPY data/ ./data/
COPY db/ ./db/
COPY --from=web /web/dist ./web/dist

# 0.0.0.0 deliberately: a container that binds 127.0.0.1 is unreachable from
# outside itself, which is the single most common way a working app appears
# broken the moment it is deployed.
ENV PORT=8000
EXPOSE 8000
CMD ["sh", "-c", "python data/preview_server.py --host 0.0.0.0 --port ${PORT}"]
