FROM node:20-alpine AS build
WORKDIR /app

# Copy the lockfile and install from it. `npm install` against package.json
# alone resolves fresh versions at build time, so the container can ship a
# different dependency tree than the one that was tested. `npm ci` is the
# whole point of committing a lockfile.
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund

COPY . .
RUN npm run build

FROM nginx:alpine
COPY --from=build /app/dist /usr/share/nginx/html
COPY nginx.conf /etc/nginx/conf.d/default.conf
EXPOSE 80
