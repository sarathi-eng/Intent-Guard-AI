FROM node:20-alpine

WORKDIR /app

RUN addgroup -g 10001 -S app \
	&& adduser -S -u 10001 -G app app

COPY package.json package-lock.json* /app/
RUN npm ci || npm install

COPY --chown=app:app src /app/src
COPY --chown=app:app test /app/test

EXPOSE 3000

USER app

CMD ["node", "src/server.js"]
