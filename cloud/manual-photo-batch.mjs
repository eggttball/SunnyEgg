import { HttpError, photoIdFromUrl } from './validation.mjs';

export const MAX_MANUAL_PHOTO_BATCH = 20;

export function normalizeManualPhotoIds(photoIds) {
  if (!Array.isArray(photoIds) || photoIds.length < 1 || photoIds.length > MAX_MANUAL_PHOTO_BATCH ||
      photoIds.some(id => typeof id !== 'string' || !/^\d{1,50}$/.test(id)) ||
      new Set(photoIds).size !== photoIds.length) {
    throw new HttpError(400, `請提供 1 到 ${MAX_MANUAL_PHOTO_BATCH} 個不重複的照片網址。`);
  }
  return photoIds;
}

export function photoIdsFromUrls(urls) {
  if (!Array.isArray(urls) || urls.length < 1 || urls.length > MAX_MANUAL_PHOTO_BATCH) {
    throw new HttpError(400, `每批需提供 1 到 ${MAX_MANUAL_PHOTO_BATCH} 個照片網址。`);
  }
  return normalizeManualPhotoIds(urls.map(photoIdFromUrl));
}
