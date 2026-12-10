// Kilat — tangkap muat turun Chrome/Edge dan hantar ke app Kilat (127.0.0.1:9614)
const APP = "http://127.0.0.1:9614";
const MIN_SIZE = 1024 * 1024; // fail < 1 MB biar Chrome urus sendiri

async function enabled() {
  const { on } = await chrome.storage.local.get({ on: true });
  return on;
}

async function cookiesFor(url) {
  try {
    const list = await chrome.cookies.getAll({ url });
    return list.map(c => `${c.name}=${c.value}`).join("; ");
  } catch { return ""; }
}

async function sendToApp(url, filename, referrer) {
  const body = { url, filename: filename || "", referrer: referrer || "", cookies: await cookiesFor(url) };
  const r = await fetch(APP + "/add", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body)
  });
  return r.ok;
}

chrome.downloads.onCreated.addListener(async (item) => {
  if (!(await enabled())) return;
  const url = item.finalUrl || item.url;
  if (!/^https?:/i.test(url)) return;                 // abaikan blob:/data:
  const isTorrent = /\.torrent(\?|$)/i.test(url) || /\.torrent$/i.test(item.filename || "") ||
                    item.mime === "application/x-bittorrent";
  if (!isTorrent && item.fileSize > 0 && item.fileSize < MIN_SIZE) return;
  try {
    await chrome.downloads.pause(item.id);
    const ok = await sendToApp(url, item.filename ? item.filename.split(/[\\/]/).pop() : "", item.referrer);
    if (ok) {
      await chrome.downloads.cancel(item.id);
      chrome.downloads.erase({ id: item.id });
    } else {
      chrome.downloads.resume(item.id);
    }
  } catch (e) {
    // Kilat tidak berjalan -> biar Chrome teruskan seperti biasa
    try { chrome.downloads.resume(item.id); } catch {}
  }
});

chrome.runtime.onInstalled.addListener(() => {
  chrome.contextMenus.create({ id: "kilat", title: "⚡ Muat turun dengan Kilat", contexts: ["link", "video", "audio", "image"] });
});

chrome.contextMenus.onClicked.addListener(async (info, tab) => {
  if (info.menuItemId !== "kilat") return;
  const url = info.linkUrl || info.srcUrl;
  if (url) { try { await sendToApp(url, "", tab && tab.url); } catch {} }
});

chrome.action.onClicked.addListener(async () => {
  const on = !(await enabled());
  await chrome.storage.local.set({ on });
  chrome.action.setBadgeText({ text: on ? "" : "OFF" });
  chrome.action.setBadgeBackgroundColor({ color: "#E6FF4A" });
});

chrome.runtime.onInstalled.addListener(() => {
  chrome.contextMenus.create({ id: "kilat-page", title: "⚡ Muat turun video halaman ini dengan Kilat", contexts: ["page"],
    documentUrlPatterns: ["*://*.youtube.com/*", "*://*.facebook.com/*", "*://*.tiktok.com/*", "*://*.instagram.com/*", "*://x.com/*", "*://*.twitter.com/*", "*://*.vimeo.com/*"] });
});
chrome.contextMenus.onClicked.addListener(async (info, tab) => {
  if (info.menuItemId === "kilat-page" && tab && tab.url) { try { await sendToApp(tab.url, "", ""); } catch {} }
});
