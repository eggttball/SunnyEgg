export const ACCESS_EMAIL = 'sunnyegg.viewer@gmail.com';
export const ACCESS_EXPIRY_KEY = 'sunnyegg-access-expiration';
export const ACCESS_DURATION_MS = 30 * 24 * 60 * 60 * 1000;

export function createAccessExpiry(now = Date.now()) {
  return now + ACCESS_DURATION_MS;
}

export function getAccessExpiry(storage, now = Date.now()) {
  const expiresAt = Number(storage.getItem(ACCESS_EXPIRY_KEY));
  return Number.isSafeInteger(expiresAt) && expiresAt > now ? expiresAt : null;
}
