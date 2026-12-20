"use strict";

const ui = {
  content: document.querySelector("#gallery-content"),
  status: document.querySelector("#fetch-status"),
  jobStatus: document.querySelector("#job-status"),
  postAudits: document.querySelector("#post-audits"),
  schedule: document.querySelector("#schedule-summary"),
  error: document.querySelector("#api-error"),
  refresh: document.querySelector("#refresh"),
  download: document.querySelector("#download-all"),
  downloadStatus: document.querySelector("#download-all-status"),
  date: document.querySelector("#date-filter"),
  monthNav: document.querySelector("#month-nav"),
  fetchForm: document.querySelector("#manual-fetch-form"),
  fetchControls: document.querySelector("#manual-fetch-controls"),
  fetchPreset: document.querySelector("#fetch-preset"),
  fetchStart: document.querySelector("#fetch-start-date"),
  fetchEnd: document.querySelector("#fetch-end-date"),
  fetchRange: document.querySelector("#fetch-range-summary"),
  fetchSubmit: document.querySelector("#manual-fetch-submit"),
  manualStatus: document.querySelector("#manual-fetch-status"),
  manualPostForm: document.querySelector("#manual-post-form"),
  manualPostUrl: document.querySelector("#manual-post-url"),
  manualPostSubmit: document.querySelector("#manual-post-submit"),
  manualPhotoForm: document.querySelector("#manual-photo-form"),
  manualPhotoUrls: document.querySelector("#manual-photo-urls"),
  manualPhotoSubmit: document.querySelector("#manual-photo-submit"),
  manualPhotoStatus: document.querySelector("#manual-photo-status"),
  heroBanner: document.querySelector("#hero-banner"),
  heroBannerBg: document.querySelector("#hero-banner-bg"),
  heroBannerImage: document.querySelector("#hero-banner-image"),
  heroBannerDate: document.querySelector("#hero-banner-date"),
  heroBannerCaption: document.querySelector("#hero-banner-caption"),
  heroBannerShuffle: document.querySelector("#hero-banner-shuffle"),
  ytReelPlayer: document.querySelector("#yt-reel-player"),
  ytPlaylistSummary: document.querySelector("#yt-playlist-summary"),
  ytPlaylistSearch: document.querySelector("#yt-playlist-search"),
  ytPlaylistList: document.querySelector("#yt-playlist-list"),
  heroBannerPhotoButton: document.querySelector("#hero-banner-photo-button"),
};
const slideshow = {
  dialog: document.querySelector("#photo-viewer"),
  image: document.querySelector("#photo-viewer-image"),
  title: document.querySelector("#photo-viewer-title"),
  date: document.querySelector("#photo-viewer-post-date"),
  count: document.querySelector("#photo-viewer-count"),
  stage: document.querySelector("#photo-viewer-stage"),
  close: document.querySelector("#photo-viewer-close"),
  autoplay: document.querySelector("#photo-viewer-autoplay"),
  previous: document.querySelector("#photo-viewer-previous"),
  next: document.querySelector("#photo-viewer-next"),
};
let gallery = null;
let galleryRequestId = 0;
let filter = "candidate";
let manualOptions = null;
let manualOptionsFailed = false;
let manualBusy = true;
let manualRun = null;
let manualPollTimer = null;
let manualPhotoBusy = false;
let manualPhotoPollTimer = null;
const cloud = window.SunnyEggCloud;
const controlRequested = new URLSearchParams(window.location.search).get("ctrl") === "1";
const appShell = document.querySelector("#page-top");
const accessChecking = document.querySelector("#access-checking");
const accessGate = document.querySelector("#access-gate");
if (!cloud) {
  appShell.hidden = false;
  accessChecking.hidden = true;
  accessGate.hidden = true;
} else {
  const accessGranted = window.SunnyEggAccess?.isGranted() === true;
  appShell.hidden = !accessGranted;
  accessChecking.hidden = accessGranted;
  accessGate.hidden = true;
  window.addEventListener("sunnyegg-access-granted", () => {
    appShell.hidden = false;
    accessChecking.hidden = true;
    accessGate.hidden = true;
    loadGallery();
  });
}
let controlMode = controlRequested && !cloud;
document.querySelectorAll("[data-control-only]").forEach(node => { node.hidden = !controlMode; });
const feedbackBusy = new Set();
const feedbackErrors = new Map();
let logicalGallery = null;
let logicalPhotoIndex = new Map();
const BANNER_STORAGE_KEY = "sunnyegg-last-banner-photo";
let bannerItems = [];
let bannerCurrentIndex = -1;
let bannerCurrentKey = null;
let slideshowItems = [];
let slideshowIndex = 0;
let swipeStartX = null;
let slideshowTimer = null;
let slideshowTimerSequence = 0;
let slideshowClosingTimer = null;
let slideshowEffectSequence = 0;
const slideshowEffectNames = ["slide-x", "fade", "slide-y", "blur", "wipe-x", "wipe-y"];
const slideshowDirectionalEffectNames = ["slide-x", "slide-y", "wipe-x", "wipe-y"];
const slideshowEffectClasses = [
  ...slideshowEffectNames.map(name => `effect-${name}`),
  ...slideshowDirectionalEffectNames.flatMap(name => [`effect-${name}-next`, `effect-${name}-previous`]),
  "effect-transition-setup",
];
let previousSlideshowEffect = null;
const publishedDateFormatter = new Intl.DateTimeFormat("en-CA", {
  timeZone: "Asia/Taipei", year: "numeric", month: "2-digit", day: "2-digit",
});
const runDateFormatter = new Intl.DateTimeFormat("zh-TW", {
  timeZone: "Asia/Taipei", year: "numeric", month: "numeric", day: "numeric",
  hour: "2-digit", minute: "2-digit", hourCycle: "h23",
});

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = String(text);
  return node;
}

function sourceLink(url, label = "查看原貼文 ↗") {
  try {
    const parsed = new URL(url);
    if (parsed.protocol !== "https:" || !(parsed.hostname === "facebook.com" || parsed.hostname.endsWith(".facebook.com")) || parsed.username || parsed.password) return null;
    const legacyPost = parsed.pathname.match(/^\/1605220068286750\/posts\/([A-Za-z0-9_.:-]+)\/?$/);
    if (legacyPost) {
      parsed.pathname = "/permalink.php";
      parsed.search = new URLSearchParams({ story_fbid: legacyPost[1], id: "100063963161862" }).toString();
    }
    const link = element("a", "source-link", label);
    link.href = parsed.href;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    link.setAttribute("aria-label", `${label.replace("↗", "").trim()}（在新分頁開啟）`);
    return link;
  } catch { return null; }
}

function mediaUrl(path) {
  if (typeof path !== "string" || !path.startsWith("media/") || path.includes("\\")) return null;
  const parts = path.split("/");
  if (parts.some(part => !part || part === "." || part === "..")) return null;
  return `/${parts.map(encodeURIComponent).join("/")}`;
}

function showSlideshowImage(direction=0) {
  if (!slideshowItems.length) return;
  const effectSequence = ++slideshowEffectSequence;
  const item = slideshowItems[slideshowIndex];
  const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const effectName = direction && !reduceMotion ? randomSlideshowEffect() : null;
  const effectClass = effectName && slideshowDirectionalEffectNames.includes(effectName)
    ? `effect-${effectName}-${direction > 0 ? "next" : "previous"}`
    : effectName ? `effect-${effectName}` : null;
  slideshow.image.classList.remove(...slideshowEffectClasses);
  if (effectClass) {
    slideshow.image.classList.add("effect-transition-setup");
  }
  let transitionStarted = false;
  const startTransition = () => {
    if (transitionStarted) return;
    transitionStarted = true;
    slideshow.image.removeEventListener("load", startTransition);
    slideshow.image.removeEventListener("error", cancelTransition);
    if (effectSequence !== slideshowEffectSequence) return;
    if (!effectClass) return;
    slideshow.image.classList.add(effectClass);
    void slideshow.image.offsetWidth;
    requestAnimationFrame(() => {
      if (effectSequence !== slideshowEffectSequence) return;
      slideshow.image.classList.remove("effect-transition-setup");
      requestAnimationFrame(() => {
        if (effectSequence !== slideshowEffectSequence) return;
        slideshow.image.classList.remove(effectClass);
      });
    });
  };
  const cancelTransition = () => {
    if (transitionStarted) return;
    transitionStarted = true;
    slideshow.image.removeEventListener("load", startTransition);
    slideshow.image.removeEventListener("error", cancelTransition);
    if (effectSequence !== slideshowEffectSequence) return;
    slideshow.image.classList.remove("effect-transition-setup");
  };
  if (effectClass) {
    slideshow.image.addEventListener("load", startTransition);
    slideshow.image.addEventListener("error", cancelTransition);
  }
  slideshow.image.src = item.src;
  slideshow.image.alt = `${item.title}，${item.date}`;
  slideshow.title.textContent = item.title;
  slideshow.date.textContent = item.date;
  slideshow.count.textContent = `${slideshowIndex + 1} / ${slideshowItems.length}`;
  slideshow.previous.disabled = slideshowItems.length < 2;
  slideshow.next.disabled = slideshowItems.length < 2;
  slideshow.autoplay.disabled = slideshowItems.length < 2;
  if (slideshow.image.complete && slideshow.image.naturalWidth > 0) startTransition();
}

function randomSlideshowEffect() {
  const available = slideshowEffectNames.filter(effect => effect !== previousSlideshowEffect);
  const selected = available[Math.floor(Math.random() * available.length)];
  previousSlideshowEffect = selected;
  return selected;
}

function moveSlideshow(direction) {
  if (slideshowItems.length < 2) return;
  slideshowIndex = (slideshowIndex + direction + slideshowItems.length) % slideshowItems.length;
  showSlideshowImage(direction);
}

