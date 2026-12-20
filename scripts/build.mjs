import { build } from 'esbuild';
import { mkdir, copyFile, readdir, rm } from 'node:fs/promises';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = fileURLToPath(new URL('../', import.meta.url)), dist = resolve(root, 'dist');
await rm(dist, { recursive: true, force: true });
await mkdir(dist, { recursive: true });
for (const file of ['index.html', 'styles.css', 'admin-auth.css', 'archive.js', 'yt-playlist.json', 'robots.txt']) {
  await copyFile(resolve(root, 'public', file), resolve(dist, file));
}
await mkdir(resolve(dist, 'videos'), { recursive: true });
const videoEntries = await readdir(resolve(root, 'data/videos'), { withFileTypes: true });
for (const entry of videoEntries.sort((a, b) => a.name.localeCompare(b.name))) {
  if (!entry.isFile() || !/^reel-preview-\d+\.png$/.test(entry.name)) continue;
  await copyFile(resolve(root, 'data/videos', entry.name), resolve(dist, 'videos', entry.name));
}
await build({ absWorkingDir: root, entryPoints: ['scripts/cloud-entry.js'], outfile: 'dist/app.js', bundle: true, minify: true, target: ['es2020'], format: 'iife', legalComments: 'none' });
console.log('Firebase Hosting 網頁已建立於 dist/。');
