import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtemp, mkdir, readFile, writeFile, symlink, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { Writable } from 'node:stream';
import { once } from 'node:events';
import { createGalleryHandler, parseRange } from '../server.mjs';

class Response extends Writable {
  constructor() {
    super(); this.statusCode = 200; this.headers = new Map(); this.chunks = []; this.headersSent = false;
  }
  setHeader(name, value) { this.headers.set(name.toLowerCase(), String(value)); }
  writeHead(code, headers = {}) {
    this.statusCode = code; this.headersSent = true;
    for (const [name, value] of Object.entries(headers)) this.setHeader(name, value);
  }
  _write(chunk, encoding, done) { this.chunks.push(Buffer.from(chunk)); done(); }
}

async function fixture(t, manifest = { version: 1, posts: [], fetchStatus: { state: 'blocked' } }) {
  const root = await mkdtemp(join(tmpdir(), 'sunnyegg-server-'));
  for (const dir of ['public', 'data/videos', 'data/media/post1', 'data/clips', 'data/reference-child']) {
    await mkdir(join(root, dir), { recursive: true });
  }
  await writeFile(join(root, 'public/index.html'), '<!doctype html><title>SunnyEgg test</title>');
  await writeFile(join(root, 'public/archive.js'), 'window.SunnyEggArchive = {};');
  await writeFile(join(root, 'data/videos/reel-preview-1100691782286606.png'), 'preview image');
  await writeFile(join(root, 'data/videos/reel-preview-1339876351195289.png'), 'second preview image');
  await writeFile(join(root, 'data/videos/reel-preview-1773163440377825.png'), 'third preview image');
  await writeFile(join(root, 'data/videos/reel-preview-937948318677667.png'), 'fourth preview image');
  await writeFile(join(root, 'data/videos/reel-preview-1806531354048956.png'), 'fifth preview image');
  await writeFile(join(root, 'data/videos/reel-preview-903582822465647.png'), 'sixth preview image');
  await writeFile(join(root, 'data/videos/reel-preview-2527548014395658.png'), 'seventh preview image');
  await writeFile(join(root, 'data/videos/reel-preview-3297682083753020.png'), 'eighth preview image');
  await writeFile(join(root, 'data/videos/reel-preview-1805823967431898.png'), 'ninth preview image');
  await writeFile(join(root, 'data/videos/reel-preview-1080426524382290.png'), 'tenth preview image');
  await writeFile(join(root, 'data/videos/reel-preview-1552014866672668.png'), 'eleventh preview image');
  await writeFile(join(root, 'data/videos/reel-preview-1040831982266781.png'), 'twelfth preview image');
  await writeFile(join(root, 'data/videos/reel-preview-2050013938954181.png'), 'thirteenth preview image');
  await writeFile(join(root, 'data/videos/reel-preview-29332162693038390.png'), 'fourteenth preview image');
  await writeFile(join(root, 'data/videos/reel-preview-1432098005439083.png'), 'fifteenth preview image');
  await writeFile(join(root, 'data/videos/reel-preview-1088176466954558.png'), 'sixteenth preview image');
  await writeFile(join(root, 'data/videos/reel-preview-2573025866495924.png'), 'seventeenth preview image');
  await writeFile(join(root, 'data/videos/reel-preview-1337880621566396.png'), 'eighteenth preview image');
  await writeFile(join(root, 'data/videos/reel-preview-1654439280058095.png'), 'nineteenth preview image');
  await writeFile(join(root, 'data/videos/reel-preview-1058278247033893.png'), 'twentieth preview image');
  await writeFile(join(root, 'data/videos/reel-preview-1440163914707809.png'), 'twenty-first preview image');
  await writeFile(join(root, 'data/videos/reel-preview-2732301620498229.png'), 'twenty-second preview image');
  await writeFile(join(root, 'data/videos/reel-preview-1779236186532599.png'), 'twenty-third preview image');
  await writeFile(join(root, 'data/videos/reel-preview-1116661877523928.png'), 'twenty-fourth preview image');
  await writeFile(join(root, 'data/videos/reel-preview-1112588391362246.png'), 'twenty-fifth preview image');
  await writeFile(join(root, 'data/videos/reel-preview-28668953862727878.png'), 'twenty-sixth preview image');
  await writeFile(join(root, 'data/videos/reel-preview-2252813088783545.png'), 'twenty-seventh preview image');
  await writeFile(join(root, 'data/videos/reel-preview-1798583168093142.png'), 'twenty-eighth preview image');
  await writeFile(join(root, 'data/videos/reel-preview-2313281846123054.png'), 'twenty-ninth preview image');
  await writeFile(join(root, 'data/videos/reel-preview-28764713579817150.png'), 'thirtieth preview image');
  await writeFile(join(root, 'data/videos/reel-preview-5180221248871622.png'), 'thirty-first preview image');
  await writeFile(join(root, 'data/videos/reel-preview-1112992241636644.png'), 'thirty-second preview image');
  await writeFile(join(root, 'data/videos/reel-preview-1116863057605773.png'), 'thirty-third preview image');
  await writeFile(join(root, 'data/videos/reel-preview-1936482447517855.png'), 'thirty-fourth preview image');
  await writeFile(join(root, 'data/videos/reel-preview-1137963219040427.png'), 'thirty-fifth preview image');
  await writeFile(join(root, 'data/videos/reel-preview-1531912315651021.png'), 'thirty-sixth preview image');
  await writeFile(join(root, 'data/videos/reel-preview-2319858155320220.png'), 'thirty-seventh preview image');
  await writeFile(join(root, 'data/videos/reel-preview-1544905431020646.png'), 'thirty-eighth preview image');
  await writeFile(join(root, 'data/videos/reel-preview-1719882782823695.png'), 'thirty-ninth preview image');
  await writeFile(join(root, 'data/manifest.json'), JSON.stringify(manifest));
  await writeFile(join(root, 'data/media/post1/test.mp4'), Buffer.from('0123456789'));
  await writeFile(join(root, 'data/reference-child/child.jpg'), Buffer.from('private reference'));
  await writeFile(join(root, '.env'), 'FACEBOOK_TOKEN=private-secret');
  await symlink(join(root, 'data/reference-child/child.jpg'), join(root, 'data/media/leak.jpg'));
  t.after(() => rm(root, { recursive: true, force: true }));
  const handler = createGalleryHandler({ root });
  const request = async (path, options = {}) => {
    const response = new Response();
    const done = once(response, 'finish');
    const headers = { host: '127.0.0.1:4173' };
    for (const [name, value] of Object.entries(options.headers || {})) headers[name.toLowerCase()] = value;
    await handler({ url: path, method: options.method || 'GET', headers }, response);
    await done;
    const body = Buffer.concat(response.chunks);
    return { status: response.statusCode, headers: { get: name => response.headers.get(name.toLowerCase()) }, text: async () => body.toString(), json: async () => JSON.parse(body.toString()) };
  };
  request.root = root;
  request.readManifest = async () => JSON.parse(await readFile(join(root, 'data/manifest.json'), 'utf8'));
  return request;
}