function scheduleSlideshowAutoplay() {
  window.clearTimeout(slideshowTimer);
  const timerSequence = ++slideshowTimerSequence;
  slideshowTimer = window.setTimeout(() => {
    if (timerSequence !== slideshowTimerSequence) return;
    slideshowTimer = null;
    moveSlideshow(1);
    scheduleSlideshowAutoplay();
  }, 5000);
}

function navigateSlideshow(direction) {
  moveSlideshow(direction);
  if (slideshowTimer !== null) scheduleSlideshowAutoplay();
}

function openSlideshow(items, index) {
  const selected = items[index];
  slideshowItems = items.filter(item => item && typeof item.src === "string");
  slideshowIndex = Math.max(0, slideshowItems.indexOf(selected));
  if (!slideshowItems.length) return;
  window.clearTimeout(slideshowClosingTimer);
  slideshowClosingTimer = null;
  previousSlideshowEffect = null;
  stopSlideshowAutoplay();
  showSlideshowImage();
  if (!slideshow.dialog.open) slideshow.dialog.showModal();
  requestAnimationFrame(() => slideshow.dialog.classList.add("is-visible"));
}

function stopSlideshowAutoplay() {
  slideshowTimerSequence++;
  window.clearTimeout(slideshowTimer);
  slideshowTimer = null;
  slideshow.autoplay.textContent = "▶ 自動播放";
  slideshow.autoplay.setAttribute("aria-pressed", "false");
}

function toggleSlideshowAutoplay() {
  if (slideshowTimer !== null) {
    stopSlideshowAutoplay();
    return;
  }
  if (slideshowItems.length < 2) return;
  slideshow.autoplay.textContent = "Ⅱ 暫停播放";
  slideshow.autoplay.setAttribute("aria-pressed", "true");
  scheduleSlideshowAutoplay();
}

function closeSlideshow() {
  if (!slideshow.dialog.open) return;
  slideshowEffectSequence++;
  stopSlideshowAutoplay();
  slideshow.dialog.classList.remove("is-visible");
  if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
    slideshow.dialog.close();
    return;
  }
  window.clearTimeout(slideshowClosingTimer);
  slideshowClosingTimer = window.setTimeout(() => {
    if (slideshow.dialog.open && !slideshow.dialog.classList.contains("is-visible")) slideshow.dialog.close();
    slideshowClosingTimer = null;
  }, 240);
}

slideshow.close.addEventListener("click", closeSlideshow);
slideshow.autoplay.addEventListener("click", toggleSlideshowAutoplay);
slideshow.previous.addEventListener("click", () => navigateSlideshow(-1));
slideshow.next.addEventListener("click", () => navigateSlideshow(1));
slideshow.dialog.addEventListener("keydown", event => {
  if (event.key === "ArrowLeft") {event.preventDefault();navigateSlideshow(-1);}
  else if (event.key === "ArrowRight") {event.preventDefault();navigateSlideshow(1);}
});
slideshow.dialog.addEventListener("click", event => {
  if (event.target === slideshow.dialog) closeSlideshow();
});
slideshow.dialog.addEventListener("cancel", event => {
  event.preventDefault();
  closeSlideshow();
});
slideshow.dialog.addEventListener("close", () => {
  slideshowEffectSequence++;
  window.clearTimeout(slideshowClosingTimer);
  slideshowClosingTimer = null;
  stopSlideshowAutoplay();
  slideshow.dialog.classList.remove("is-visible");
  slideshow.image.removeAttribute("src");
  slideshow.image.classList.remove(...slideshowEffectClasses);
  previousSlideshowEffect = null;
  slideshowItems = [];
  slideshowIndex = 0;
});
slideshow.stage.addEventListener("touchstart", event => {
  swipeStartX = event.touches.length === 1 ? event.touches[0].clientX : null;
}, { passive: true });
slideshow.stage.addEventListener("touchend", event => {
  if (swipeStartX === null || !event.changedTouches.length) return;
  const distance = event.changedTouches[0].clientX - swipeStartX;
  swipeStartX = null;
  if (Math.abs(distance) >= 48) navigateSlideshow(distance < 0 ? 1 : -1);
}, { passive: true });
slideshow.stage.addEventListener("touchcancel", () => { swipeStartX = null; }, { passive: true });

function dateKey(value) {
  if (typeof value !== "string" || !/^\d{4}-\d{2}-\d{2}(?:T|$)/.test(value) || !Number.isFinite(Date.parse(value))) return "unknown";
  if (/^\d{4}-\d{2}-\d{2}$/.test(value)) return value;
  const parts = publishedDateFormatter.formatToParts(new Date(value));
  const get = type => parts.find(part => part.type === type).value;
  return `${get("year")}-${get("month")}-${get("day")}`;
}

function dateLabel(value) {
  if (value === "unknown") return "日期未提供";
  const [year, month, day] = value.split("-");
  return `${year} 年 ${Number(month)} 月 ${Number(day)} 日`;
}

function newestFirst(posts) {
  const publishTime = post => {
    const value = post.publishedAt;
    if (typeof value !== "string" || !/^\d{4}-\d{2}-\d{2}(?:T|$)/.test(value)) return -Infinity;
    const day = value.slice(0, 10);
    const dayStart = Date.parse(`${day}T00:00:00+08:00`);
    if (!Number.isFinite(dayStart) || dateKey(new Date(dayStart).toISOString()) !== day) return -Infinity;
    const time = value.length === 10 ? dayStart : Date.parse(value);
    return Number.isFinite(time) ? time : -Infinity;
  };
  return posts.map((post, index) => ({ post, index, time: publishTime(post) }))
    .sort((first, second) => first.time === second.time ? first.index - second.index : first.time > second.time ? -1 : 1)
    .map(entry => entry.post);
}

function sourcePhotoId(post, asset) {
  const current = asset?.sourcePhotoId;
  if (current != null) return typeof current === "string" && /^\d+$/.test(current) ? current : null;
  const assets = Array.isArray(post?.assets) ? post.assets : [];
  const index = assets.findIndex(entry => entry?.id === asset?.id);
  const legacy = index >= 0 && Array.isArray(post?.dailyPhotoIds) && post.dailyPhotoIds.length === assets.length
    ? post.dailyPhotoIds[index] : null;
  return typeof legacy === "string" && /^\d+$/.test(legacy) ? legacy : null;
}

function indexLogicalPhotos() {
  if (logicalGallery === gallery) return;
  const records = [];
  const byId = new Map();
  const validId = value => typeof value === "string" && /^[A-Za-z0-9_-]{1,200}$/.test(value);
  logicalPhotoIndex = new Map(gallery.posts.map(post => [post, []]));
  for (const post of gallery.posts) {
    const assets = Array.isArray(post.assets) ? post.assets : [];
    const results = Array.isArray(post.recognition?.results) ? post.recognition.results : [];
    for (const asset of assets) {
      if (!asset || asset.type !== "image") continue;
      const photoId = sourcePhotoId(post, asset);
      const record = { post, asset, index: records.length,
        photoId,
        result: results.find(result => result && result.assetId === asset.id) };
      records.push(record);
      if (validId(post.id) && validId(asset.id)) byId.set(asset.id, byId.has(asset.id) ? null : record);
    }
  }
  const parents = records.map(record => record.index);
  const identities = records.map(record => record.photoId);
  const root = index => {
    while (parents[index] !== index) { parents[index] = parents[parents[index]]; index = parents[index]; }
    return index;
  };
  const join = (a, b) => {
    const first = root(a), second = root(b);
    if (first === second) return true;
    if (identities[first] && identities[second] && identities[first] !== identities[second]) return false;
    parents[second] = first;
    identities[first] ||= identities[second];
    return true;
  };
  const byPhotoId = new Map();
  for (const record of records) {
    if (byId.get(record.asset.id) !== record || !record.photoId) continue;
    if (byPhotoId.has(record.photoId)) join(byPhotoId.get(record.photoId), record.index);
    else byPhotoId.set(record.photoId, record.index);
  }
  const aliases = new Set();
  const chains = new Map();
  for (const record of records) {
    if (byId.get(record.asset.id) !== record) continue;
    let current = record;
    const path = [], visited = new Set();
    while (current && !visited.has(current.index)) {
      visited.add(current.index);
      path.push(current);
      const target = current.asset.duplicateOf;
      if (target == null) {
        if (!chains.has(current)) chains.set(current, new Set());
        path.forEach(member => chains.get(current).add(member));
        break;
      }
      if (!validId(target)) break;
      current = byId.get(target);
    }
  }
  for (const [canonical, members] of chains) {
    const photoIds = new Set([...members].map(member => member.photoId).filter(Boolean));
    if (photoIds.size > 1) continue;
    for (const member of members) {
      join(canonical.index, member.index);
      if (member !== canonical) aliases.add(member.index);
    }
  }
  const groups = new Map();
  for (const record of records) {
    const identity = root(record.index);
    if (!groups.has(identity)) groups.set(identity, []);
    groups.get(identity).push(record);
  }
  for (const members of groups.values()) {
    const canonical = members.find(record => !aliases.has(record.index)) || members[0];
    const manualSelection = members.some(record => record.asset.manualSelection === true);
    logicalPhotoIndex.get(canonical.post).push({ result: manualSelection ? { state: "candidate" } : canonical.result,
      asset: { ...canonical.asset, manualSelection, userExcluded: members.some(record => record.asset.userExcluded === true),
        logicalMembers: members.map(record => record.asset) } });
  }
  logicalGallery = gallery;
}

function photos(post) {
  indexLogicalPhotos();
  return logicalPhotoIndex.get(post) || [];
}

function feedbackKey(postId, assetId) {
  return JSON.stringify([postId, assetId]);
}

