/* Customer page of the sales bot (Telegram Mini App).
   No external scripts: the Telegram bridge below talks to the app directly, so the page also
   loads where telegram.org is blocked. Every string from the server is inserted as text. */
"use strict";

(() => {
  const BRAND = document.body.dataset.brand || "";
  const BOT = document.body.dataset.bot || "";
  const BG = "#070a18";

  /* ---- Telegram bridge (https://core.telegram.org/api/web-events) --------------------------- */
  const tg = (() => {
    const decode = (value) => {
      try {
        return decodeURIComponent(value.replace(/\+/g, "%20"));
      } catch (e) {
        return value;
      }
    };
    const parseHash = (hash) => {
      const params = {};
      hash = hash.replace(/^#/, "");
      if (!hash || (hash.indexOf("=") < 0 && hash.indexOf("?") < 0)) return params;
      const q = hash.indexOf("?");
      if (q >= 0) hash = hash.slice(q + 1);
      for (const part of hash.split("&")) {
        const [key, value] = part.split("=");
        params[decode(key)] = value == null ? null : decode(value);
      }
      return params;
    };
    let params = {};
    try {
      params = parseHash(location.hash.toString());
    } catch (e) {}
    try {
      // Telegram passes its parameters only on the first load: keep them for reloads.
      const stored = JSON.parse(sessionStorage.getItem("__tg_params") || "null");
      if (stored) for (const key in stored) if (params[key] === undefined) params[key] = stored[key];
      sessionStorage.setItem("__tg_params", JSON.stringify(params));
    } catch (e) {}

    let inIframe = false;
    try {
      inIframe = window.parent != null && window !== window.parent;
    } catch (e) {
      inIframe = true;
    }
    const handlers = {};
    const receive = (type, data) => {
      for (const fn of handlers[type] || []) {
        try {
          fn(data);
        } catch (e) {}
      }
    };
    window.Telegram = window.Telegram || {};
    window.Telegram.WebView = { receiveEvent: receive, initParams: params, isIframe: inIframe };
    window.TelegramGameProxy = { receiveEvent: receive };
    window.TelegramGameProxy_receiveEvent = receive;
    if (inIframe) {
      window.addEventListener("message", (event) => {
        if (event.source !== window.parent) return;
        let msg;
        try {
          msg = JSON.parse(event.data);
        } catch (e) {
          return;
        }
        if (!msg || !msg.eventType) return;
        if (msg.eventType === "reload_iframe") {
          try {
            window.parent.postMessage(JSON.stringify({ eventType: "iframe_will_reload" }), "*");
          } catch (e) {}
          location.reload();
          return;
        }
        receive(msg.eventType, msg.eventData);
      });
      try {
        window.parent.postMessage(JSON.stringify({ eventType: "iframe_ready", eventData: { reload_supported: true } }), "*");
      } catch (e) {}
    }

    const post = (type, data) => {
      const payload = data === undefined ? "" : data;
      try {
        if (window.TelegramWebviewProxy !== undefined) {
          window.TelegramWebviewProxy.postEvent(type, JSON.stringify(payload));
        } else if (window.external && "notify" in window.external) {
          window.external.notify(JSON.stringify({ eventType: type, eventData: payload }));
        } else if (inIframe) {
          window.parent.postMessage(JSON.stringify({ eventType: type, eventData: payload }), "*");
        } else {
          return false;
        }
        return true;
      } catch (e) {
        return false;
      }
    };
    const version = params.tgWebAppVersion || "6.0";
    const atLeast = (wanted) => {
      const a = version.split("."), b = wanted.split(".");
      for (let i = 0; i < Math.max(a.length, b.length); i++) {
        const x = parseInt(a[i] || "0", 10), y = parseInt(b[i] || "0", 10);
        if (x !== y) return x > y;
      }
      return true;
    };
    const initData = params.tgWebAppData || "";
    return {
      initData,
      platform: params.tgWebAppPlatform || "unknown",
      atLeast,
      post,
      on(type, fn) {
        (handlers[type] = handlers[type] || []).push(fn);
      },
      openTg(path) {
        if (initData && (inIframe || atLeast("6.1"))) post("web_app_open_tg_link", { path_full: path });
        else location.href = "https://t.me" + path;
      },
      openLink(url) {
        if (initData && atLeast("6.1")) post("web_app_open_link", { url });
        else window.open(url, "_blank", "noopener");
      },
      haptic(kind) {
        if (!initData || !atLeast("6.1")) return;
        if (kind === "success" || kind === "error" || kind === "warning") {
          post("web_app_trigger_haptic_feedback", { type: "notification", notification_type: kind });
        } else if (kind === "select") {
          post("web_app_trigger_haptic_feedback", { type: "selection_change" });
        } else {
          post("web_app_trigger_haptic_feedback", { type: "impact", impact_style: "light" });
        }
      },
      backButton(visible) {
        if (initData && atLeast("6.1")) post("web_app_setup_back_button", { is_visible: !!visible });
      },
      close() {
        post("web_app_close");
      },
    };
  })();

  /* ---- icons (fixed markup, never built from data) --------------------------------------------- */
  const ICONS = {
    subs: '<path d="M12 3l7 3v5c0 4.6-3 8.4-7 10-4-1.6-7-5.4-7-10V6z"/><path d="M9 12l2 2 4-4"/>',
    buy: '<path d="M13 2L4 14h7l-1 8 9-12h-7z"/>',
    invite: '<rect x="3" y="8" width="18" height="5" rx="1.5"/><path d="M5 13v7h14v-7M12 8v12"/><path d="M12 8C10.5 4.5 6.5 4.6 6.5 6.6 6.5 8 9 8 12 8zM12 8c1.5-3.5 5.5-3.4 5.5-1.4C17.5 8 15 8 12 8z"/>',
    help: '<circle cx="12" cy="12" r="9"/><path d="M9.6 9.3a2.5 2.5 0 114.1 1.9c-.9.7-1.7 1.2-1.7 2.5"/><path d="M12 17h.01"/>',
    refresh: '<path d="M20 12a8 8 0 11-2.34-5.66"/><path d="M20 4v5h-5"/>',
    copy: '<rect x="9" y="9" width="11" height="11" rx="2.5"/><path d="M5 15V6.5A2.5 2.5 0 017.5 4H15"/>',
    qr: '<rect x="4" y="4" width="6" height="6" rx="1.2"/><rect x="14" y="4" width="6" height="6" rx="1.2"/><rect x="4" y="14" width="6" height="6" rx="1.2"/><path d="M14 14h2v2h-2zM18 18h2v2h-2zM14 19h1M19 14h1"/>',
    renew: '<path d="M4.5 10a8 8 0 0114.2-3.2L20 8"/><path d="M20 4v4h-4"/><path d="M19.5 14a8 8 0 01-14.2 3.2L4 16"/><path d="M4 20v-4h4"/>',
    bolt: '<path d="M13 2L4 14h7l-1 8 9-12h-7z"/>',
    cart: '<circle cx="9" cy="20" r="1.4"/><circle cx="17" cy="20" r="1.4"/><path d="M3 4h2l2.3 11h10.4L20 8H6.3"/>',
    chev: '<path d="M15 6l-6 6 6 6"/>',
    share: '<path d="M12 15V3"/><path d="M7 8l5-5 5 5"/><path d="M5 14v5a2 2 0 002 2h10a2 2 0 002-2v-5"/>',
    chat: '<path d="M4 5h16v11H9l-5 4z"/>',
    channel: '<path d="M3 10v4h4l6 4V6l-6 4z"/><path d="M16.5 8.5a5 5 0 010 7"/>',
    gift: '<rect x="3" y="8" width="18" height="5" rx="1.5"/><path d="M5 13v7h14v-7M12 8v12"/><path d="M12 8C10.5 4.5 6.5 4.6 6.5 6.6 6.5 8 9 8 12 8zM12 8c1.5-3.5 5.5-3.4 5.5-1.4C17.5 8 15 8 12 8z"/>',
    download: '<path d="M12 4v11"/><path d="M7 10l5 5 5-5"/><path d="M5 20h14"/>',
    wifi: '<path d="M2 9a15 15 0 0120 0M5 12.5a10 10 0 0114 0M8.5 16a5 5 0 017 0"/><path d="M12 19.5h.01"/>',
    clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  };
  const icon = (name, cls) => {
    const tpl = document.createElement("template");
    tpl.innerHTML =
      '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
      ICONS[name] +
      "</svg>";
    const svg = tpl.content.firstChild;
    if (cls) svg.setAttribute("class", cls);
    return svg;
  };

  /* ---- DOM helpers ------------------------------------------------------------------------------ */
  const h = (tag, props, ...kids) => {
    const el = document.createElement(tag);
    for (const [key, value] of Object.entries(props || {})) {
      if (value == null || value === false) continue;
      if (key === "class") el.className = value;
      else if (key === "text") el.textContent = value;
      else if (key.startsWith("on")) el.addEventListener(key.slice(2), value);
      else el.setAttribute(key, value === true ? "" : value);
    }
    for (const kid of kids.flat()) {
      if (kid == null || kid === false) continue;
      el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
    }
    return el;
  };
  const fill = (el, ...kids) => {
    el.textContent = "";
    for (const kid of kids.flat()) if (kid != null && kid !== false) el.append(kid);
  };
  const fa = (value) => String(value).replace(/\d/g, (d) => "۰۱۲۳۴۵۶۷۸۹"[d]);
  const $ = (id) => document.getElementById(id);

  const view = $("view");
  const tabsEl = $("tabs");
  const sheet = $("sheet");
  const toastEl = $("toast");
  const refreshBtn = $("refresh");

  /* ---- state ------------------------------------------------------------------------------------- */
  let data = null;
  const payHint = () =>
    data && data.usdt ? "پرداخت کارت‌به‌کارت یا با تتر، توی چت ربات انجام می‌شه." : "پرداخت کارت‌به‌کارت توی چت ربات انجام می‌شه.";
  let tab = "subs";
  let busy = false;
  let loadedAt = 0;

  const STATE = {
    active: "فعال",
    waiting: "منتظر اولین اتصال",
    ended: "تموم شده",
    off: "غیرفعال",
    unknown: "نامعلوم",
  };
  const APPS = [
    { id: "v2rayng", name: "v2rayNG", letter: "V", on: ["android"], note: "اندروید" },
    { id: "happ", name: "Happ", letter: "H", on: ["android", "ios", "mac", "desktop"], note: "اندروید، آیفون، مک و ویندوز" },
    { id: "hiddify", name: "Hiddify", letter: "H", on: ["android", "ios", "mac", "desktop"], note: "اندروید، آیفون، مک و ویندوز" },
    { id: "streisand", name: "Streisand", letter: "S", on: ["ios", "mac"], note: "آیفون و مک" },
    { id: "v2box", name: "V2Box", letter: "V2", on: ["ios", "mac"], note: "آیفون و مک" },
    { id: "v2raytun", name: "v2RayTun", letter: "T", on: ["android", "ios"], note: "اندروید و آیفون" },
  ];
  const OS_NAME = { android: "اندروید", ios: "آیفون", mac: "مک", desktop: "کامپیوتر" };
  const DOWNLOADS = [
    {
      os: "اندروید",
      apps: [
        ["v2rayNG", "https://github.com/2dust/v2rayNG/releases/latest"],
        ["Happ", "https://github.com/Happ-proxy/happ-android/releases/latest/download/Happ.apk"],
        ["Hiddify", "https://github.com/hiddify/hiddify-app/releases/latest"],
      ],
    },
    {
      os: "آیفون و آیپد",
      apps: [
        ["Happ", "https://apps.apple.com/us/app/happ-proxy-utility/id6504287215"],
        ["Streisand", "https://apps.apple.com/us/app/streisand/id6450534064"],
        ["V2Box", "https://apps.apple.com/app/v2box-v2ray-client/id6446814690"],
      ],
    },
    {
      os: "ویندوز",
      apps: [
        ["v2rayN", "https://github.com/2dust/v2rayN/releases/latest"],
        ["Hiddify", "https://github.com/hiddify/hiddify-app/releases/latest"],
        ["Happ", "https://github.com/Happ-proxy/happ-desktop/releases/latest"],
      ],
    },
  ];

  const platform = () => {
    const p = tg.platform;
    if (p === "android" || p === "android_x") return "android";
    if (p === "ios") return "ios";
    if (p === "macos") return "mac";
    const ua = navigator.userAgent || "";
    if (/Android/i.test(ua)) return "android";
    if (/iPhone|iPad|iPod/i.test(ua)) return "ios";
    if (/Macintosh/i.test(ua)) return "mac";
    return "desktop";
  };

  /* ---- feedback ------------------------------------------------------------------------------------ */
  let toastTimer = 0;
  const toast = (text, ms = 2800) => {
    toastEl.textContent = text;
    toastEl.hidden = false;
    toastEl.classList.remove("show");
    void toastEl.offsetWidth; // restart the animation
    toastEl.classList.add("show");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => (toastEl.hidden = true), ms);
  };

  const syncBack = () => tg.backButton(!sheet.hidden || tab !== "subs");
  const openSheet = (title, ...content) => {
    $("sheet-title").textContent = title;
    fill($("sheet-body"), ...content);
    sheet.hidden = false;
    document.body.classList.add("locked");
    $("sheet-body").parentElement.scrollTop = 0;
    syncBack();
  };
  const closeSheet = () => {
    if (sheet.hidden) return;
    sheet.hidden = true;
    document.body.classList.remove("locked");
    syncBack();
  };

  const copy = async (text, message) => {
    let ok = false;
    try {
      if (navigator.clipboard && window.isSecureContext) {
        await navigator.clipboard.writeText(text);
        ok = true;
      }
    } catch (e) {}
    if (!ok) {
      const area = h("textarea", { readonly: true, class: "defs" });
      area.value = text;
      document.body.append(area);
      area.select();
      area.setSelectionRange(0, text.length);
      try {
        ok = document.execCommand("copy");
      } catch (e) {}
      area.remove();
    }
    if (ok) {
      tg.haptic("success");
      toast(message || "کپی شد ✅");
    } else {
      manualCopy(text);
    }
  };
  const manualCopy = (text) => {
    const box = h("div", { class: "link", text });
    openSheet("کپی دستی", h("p", { class: "muted", text: "کپی خودکار کار نکرد. روی متن زیر نگه دار و کپیش کن." }), h("div", { class: "list" }, box));
    try {
      const range = document.createRange();
      range.selectNodeContents(box);
      const selection = window.getSelection();
      selection.removeAllRanges();
      selection.addRange(range);
    } catch (e) {}
  };

  /* ---- server --------------------------------------------------------------------------------------- */
  const api = async (path, payload) => {
    const options = { method: payload ? "POST" : "GET", headers: { Authorization: "tma " + tg.initData } };
    if (payload) {
      options.headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(payload);
    }
    const response = await fetch(path, options);
    let body = null;
    try {
      body = await response.json();
    } catch (e) {}
    if (!response.ok) {
      const error = new Error((body && body.error) || "http " + response.status);
      error.status = response.status;
      throw error;
    }
    return body;
  };

  const load = async (quiet) => {
    if (!quiet || !data) skeleton();
    refreshBtn.classList.add("spin");
    try {
      data = await api("api/me");
      loadedAt = Date.now();
      $("hello").textContent = data.name ? `سلام ${data.name} 👋` : "سلام 👋";
      tabsEl.hidden = false;
      refreshBtn.hidden = false;
      render();
    } catch (error) {
      if (error.status === 401) fatal("expired");
      else if (!data) fatal("network");
      else toast("اتصال برقرار نشد. دوباره امتحان کن.");
    } finally {
      refreshBtn.classList.remove("spin");
    }
  };

  const chat = (start) => tg.openTg("/" + data.bot + (start ? "?start=" + start : ""));

  const handleResult = (result, startParam) => {
    closeSheet();
    switch (result && result.result) {
      case "sent":
        tg.haptic("success");
        toast("سفارشت توی چت ربات آماده‌ست ✅");
        setTimeout(() => chat(), 700);
        break;
      case "created":
        tg.haptic("success");
        toast("اکانت تستت ساخته شد 🎉");
        switchTab("subs");
        load(true);
        break;
      case "join":
        toast("اول باید عضو کانال بشی. ادامه‌اش توی چت ربات‌ه.", 3500);
        setTimeout(() => chat(), 1200);
        break;
      case "start":
        chat(startParam);
        break;
      default:
        tg.haptic("error");
        toast((result && result.message) || "یه مشکلی پیش اومد. دوباره امتحان کن.", 4000);
    }
  };
  const handleError = (error) => {
    tg.haptic("error");
    if (error.status === 401) fatal("expired");
    else if (error.status === 429) toast("یه لحظه صبر کن و دوباره بزن.");
    else toast("اتصال برقرار نشد. دوباره امتحان کن.");
  };

  const order = async (planId, serviceId) => {
    if (busy) return;
    const startParam = serviceId ? `renew_${serviceId}_${planId}` : `buy_${planId}`;
    tg.haptic();
    if (!data.started) {
      closeSheet();
      chat(startParam);
      return;
    }
    busy = true;
    toast("در حال ثبت سفارش…");
    try {
      handleResult(await api("api/order", { plan_id: planId, service_id: serviceId || null }), startParam);
    } catch (error) {
      handleError(error);
    } finally {
      busy = false;
    }
  };

  const getTrial = async (button) => {
    if (busy) return;
    tg.haptic();
    if (!data.started) {
      chat("trial");
      return;
    }
    busy = true;
    button.classList.add("busy");
    try {
      handleResult(await api("api/trial", {}), "trial");
    } catch (error) {
      handleError(error);
    } finally {
      busy = false;
      button.classList.remove("busy");
    }
  };

  const goUrl = (app, subId) => {
    const base = location.origin + location.pathname.replace(/[^/]*$/, "");
    return `${base}go#${app}/${encodeURIComponent(subId)}`;
  };
  const openSupport = () => data.support && tg.openTg(new URL(data.support).pathname);

  /* ---- sheets ----------------------------------------------------------------------------------------- */
  const appRow = (app, service) =>
    h(
      "button",
      {
        class: "item",
        type: "button",
        onclick: () => {
          tg.haptic();
          tg.openLink(goUrl(app.id, service.sub_id));
        },
      },
      h("span", { class: "av " + app.id, text: app.letter }),
      h("span", { class: "t" }, h("b", { text: app.name }), h("span", { text: app.note })),
      icon("chev", "chev"),
    );

  const connectSheet = (service) => {
    const os = platform();
    const mine = APPS.filter((a) => a.on.includes(os));
    const others = APPS.filter((a) => !a.on.includes(os));
    const list = h("div", { class: "list" }, mine.map((a) => appRow(a, service)));
    const more = others.length
      ? h("button", {
          class: "linkish",
          type: "button",
          text: "برنامه‌های دیگه",
          onclick: () => {
            more.remove();
            list.append(...others.map((a) => appRow(a, service)));
          },
        })
      : null;
    openSheet(
      "اتصال سریع",
      h("p", { class: "muted", text: `برنامه‌ای که روی ${OS_NAME[os]} نصب کردی رو انتخاب کن؛ اشتراک خودکار بهش اضافه می‌شه.` }),
      list,
      more,
      h("div", { class: "or", text: "یا" }),
      h(
        "button",
        { class: "btn block", type: "button", onclick: () => copy(service.link, "لینک کپی شد. توی برنامه «افزودن از کلیپ‌بورد» رو بزن.") },
        icon("copy"),
        "کپی لینک اشتراک",
      ),
      h("p", { class: "hint", text: "برنامه نداری؟ از تب «راهنما» نصبش کن." }),
    );
  };

  const qrSheet = (service) =>
    openSheet(
      "کد QR اشتراک",
      h("p", { class: "muted", text: "با برنامه‌ی یه دستگاه دیگه اسکنش کن تا اشتراک بهش اضافه بشه." }),
      h("img", { class: "qr", src: service.qr, alt: "کد QR اشتراک", width: "240", height: "240" }),
      h("div", { class: "link", text: service.link }),
      h("button", { class: "btn block", type: "button", onclick: () => copy(service.link) }, icon("copy"), "کپی لینک"),
    );

  const renewSheet = (service) => {
    if (!data.plans.length) {
      toast("فعلاً پلنی برای تمدید نیست.");
      return;
    }
    openSheet(
      "تمدید اشتراک",
      h("p", { class: "muted", text: `«${service.title}» — حجمش دوباره پر می‌شه و روزهای پلن به اشتراکت اضافه می‌شه.` }),
      data.renew_offer
        ? h("div", { class: "note info", text: `🎁 ${data.renew_offer}٪ تخفیف تمدید داری؛ خودکار روی سفارشت اعمال می‌شه.` })
        : null,
      h(
        "div",
        { class: "list" },
        data.plans.map((plan) =>
          h(
            "button",
            { class: "item", type: "button", onclick: () => order(plan.id, service.id) },
            h("span", { class: "t" }, h("b", { text: plan.title }), h("span", { text: `${plan.gb}، ${plan.days} روز` })),
            h("span", { class: "side", text: plan.free ? "رایگان" : `${plan.price} تومان` }),
            icon("chev", "chev"),
          ),
        ),
      ),
      h("p", { class: "hint", text: payHint() }),
    );
  };

  /* ---- views -------------------------------------------------------------------------------------------- */
  const heading = (title, extra) => h("div", { class: "h" }, h("h1", { text: title }), extra || null);

  const ring = (service) => {
    const r = 50;
    const length = 2 * Math.PI * r;
    const tpl = document.createElement("template");
    tpl.innerHTML =
      '<svg viewBox="0 0 120 120" aria-hidden="true"><circle class="ring-track" cx="60" cy="60" r="50"/>' +
      '<circle class="ring-bar" cx="60" cy="60" r="50"/></svg>';
    const svg = tpl.content.firstChild;
    const bar = svg.querySelector(".ring-bar");
    const left = Math.max(0, Math.min(1, Number(service.left) || 0));
    bar.setAttribute("stroke-dasharray", `0 ${length}`);
    if (left <= 0) bar.classList.add("zero");
    requestAnimationFrame(() => requestAnimationFrame(() => bar.setAttribute("stroke-dasharray", `${left * length} ${length}`)));
    let number = "∞", unit = "نامحدود";
    if (service.total) {
      const i = service.remaining.lastIndexOf(" ");
      number = i > 0 ? service.remaining.slice(0, i) : service.remaining;
      unit = i > 0 ? service.remaining.slice(i + 1) : "";
    }
    return h(
      "div",
      { class: "ring" },
      svg,
      h("div", { class: "ring-center" }, h("div", { class: "ring-num", text: number }), h("div", { class: "ring-unit", text: unit }), h("div", { class: "ring-cap", text: "باقی‌مونده" })),
    );
  };
  const stat = (key, value) => h("div", { class: "stat" }, h("div", { class: "k", text: key }), h("div", { class: "v", text: value }));
  const tile = (label, name, onclick) => h("button", { class: "tile", type: "button", onclick }, icon(name), label);

  const serviceCard = (s) => {
    const ended = s.state === "ended" || s.state === "off";
    const card = h("article", { class: "card" + (ended ? " muted-card" : "") });
    card.append(h("div", { class: "svc-head" }, h("div", { class: "svc-title", text: s.title }), h("span", { class: "chip " + s.state, text: STATE[s.state] || STATE.unknown })));

    if (s.state !== "unknown") {
      let expiry = "بدون محدودیت", daysText = "—";
      if (s.expiry) {
        expiry = s.expiry;
        daysText = `${s.days_left} روز`;
      } else if (s.waiting_days) {
        expiry = "از اولین اتصال";
        daysText = `${s.waiting_days} روز`;
      }
      card.append(
        h("div", { class: "svc-body" }, ring(s), h("div", { class: "stats" }, stat("حجم کل", s.total || "نامحدود"), stat("مصرف‌شده", s.used), stat("انقضا", expiry), stat("زمان باقی‌مونده", daysText))),
      );
      if (s.time_left != null && s.state === "active") {
        const fillBar = h("i");
        fillBar.style.setProperty("--p", "0");
        requestAnimationFrame(() => requestAnimationFrame(() => fillBar.style.setProperty("--p", String(s.time_left))));
        card.append(h("div", { class: "time" }, h("div", { class: "time-row" }, h("span", { text: "اعتبار زمانی" }), h("span", { text: `${s.days_left} روز مونده` })), h("div", { class: "bar" }, fillBar)));
      }
    }

    let note = null;
    if (s.state === "waiting") note = ["info", `مدت ${s.waiting_days} روزه‌ی اشتراک از اولین باری که وصل بشی شروع می‌شه.`];
    else if (s.state === "ended" && s.trial) note = ["bad", "اکانت تستت تموم شد. برای ادامه، یکی از پلن‌ها رو بخر."];
    else if (s.state === "ended") note = ["bad", "این اشتراک تموم شده. با تمدید، حجمش پر می‌شه و دوباره وصل می‌شی."];
    else if (s.state === "off") note = ["bad", "این اشتراک غیرفعال شده. برای پیگیری به پشتیبانی پیام بده."];
    else if (s.state === "unknown") note = ["", "الان نمی‌شه اطلاعات این اشتراک رو گرفت. کمی بعد دوباره امتحان کن."];
    else if (s.state === "active" && !s.trial && s.total && s.left < 0.1) note = ["warn", "حجمت داره تموم می‌شه. برای این‌که قطع نشی، تمدیدش کن."];
    else if (s.state === "active" && !s.trial && s.days_left_n != null && s.days_left_n <= 3) note = ["warn", "اشتراکت به‌زودی تموم می‌شه. برای این‌که قطع نشی، تمدیدش کن."];
    if (note) card.append(h("div", { class: "note " + note[0], text: note[1] }));

    const connect = () => connectSheet(s);
    let primary;
    let third;
    if (s.state === "ended" && !s.trial) {
      primary = ["تمدید اشتراک", "renew", () => renewSheet(s)];
      third = tile("اتصال", "bolt", connect);
    } else if (s.state === "ended" || (s.state === "off" && s.trial)) {
      primary = ["خرید اشتراک", "cart", () => switchTab("buy")];
      third = tile("اتصال", "bolt", connect);
    } else if (s.state === "off") {
      primary = data.support ? ["پیام به پشتیبانی", "chat", openSupport] : null;
      third = tile("اتصال", "bolt", connect);
    } else {
      primary = ["اتصال سریع", "bolt", connect];
      third = s.trial ? tile("خرید", "cart", () => switchTab("buy")) : tile("تمدید", "renew", () => renewSheet(s));
    }
    card.append(
      h(
        "div",
        { class: "actions" },
        primary ? h("button", { class: "btn primary block", type: "button", onclick: primary[2] }, icon(primary[1]), primary[0]) : null,
        h("div", { class: "tiles" }, tile("کپی لینک", "copy", () => copy(s.link)), tile("کد QR", "qr", () => qrSheet(s)), third),
      ),
    );
    return card;
  };

  const trialButton = (label, primary) => {
    const button = h("button", { class: "btn small" + (primary ? " primary" : ""), type: "button" }, label);
    button.addEventListener("click", () => getTrial(button));
    return button;
  };

  const renderSubs = () => {
    const items = [heading("اشتراک‌های من", data.services.length ? h("span", { class: "count", text: `${fa(data.services.length)} اشتراک` }) : null)];
    if (!data.services.length) {
      const trial = data.trial.available ? trialButton(`🎁 اکانت تست رایگان (${data.trial.gb})`) : null;
      if (trial) trial.classList.add("block");
      items.push(
        h(
          "section",
          { class: "card empty" },
          h("div", { class: "art" }, icon("wifi")),
          h("h2", { text: "هنوز اشتراکی نداری" }),
          h("p", { text: data.trial.available ? "یه پلن بخر یا اول اکانت تست رایگان رو امتحان کن." : "یکی از پلن‌ها رو انتخاب کن و در چند دقیقه وصل شو." }),
          h("div", { class: "stack" }, h("button", { class: "btn primary block", type: "button", onclick: () => switchTab("buy") }, icon("cart"), "خرید اشتراک"), trial),
        ),
      );
    } else {
      items.push(...data.services.map(serviceCard));
    }
    return items;
  };

  const renderBuy = () => {
    const items = [heading("خرید اشتراک"), h("p", { class: "lead", text: "پلنت رو انتخاب کن؛ " + payHint() })];
    if (data.trial.available) {
      items.push(
        h(
          "article",
          { class: "card glow trial" },
          h("div", { class: "badge-icon" }, icon("gift")),
          h("div", { class: "plan-main" }, h("div", { class: "card-title", text: "اکانت تست رایگان" }), h("p", { class: "muted", text: `${data.trial.gb}، ${data.trial.days} روز؛ قبل از خرید امتحانش کن.` })),
          trialButton("دریافت", true),
        ),
      );
    }
    if (!data.plans.length) {
      items.push(h("section", { class: "card empty" }, h("div", { class: "art" }, icon("clock")), h("h2", { text: "فعلاً پلنی برای فروش نیست" }), h("p", { text: "کمی بعد دوباره سر بزن." })));
    }
    for (const plan of data.plans) {
      items.push(
        h(
          "article",
          { class: "card plan" },
          h(
            "div",
            { class: "plan-main" },
            h("div", { class: "plan-title", text: plan.title }),
            h(
              "div",
              { class: "tags" },
              h("span", { class: "tag", text: plan.gb }),
              h("span", { class: "tag alt", text: `${plan.days} روز` }),
              data.devices > 0 ? h("span", { class: "tag dev", text: `${data.devices_text} دستگاه` }) : null,
            ),
            h("div", { class: "price" }, plan.free ? "رایگان" : plan.price, plan.free ? null : h("small", { text: "تومان" })),
          ),
          h("button", { class: "btn primary small", type: "button", onclick: () => order(plan.id, null) }, "خرید", icon("chev")),
        ),
      );
    }
    return items;
  };

  const renderInvite = () => {
    const ref = data.referral;
    const shareText = `با ${data.brand || BRAND} به اینترنت آزاد و پرسرعت وصل شو 🚀`;
    const items = [heading("دعوت دوستان")];
    items.push(
      h(
        "section",
        { class: "card glow" },
        h("div", { class: "trial" }, h("div", { class: "badge-icon" }, icon("gift")), h("div", { class: "plan-main" }, h("div", { class: "card-title", text: "لینک دعوت تو" }), h("p", { class: "muted", text: ref.percent > 0 ? `به ازای هر دوستی که با لینک تو بیاد و اولین خریدش رو انجام بده، یه کد تخفیف ${ref.percent_text}٪ هدیه می‌گیری.` : "لینکت رو برای دوستات بفرست." }))),
        h("div", { class: "link", text: ref.link }),
        h(
          "div",
          { class: "pair" },
          h("button", { class: "btn primary", type: "button", onclick: () => tg.openTg("/share/url?url=" + encodeURIComponent(ref.link) + "&text=" + encodeURIComponent(shareText)) }, icon("share"), "اشتراک‌گذاری"),
          h("button", { class: "btn", type: "button", onclick: () => copy(ref.link, "لینک دعوت کپی شد ✅") }, icon("copy"), "کپی لینک"),
        ),
        h("div", { class: "stat-tiles" }, h("div", { class: "stat-tile" }, h("b", { text: ref.joined }), h("span", { text: "دوستِ دعوت‌شده" })), h("div", { class: "stat-tile" }, h("b", { text: ref.bought }), h("span", { text: "خرید کرده" }))),
      ),
    );
    if (ref.codes.length) {
      items.push(
        h(
          "section",
          { class: "card" },
          h("div", { class: "card-title", text: "🎁 کدهای تخفیف تو" }),
          h("p", { class: "muted", text: "موقع خرید، توی چت ربات «کد تخفیف دارم» رو بزن و کد رو بفرست." }),
          ref.codes.map((c) => h("div", { class: "code-row" }, h("code", { text: c.code }), h("span", { class: "pct", text: `${c.percent}٪` }), h("button", { class: "btn small", type: "button", onclick: () => copy(c.code, "کد کپی شد ✅") }, icon("copy"), "کپی"))),
        ),
      );
    }
    return items;
  };

  const renderHelp = () => {
    const step = (n, title, text) => h("div", { class: "step" }, h("span", { class: "n", text: n }), h("div", {}, h("b", { text: title }), h("p", { text })));
    const items = [heading("راهنمای اتصال")];
    items.push(
      h(
        "section",
        { class: "card steps" },
        step("۱", "برنامه رو نصب کن", "از لیست پایین، برنامه‌ی مخصوص گوشی یا کامپیوترت رو نصب کن."),
        step("۲", "اشتراک رو اضافه کن", "توی تب «اشتراک‌ها» دکمه‌ی «اتصال سریع» رو بزن و برنامه‌ات رو انتخاب کن. یا لینک رو کپی کن و توی برنامه از کلیپ‌بورد اضافه کن."),
        step("۳", "وصل شو", "توی برنامه اشتراک رو به‌روزرسانی کن، یکی از کانفیگ‌ها رو انتخاب کن و وصل شو. خط اول لیست فقط اطلاعات حجم و تاریخه."),
      ),
    );
    items.push(
      h(
        "section",
        { class: "card" },
        h("div", { class: "card-title", text: "دانلود برنامه‌ها" }),
        DOWNLOADS.map((group) =>
          h(
            "div",
            { class: "dl-group" },
            h("h3", { text: group.os }),
            h("div", { class: "dl" }, group.apps.map(([name, url]) => h("button", { class: "btn small", type: "button", onclick: () => tg.openLink(url) }, icon("download"), name))),
          ),
        ),
      ),
    );
    const contact = [];
    if (data.support) contact.push(h("button", { class: "btn primary", type: "button", onclick: openSupport }, icon("chat"), "پشتیبانی"));
    if (data.channel) contact.push(h("button", { class: "btn", type: "button", onclick: () => tg.openTg(new URL(data.channel).pathname + new URL(data.channel).search) }, icon("channel"), "کانال"));
    items.push(
      h(
        "section",
        { class: "card" },
        h("div", { class: "card-title", text: "وصل نمی‌شی؟" }),
        h("p", { class: "muted", text: "اول اشتراک رو توی برنامه آپدیت کن و یه کانفیگ دیگه رو امتحان کن. اگه باز هم وصل نشدی، به پشتیبانی پیام بده." + (!data.support && data.support_text ? " " + data.support_text : "") }),
        data.devices > 0
          ? h("p", { class: "note", text: `هر اشتراک همزمان روی حداکثر ${data.devices_text} دستگاه کار می‌کنه. اگه روی دستگاه‌های بیشتری وصل بشه، اتصال یکی از دستگاه‌ها موقتاً قطع می‌شه.` })
          : null,
        contact.length ? h("div", { class: contact.length > 1 ? "pair actions" : "stack actions" }, contact) : null,
      ),
    );
    return items;
  };

  const render = () => {
    const views = { subs: renderSubs, buy: renderBuy, invite: renderInvite, help: renderHelp };
    fill(view, (views[tab] || renderSubs)());
    for (const button of tabsEl.querySelectorAll(".tab")) button.classList.toggle("on", button.dataset.tab === tab);
  };

  const switchTab = (name) => {
    if (name !== tab) tg.haptic("select");
    tab = name;
    closeSheet();
    if (data) render();
    window.scrollTo(0, 0);
    syncBack();
  };

  const skeleton = () => fill(view, h("div", { class: "h" }, h("h1", { text: "اشتراک‌های من" })), h("div", { class: "skel" }), h("div", { class: "skel short" }));

  const fatal = (kind) => {
    tabsEl.hidden = true;
    refreshBtn.hidden = true;
    closeSheet();
    const screens = {
      outside: ["این صفحه رو از داخل تلگرام باز کن", `ربات ${BRAND} رو توی تلگرام باز کن و دکمه‌ی Open رو بزن.`, BOT ? h("a", { class: "btn primary block", href: `https://t.me/${BOT}` }, "باز کردن ربات") : null],
      expired: ["این صفحه قدیمی شده", "صفحه رو ببند و دوباره از ربات بازش کن.", h("button", { class: "btn primary block", type: "button", onclick: () => tg.close() }, "بستن")],
      network: ["اتصال برقرار نشد", "اینترنتت رو چک کن و دوباره امتحان کن.", h("button", { class: "btn primary block", type: "button", onclick: () => load(false) }, icon("refresh"), "تلاش دوباره")],
    };
    const [title, text, action] = screens[kind];
    fill(view, h("section", { class: "fatal" }, h("div", { class: "empty" }, h("div", { class: "art" }, icon("wifi")), h("h2", { text: title }), h("p", { text }), action)));
  };

  /* ---- start ------------------------------------------------------------------------------------------- */
  for (const button of tabsEl.querySelectorAll(".tab")) button.prepend(icon(button.dataset.tab));
  refreshBtn.append(icon("refresh"));
  tabsEl.addEventListener("click", (event) => {
    const button = event.target.closest("[data-tab]");
    if (button) switchTab(button.dataset.tab);
  });
  refreshBtn.addEventListener("click", () => {
    tg.haptic();
    load(true);
  });
  sheet.addEventListener("click", (event) => {
    if (event.target.closest("[data-close]")) closeSheet();
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") closeSheet();
  });
  tg.on("back_button_pressed", () => {
    if (!sheet.hidden) closeSheet();
    else if (tab !== "subs") switchTab("subs");
  });
  const maybeReload = () => {
    if (data && Date.now() - loadedAt > 20000) load(true);
  };
  tg.on("visibility_changed", (event) => event && event.is_visible && maybeReload());
  document.addEventListener("visibilitychange", () => !document.hidden && maybeReload());

  tg.post("web_app_ready");
  tg.post("web_app_expand");
  if (tg.atLeast("6.9")) tg.post("web_app_set_header_color", { color: BG });
  if (tg.atLeast("6.1")) tg.post("web_app_set_background_color", { color: BG });
  if (tg.atLeast("7.10")) tg.post("web_app_set_bottom_bar_color", { color: BG });

  if (!tg.initData) fatal("outside");
  else load(false);
})();
