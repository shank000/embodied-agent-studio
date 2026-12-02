// Usage: node tools/build-safe-sw.mjs /absolute/final/dist
// Reads public/sw.js, hashes final JS/CSS outputs, and writes only dist/sw.js.
import {readFile, writeFile, readdir, lstat} from 'node:fs/promises';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {createHash} from 'node:crypto';
const root = fileURLToPath(new URL('../', import.meta.url));
const dist = path.resolve(process.argv[2] || path.join(root, 'dist'));
const template = await readFile(path.join(root, 'public/sw.js'), 'utf8');
const assets = {};
for (const name of (await readdir(path.join(dist, 'assets'))).sort()) {
  if (!/^[A-Za-z0-9_-]+-[A-Za-z0-9_-]{8,}\.(js|css)$/.test(name)) continue;
  const file = path.join(dist, 'assets', name), info = await lstat(file);
  if (!info.isFile() || info.isSymbolicLink() || info.size > 16 * 1024 * 1024) continue;
  const data = await readFile(file);
  assets['/assets/' + name] = {sha256:createHash('sha256').update(data).digest('hex'), bytes:data.length,
    mime:name.endsWith('.css') ? ['text/css'] : ['application/javascript','text/javascript']};
}
const build = createHash('sha256').update(JSON.stringify(assets)).digest('hex');
if (!template.includes('const BUILD_ID = "disabled";') || !template.includes('const BUILD_ASSETS = {};'))
  throw Error('Expected fail-closed service-worker template');
await writeFile(path.join(dist, 'sw.js'), template.replace('const BUILD_ID = "disabled";', 'const BUILD_ID = '+JSON.stringify(build)+';')
  .replace('const BUILD_ASSETS = {};', 'const BUILD_ASSETS = '+JSON.stringify(assets,null,2)+';'));
console.log(JSON.stringify({assets:Object.keys(assets).length,build_id:build}));
