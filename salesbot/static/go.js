/* Opens a VPN app with the user's subscription. The Mini App sends people here in the browser
   (go#<app>/<subscription id>) because Telegram does not open app links from inside a Mini App.
   Only the apps below are possible, and the link always points at this shop's subscriptions. */
"use strict";

(() => {
  const enc = encodeURIComponent;
  const APPS = {
    v2rayng: { name: "v2rayNG", link: (url, name) => `v2rayng://install-sub?url=${enc(url)}#${enc(name)}` },
    happ: { name: "Happ", link: (url) => `happ://add/${url}` },
    hiddify: { name: "Hiddify", link: (url, name) => `hiddify://import/${url}#${enc(name)}` },
    streisand: { name: "Streisand", link: (url, name) => `streisand://import/${url}#${enc(name)}` },
    v2box: { name: "V2Box", link: (url, name) => `v2box://install-sub?url=${enc(url)}&name=${enc(name)}` },
    v2raytun: { name: "v2RayTun", link: (url) => `v2raytun://import/${url}` },
  };
  const $ = (id) => document.getElementById(id);
  let hash = "";
  try {
    hash = decodeURIComponent(location.hash.slice(1));
  } catch (e) {}
  const [appId, subId] = hash.split("/");
  const prefix = document.body.dataset.sub || "";
  if (!Object.prototype.hasOwnProperty.call(APPS, appId) || !/^[A-Za-z0-9_-]{1,64}$/.test(subId || "") || !/^https?:\/\//.test(prefix)) {
    $("title").textContent = "لینک نامعتبره";
    $("text").textContent = "این صفحه رو از دکمه‌ی «اتصال سریع» توی ربات باز کن.";
    $("hint").hidden = true;
    return;
  }
  const app = APPS[appId];
  const target = app.link(prefix + subId, document.body.dataset.brand || "VPN");
  $("title").textContent = `باز کردن ${app.name}`;
  const button = $("open");
  button.textContent = `باز کردن ${app.name}`;
  button.href = target;
  button.hidden = false;
  setTimeout(() => {
    location.href = target;
  }, 300);
})();
