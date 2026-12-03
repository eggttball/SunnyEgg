import assert from 'node:assert/strict';
import test from 'node:test';
import { MAX_MANUAL_PHOTO_BATCH, normalizeManualPhotoIds, photoIdsFromUrls } from '../cloud/manual-photo-batch.mjs';

test('manual photo batches accept distinct Facebook photo URLs and normalize them to IDs', () => {
  assert.deepEqual(photoIdsFromUrls([
    'https://www.facebook.com/photo/?fbid=123',
    'https://m.facebook.com/photo.php?fbid=456',
  ]), ['123', '456']);
});

test('manual photo batches reject empty, oversized, duplicate, and invalid photo lists', () => {
  assert.throws(() => photoIdsFromUrls([]), /1 到 20/);
  assert.throws(() => photoIdsFromUrls(Array.from({ length: MAX_MANUAL_PHOTO_BATCH + 1 }, (_, index) =>
    `https://www.facebook.com/photo/?fbid=${index + 1}`)), /1 到 20/);
  assert.throws(() => photoIdsFromUrls([
    'https://www.facebook.com/photo/?fbid=123',
    'https://www.facebook.com/photo/?fbid=123',
  ]), /不重複/);
  assert.throws(() => photoIdsFromUrls(['https://example.com/photo/?fbid=123']));
  assert.throws(() => normalizeManualPhotoIds(['123', 'not-an-id']));
});