async function submitPhotoFeedback(postId, asset, button) {
  const key = feedbackKey(postId, asset.id);
  if (!controlMode || feedbackBusy.has(key)) return;
  const excluded = asset.userExcluded !== true;
  feedbackBusy.add(key);
  feedbackErrors.delete(key);
  button.disabled = true;
  button.textContent = "儲存中…";
  try {
    const { response, data } = await manualRequest("/api/photo-feedback", {
      method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ postId, assetId: asset.id, excluded }),
    });
    if (!response.ok || data.postId !== postId || data.assetId !== asset.id || data.excluded !== excluded) {
      throw new Error("Feedback unavailable");
    }
    asset.userExcluded = excluded;
    for (const member of asset.logicalMembers || []) member.userExcluded = excluded;
    logicalGallery = null;
    render();
    await loadGallery();
  } catch {
    feedbackErrors.set(key, "未能儲存這張照片的標記，請重試。");
  } finally {
    feedbackBusy.delete(key);
    button.disabled = false;
    render();
  }
}

function mediaCard(postId, asset, result, photoIndex, photoId=null, slideshowItems=[], slideshowIndex=0) {
  const card = element("figure", "media-card");
  if (asset.userExcluded === true) card.classList.toggle("user-excluded", true);
  if (cloud && asset.userExcluded === true) {
    const caption = element("figcaption", "media-caption");
    caption.append(element("span", "photo-excluded-label", "已排除 · 等待照片更新部署"));
    const button = element("button", "photo-feedback-button", "恢復照片");
    button.type = "button";
    button.disabled = feedbackBusy.has(feedbackKey(postId, asset.id));
    button.addEventListener("click", () => submitPhotoFeedback(postId, asset, button));
    caption.append(button);
    card.append(element("div", "excluded-photo-placeholder", "照片已排除"), caption);
    return card;
  }
  const url = mediaUrl(asset.path);
  if (!url) {
    card.append(element("p", "media-error", "無法顯示這張照片：本機照片路徑不符合格式。"));
    return card;
  }
  const image = element("img");
  image.alt = "托嬰中心照片";
  image.loading = "lazy";
  image.decoding = "async";
  image.addEventListener("error", () => {
    if (image.hidden) return;
    image.hidden = true;
    const message = element("p", "media-error", "無法讀取本機照片。請確認原始檔案仍在資料夾內。" );
    message.setAttribute("role", "status");
    card.prepend(message);
  });
  const imageButton = element("button", "media-image-button");
  imageButton.type = "button";
  imageButton.setAttribute("aria-label", `開啟幻燈片，第 ${slideshowIndex + 1} 張，共 ${slideshowItems.length} 張`);
  imageButton.addEventListener("click", () => openSlideshow(slideshowItems, slideshowIndex));
  imageButton.append(image);
  const imageStage = element("div", "media-image-stage");
  imageStage.append(imageButton);
  const candidatePhotoId = result?.state === "candidate" && typeof photoId === "string" && /^\d+$/.test(photoId)
    ? photoId : null;
  const caption = element("figcaption", "media-caption");
  if (candidatePhotoId) {
    const originalLink = element("a", "photo-source-link icon-link photo-source-icon", "原圖");
    originalLink.href = "https://www.facebook.com/photo/?fbid=" + encodeURIComponent(candidatePhotoId);
    originalLink.target = "_blank";
    originalLink.rel = "noopener noreferrer";
    originalLink.setAttribute("aria-label", "在新分頁開啟這張照片的 Facebook 原照");
    originalLink.title = "原圖";
    imageStage.append(originalLink);
  }
  card.append(imageStage);
  image.src = url;
  const labels = {
    no_match: "人臉比對未命中 · 不代表孩子沒有出現",
    no_face: "未偵測到人臉 · 尚無可供比對的人臉",
    error: "這張照片辨識失敗 · 尚未完成檢查",
  };
  if (asset.manualSelection !== true && result?.state !== "candidate") {
    caption.append(element("span", "match-label", labels[result?.state] || "尚未產生辨識結果"));
  }
  if (controlMode) {
    const key = feedbackKey(postId, asset.id);
    if (asset.userExcluded === true) caption.append(element("span", "photo-excluded-label", "已排除 · 不會出現在一般相簿"));
    const button = element("button", "photo-feedback-button", feedbackBusy.has(key) ? "儲存中…"
      : asset.userExcluded === true ? "恢復照片" : "排除");
    button.type = "button";
    button.disabled = feedbackBusy.has(key);
    button.setAttribute("aria-label", `${asset.userExcluded === true ? "恢復照片" : "排除"}：第 ${photoIndex + 1} 張，${asset.name || "未命名照片"}`);
    button.addEventListener("click", () => submitPhotoFeedback(postId, asset, button));
    caption.append(button);
    if (feedbackErrors.has(key)) {
      const error = element("p", "photo-feedback-error", feedbackErrors.get(key));
      error.setAttribute("role", "status");
      caption.append(error);
    }
  }
  if (caption.children.length) card.append(caption);
  return card;
}

function postCard(post, displayedPhotos, monthAnchorId=null, latest=false, slideshowItems=[], slideshowIndices=new Map()) {
  const article = element("article", "post-card");
  article.dataset.postId = post.id;
  if (monthAnchorId) article.id = monthAnchorId;
  else if (latest) article.id = "latest-post";
  if (monthAnchorId && latest) {
    const latestAnchor = element("span", "post-anchor");
    latestAnchor.id = "latest-post";
    latestAnchor.setAttribute("aria-hidden", "true");
    article.prepend(latestAnchor);
  }
  article.dataset.photoLayout = displayedPhotos.length >= 3 ? "three-plus" : String(displayedPhotos.length);
  const header = element("div", "post-header");
  const heading = element("div", "post-heading");
  const title = post.title || "照片貼文";
  const titleHeading = element("h3");
  const titleLink = sourceLink(post.sourceUrl, title);
  if (titleLink) {
    titleLink.className = "post-title-link";
    titleHeading.append(titleLink);
  } else titleHeading.textContent = title;
  heading.append(titleHeading);
  const meta = element("div", "post-meta");
  meta.append(element("span", "", dateLabel(dateKey(post.publishedAt))));
  const topLink = element("a", "post-top-link", "↑ 頁首");
  topLink.href = "#page-top";
  topLink.setAttribute("aria-label", "回到頁首");
  meta.append(topLink);
  heading.append(meta);
  header.append(heading);
  article.append(header);
  const grid = element("div", "media-grid");
  displayedPhotos.forEach(({ asset, result }, index) =>
    grid.append(mediaCard(post.id, asset, result, index, sourcePhotoId(post, asset), slideshowItems,
      slideshowIndices.get(JSON.stringify([post.id, asset.id])) ?? 0)));
  article.append(grid);
  return article;
}

function setFilter(value) {
  filter = value === "all" ? "all" : "candidate";
  document.querySelectorAll("[data-filter]").forEach(button => {
    const active = button.dataset.filter === filter;
    button.classList.toggle("active", active);
    button.setAttribute("aria-pressed", String(active));
  });
}

function updateMonthNavigation(entries) {
  ui.monthNav.replaceChildren();
  const latestPost = entries[0]?.post || null;
  const addLink = (label, targetId) => {
    const link = element("a", "nav-item archive-nav-item", label);
    link.href = `#${targetId}`;
    ui.monthNav.append(link);
  };
  addLink("小鹿影片回顧", "featured-reel");
  addLink("YT 影片回顧", "yt-reel");
  addLink("最新貼文", latestPost ? "latest-post" : "gallery");
  const firstPostByMonth = new Map();
  for (const { post } of entries) {
    const date = dateKey(post.publishedAt);
    if (date !== "unknown") {
      const month = date.slice(0, 7);
      if (!firstPostByMonth.has(month)) firstPostByMonth.set(month, post);
    }
  }
  for (const [month] of firstPostByMonth) {
    const [year, number] = month.split("-");
    addLink(`${year} 年 ${Number(number)} 月`, `month-${month}`);
  }
}

function emptyState(photoCount) {
  const section = element("div", "empty-state");
  const illustration = element("div", "empty-illustration");
  illustration.setAttribute("aria-hidden", "true");
  illustration.append(element("span", "photo-shape"), element("span", "photo-shape photo-front"), element("span", "sparkle", "✳"));
  section.append(illustration);
  if (filter === "candidate") {
    section.append(element("h3", "", ui.date.value === "all" ? "目前沒有候選照片" : "這個範圍沒有候選照片"));
    section.append(element("p", "", photoCount ? "可以查看本機保留照片，確認既有照片的比對結果。新抓取的照片只有候選會保留；逐篇檢查紀錄會列出比對數量。" : "新抓取的照片只有候選會加入相簿；沒有保留照片不代表尚未檢查。請查看上方逐篇照片檢查紀錄。"));
    if (photoCount && controlMode) {
      const inspect = element("button", "button", "查看本機保留照片");
      inspect.type = "button";
      inspect.addEventListener("click", () => { setFilter("all"); ui.date.value = "all"; render(); });
      section.append(inspect);
    }
  } else {
    section.append(element("h3", "", photoCount ? "這個範圍沒有照片" : "相簿，正等著第一個小日常"));
    section.append(element("p", "", photoCount ? "試試其他範圍，看看已保留的照片。" : "目前尚未加入照片。每日照片流程完成後，可在這裡查看候選與已保留的照片。"));
    if (photoCount) {
      const reset = element("button", "button", "查看所有貼文");
      reset.type = "button";
      reset.addEventListener("click", () => { ui.date.value = "all"; render(); });
      section.append(reset);
    }
  }
  return section;
}

function monthNumber(value) {
  const [year, month] = value.split("-").map(Number);
  return year * 12 + month - 1;
}

