# Stage 1: build the React UI (served by FastAPI, so it all runs as one process on one port)
FROM node:22-alpine AS ui
WORKDIR /ui
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
ARG VITE_DATA_SOURCE=live
ENV VITE_DATA_SOURCE=$VITE_DATA_SOURCE
RUN npm run build

# Stage 2: Python backend
FROM python:3.13-slim
WORKDIR /app
COPY backend/requirements.txt backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt
COPY backend/ backend/
COPY regulatory_data/ regulatory_data/
COPY tests/trap_pack/ tests/trap_pack/
COPY tests/trap-pack/ tests/trap-pack/
COPY traces/llm/ traces/llm/
COPY --from=ui /ui/dist frontend/dist
ENV QCOGATE_DATA_DIR=/data \
    INBOX_MODE=imap IMAP_HOST=greenmail IMAP_PORT=3143 \
    MAIL_TRANSPORT=smtp SMTP_HOST=greenmail SMTP_PORT=3025
WORKDIR /app/backend
EXPOSE 8000
CMD ["uvicorn", "qcogate.api:api", "--host", "0.0.0.0", "--port", "8000"]