test('gallery API counts references without exposing their names or bytes', async t => {
  const request = await fixture(t);
  const response = await request('/api/gallery');
  assert.equal(response.status, 200);
  const data = await response.json();
  assert.equal(data.reference.count, 1);
  assert.equal(data.reference.directory, 'data/reference-child');
  assert.deepEqual(data.posts, []);
  assert.equal(JSON.stringify(data).includes('child.jpg'), false);
});

test('page responses allow only YouTube embed frames and block media players while keeping scripts and requests local', async t => {
  const request = await fixture(t);
  const archive = await request('/archive.js');
  assert.equal(archive.status, 200);
  assert.match(await archive.text(), /SunnyEggArchive/);
  const response = await request('/');
  const directives = new Map(response.headers.get('content-security-policy').split(';').map(part => {
    const [name, ...sources] = part.trim().split(/\s+/);
    return [name, sources];
  }));
  assert.deepEqual(directives.get('frame-src'), ['https://www.youtube.com', 'https://www.youtube-nocookie.com']);
  assert.deepEqual(directives.get('media-src'), ["'none'"]);
  for (const type of ['script-src', 'connect-src']) {
    assert.deepEqual(directives.get(type), ["'self'"]);
  }
  assert.deepEqual(directives.get('frame-ancestors'), ["'none'"]);
});