function monthsForFilter() {
  const postMonths = gallery.posts.filter(post => photos(post).length)
    .map(post => dateKey(post.publishedAt)).filter(date => date !== "unknown").map(date => date.slice(0, 7));
  const reelMonths = [...document.querySelectorAll("#featured-reel time.featured-reel-date[datetime]")]
    .map(time => dateKey(time.getAttribute("datetime"))).filter(date => date !== "unknown").map(date => date.slice(0, 7));
  const months = [...new Set([...postMonths, ...reelMonths])].sort().reverse();
  if (ui.date.value === "all") return new Set(months);
  const count = Number(ui.date.value);
  if (![1, 2, 3, 6].includes(count) || !months.length) return new Set(months);
  const cutoff = monthNumber(months[0]) - count + 1;
  return new Set(months.filter(month => monthNumber(month) >= cutoff));
}

function dateInSelectedRange(value, includedMonths) {
  if (ui.date.value === "all") return true;
  const date = dateKey(value);
  return date !== "unknown" && includedMonths.has(date.slice(0, 7));
}

function updateFeaturedReels(includedMonths) {
  for (const grid of document.querySelectorAll("#featured-reel .featured-reel-grid")) {
    let visible = 0;
    for (const link of grid.querySelectorAll(".featured-reel-link")) {
      const date = link.querySelector("time.featured-reel-date")?.getAttribute("datetime");
      link.hidden = !dateInSelectedRange(date, includedMonths);
      if (!link.hidden) visible++;
    }
    grid.hidden = visible === 0;
    if (grid.previousElementSibling?.classList.contains("featured-reel-month")) {
      grid.previousElementSibling.hidden = grid.hidden;
    }
  }
}

function readLastBannerKey() {
  try {
    return window.localStorage?.getItem(BANNER_STORAGE_KEY) || null;
  } catch {
    return null;
  }
}

function saveLastBannerKey(key) {
  try {
    window.localStorage?.setItem(BANNER_STORAGE_KEY, key);
  } catch {}
}

function updateHeroBanner(forceShuffle = false) {
  if (!ui.heroBanner) return;
  bannerItems = newestFirst(gallery.posts).reverse().flatMap(post => photos(post)
    .filter(({ asset, result }) => asset.userExcluded !== true && (asset.manualSelection === true || result?.state === "candidate"))
    .map(({ asset }) => ({
      key: JSON.stringify([post.id, asset.id]),
      src: mediaUrl(asset.path),
      title: post.title || "照片貼文",
      date: dateLabel(dateKey(post.publishedAt)),
      dateIso: dateKey(post.publishedAt),
      postId: post.id,
      assetId: asset.id,
    }))).filter(item => item.src);
  if (!bannerItems.length) {
    bannerCurrentIndex = -1;
    bannerCurrentKey = null;
    ui.heroBanner.hidden = true;
    return;
  }
  const existingIndex = !forceShuffle && bannerCurrentKey !== null
    ? bannerItems.findIndex(item => item.key === bannerCurrentKey)
    : -1;
  if (existingIndex >= 0) {
    bannerCurrentIndex = existingIndex;
  } else {
    const avoidKey = forceShuffle ? bannerCurrentKey : readLastBannerKey();
    const candidates = bannerItems.length > 1 && avoidKey
      ? bannerItems.map((item, index) => ({ item, index })).filter(({ item }) => item.key !== avoidKey).map(({ index }) => index)
      : bannerItems.map((_, index) => index);
    const pool = candidates.length ? candidates : bannerItems.map((_, index) => index);
    bannerCurrentIndex = pool[Math.floor(Math.random() * pool.length)];
  }
  const item = bannerItems[bannerCurrentIndex];
  bannerCurrentKey = item.key;
  saveLastBannerKey(item.key);
  if (ui.heroBannerBg) ui.heroBannerBg.src = item.src;
  if (ui.heroBannerImage) {
    ui.heroBannerImage.src = item.src;
    ui.heroBannerImage.alt = `${item.title}，${item.date}`;
  }
  if (ui.heroBannerDate) {
    ui.heroBannerDate.textContent = item.date;
    if (item.dateIso && item.dateIso !== "unknown") ui.heroBannerDate.setAttribute("datetime", item.dateIso);
  }
  if (ui.heroBannerCaption) ui.heroBannerCaption.textContent = item.title;
  if (ui.heroBannerShuffle) ui.heroBannerShuffle.disabled = bannerItems.length < 2;
  ui.heroBanner.hidden = false;
}

function render() {
  if (!gallery) return;
  updateHeroBanner(false);
  const allPhotos = gallery.posts.flatMap(photos);
  const includedMonths = monthsForFilter();
  const inSelectedRange = post => dateInSelectedRange(post.publishedAt, includedMonths);
  updateFeaturedReels(includedMonths);
  const visiblePhotos = post => photos(post).filter(photo =>
    photo.asset.userExcluded === true ? controlMode : filter === "all" || photo.result?.state === "candidate");
  const navEntries = newestFirst(gallery.posts).map(post => ({ post, photos: visiblePhotos(post) }))
    .filter(entry => entry.photos.length && inSelectedRange(entry.post));
  updateMonthNavigation(navEntries);
  const datePosts = newestFirst(gallery.posts.filter(inSelectedRange));
  const datePhotos = datePosts.flatMap(photos);
  document.querySelector("#count-all").textContent = datePhotos.filter(photo => controlMode || photo.asset.userExcluded !== true).length;
  document.querySelector("#count-candidate").textContent = datePhotos.filter(photo => photo.asset.userExcluded !== true && photo.result?.state === "candidate").length;
  const displayed = navEntries;
  const firstPostByMonth = new Map();
  for (const { post } of navEntries) {
    const date = dateKey(post.publishedAt);
    // Entries are newest first, so the final post stored for each month is
    // the earliest visible post in that month.
    if (date !== "unknown") firstPostByMonth.set(date.slice(0, 7), post.id);
  }
  const latestPostId = navEntries[0]?.post.id;
  const slideshowItems = [...displayed].reverse().flatMap(entry => entry.photos.map(({ asset }) => ({
    src: mediaUrl(asset.path),
    title: entry.post.title || "照片貼文",
    date: dateLabel(dateKey(entry.post.publishedAt)),
    postId: entry.post.id,
    assetId: asset.id,
  }))).filter(item => item.src);
  const slideshowIndices = new Map(slideshowItems.map((item, index) =>
    [JSON.stringify([item.postId, item.assetId]), index]));
  ui.content.replaceChildren();
  if (displayed.length) {
    const list = element("div", "post-list");
    displayed.forEach(entry => {
      const date = dateKey(entry.post.publishedAt);
      const month = date === "unknown" ? null : date.slice(0, 7);
      const monthAnchorId = month && firstPostByMonth.get(month) === entry.post.id ? `month-${month}` : null;
      list.append(postCard(entry.post, entry.photos, monthAnchorId, entry.post.id === latestPostId,
        slideshowItems, slideshowIndices));
    });
    ui.content.append(list);
  } else ui.content.append(emptyState(allPhotos.length));
}

function validCount(value) {
  return Number.isSafeInteger(value) && value >= 0;
}

function appendRunCounts(container, status) {
  const counts = status.counts || {};
  const photoLabels = { inspectedPhotos: "本次新檢查", candidatePhotos: "本次候選", noMatchPhotos: "人臉比對未命中", noFacePhotos: "未偵測到人臉", likedPhotos: "照片新增讚" };
  const photoText = Object.entries(photoLabels).filter(([key]) => validCount(counts[key]))
    .map(([key, label]) => `${label} ${counts[key]} 張`).join(" · ");
  if (photoText) container.append(element("p", "job-counts", photoText));
  const cachedPosts = validCount(counts.cachedPosts) ? counts.cachedPosts : Array.isArray(status.posts)
    ? status.posts.filter(post => post && (post.checkMode === "cached" || post.reason === "already_processed")).length : null;
  const postCounts = [["本次處理", counts.processedPosts], ["沿用先前結果", cachedPosts], ["略過", counts.skippedPosts], ["失敗", counts.failedPosts]];
  const postText = postCounts.filter(([, count]) => validCount(count)).map(([label, count]) => `${label} ${count} 篇`).join(" · ");
  if (postText) container.append(element("p", "job-counts", postText));
}

