#!/usr/bin/env node
/**
 * Reproducible Shared Frontend Asset Preparation for Capacitor (C10) & Tauri (C11).
 * Copies authoritative shared scripts from `src/frontend/js/` into `apps/mobile/www/vendor/`
 * (the shared native `webDir` / `frontendDist`) and writes a deterministic SHA-256 manifest.
 */
import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';

const ROOT = path.resolve(import.meta.dirname, '..');
const OUT_DIR = path.join(ROOT, 'apps', 'mobile', 'www', 'vendor');

const ASSETS = [
  { src: path.join(ROOT, 'src', 'frontend', 'js', 'native_bridge.js'), dst: 'native_bridge.js' },
  { src: path.join(ROOT, 'src', 'frontend', 'js', 'api_client.js'), dst: 'api_client.js' },
  { src: path.join(ROOT, 'src', 'frontend', 'js', 'vendor', 'gsap.min.js'), dst: 'gsap.min.js' },
];

fs.mkdirSync(OUT_DIR, { recursive: true });

const manifest = {};
for (const item of ASSETS) {
  if (!fs.existsSync(item.src)) {
    console.error(`Missing authoritative frontend asset: ${item.src}`);
    process.exit(1);
  }
  const buf = fs.readFileSync(item.src);
  const sha256 = crypto.createHash('sha256').update(buf).digest('hex');
  const destPath = path.join(OUT_DIR, item.dst);
  fs.writeFileSync(destPath, buf);
  manifest[item.dst] = {
    source: path.relative(ROOT, item.src).replace(/\\/g, '/'),
    bytes: buf.length,
    sha256,
  };
}

fs.writeFileSync(
  path.join(OUT_DIR, 'asset-manifest.json'),
  JSON.stringify({ schema_version: 1, assets: manifest }, null, 2) + '\n',
  'utf8',
);

console.log(`Prepared ${ASSETS.length} shared native assets into ${path.relative(ROOT, OUT_DIR)}`);
for (const [name, info] of Object.entries(manifest)) {
  console.log(`  - ${name}: ${info.bytes} bytes (sha256:${info.sha256.slice(0, 12)})`);
}