test('featured Reel screenshot is served from the videos folder as a local PNG', async t => {
  const request = await fixture(t);
  for (const [filename, expectedBody] of [
    ['reel-preview-1100691782286606.png', 'preview image'],
    ['reel-preview-1339876351195289.png', 'second preview image'],
    ['reel-preview-1773163440377825.png', 'third preview image'],
    ['reel-preview-937948318677667.png', 'fourth preview image'],
    ['reel-preview-1806531354048956.png', 'fifth preview image'],
    ['reel-preview-903582822465647.png', 'sixth preview image'],
    ['reel-preview-2527548014395658.png', 'seventh preview image'],
    ['reel-preview-3297682083753020.png', 'eighth preview image'],
    ['reel-preview-1805823967431898.png', 'ninth preview image'],
    ['reel-preview-1080426524382290.png', 'tenth preview image'],
    ['reel-preview-1552014866672668.png', 'eleventh preview image'],
    ['reel-preview-1040831982266781.png', 'twelfth preview image'],
    ['reel-preview-2050013938954181.png', 'thirteenth preview image'],
    ['reel-preview-29332162693038390.png', 'fourteenth preview image'],
    ['reel-preview-1432098005439083.png', 'fifteenth preview image'],
    ['reel-preview-1088176466954558.png', 'sixteenth preview image'],
    ['reel-preview-2573025866495924.png', 'seventeenth preview image'],
    ['reel-preview-1337880621566396.png', 'eighteenth preview image'],
    ['reel-preview-1654439280058095.png', 'nineteenth preview image'],
    ['reel-preview-1058278247033893.png', 'twentieth preview image'],
    ['reel-preview-1440163914707809.png', 'twenty-first preview image'],
    ['reel-preview-2732301620498229.png', 'twenty-second preview image'],
    ['reel-preview-1779236186532599.png', 'twenty-third preview image'],
    ['reel-preview-1116661877523928.png', 'twenty-fourth preview image'],
    ['reel-preview-1112588391362246.png', 'twenty-fifth preview image'],
    ['reel-preview-28668953862727878.png', 'twenty-sixth preview image'],
    ['reel-preview-2252813088783545.png', 'twenty-seventh preview image'],
    ['reel-preview-1798583168093142.png', 'twenty-eighth preview image'],
    ['reel-preview-2313281846123054.png', 'twenty-ninth preview image'],
    ['reel-preview-28764713579817150.png', 'thirtieth preview image'],
    ['reel-preview-5180221248871622.png', 'thirty-first preview image'],
    ['reel-preview-1112992241636644.png', 'thirty-second preview image'],
    ['reel-preview-1116863057605773.png', 'thirty-third preview image'],
    ['reel-preview-1936482447517855.png', 'thirty-fourth preview image'],
    ['reel-preview-1137963219040427.png', 'thirty-fifth preview image'],
    ['reel-preview-1531912315651021.png', 'thirty-sixth preview image'],
    ['reel-preview-2319858155320220.png', 'thirty-seventh preview image'],
    ['reel-preview-1544905431020646.png', 'thirty-eighth preview image'],
    ['reel-preview-1719882782823695.png', 'thirty-ninth preview image'],
  ]) {
    const response = await request(`/videos/${filename}`);
    assert.equal(response.status, 200);
    assert.equal(response.headers.get('content-type'), 'image/png');
    assert.equal(await response.text(), expectedBody);
  }
  assert.equal((await request('/videos/other.png')).status, 404);
  assert.equal((await request('/videos/reel-preview-abc.png')).status, 404);
  await writeFile(join(request.root, 'data/videos/reel-preview-999888777.png'), 'dynamic preview image');
  const dynamic = await request('/videos/reel-preview-999888777.png');
  assert.equal(dynamic.status, 200);
  assert.equal(dynamic.headers.get('content-type'), 'image/png');
  assert.equal(await dynamic.text(), 'dynamic preview image');
});

test('video range requests return exact bytes and content range', async t => {
  const request = await fixture(t);
  const response = await request('/media/post1/test.mp4', { headers: { Range: 'bytes=2-5' } });
  assert.equal(response.status, 206);
  assert.equal(response.headers.get('content-range'), 'bytes 2-5/10');
  assert.equal(response.headers.get('content-type'), 'video/mp4');
  assert.equal(await response.text(), '2345');
  const suffix = await request('/media/post1/test.mp4', { headers: { Range: 'bytes=-3' } });
  assert.equal(await suffix.text(), '789');
  const invalid = await request('/media/post1/test.mp4', { headers: { Range: 'bytes=99-' } });
  assert.equal(invalid.status, 416);
  assert.equal(invalid.headers.get('content-range'), 'bytes */10');
});