function updatePostAudits() {
  const status = gallery.jobStatus || {};
  const posts = newestFirst(Array.isArray(status.posts) ? status.posts.filter(post => post && typeof post === "object" && !["out_of_range", "missing_date"].includes(post.reason)) : []);
  ui.postAudits.replaceChildren();
  if (!posts.length) {
    ui.postAudits.append(element("p", "audit-note", "尚無逐篇照片核對紀錄。本機保留照片的數量無法確認原貼文是否全部檢查。"));
    return;
  }
  const discoveryIncomplete = status.discovery?.state === "partial" || ["scan_limit", "feed_stalled", "missing_date"].includes(status.reason);
  const auditNote = status.discoveryMode === "direct_post"
    ? "以下是指定貼文的照片檢查紀錄；本次沒有掃描粉專動態列表。"
    : discoveryIncomplete
      ? "貼文列表掃描尚未完整，所選日期範圍尚未完整。逐篇照片比對完成不代表已取得範圍內所有貼文。"
      : "以下紀錄列出本次取得的貼文；逐篇照片比對完成不代表已取得日期範圍內所有貼文。";
  ui.postAudits.append(element("p", "audit-note", auditNote));
  const wrapper = element("div", "audit-table-scroll");
  wrapper.setAttribute("tabindex", "0");
  wrapper.setAttribute("role", "region");
  wrapper.setAttribute("aria-label", "逐篇照片檢查紀錄，可水平捲動");
  const table = element("table", "audit-table");
  const caption = element("caption", "visually-hidden", "本次取得貼文的照片總數與比對紀錄");
  const head = element("thead");
  const headings = element("tr");
  ["貼文日期／原貼文", "照片總數", "已比對", "候選", "本機保留", "檢查狀態"].forEach(label => {
    const cell = element("th", "", label);
    cell.setAttribute("scope", "col");
    headings.append(cell);
  });
  head.append(headings);
  const body = element("tbody");
  posts.forEach(post => {
    const row = element("tr");
    const source = element("td", "audit-source");
    const date = dateKey(post.publishedAt);
    source.append(element("span", "audit-date", date === "unknown" ? "日期未核對" : dateLabel(date)));
    source.append(element("span", "audit-title", post.title || "照片貼文"));
    const link = sourceLink(post.sourceUrl);
    if (link) source.append(link);
    row.append(source);
    const attachments = post.attachments || {};
    const attachmentComplete = attachments.state === "complete" && attachments.method === "explicit_limit_and_pagination"
      && attachments.requestedLimit === 100 && validCount(post.photoCount) && attachments.photoCount === post.photoCount;
    const candidateCount = validCount(post.candidatePhotoCount) ? post.candidatePhotoCount : post.historicalCandidatePhotoCount;
    const retainedPosts = typeof post.galleryPostId === "string" ? gallery.posts.filter(item => item.id === post.galleryPostId) : [];
    const retainedCount = retainedPosts.length === 1 ? photos(retainedPosts[0]).length : post.retainedPhotoCount;
    const values = [attachmentComplete ? post.photoCount : null, post.inspectedPhotoCount, candidateCount, retainedCount];
    values.forEach(value => row.append(element("td", "audit-number", validCount(value) ? value : "未核對")));
    const check = element("td", "audit-check");
    const mode = post.checkMode === "cached" ? "沿用先前結果" : post.checkMode === "fresh" ? "本次檢查" : "檢查方式未核對";
    const fullyChecked = attachmentComplete && validCount(post.inspectedPhotoCount) && post.inspectedPhotoCount === post.photoCount
      && ["fresh", "cached"].includes(post.checkMode) && typeof post.checkedAt === "string" && Number.isFinite(Date.parse(post.checkedAt));
    const result = attachments.state === "incomplete" ? "附件尚未完整" : fullyChecked ? "全部照片已比對"
      : attachmentComplete ? "尚未全部比對" : "照片總數未核對";
    check.append(element("span", "", `${mode} · ${result}`));
    if (typeof post.checkedAt === "string" && Number.isFinite(Date.parse(post.checkedAt))) {
      check.append(element("span", "audit-time", `${runDateFormatter.format(new Date(post.checkedAt))}（台灣時間）`));
    } else check.append(element("span", "audit-time", "檢查時間未核對"));
    row.append(check);
    body.append(row);
  });
  table.append(caption, head, body);
  wrapper.append(table);
  ui.postAudits.append(wrapper);
}

function updateJobStatus() {
  ui.schedule.textContent = "每天 20:00（台灣時間）";
  const status = gallery.jobStatus;
  ui.jobStatus.replaceChildren();
  ui.jobStatus.hidden = !status || typeof status !== "object";
  if (ui.jobStatus.hidden) return;
  const states = { complete: "最近一次流程已完成", partial: "最近一次流程部分完成", blocked: "最近一次流程受阻", failed: "最近一次流程失敗", error: "最近一次流程失敗", running: "照片流程進行中", idle: "等待每日照片流程", skipped: "最近一次流程已略過", locked: "已有照片流程正在執行" };
  ui.jobStatus.append(element("strong", "", states[status.state] || "每日照片流程狀態"));
  const mode = status.discoveryMode === "direct_post" ? "指定貼文直取" : status.discoveryMode === "replay" ? "觀察紀錄重播" : status.discoveryMode === "live" ? "即時瀏覽器掃描" : "發現方式未提供";
  ui.jobStatus.append(element("p", "job-mode", `${status.simulated === true ? "模擬執行" : "正式執行"} · ${mode}`));
  appendRunCounts(ui.jobStatus, status);
  if (typeof status.message === "string" && status.message) ui.jobStatus.append(element("p", "", status.message));
  if (typeof status.lastRunAt === "string" && Number.isFinite(Date.parse(status.lastRunAt))) {
    ui.jobStatus.append(element("p", "job-time", `最近執行：${runDateFormatter.format(new Date(status.lastRunAt))}（台灣時間）`));
  }
}

function updateMetadata() {
  if (!["all", "1", "2", "3", "6"].includes(ui.date.value)) ui.date.value = "all";
  const fetchStatus = gallery.fetchStatus || {};
  ui.status.replaceChildren();
  ui.status.hidden = !controlMode || (!fetchStatus.message && fetchStatus.state !== "blocked");
  if (!ui.status.hidden) {
    ui.status.append(element("strong", "", fetchStatus.state === "blocked" ? "Facebook 照片取得尚未成功" : "照片匯入狀態"));
    if (typeof fetchStatus.message === "string") ui.status.append(element("p", "", fetchStatus.message));
    if (fetchStatus.state === "blocked") ui.status.append(element("p", "", "照片取得流程尚未完成，已保留的本機照片仍可查看。"));
  }
  updateJobStatus();
  updatePostAudits();
  const source = sourceLink(gallery.sourcePage, "小鹿托嬰中心 ↗");
  if (source) { source.id = "source-page"; document.querySelector("#source-page").replaceWith(source); }
}

function archiveSegment(value, fallback) {
  const safe = String(value || "").normalize("NFKC").replace(/[\\/:*?"<>|\u0000-\u001f]/g, "_").replace(/^\.+/, "").trim().slice(0, 100);
  return safe || fallback;
}

function downloadableImages() {
  const files = [], paths = new Set(), names = new Set();
  const includedMonths = monthsForFilter();
  const add = (url, name) => {
    const extensionStart = name.lastIndexOf(".");
    const directoryStart = name.lastIndexOf("/");
    const stem = extensionStart > directoryStart ? name.slice(0, extensionStart) : name;
    const extension = extensionStart > directoryStart ? name.slice(extensionStart) : "";
    let uniqueName = name, suffix = 2;
    while (names.has(uniqueName)) uniqueName = `${stem}-${suffix++}${extension}`;
    names.add(uniqueName);
    files.push({ url, name: uniqueName });
  };
  for (const post of gallery.posts) {
    if (!dateInSelectedRange(post.publishedAt, includedMonths)) continue;
    const date = dateKey(post.publishedAt);
    for (const asset of Array.isArray(post.assets) ? post.assets : []) {
      if (asset?.type !== "image" || asset.userExcluded === true || typeof asset.path !== "string") continue;
      const url = mediaUrl(asset.path);
      if (!url || paths.has(url)) continue;
      paths.add(url);
      const filename = archiveSegment(asset.path.split("/").at(-1), `${asset.id || "image"}.jpg`);
      add(url, `日常相簿/${date}_${archiveSegment(post.id, "貼文")}/${filename}`);
    }
  }
  document.querySelectorAll("#featured-reel .featured-reel-link").forEach(link => {
    const date = link.querySelector("time.featured-reel-date")?.getAttribute("datetime");
    if (!dateInSelectedRange(date, includedMonths)) return;
    const image = link.querySelector("img[src]");
    if (!image) return;
    const parsed = new URL(image.getAttribute("src"), window.location.href);
    if (parsed.origin !== window.location.origin || !/^\/videos\/reel-preview-\d+\.png$/.test(parsed.pathname) || paths.has(parsed.pathname)) return;
    paths.add(parsed.pathname);
    add(parsed.pathname, `影片預覽/${parsed.pathname.split("/").at(-1)}`);
  });
  return files;
}

function updateDownloadLabel() {
  const labels = {
    all: "下載所有圖片",
    1: "下載近一個月圖片",
    2: "下載近二個月圖片",
    3: "下載近三個月圖片",
    6: "下載近六個月圖片",
  };
  ui.download.textContent = labels[ui.date.value] || labels.all;
}

async function downloadAllImages() {
  if (!gallery || ui.download.disabled) return;
  const files = downloadableImages();
  if (!files.length) {
    ui.downloadStatus.hidden = false;
    ui.downloadStatus.textContent = "目前沒有可下載的圖片。";
    return;
  }
  ui.download.disabled = true;
  ui.downloadStatus.hidden = false;
  ui.downloadStatus.textContent = `正在準備 ${files.length} 張圖片…`;
  try {
    const entries = new Array(files.length);
    let next = 0, completed = 0, failure = null;
    const worker = async () => {
      while (!failure) {
        const index = next++;
        if (index >= files.length) return;
        const file = files[index];
        try {
          const response = await fetch(file.url, { cache: "no-store" });
          if (!response.ok) throw new Error(`${file.name}（HTTP ${response.status}）`);
          entries[index] = { name: file.name, data: new Uint8Array(await response.arrayBuffer()) };
          completed++;
          ui.downloadStatus.textContent = `正在下載並壓縮圖片 ${completed}/${files.length}…`;
        } catch (error) {
          failure = error;
        }
      }
    };
    await Promise.all(Array.from({ length: Math.min(6, files.length) }, worker));
    if (failure) throw failure;
    ui.downloadStatus.textContent = `正在建立 ${files.length} 張圖片的 ZIP 壓縮檔…`;
    const archive = await window.SunnyEggArchive.createZip(entries);
    const url = URL.createObjectURL(archive);
    const link = document.createElement("a");
    link.href = url;
    link.download = `我在小鹿的每一天-${new Date().toISOString().slice(0, 10)}.zip`;
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 60_000);
    ui.downloadStatus.textContent = `完成，已打包下載 ${files.length} 張圖片。`;
  } catch (error) {
    ui.downloadStatus.textContent = `下載失敗：${error instanceof Error ? error.message : "圖片壓縮未完成，請稍後重試。"}`;
  } finally {
    ui.download.disabled = false;
  }
}

async function loadGallery() {
  if (cloud && window.SunnyEggAccess?.isGranted() !== true) return;
  const requestId = ++galleryRequestId;
  ui.refresh.disabled = true;
  ui.content.setAttribute("aria-busy", "true");
  ui.error.hidden = true;
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 15000);
  try {
    const galleryUrl = cloud && controlMode ? "/api/gallery?ctrl=1" : "/api/gallery";
    const response = await (cloud ? cloud.request(galleryUrl, { cache: "no-store", signal: controller.signal }) : fetch(galleryUrl, { cache: "no-store", signal: controller.signal }));
    if (requestId !== galleryRequestId) return;
    if (!response.ok) {
      const detail = await response.json().catch(() => ({}));
      throw new Error(`相簿服務回應 HTTP ${response.status}${typeof detail.error === "string" ? `：${detail.error}` : ""}`);
    }
    const data = await response.json();
    if (requestId !== galleryRequestId) return;
    if (data.version !== 1 || !Array.isArray(data.posts)) throw new Error("相簿資料格式不符合版本 1");
    gallery = { ...data, posts: data.posts.filter(post => post && typeof post === "object" && post.kind === "photos") };
    updateMetadata();
    setFilter(filter);
    render();
  } catch (error) {
    if (requestId !== galleryRequestId) return;
    const detail = error.name === "AbortError" ? "讀取超過 15 秒" : error.message;
    ui.error.textContent = cloud ? `無法讀取相簿：${detail}。請稍後重新整理頁面。` : `無法讀取本機相簿：${detail}。請確認本機服務已啟動，再按「重新讀取本機資料」。${gallery ? "下方保留上次成功讀取的內容，可能不是最新狀態。" : ""}`;
    ui.error.hidden = false;
    if (!gallery) {
      ui.content.replaceChildren(element("div", "loading-state", "本機服務連線成功後，這裡會顯示候選照片與已保留的照片。"));
    }
  } finally {
    clearTimeout(timeout);
    if (requestId === galleryRequestId) {
      ui.refresh.disabled = false;
      ui.content.setAttribute("aria-busy", "false");
      if (window.location.hash === "#featured-reel" || window.location.hash === "#yt-reel") {
        document.querySelector(window.location.hash)?.scrollIntoView({ behavior: "instant", block: "start" });
      }
    }
  }
}

