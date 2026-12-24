/**
 * Serves the web chat harness as a customer site on its own origin, so that the browser applies real CORS.
 * Usage: node scripts/c16/webchat_embed_server.mjs --api http://127.0.0.1:8000 --widget PUBLIC_WIDGET_ID [--port 8788]
 * The origin it prints (http://127.0.0.1:PORT) must be in the widget's allowed_origins, or the widget is refused.
 */
import fs from 'node:fs';
import http from 'node:http';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const HARNESS = path.resolve(import.meta.dirname, '..', '..', 'src', 'frontend', 'webchat_widget', 'harness.html');

/** @returns {Promise<{origin: string, close: () => void}>} */
export function serveHarness({ api, widget, port = 0, headers = {} }) {
  const attribute = (v) => String(v).replace(/[&"<>]/g, (c) => `&#${c.charCodeAt(0)};`);
  const html = fs.readFileSync(HARNESS, 'utf8').replaceAll('{{API}}', attribute(new URL(api).origin)).replaceAll('{{WIDGET_ID}}', attribute(widget));
  const server = http.createServer((_, res) => res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8', ...headers }).end(html));
  return new Promise((resolve) => server.listen(port, '127.0.0.1', () => resolve({ origin: `http://127.0.0.1:${server.address().port}`, close: () => server.close() })));
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const option = (name) => { const i = process.argv.indexOf('--' + name); return i > 0 ? process.argv[i + 1] : undefined; };
  if (!option('api') || !option('widget')) { console.error('Both --api and --widget are required.'); process.exit(2); }
  const { origin } = await serveHarness({ api: option('api'), widget: option('widget'), port: Number(option('port') || 8788) });
  console.log(`Test site: ${origin} (this origin must be in the widget's allowed_origins)`);
}
