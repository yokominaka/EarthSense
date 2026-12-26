# Stage 1: Build optimized static bundle with Vite
#person2
FROM node:22.12-alpine AS builder

WORKDIR /app
COPY package.json vite.config.js index.html ./
RUN npm install --no-audit --no-fund
COPY src ./src
RUN npm run build

# Stage 2: Serve static bundle + API/WebSocket reverse proxy with nginx
FROM nginx:1.27.3-alpine

COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=builder /app/dist /usr/share/nginx/html

EXPOSE 80
