FROM node:22-alpine AS build
WORKDIR /srv/frontend

COPY package.json package-lock.json ./
RUN npm ci

COPY . .
# The browser calls the API directly, so its address is fixed at build time.
ARG NEXT_PUBLIC_API_URL=http://localhost:8000
ENV NEXT_PUBLIC_API_URL=$NEXT_PUBLIC_API_URL \
    NEXT_TELEMETRY_DISABLED=1
RUN npm run build

FROM node:22-alpine
WORKDIR /srv/frontend
ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1

COPY --from=build /srv/frontend/package.json /srv/frontend/package-lock.json ./
RUN npm ci --omit=dev
COPY --from=build /srv/frontend/.next ./.next
COPY --from=build /srv/frontend/next.config.ts ./next.config.ts

USER node
EXPOSE 3000
CMD ["npx", "next", "start", "--hostname", "0.0.0.0", "--port", "3000"]