function setManualBusy(busy) {
  manualBusy = busy;
  const disabled = busy || !manualOptions;
  ui.fetchControls.disabled = disabled;
  [ui.fetchPreset, ui.fetchStart, ui.fetchEnd, ui.fetchSubmit].forEach(control => { control.disabled = disabled; });
  ui.manualPostUrl.disabled = busy;
  ui.manualPostSubmit.disabled = busy;
  ui.manualPostSubmit.textContent = busy ? "抓取進行中…" : "抓取指定貼文";
  ui.manualPostForm.setAttribute("aria-busy", String(busy));
  ui.fetchForm.setAttribute("aria-busy", String(busy));
  ui.fetchSubmit.textContent = busy ? (manualRun?.state === "running" ? "抓取進行中…" : "確認抓取狀態…") : "立即抓取貼文";
}

function showManualMessage(message) {
  ui.manualStatus.hidden = false;
  ui.manualStatus.replaceChildren(element("strong", "", message));
}

function updateFetchRange() {
  ui.fetchRange.textContent = `抓取日期：${ui.fetchStart.value} 至 ${ui.fetchEnd.value}（台灣時間，含起訖日）`;
}

function selectFetchPreset() {
  if (manualBusy || !manualOptions) return;
  const preset = manualOptions.presets.find(preset => preset.value === ui.fetchPreset.value);
  if (preset) {
    ui.fetchStart.value = preset.startDate;
    ui.fetchEnd.value = preset.endDate;
  }
  updateFetchRange();
}

async function manualRequest(url, init = {}) {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 15000);
  try {
    if (cloud && !controlMode) throw new Error("請先登入管理員帳號。");
    const response = await (cloud ? cloud.request(url, { cache: "no-store", ...init, signal: controller.signal }) : fetch(url, { cache: "no-store", ...init, signal: controller.signal }));
    const data = await response.json();
    return { response, data };
  } finally { clearTimeout(timeout); }
}

function scheduleManualPoll() {
  clearTimeout(manualPollTimer);
  if (cloud && !controlMode) return;
  manualPollTimer = setTimeout(() => { manualPollTimer = null; reconcileManualStatus(); }, 2000);
}

function appendManualProgress(container, status) {
  const progress = status.progress;
  if (status.state !== "running" || !progress || typeof progress !== "object") return;
  const titles = {
    preparing: "準備本機辨識",
    opening_post: "開啟指定貼文",
    scanning: "掃描貼文列表",
    resolving: "讀取貼文資訊",
    collecting: "讀取相簿照片",
    downloading: "下載照片",
    recognizing: "辨識照片",
    saving: "保存照片與結果",
    finalizing: "整理抓取結果",
  };
  const title = titles[progress.phase];
  if (!title) return;
  const panel = element("div", "fetch-progress");
  panel.setAttribute("aria-live", "off");
  panel.append(element("strong", "fetch-progress-title", title));

  let detail = "工作正在進行，請稍候。";
  if (progress.phase === "opening_post") detail = "直接載入該貼文，不掃描動態列表。";
  else if (progress.phase === "collecting") detail = `已讀取 ${validCount(progress.currentPhoto) ? progress.currentPhoto : 0} 張照片；正在確認相簿完整性。`;
  else if (progress.phase === "scanning" && validCount(progress.scrolls) && validCount(progress.scrollLimit)) {
    detail = `已捲動 ${progress.scrolls}/${progress.scrollLimit} 次 · 發現 ${validCount(progress.discoveredPosts) ? progress.discoveredPosts : 0} 篇照片貼文`;
  } else if (validCount(progress.totalPosts) && progress.totalPosts > 0) {
    const completed = Math.min(validCount(progress.completedPosts) ? progress.completedPosts : 0, progress.totalPosts);
    const current = Math.min(validCount(progress.currentPost) && progress.currentPost > 0
      ? progress.currentPost : completed + 1, progress.totalPosts);
    detail = `貼文 ${current}/${progress.totalPosts} · 已完成 ${completed}/${progress.totalPosts} 篇`;
    if (["downloading", "recognizing"].includes(progress.phase) &&
        validCount(progress.currentPhoto) && validCount(progress.currentPhotoTotal) && progress.currentPhotoTotal > 0) {
      detail += ` · 照片 ${Math.min(progress.currentPhoto, progress.currentPhotoTotal)}/${progress.currentPhotoTotal} 張`;
    }
  } else if (progress.phase === "resolving") detail = "正在整理已發現的貼文。";

  panel.append(element("span", "fetch-progress-detail", detail));
  const track = element("div", "fetch-progress-track");
  track.setAttribute("role", "progressbar");
  track.setAttribute("aria-label", "貼文抓取進度");
  const fill = element("div", "fetch-progress-fill");
  if (["scanning", "preparing", "opening_post", "collecting"].includes(progress.phase) || !validCount(progress.totalPosts) || progress.totalPosts === 0) {
    track.setAttribute("aria-valuetext", "進行中");
    fill.classList.add("indeterminate");
  } else {
    const completed = Math.min(validCount(progress.completedPosts) ? progress.completedPosts : 0, progress.totalPosts);
    let withinPost = 0;
    if (["downloading", "recognizing"].includes(progress.phase) &&
        validCount(progress.currentPhoto) && validCount(progress.currentPhotoTotal) && progress.currentPhotoTotal > 0) {
      const photoRatio = Math.min(progress.currentPhoto / progress.currentPhotoTotal, 1);
      withinPost = progress.phase === "downloading" ? 0.05 + 0.45 * photoRatio : 0.5 + 0.45 * photoRatio;
    } else if (progress.phase === "saving") withinPost = 0.98;
    else if (progress.phase === "resolving") withinPost = 0.05;
    const ratio = Math.min(0.99, (completed + withinPost) / progress.totalPosts);
    track.setAttribute("aria-valuemin", "0");
    track.setAttribute("aria-valuemax", String(progress.totalPosts));
    track.setAttribute("aria-valuenow", String(Math.min(progress.totalPosts, completed + withinPost)));
    track.setAttribute("aria-valuetext", `${Math.round(ratio * 100)}%`);
    fill.style.width = `${Math.round(ratio * 100)}%`;
  }
  track.append(fill);
  panel.append(track);
  container.append(panel);
}

function applyManualStatus(status, refreshGallery = true) {
  const labels = { idle: "", running: "貼文抓取進行中", complete: "貼文抓取已完成", partial: "貼文抓取部分完成", blocked: "貼文抓取受阻", failed: "貼文抓取失敗" };
  if (!status || !Object.hasOwn(labels, status.state)) throw new Error("Invalid fetch status");
  const wasBusy = manualBusy;
  manualRun = status;
  clearTimeout(manualPollTimer);
  manualPollTimer = null;
  setManualBusy(status.state === "running");
  ui.manualStatus.replaceChildren();
  ui.manualStatus.hidden = status.state === "idle";
  if (status.state !== "idle") {
    ui.manualStatus.append(element("strong", "", labels[status.state]));
    if (status.range && /^\d{4}-\d{2}-\d{2}$/.test(status.range.startDate) && /^\d{4}-\d{2}-\d{2}$/.test(status.range.endDate)) {
      ui.manualStatus.append(element("p", "", `${status.range.startDate} 至 ${status.range.endDate}（台灣時間，含起訖日）`));
    } else if (status.targetType === "post") ui.manualStatus.append(element("p", "", "直接處理指定貼文；不掃描動態列表。"));
    if (typeof status.message === "string" && status.message) ui.manualStatus.append(element("p", "", status.message));
    appendManualProgress(ui.manualStatus, status);
    appendRunCounts(ui.manualStatus, status);
    if (typeof status.finishedAt === "string" && Number.isFinite(Date.parse(status.finishedAt))) {
      ui.manualStatus.append(element("p", "job-time", `結束時間：${runDateFormatter.format(new Date(status.finishedAt))}（台灣時間）`));
    }
  }
  if (status.state === "running") scheduleManualPoll();
  else if (refreshGallery && wasBusy && status.state !== "idle") loadGallery();
  if (manualOptionsFailed) {
    if (status.state === "idle") showManualMessage("無法讀取抓取設定，請重新整理頁面後再試。");
    else ui.manualStatus.append(element("p", "", "無法讀取抓取設定，請重新整理頁面後再試。"));
  }
}

