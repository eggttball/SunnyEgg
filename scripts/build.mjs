import { build } from 'esbuild';
import { mkdir, copyFile, rm } from 'node:fs/promises';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = fileURLToPath(new URL('../', import.meta.url)), dist = resolve(root, 'dist');
await rm(dist, { recursive: true, force: true });
await mkdir(dist, { recursive: true });
for (const file of ['index.html', 'styles.css', 'admin-auth.css']) {
  await copyFile(resolve(root, 'public', file), resolve(dist, file));
}
await mkdir(resolve(dist, 'videos'), { recursive: true });
await copyFile(resolve(root, 'data/videos/reel-preview-1100691782286606.png'), resolve(dist, 'videos/reel-preview-1100691782286606.png'));
await copyFile(resolve(root, 'data/videos/reel-preview-1339876351195289.png'), resolve(dist, 'videos/reel-preview-1339876351195289.png'));
await copyFile(resolve(root, 'data/videos/reel-preview-1773163440377825.png'), resolve(dist, 'videos/reel-preview-1773163440377825.png'));
await copyFile(resolve(root, 'data/videos/reel-preview-937948318677667.png'), resolve(dist, 'videos/reel-preview-937948318677667.png'));
await copyFile(resolve(root, 'data/videos/reel-preview-1806531354048956.png'), resolve(dist, 'videos/reel-preview-1806531354048956.png'));
await copyFile(resolve(root, 'data/videos/reel-preview-903582822465647.png'), resolve(dist, 'videos/reel-preview-903582822465647.png'));
await copyFile(resolve(root, 'data/videos/reel-preview-2527548014395658.png'), resolve(dist, 'videos/reel-preview-2527548014395658.png'));
await copyFile(resolve(root, 'data/videos/reel-preview-3297682083753020.png'), resolve(dist, 'videos/reel-preview-3297682083753020.png'));
await copyFile(resolve(root, 'data/videos/reel-preview-1805823967431898.png'), resolve(dist, 'videos/reel-preview-1805823967431898.png'));
await copyFile(resolve(root, 'data/videos/reel-preview-1080426524382290.png'), resolve(dist, 'videos/reel-preview-1080426524382290.png'));
await copyFile(resolve(root, 'data/videos/reel-preview-1552014866672668.png'), resolve(dist, 'videos/reel-preview-1552014866672668.png'));
await copyFile(resolve(root, 'data/videos/reel-preview-1040831982266781.png'), resolve(dist, 'videos/reel-preview-1040831982266781.png'));
await copyFile(resolve(root, 'data/videos/reel-preview-2050013938954181.png'), resolve(dist, 'videos/reel-preview-2050013938954181.png'));
await copyFile(resolve(root, 'data/videos/reel-preview-29332162693038390.png'), resolve(dist, 'videos/reel-preview-29332162693038390.png'));
await copyFile(resolve(root, 'data/videos/reel-preview-1432098005439083.png'), resolve(dist, 'videos/reel-preview-1432098005439083.png'));
await copyFile(resolve(root, 'data/videos/reel-preview-1088176466954558.png'), resolve(dist, 'videos/reel-preview-1088176466954558.png'));
await copyFile(resolve(root, 'data/videos/reel-preview-2573025866495924.png'), resolve(dist, 'videos/reel-preview-2573025866495924.png'));
await copyFile(resolve(root, 'data/videos/reel-preview-1337880621566396.png'), resolve(dist, 'videos/reel-preview-1337880621566396.png'));
await copyFile(resolve(root, 'data/videos/reel-preview-1654439280058095.png'), resolve(dist, 'videos/reel-preview-1654439280058095.png'));
await copyFile(resolve(root, 'data/videos/reel-preview-1058278247033893.png'), resolve(dist, 'videos/reel-preview-1058278247033893.png'));
await copyFile(resolve(root, 'data/videos/reel-preview-1440163914707809.png'), resolve(dist, 'videos/reel-preview-1440163914707809.png'));
await copyFile(resolve(root, 'data/videos/reel-preview-2732301620498229.png'), resolve(dist, 'videos/reel-preview-2732301620498229.png'));
await copyFile(resolve(root, 'data/videos/reel-preview-1779236186532599.png'), resolve(dist, 'videos/reel-preview-1779236186532599.png'));
await copyFile(resolve(root, 'data/videos/reel-preview-1116661877523928.png'), resolve(dist, 'videos/reel-preview-1116661877523928.png'));
await copyFile(resolve(root, 'data/videos/reel-preview-1112588391362246.png'), resolve(dist, 'videos/reel-preview-1112588391362246.png'));
await build({ absWorkingDir: root, entryPoints: ['scripts/cloud-entry.js'], outfile: 'dist/app.js', bundle: true, minify: true, target: ['es2020'], format: 'iife', legalComments: 'none' });
console.log('Firebase Hosting 網頁已建立於 dist/。');