test('private references, arbitrary project files and symlink escapes are denied', async t => {
  const request = await fixture(t);
  for (const path of ['/data/reference-child/child.jpg', '/reference-child/child.jpg', '/data/manifest.json', '/server.mjs', '/.env', '/media/leak.jpg', '/media/%2e%2e%2freference-child%2fchild.jpg']) {
    const response = await request(path);
    assert.ok([403, 404].includes(response.status), `${path}: ${response.status}`);
    assert.equal((await response.text()).includes('private reference'), false);
  }
});

test('gallery API excludes legacy videos and video data within photo posts without changing the manifest', async t => {
  const manifest = { version: 1, posts: [
    { id: 'photos', kind: 'photos', assets: [
      { id: 'image', type: 'image', path: 'media/image.jpg' },
      { id: 'stale-video', type: 'video', path: 'media/stale.mp4' },
    ], recognition: { state: 'complete', results: [
      { assetId: 'image', state: 'candidate' }, { assetId: 'stale-video', state: 'candidate' },
    ] }, clips: [{ type: 'video', path: 'clips/stale.mp4' }] },
    { id: 'legacy-reel', kind: 'video', playback: 'facebook_embed', sourceUrl: 'https://www.facebook.com/reel/123/' },
  ], jobStatus: { state: 'complete', simulated: true, counts: { inspectedPhotos: 12, noFacePhotos: 12 }, message: '已完成模擬' } };
  const request = await fixture(t, manifest);
  const response = await request('/api/gallery');
  assert.equal(response.status, 200);
  const data = await response.json();
  assert.deepEqual(data.posts.map(post => post.id), ['photos']);
  assert.deepEqual(data.posts[0].assets, [{ id: 'image', type: 'image', path: 'media/image.jpg' }]);
  assert.deepEqual(data.posts[0].recognition.results, [{ assetId: 'image', state: 'candidate' }]);
  assert.equal(Object.hasOwn(data.posts[0], 'clips'), false);
  assert.doesNotMatch(JSON.stringify(data.posts), /stale.mp4|legacy-reel|facebook_embed/);
  assert.deepEqual(data.jobStatus, manifest.jobStatus);
  assert.deepEqual(await request.readManifest(), manifest);
});

test('missing and malformed manifests produce clear failures without exposing private data', async t => {
  const root = await mkdtemp(join(tmpdir(), 'sunnyegg-manifest-'));
  t.after(() => rm(root, { recursive: true, force: true }));
  const handler = createGalleryHandler({ root });
  async function request() {
    const response = new Response();
    const done = once(response, 'finish');
    await handler({ url: '/api/gallery', method: 'GET', headers: { host: 'localhost:4173' } }, response);
    await done;
    return { status: response.statusCode, body: Buffer.concat(response.chunks).toString() };
  }
  const missing = await request();
  assert.equal(missing.status, 404);
  await mkdir(join(root, 'data'));
  await writeFile(join(root, 'data/manifest.json'), '{ private-secret');
  const malformed = await request();
  assert.equal(malformed.status, 500);
  assert.match(malformed.body, /相簿資料讀取失敗/);
  assert.doesNotMatch(malformed.body, /private-secret/);
});

test('rejects Host values from unrelated origins', async t => {
  const request = await fixture(t);
  const response = await request('/api/gallery', { headers: { Host: 'attacker.example' } });
  assert.equal(response.status, 403);
});

test('parses bounded, open and suffix ranges and rejects malformed ranges', () => {
  assert.deepEqual(parseRange('bytes=2-20', 10), { start: 2, end: 9 });
  assert.deepEqual(parseRange('bytes=3-', 10), { start: 3, end: 9 });
  assert.deepEqual(parseRange('bytes=-20', 10), { start: 0, end: 9 });
  for (const value of ['bytes=5-2', 'bytes=-0', 'bytes=1-2,4-5', 'bytes=abc', 'bytes=20-', 'bytes=999999999999999999999-']) {
    assert.equal(parseRange(value, 10), null, value);
  }
  assert.equal(parseRange('bytes=0-', 0), null);
});