async function reconcileManualStatus(refreshGallery = true) {
  try {
    const { response, data } = await manualRequest("/api/manual-fetch/status");
    if (!response.ok) throw new Error("Status unavailable");
    applyManualStatus(data, refreshGallery);
  } catch {
    setManualBusy(true);
    showManualMessage("暫時無法確認抓取狀態，正在重新連線。請稍候。");
    scheduleManualPoll();
  }
}

async function refreshManualOptions(useDefault = false) {
  const selected = useDefault ? "3d" : ui.fetchPreset.value;
  const { response, data } = await manualRequest("/api/manual-fetch/options");
  if (!response.ok || data.timeZone !== "Asia/Taipei" || !Array.isArray(data.presets) || !data.defaultRange || !data.minDate || !data.maxDate) throw new Error("Options unavailable");
  manualOptions = data;
  manualOptionsFailed = false;
  ui.fetchPreset.replaceChildren(...data.presets.map(preset => new Option(preset.label, preset.value)), new Option("自訂日期", "custom"));
  const preset = data.presets.find(preset => preset.value === selected);
  ui.fetchPreset.value = preset ? selected : "custom";
  const range = useDefault ? data.defaultRange : preset;
  if (range) {
    ui.fetchStart.value = range.startDate;
    ui.fetchEnd.value = range.endDate;
  }
  [ui.fetchStart, ui.fetchEnd].forEach(input => { input.min = data.minDate; input.max = data.maxDate; });
  updateFetchRange();
}

async function initializeManualFetch() {
  if (cloud && !controlMode) return;
  setManualBusy(true);
  await Promise.all([
    (async () => {
      try {
        await refreshManualOptions(true);
        setManualBusy(manualBusy);
      } catch {
        manualOptionsFailed = true;
        setManualBusy(manualRun?.state === "running");
        if (manualRun && manualRun.state !== "idle") ui.manualStatus.append(element("p", "", "無法讀取抓取設定，請重新整理頁面後再試。"));
        else showManualMessage("無法讀取抓取設定，請重新整理頁面後再試。");
      }
    })(),
    reconcileManualStatus(),
  ]);
}

async function submitManualFetch(event) {
  event.preventDefault();
  if (manualBusy || !manualOptions) return;
  setManualBusy(true);
  ui.fetchSubmit.textContent = "確認最新日期…";
  showManualMessage("正在確認最新的抓取日期…");
  try {
    await refreshManualOptions();
  } catch {
    setManualBusy(false);
    showManualMessage("無法確認最新抓取日期，尚未送出抓取請求。請稍後再試。");
    return;
  }
  const startDate = ui.fetchStart.value, endDate = ui.fetchEnd.value;
  const validDate = value => /^\d{4}-\d{2}-\d{2}$/.test(value) && value >= manualOptions.minDate && value <= manualOptions.maxDate;
  if (!validDate(startDate) || !validDate(endDate) || startDate > endDate) {
    setManualBusy(false);
    showManualMessage("請確認抓取日期：起日須早於或等於迄日，範圍最多往前 3 個月。");
    return;
  }
  ui.fetchSubmit.textContent = "正在送出…";
  showManualMessage("正在送出貼文抓取請求…");
  try {
    const { response, data } = await manualRequest("/api/manual-fetch", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ startDate, endDate }),
    });
    if (response.status === 400) {
      setManualBusy(false);
      showManualMessage("無法開始抓取，請確認日期範圍後再試。最多可往前 3 個月。");
      return;
    }
    if (!response.ok && response.status !== 409) throw new Error("Fetch request unavailable");
    applyManualStatus(data.status && typeof data.status === "object" ? data.status : data);
  } catch {
    setManualBusy(true);
    showManualMessage("暫時無法確認抓取是否已開始，正在重新連線。請稍候。");
    scheduleManualPoll();
  }
}

async function submitManualPost(event) {
  event.preventDefault();
  if (manualBusy || !controlMode || !ui.manualPostForm.reportValidity()) return;
  setManualBusy(true);
  ui.manualPostSubmit.textContent = "正在送出…";
  showManualMessage("正在開啟指定貼文，不會掃描動態列表…");
  try {
    const { response, data } = await manualRequest("/api/manual-fetch/post?ctrl=1", {
      method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url: ui.manualPostUrl.value }),
    });
    if (response.status === 409 && data.status) {
      applyManualStatus(data.status);
      return;
    }
    if (!response.ok) {
      setManualBusy(false);
      showManualMessage(typeof data.error === "string" ? data.error : "無法開始指定貼文抓取，請確認網址後重試。");
      return;
    }
    applyManualStatus(data);
  } catch {
    setManualBusy(true);
    showManualMessage("暫時無法確認指定貼文抓取是否已開始，正在重新連線。請稍候。");
    scheduleManualPoll();
  }
}

function setManualPhotoBusy(busy) {
  manualPhotoBusy = busy;
  ui.manualPhotoUrls.disabled = busy;
  ui.manualPhotoSubmit.disabled = busy;
  ui.manualPhotoForm.setAttribute("aria-busy", String(busy));
  ui.manualPhotoSubmit.textContent = busy ? "正在處理照片…" : "送出並加入照片";
}

function applyManualPhotoStatus(status) {
  const labels = { idle: "", running: "正在手動加入照片", complete: "手動加入完成", partial: "批次部分完成", blocked: "手動加入受阻", failed: "手動加入失敗" };
  if (!status || !Object.hasOwn(labels, status.state)) throw new Error("Invalid manual photo status");
  const wasBusy = manualPhotoBusy;
  clearTimeout(manualPhotoPollTimer);
  manualPhotoPollTimer = null;
  setManualPhotoBusy(status.state === "running");
  ui.manualPhotoStatus.replaceChildren();
  ui.manualPhotoStatus.hidden = status.state === "idle";
  if (status.state !== "idle") {
    ui.manualPhotoStatus.append(element("strong", "", labels[status.state]));
    if (typeof status.message === "string" && status.message) ui.manualPhotoStatus.append(element("p", "", status.message));
    if (status.targetType === "photo_batch" && Number.isSafeInteger(status.photoCount)) {
      ui.manualPhotoStatus.append(element("p", "job-counts", `批次共 ${status.photoCount} 張照片`));
    }
    if (Array.isArray(status.photoResults)) {
      const results = element("ul", "manual-photo-results");
      status.photoResults.forEach((result, index) => {
        const label = { complete: "完成", partial: "部分完成", blocked: "受阻", failed: "失敗" }[result.state] || "處理中";
        const details = [label, result.message].filter(Boolean).join("：");
        results.append(element("li", "", `${index + 1}. ${details}`));
      });
      ui.manualPhotoStatus.append(results);
    }
    if (status.progress && Number.isSafeInteger(status.progress.currentPhoto) && Number.isSafeInteger(status.progress.totalPhotos)) {
      ui.manualPhotoStatus.append(element("p", "job-counts", `處理進度：${status.progress.currentPhoto}/${status.progress.totalPhotos}`));
    }
    if (typeof status.finishedAt === "string" && Number.isFinite(Date.parse(status.finishedAt))) {
      ui.manualPhotoStatus.append(element("p", "job-time", `結束時間：${runDateFormatter.format(new Date(status.finishedAt))}（台灣時間）`));
    }
  }
  if (status.state === "running") {
    manualPhotoPollTimer = setTimeout(reconcileManualPhotoStatus, 900);
  } else if (wasBusy && ["complete", "partial"].includes(status.state)) {
    if (status.state === "complete") ui.manualPhotoUrls.value = "";
    loadGallery();
  }
}

async function reconcileManualPhotoStatus() {
  try {
    const { response, data } = await manualRequest("/api/manual-photo/status?ctrl=1");
    if (!response.ok) throw new Error("Status unavailable");
    applyManualPhotoStatus(data);
  } catch {
    setManualPhotoBusy(true);
    ui.manualPhotoStatus.hidden = false;
    ui.manualPhotoStatus.replaceChildren(element("strong", "", "暫時無法確認手動加入狀態，正在重新連線。"));
    manualPhotoPollTimer = setTimeout(reconcileManualPhotoStatus, 1200);
  }
}

async function initializeManualPhoto() {
  if (!controlMode) return;
  await reconcileManualPhotoStatus();
}

async function submitManualPhoto(event) {
  event.preventDefault();
  if (!controlMode || manualPhotoBusy) return;
  const urls = ui.manualPhotoUrls.value.split(/\r?\n/).map(url => url.trim()).filter(Boolean);
  if (!urls.length || urls.length > 20) {
    ui.manualPhotoStatus.hidden = false;
    ui.manualPhotoStatus.replaceChildren(element("strong", "", "請每行輸入一個照片網址；一次可加入 1 到 20 張。"));
    return;
  }
  setManualPhotoBusy(true);
  ui.manualPhotoStatus.hidden = false;
  ui.manualPhotoStatus.replaceChildren(element("strong", "", `已送出 ${urls.length} 張照片，正在確認粉專來源…`));
  try {
    const { response, data } = await manualRequest("/api/manual-photo?ctrl=1", {
      method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ urls }),
    });
    if (response.status === 409 && data.status) {
      applyManualPhotoStatus(data.status);
      return;
    }
    if (!response.ok) {
      setManualPhotoBusy(false);
      ui.manualPhotoStatus.replaceChildren(element("strong", "", typeof data.error === "string" ? data.error : "無法手動加入照片，請確認網址後重試。"));
      return;
    }
    applyManualPhotoStatus(data);
  } catch {
    ui.manualPhotoStatus.replaceChildren(element("strong", "", "暫時無法確認手動加入是否已開始，正在重新連線。"));
    manualPhotoPollTimer = setTimeout(reconcileManualPhotoStatus, 900);
  }
}

