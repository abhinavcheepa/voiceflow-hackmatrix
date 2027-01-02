# VoiceGuru WhatsApp Web Bridge Dockerfile
FROM node:22-bookworm-slim

ENV DEBIAN_FRONTEND=noninteractive \
    PUPPETEER_SKIP_DOWNLOAD=true \
    CHROME_PATH=/usr/bin/chromium \
    NODE_ENV=production \
    BRIDGE_PORT=8100

# Install Chromium and fonts (Debian Bookworm packages all required dependencies automatically)
RUN apt-get update && apt-get install -y --no-install-recommends \
    chromium \
    fonts-liberation \
    ca-certificates \
    curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Install npm dependencies; our repairs to whatsapp-web.js go in right after (see PATCHES.md)
COPY package*.json repair_library.js ./
COPY repairs ./repairs
RUN npm ci --omit=dev

# Create persistent directories and assign permissions to non-root node user
RUN mkdir -p /app/.session /app/.wwebjs_auth && \
    chown -R node:node /app

# Copy source code (excluding .env via .dockerignore)
COPY --chown=node:node . .

USER node

EXPOSE 8100

CMD ["node", "index.js"]
