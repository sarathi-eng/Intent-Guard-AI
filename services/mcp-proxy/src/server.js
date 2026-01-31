const cluster = require('node:cluster');
const os = require('node:os');

const { setupTracing } = require('./otel');
const { buildApp } = require('./app');

const WEB_CONCURRENCY = Number(process.env.WEB_CONCURRENCY || 1);

if (cluster.isPrimary && WEB_CONCURRENCY > 1) {
  for (let i = 0; i < Math.min(WEB_CONCURRENCY, os.cpus().length); i += 1) {
    cluster.fork();
  }

  cluster.on('exit', () => {
    // best-effort: keep desired worker count
    cluster.fork();
  });
} else {
  setupTracing();
  const app = buildApp();
  app.listen({ host: '0.0.0.0', port: 3000 }).catch((err) => {
    app.log.error(err);
    process.exit(1);
  });
}