document.querySelectorAll("[data-filter]").forEach(button => button.addEventListener("click", () => { setFilter(button.dataset.filter); render(); }));
updateDownloadLabel();
ui.date.addEventListener("change", () => { updateDownloadLabel(); render(); });
ui.refresh.addEventListener("click", loadGallery);
ui.download.addEventListener("click", downloadAllImages);
let diceAudioContext = null;
let bannerSwapTimer = null;

function playDiceRollSound() {
  try {
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtx) return;
    if (!diceAudioContext) diceAudioContext = new AudioCtx();
    const ctx = diceAudioContext;
    if (ctx.state === "suspended") ctx.resume().catch(() => {});
    const now = ctx.currentTime;
    const taps = [
      { offset: 0, gain: 0.22, freq: 1850, pitch: 380 },
      { offset: 0.055, gain: 0.19, freq: 2150, pitch: 430 },
      { offset: 0.12, gain: 0.16, freq: 1650, pitch: 340 },
      { offset: 0.20, gain: 0.13, freq: 2000, pitch: 390 },
      { offset: 0.30, gain: 0.09, freq: 1500, pitch: 310 },
      { offset: 0.42, gain: 0.06, freq: 1350, pitch: 270 },
    ];
    const noiseLength = Math.floor(ctx.sampleRate * 0.025);
    const noiseBuffer = ctx.createBuffer(1, noiseLength, ctx.sampleRate);
    const data = noiseBuffer.getChannelData(0);
    for (let i = 0; i < noiseLength; i++) data[i] = (Math.random() * 2 - 1) * Math.exp(-i / (noiseLength * 0.28));

    for (const tap of taps) {
      const start = now + tap.offset;
      const noise = ctx.createBufferSource();
      noise.buffer = noiseBuffer;
      const filter = ctx.createBiquadFilter();
      filter.type = "bandpass";
      filter.frequency.setValueAtTime(tap.freq, start);
      filter.Q.setValueAtTime(3.2, start);
      const noiseGain = ctx.createGain();
      noiseGain.gain.setValueAtTime(tap.gain, start);
      noiseGain.gain.exponentialRampToValueAtTime(0.001, start + 0.024);
      noise.connect(filter);
      filter.connect(noiseGain);
      noiseGain.connect(ctx.destination);
      noise.start(start);

      const osc = ctx.createOscillator();
      osc.type = "triangle";
      osc.frequency.setValueAtTime(tap.pitch, start);
      osc.frequency.exponentialRampToValueAtTime(tap.pitch * 0.55, start + 0.028);
      const oscGain = ctx.createGain();
      oscGain.gain.setValueAtTime(tap.gain * 0.45, start);
      oscGain.gain.exponentialRampToValueAtTime(0.001, start + 0.03);
      osc.connect(oscGain);
      oscGain.connect(ctx.destination);
      osc.start(start);
      osc.stop(start + 0.032);
    }
  } catch {}
}

if (ui.heroBannerShuffle) {
  ui.heroBannerShuffle.addEventListener("click", () => {
    ui.heroBannerShuffle.classList.remove("is-rolling");
    void ui.heroBannerShuffle.offsetWidth;
    ui.heroBannerShuffle.classList.add("is-rolling");
    playDiceRollSound();
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches || !ui.heroBanner) {
      updateHeroBanner(true);
      return;
    }
    window.clearTimeout(bannerSwapTimer);
    ui.heroBanner.classList.add("is-swapping");
    bannerSwapTimer = window.setTimeout(() => {
      bannerSwapTimer = null;
      updateHeroBanner(true);
      requestAnimationFrame(() => ui.heroBanner.classList.remove("is-swapping"));
    }, 480);
  });
  ui.heroBannerShuffle.addEventListener("animationend", () => {
    ui.heroBannerShuffle.classList.remove("is-rolling");
  });
}
if (ui.heroBannerPhotoButton) {
  ui.heroBannerPhotoButton.addEventListener("click", () => {
    if (bannerCurrentIndex >= 0 && bannerItems.length) openSlideshow(bannerItems, bannerCurrentIndex);
  });
}
ui.fetchPreset.addEventListener("change", selectFetchPreset);
[ui.fetchStart, ui.fetchEnd].forEach(input => input.addEventListener("change", () => {
  if (manualBusy) return;
  ui.fetchPreset.value = "custom";
  updateFetchRange();
}));
ui.fetchForm.addEventListener("submit", submitManualFetch);
ui.manualPostForm.addEventListener("submit", submitManualPost);
ui.manualPhotoForm.addEventListener("submit", submitManualPhoto);
let ytPlaylistData = null;
let ytSelectedVideoId = "";
let ytPlaylistLoaded = false;

function formatYtDuration(seconds) {
  if (!Number.isFinite(seconds) || seconds < 0) return "";
  const total = Math.round(seconds);
  const mins = Math.floor(total / 60);
  const secs = total % 60;
  return `${mins}:${String(secs).padStart(2, "0")}`;
}

function selectYtVideo(item, autoplay = true) {
  if (!item?.id || !ui.ytReelPlayer || !ytPlaylistData?.id) return;
  ytSelectedVideoId = item.id;
  const items = ytPlaylistData.items || [];
  const idx = items.findIndex(entry => entry.id === item.id);
  const params = new URLSearchParams({
    rel: "0",
  });
  // YouTube's embed player only loads the first 200 items of a playlist.
  if (idx >= 0 && idx < 200) {
    params.set("list", ytPlaylistData.id);
  }
  if (autoplay) params.set("autoplay", "1");
  ui.ytReelPlayer.src = `https://www.youtube.com/embed/${encodeURIComponent(item.id)}?${params.toString()}`;
  ui.ytPlaylistList?.querySelectorAll(".yt-reel-item").forEach(button => {
    const active = button.dataset.videoId === ytSelectedVideoId;
    button.classList.toggle("active", active);
    button.setAttribute("aria-current", active ? "true" : "false");
  });
}

function renderYtPlaylist(query = "") {
  if (!ui.ytPlaylistList || !ytPlaylistData) return;
  const normalized = query.trim().toLowerCase();
  const items = ytPlaylistData.items || [];
  const filtered = normalized
    ? items.filter(item => (item.title || "").toLowerCase().includes(normalized))
    : items;

  if (ui.ytPlaylistSummary) {
    const title = ytPlaylistData.title || "YouTube 播放清單";
    ui.ytPlaylistSummary.textContent = normalized
      ? `${title}（符合 ${filtered.length} / ${items.length} 部）`
      : `${title}（共 ${items.length} 部）`;
  }

  ui.ytPlaylistList.replaceChildren();
  if (!filtered.length) {
    ui.ytPlaylistList.append(element("p", "yt-reel-empty", "找不到符合的影片"));
    return;
  }

  const nodes = filtered.map(item => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "yt-reel-item";
    button.dataset.videoId = item.id;
    button.setAttribute("role", "listitem");
    if (item.id === ytSelectedVideoId) {
      button.classList.add("active");
      button.setAttribute("aria-current", "true");
    }
    const indexLabel = element("span", "yt-reel-item-index", String(items.indexOf(item) + 1));
    const titleLabel = element("span", "yt-reel-item-title", item.title || item.id);
    button.append(indexLabel, titleLabel);
    const durText = formatYtDuration(item.duration);
    if (durText) button.append(element("span", "yt-reel-item-duration", durText));
    button.addEventListener("click", () => selectYtVideo(item, true));
    return button;
  });
  ui.ytPlaylistList.replaceChildren(...nodes);
}

async function loadYtPlaylist() {
  if (ytPlaylistLoaded || !ui.ytPlaylistList) return;
  ytPlaylistLoaded = true;
  try {
    const response = await fetch("/yt-playlist.json", { cache: "no-store" });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    ytPlaylistData = await response.json();
    if (!ytSelectedVideoId && ytPlaylistData.items?.length) {
      ytSelectedVideoId = ytPlaylistData.items[0].id;
    }
    renderYtPlaylist(ui.ytPlaylistSearch?.value || "");
  } catch {
    if (ui.ytPlaylistList) {
      ui.ytPlaylistList.replaceChildren(element("p", "yt-reel-empty", "暫時無法載入播放清單，請點上方按鈕前往 YouTube 觀看。"));
    }
  }
}

if (ui.ytPlaylistSearch) {
  ui.ytPlaylistSearch.addEventListener("input", () => renderYtPlaylist(ui.ytPlaylistSearch.value));
}

if (!cloud || window.SunnyEggAccess?.isGranted() === true) {
  loadGallery();
  loadYtPlaylist();
}
if (!cloud) { initializeManualFetch(); initializeManualPhoto(); }
else {
  ui.refresh.textContent = "↻ 重新讀取相簿";
  cloud.onGalleryChange(loadGallery);
  window.addEventListener("sunnyegg-job-queued", () => { if (controlMode) reconcileManualStatus(); });
  window.addEventListener("sunnyegg-access-granted", loadYtPlaylist);
  cloud.subscribe(allowed => {
    controlMode = controlRequested && allowed === true;
    document.querySelectorAll("[data-control-only]").forEach(node => { node.hidden = !controlMode; });
    clearTimeout(manualPollTimer); clearTimeout(manualPhotoPollTimer);
    manualOptions = null; manualRun = null;
    setManualBusy(true); setManualPhotoBusy(!controlMode);
    if (controlMode) { initializeManualFetch(); initializeManualPhoto(); }
    if (window.SunnyEggAccess?.isGranted() === true) {
      loadGallery();
      loadYtPlaylist();
    }
  });
}
