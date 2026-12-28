#!/usr/bin/env node
/**
 * Idempotently ensures required Selia Android permissions exist in the generated
 * `apps/mobile/android/app/src/main/AndroidManifest.xml`.
 */
import fs from 'node:fs';
import path from 'node:path';

const ROOT = path.resolve(import.meta.dirname, '..');
const MANIFEST = path.join(ROOT, 'apps', 'mobile', 'android', 'app', 'src', 'main', 'AndroidManifest.xml');

if (!fs.existsSync(MANIFEST)) {
  console.log('AndroidManifest.xml not present yet (run `npm run cap:android` first).');
  process.exit(0);
}

const REQUIRED = [
  'android.permission.INTERNET',
  'android.permission.RECORD_AUDIO',
  'android.permission.MODIFY_AUDIO_SETTINGS',
  'android.permission.POST_NOTIFICATIONS',
];

let xml = fs.readFileSync(MANIFEST, 'utf8');
let added = 0;
for (const perm of REQUIRED) {
  if (!xml.includes(perm)) {
    xml = xml.replace(
      '</manifest>',
      `    <uses-permission android:name="${perm}" />\n</manifest>`,
    );
    added += 1;
  }
}

if (added > 0) {
  fs.writeFileSync(MANIFEST, xml, 'utf8');
}
console.log(`AndroidManifest.xml verified (${REQUIRED.length} required permissions present; ${added} added).`);
