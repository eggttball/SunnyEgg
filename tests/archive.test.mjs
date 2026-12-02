import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import vm from 'node:vm';
import { inflateRawSync } from 'node:zlib';

const source = await readFile(new URL('../public/archive.js', import.meta.url), 'utf8');
const window = {};
vm.runInNewContext(source, {
  Blob, CompressionStream, DataView, Response, TextEncoder, Uint8Array, window,
}, { filename: 'archive.js' });

test('creates a DEFLATE ZIP containing UTF-8 filenames and exact image bytes', async () => {
  const files = [
    { name: '日常相簿/2026-11-29_貼文/01.jpg', data: new TextEncoder().encode('image one') },
    { name: '影片預覽/reel.png', data: new TextEncoder().encode('image two') },
  ];
  const archive = await window.SunnyEggArchive.createZip(files);
  assert.equal(archive.type, 'application/zip');
  const bytes = new Uint8Array(await archive.arrayBuffer());
  const view = new DataView(bytes.buffer);
  let offset = 0;
  for (const file of files) {
    assert.equal(view.getUint32(offset, true), 0x04034b50);
    assert.equal(view.getUint16(offset + 8, true), 8);
    const compressedSize = view.getUint32(offset + 18, true);
    const nameLength = view.getUint16(offset + 26, true);
    const extraLength = view.getUint16(offset + 28, true);
    const nameStart = offset + 30;
    const name = new TextDecoder().decode(bytes.subarray(nameStart, nameStart + nameLength));
    assert.equal(name, file.name);
    const dataStart = nameStart + nameLength + extraLength;
    const compressed = bytes.subarray(dataStart, dataStart + compressedSize);
    assert.deepEqual(inflateRawSync(compressed), Buffer.from(file.data));
    offset = dataStart + compressedSize;
  }
  assert.equal(view.getUint32(bytes.length - 22, true), 0x06054b50);
});

test('rejects unsafe and duplicate archive paths', async () => {
  await assert.rejects(window.SunnyEggArchive.createZip([
    { name: '../private.jpg', data: new Uint8Array([1]) },
  ]), /無效的圖片路徑/);
  await assert.rejects(window.SunnyEggArchive.createZip([
    { name: 'same.jpg', data: new Uint8Array([1]) },
    { name: 'same.jpg', data: new Uint8Array([2]) },
  ]), /重複或過長/);
});
