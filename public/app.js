const state = {
  overview: null,
  mode: "all",
  activeCompanies: [],
  sideTab: "companies",
  favorites: [],
  readEvents: new Set(),
  hotItems: [],
  currentEvents: [],
  importanceSortedDays: new Set(),
  sourceTier: "",
  keyword: "",
  page: 1,
  pageSize: 20,
  eventGroup: "",
  eventTag: "",
  sourcesLoaded: false,
  sourcesLoading: false,
};

const SOURCE_CATEGORY_LABELS = {
  official: "官方动态",
  filing: "监管公告",
  earnings: "投资者关系",
  developer_docs: "开发者文档",
  engineering_blog: "技术博客",
  product_surface: "产品页面",
  hiring: "招聘动态",
  app_store: "应用商店",
  pricing: "价格政策",
  policy_page: "政策页面",
  public_media: "公共平台",
  top_media: "头部媒体",
  specialist_media: "专业媒体",
  analyst: "分析师研究",
  industry_data: "行业数据",
  wechat: "微信文章",
  wechat_account: "公众号文章",
  wechat_discovery: "微信线索",
  social: "社交平台",
  forum: "社区论坛",
  leak: "爆料线索",
  community: "社区线索",
};

const companyNav = document.querySelector("#companyNav");
const hotList = document.querySelector("#hotList");
const eventList = document.querySelector("#eventList");
const pagination = document.querySelector("#pagination");
const eventTypeFilter = document.querySelector("#eventTypeFilter");
const sourceTierFilter = document.querySelector("#sourceTierFilter");
const keywordFilter = document.querySelector("#keywordFilter");
const modeButtons = document.querySelectorAll("[data-mode]");
const clearFiltersBtn = document.querySelector("#clearFiltersBtn");
const clearCompaniesBtn = document.querySelector("#clearCompaniesBtn");
const companyPickerHint = document.querySelector("#companyPickerHint");
const activeCompanyFilters = document.querySelector("#activeCompanyFilters");
const activeTagFilter = document.querySelector("#activeTagFilter");
const hotBoard = document.querySelector(".hot-board");
const sourcePolicy = document.querySelector("#sourcePolicy");
const sourceCatalog = document.querySelector("#sourceCatalog");
const sourceInventory = document.querySelector("#sourceInventory");
const eventTaxonomy = document.querySelector("#eventTaxonomy");
const refreshStatus = document.querySelector("#refreshStatus");
const refreshDetail = document.querySelector("#refreshDetail");
const themeToggle = document.querySelector("#themeToggle");
const sidebarToggle = document.querySelector("#sidebarToggle");
const sideTabButtons = document.querySelectorAll("[data-side-tab]");
const sidePanels = document.querySelectorAll("[data-side-panel]");
const favoriteList = document.querySelector("#favoriteList");
const favoriteCount = document.querySelector("#favoriteCount");
const feedbackForm = document.querySelector("#feedbackForm");
const feedbackStatus = document.querySelector("#feedbackStatus");
const DISPLAY_TIME_ZONE = "Asia/Shanghai";
const THEME_KEY = "meridian-theme";
const SIDEBAR_KEY = "meridian-sidebar-collapsed";
const SIDE_TAB_KEY = "meridian-side-tab";
const FAVORITES_KEY = "meridian-favorites-v1";
const READ_EVENTS_KEY = "meridian-read-events-v1";
const EVENT_TAG_PATTERN = /^(type|group):[A-Za-z0-9_-]{1,40}$/;
let hotTopicsRequestId = 0;
let eventsRequestId = 0;

function readPreference(key) {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}

function writePreference(key, value) {
  try {
    localStorage.setItem(key, value);
    return true;
  } catch {
    return false;
  }
}

function preferredTheme() {
  const saved = readPreference(THEME_KEY);
  if (saved === "dark" || saved === "light") return saved;
  return window.matchMedia?.("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

function applyTheme(theme) {
  document.documentElement.dataset.theme = theme;
  document.body.dataset.theme = theme;
  if (themeToggle) {
    themeToggle.setAttribute("aria-pressed", String(theme === "dark"));
    themeToggle.title = theme === "dark" ? "切换浅色模式" : "切换深色模式";
    themeToggle.setAttribute("aria-label", themeToggle.title);
    const icon = themeToggle.querySelector(".theme-icon");
    if (icon) icon.textContent = theme === "dark" ? "☼" : "☾";
  }
  document.querySelector('meta[name="theme-color"]')?.setAttribute("content", theme === "dark" ? "#151817" : "#f3f1eb");
}

function applySidebarState(collapsed) {
  document.body.classList.toggle("sidebar-collapsed", collapsed);
  if (sidebarToggle) {
    sidebarToggle.textContent = collapsed ? "›" : "‹";
    sidebarToggle.title = collapsed ? "展开侧栏" : "折叠侧栏";
    sidebarToggle.setAttribute("aria-label", collapsed ? "展开侧栏" : "折叠侧栏");
    sidebarToggle.setAttribute("aria-expanded", String(!collapsed));
  }
}

function initPreferences() {
  applyTheme(preferredTheme());
  state.activeCompanies = companyIdsFromUrl();
  restoreFilters();
  state.favorites = loadFavorites();
  state.readEvents = loadReadEvents();
  setSideTab(readPreference(SIDE_TAB_KEY) || "companies");
  renderFavorites();
  const savedSidebar = readPreference(SIDEBAR_KEY);
  const mobileDefault = window.matchMedia?.("(max-width: 760px)").matches;
  applySidebarState(savedSidebar === null ? mobileDefault : savedSidebar === "1");
}

function contentTitle(item) {
  return item.title || "";
}

function contentSummary(item) {
  return item.summary || "";
}

function setSideTab(tab) {
  const allowed = new Set(["companies", "favorites", "feedback", "method", "version"]);
  state.sideTab = allowed.has(tab) ? tab : "companies";
  writePreference(SIDE_TAB_KEY, state.sideTab);
  sideTabButtons.forEach((button) => {
    const active = button.dataset.sideTab === state.sideTab;
    button.classList.toggle("active", active);
    button.setAttribute("aria-selected", String(active));
    button.tabIndex = active ? 0 : -1;
  });
  sidePanels.forEach((panel) => {
    const active = panel.dataset.sidePanel === state.sideTab;
    panel.classList.toggle("active", active);
    panel.hidden = !active;
  });
  if (state.sideTab === "favorites") renderFavorites();
  if (state.sideTab === "method") loadSources();
}

function companyIdsFromUrl() {
  const value = new URLSearchParams(window.location.search).get("company") || "";
  return [...new Set(
    value
      .split(",")
      .map((item) => item.trim())
      .filter((item) => /^[A-Za-z0-9][A-Za-z0-9_-]{0,79}$/.test(item)),
  )].slice(0, 50);
}

function eventTagFromUrl() {
  const value = new URLSearchParams(window.location.search).get("tag") || "";
  return EVENT_TAG_PATTERN.test(value) ? value : "";
}

function restoreFilters() {
  const params = new URLSearchParams(location.search);
  state.mode = params.get("mode") === "selected" ? "selected" : "all";
  state.eventTag = eventTagFromUrl();
  state.eventGroup = state.eventTag ? "" : (params.get("event_group") || "").slice(0, 40);
  state.sourceTier = (params.get("source_tier") || "").slice(0, 8);
  state.keyword = (params.get("q") || "").trim().slice(0, 120);
  keywordFilter.value = state.keyword;
  if (state.overview) matchFilterOptions();
  renderModeTabs();
}

function matchFilterOptions() {
  eventTypeFilter.value = state.eventGroup;
  sourceTierFilter.value = state.sourceTier;
  state.eventGroup = eventTypeFilter.value;
  state.sourceTier = sourceTierFilter.value;
}

function normalizedCompanyIds(ids) {
  const unique = [...new Set(ids)].slice(0, 50);
  if (!state.overview) return unique;
  const known = new Set(state.overview.companies.map((company) => company.id));
  return unique.filter((companyId) => known.has(companyId));
}

function syncFilterUrl(historyMode = "replace") {
  const url = new URL(window.location.href);
  if (state.activeCompanies.length) {
    url.searchParams.set("company", state.activeCompanies.join(","));
  } else {
    url.searchParams.delete("company");
  }
  if (state.eventTag) {
    url.searchParams.set("tag", state.eventTag);
  } else {
    url.searchParams.delete("tag");
  }
  for (const [key, value] of Object.entries({
    mode: state.mode === "selected" ? "selected" : "",
    event_group: state.eventGroup, source_tier: state.sourceTier, q: state.keyword,
  })) {
    if (value) url.searchParams.set(key, value);
    else url.searchParams.delete(key);
  }
  const nextUrl = `${url.pathname}${url.search}${url.hash}`;
  if (historyMode === "push") {
    window.history.pushState({}, "", nextUrl);
  } else {
    window.history.replaceState({}, "", nextUrl);
  }
}

function setActiveCompanies(ids, { historyMode = "push", reload = true } = {}) {
  state.activeCompanies = normalizedCompanyIds(ids);
  resetPage();
  if (state.overview) {
    renderCompanies(state.overview.companies);
    renderActiveCompanyFilters();
  }
  syncFilterState();
  if (historyMode) syncFilterUrl(historyMode);
  if (reload) reloadStreams();
}

function renderActiveCompanyFilters() {
  if (!activeCompanyFilters || !clearCompaniesBtn || !companyPickerHint) return;
  const selected = state.activeCompanies
    .map((companyId) => state.overview?.companies.find((company) => company.id === companyId))
    .filter(Boolean);

  clearCompaniesBtn.hidden = !selected.length;
  companyPickerHint.textContent = selected.length
    ? `已选 ${selected.length} 家，可继续添加`
    : "点击公司可多选";
  activeCompanyFilters.replaceChildren();
  activeCompanyFilters.hidden = !selected.length;
  if (!selected.length) return;

  const summary = document.createElement("div");
  summary.className = "company-filter-summary";
  summary.innerHTML = `<strong>组合视图</strong><span>${selected.length} 家公司</span>`;

  const chips = document.createElement("div");
  chips.className = "company-filter-chips";
  selected.forEach((company) => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "company-filter-chip";
    button.dataset.companyRemove = company.id;
    const label = company.display_name || company.name;
    button.setAttribute("aria-label", `移除 ${label}`);
    button.innerHTML = `${companyLogoMarkup(company.id)}<span>${escapeHtml(label)}</span><i aria-hidden="true">×</i>`;
    button.onclick = () => {
      setActiveCompanies(state.activeCompanies.filter((companyId) => companyId !== company.id));
    };
    chips.appendChild(button);
  });

  activeCompanyFilters.append(summary, chips);
}

function tagLabel(tagId) {
  const [kind, id] = String(tagId || "").split(":", 2);
  if (kind === "type") {
    const item = state.overview?.filters?.event_types?.find((entry) => entry.id === id);
    return item?.short_label || item?.label || id;
  }
  if (kind === "group") {
    const item = state.overview?.filters?.event_groups?.find((entry) => entry.id === id);
    return item?.label || id;
  }
  return id || "";
}

function renderActiveTagFilter() {
  if (!activeTagFilter) return;
  activeTagFilter.replaceChildren();
  activeTagFilter.hidden = !state.eventTag;
  if (!state.eventTag) return;
  const button = document.createElement("button");
  button.type = "button";
  button.className = "active-tag-chip";
  button.setAttribute("aria-label", `清除标签 ${tagLabel(state.eventTag)}`);
  button.innerHTML = `<span>标签</span><strong>${escapeHtml(tagLabel(state.eventTag))}</strong><i aria-hidden="true">×</i>`;
  button.onclick = () => setActiveTag("");
  activeTagFilter.appendChild(button);
}

function setActiveTag(tagId, { historyMode = "push", reload = true, scroll = true } = {}) {
  state.eventTag = EVENT_TAG_PATTERN.test(tagId || "") ? tagId : "";
  state.mode = "all";
  state.eventGroup = "";
  state.page = 1;
  if (eventTypeFilter) eventTypeFilter.value = "";
  renderModeTabs();
  renderActiveTagFilter();
  if (historyMode) syncFilterUrl(historyMode);
  if (reload) reloadStreams();
  if (scroll && state.eventTag) {
    requestAnimationFrame(() => eventList.scrollIntoView({ behavior: "smooth", block: "start" }));
  }
}

function loadFavorites() {
  try {
    const parsed = JSON.parse(localStorage.getItem(FAVORITES_KEY) || "[]");
    return Array.isArray(parsed) ? parsed.filter((item) => item && item.favorite_key).slice(0, 200) : [];
  } catch {
    return [];
  }
}

function favoriteKey(item) {
  return String(item.favorite_key || item.event_key || `${item.company_id || "event"}:${item.id || item.url || "unknown"}`);
}

function loadReadEvents() {
  try {
    const parsed = JSON.parse(localStorage.getItem(READ_EVENTS_KEY) || "[]");
    return new Set(Array.isArray(parsed) ? parsed.filter((key) => typeof key === "string").slice(-1000) : []);
  } catch {
    return new Set();
  }
}

function isRead(itemOrKey) {
  const key = typeof itemOrKey === "string" ? itemOrKey : favoriteKey(itemOrKey);
  return state.readEvents.has(key);
}

function markEventRead(key) {
  if (!key || state.readEvents.has(key)) return;
  state.readEvents.add(key);
  const keys = [...state.readEvents].slice(-1000);
  state.readEvents = new Set(keys);
  try {
    localStorage.setItem(READ_EVENTS_KEY, JSON.stringify(keys));
  } catch {
    // Reading still works in this tab when persistent storage is disabled.
  }
  document.querySelectorAll("[data-event-read-key]").forEach((link) => {
    if (link.dataset.eventReadKey !== key) return;
    link.closest(".event, .hot-item, .favorite-card")?.classList.add("is-read");
  });
}

function isFavorite(itemOrKey) {
  const key = typeof itemOrKey === "string" ? itemOrKey : favoriteKey(itemOrKey);
  return state.favorites.some((item) => item.favorite_key === key);
}

function favoritePayload(item) {
  return {
    favorite_key: favoriteKey(item),
    id: item.id,
    event_key: item.event_key || "",
    company_id: item.company_id || "",
    company_name: item.company_name || "",
    display_company_name: item.display_company_name || item.company_name || "科技行业",
    related_companies: Array.isArray(item.related_companies) ? item.related_companies : [],
    title: item.title || "",
    summary: item.summary || "",
    original_title: item.original_title || item.title || "",
    original_summary: item.original_summary || item.summary || "",
    event_type: item.event_type || "general",
    event_label: item.event_label || "综合",
    decision_state: item.decision_state || "",
    url: safeHttpUrl(item.url),
    published_at: item.published_at || "",
    published_precision: item.published_precision || "datetime",
    saved_at: new Date().toISOString(),
  };
}

const favoriteNotice = document.querySelector("#favoriteNotice");
let noticeTimer;

function warnFavorite(message) {
  clearTimeout(noticeTimer);
  favoriteNotice.textContent = message;
  noticeTimer = setTimeout(() => { favoriteNotice.textContent = ""; }, 6000);
}

function toggleFavorite(item) {
  const key = favoriteKey(item);
  const removing = isFavorite(key);
  if (!removing && state.favorites.length >= 200) {
    warnFavorite("收藏已满 200 条，请先取消一条收藏。");
    return;
  }
  const next = removing
    ? state.favorites.filter((entry) => entry.favorite_key !== key)
    : [favoritePayload(item), ...state.favorites];
  if (!writePreference(FAVORITES_KEY, JSON.stringify(next))) {
    warnFavorite("收藏未更改，请检查浏览器存储权限或剩余空间。");
    return;
  }
  favoriteNotice.textContent = "";
  state.favorites = next;
  renderFavorites();
  refreshFavoriteButtons();
}

window.addEventListener("storage", (event) => {
  if (event.key !== FAVORITES_KEY && event.key !== null) return;
  state.favorites = loadFavorites();
  renderFavorites();
  refreshFavoriteButtons();
});

function favoriteButtonMarkup(item, compact = false) {
  const key = favoriteKey(item);
  const active = isFavorite(key);
  return `
    <button type="button" class="favorite-toggle ${compact ? "compact" : ""} ${active ? "active" : ""}"
      aria-label="收藏事件：${escapeHtml(contentTitle(item))}" data-favorite-key="${escapeHtml(key)}" aria-pressed="${active}" title="${active ? "取消收藏" : "收藏事件"}">
      <span aria-hidden="true">${active ? "★" : "☆"}</span>${compact ? "" : `<small>${active ? "已收藏" : "收藏"}</small>`}
    </button>
  `;
}

function refreshFavoriteButtons() {
  document.querySelectorAll("[data-favorite-key]").forEach((button) => {
    const active = isFavorite(button.dataset.favoriteKey || "");
    button.classList.toggle("active", active);
    button.setAttribute("aria-pressed", String(active));
    button.title = active ? "取消收藏" : "收藏事件";
    const icon = button.querySelector("span");
    const label = button.querySelector("small");
    if (icon) icon.textContent = active ? "★" : "☆";
    if (label) label.textContent = active ? "已收藏" : "收藏";
  });
}

function renderFavorites() {
  if (!favoriteList || !favoriteCount) return;
  favoriteCount.textContent = String(state.favorites.length);
  if (!state.favorites.length) {
    favoriteList.innerHTML = `<div class="side-empty"><span aria-hidden="true">☆</span><strong>还没有收藏</strong><p>在热点或时间线中点击星标，事件会保存在当前浏览器。</p></div>`;
    return;
  }
  favoriteList.innerHTML = state.favorites.map((item) => {
    const href = safeHttpUrl(item.url);
    const readKey = favoriteKey(item);
    const title = escapeHtml(contentTitle(item));
    const summary = escapeHtml(contentSummary(item) || "暂无摘要。");
    return `
      <article class="favorite-card${isRead(readKey) ? " is-read" : ""}">
        <div class="favorite-card-meta">
          <span>${escapeHtml(item.display_company_name || item.company_name || "科技行业")}</span>
          <time>${escapeHtml(fmtTime(item.published_at, item.published_precision))}</time>
          ${unverifiedBadge(item)}
        </div>
        <h3>${href ? `<a href="${escapeHtml(href)}" target="_blank" rel="noopener noreferrer" data-event-read-key="${escapeHtml(readKey)}">${title}</a>` : title}</h3>
        <p>${summary}</p>
        ${item.saved_at ? `<small>收藏于 ${escapeHtml(fmtDate(item.saved_at))}</small>` : ""}
        ${favoriteButtonMarkup(item, true)}
      </article>
    `;
  }).join("");
}

async function fetchJson(url, options) {
  const res = await fetch(url, { signal: AbortSignal.timeout?.(20000), ...options });
  if (!res.ok) throw new Error(`${res.status} ${res.statusText}`);
  return res.json();
}

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (char) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    "\"": "&quot;",
    "'": "&#39;",
  }[char]));
}

function companyLogoMarkup(companyId) {
  const id = String(companyId || "company");
  const source = `/company-logos/${encodeURIComponent(id)}.svg?v=20261128-1`;
  return `<span class="company-logo" aria-hidden="true"><img src="${source}" alt="" decoding="async"></span>`;
}

function eventCompanies(item) {
  const companies = Array.isArray(item.related_companies) ? item.related_companies : [];
  const normalized = companies
    .filter((company) => company && company.id && company.name)
    .map((company) => ({ id: String(company.id), name: String(company.name) }));
  if (normalized.length) return normalized;
  return [{
    id: String(item.company_id || "company"),
    name: String(item.display_company_name || item.company_name || "科技行业"),
  }];
}

function eventCompaniesMarkup(item) {
  return `<span class="event-companies" aria-label="涉及企业">${eventCompanies(item).map((company) => `
    <span class="event-company-identity">
      ${companyLogoMarkup(company.id)}
      <strong class="event-company">${escapeHtml(company.name)}</strong>
    </span>
  `).join("")}</span>`;
}

function safeHttpUrl(value) {
  if (!String(value || "").trim()) return "";
  try {
    const url = new URL(String(value || ""), window.location.origin);
    return url.protocol === "http:" || url.protocol === "https:" ? url.href : "";
  } catch {
    return "";
  }
}

function sourceLinkMarkup(source) {
  const displayUrl = escapeHtml(source.display_url || source.url || "内部信源");
  const externalUrl = safeHttpUrl(source.external_url);
  if (source.linkable && externalUrl) {
    return `<a href="${escapeHtml(externalUrl)}" target="_blank" rel="noopener noreferrer">${displayUrl}</a>`;
  }
  return `<span class="source-link-static">${displayUrl}</span>`;
}

function sourceTierLabel(source, policy) {
  const item = (policy || []).find((entry) => entry.tier === source.tier);
  return item?.label || source.tier || "来源";
}

function sourceCategoryLabel(category) {
  return SOURCE_CATEGORY_LABELS[category] || category || "未分类";
}

function sourceLinkLabel(source) {
  return source.linkable ? "可打开" : "内部入口";
}

function sourceScopeLabel(source) {
  return source.scope_label || "参考源";
}

function fmtDate(value) {
  if (!value) return "暂无";
  return new Date(value).toLocaleString("zh-CN", {
    timeZone: DISPLAY_TIME_ZONE,
    hour12: false,
  });
}

function fmtDay(value) {
  if (!value || !Number.isFinite(Date.parse(value))) return "暂无日期";
  const parts = new Intl.DateTimeFormat("zh-CN", {
    timeZone: DISPLAY_TIME_ZONE,
    month: "numeric",
    day: "numeric",
    weekday: "short",
  }).formatToParts(new Date(value));
  const month = parts.find((part) => part.type === "month")?.value;
  const day = parts.find((part) => part.type === "day")?.value;
  const weekday = parts.find((part) => part.type === "weekday")?.value;
  return `${month}月${day}日 ${weekday}`;
}

function fmtDayKey(key, fallbackValue) {
  if (!key || key === "unknown" || !Number.isFinite(Date.parse(key))) return fmtDay(fallbackValue);
  const [year, month, day] = key.split("-").map(Number);
  const date = new Date(year, month - 1, day);
  const weekday = ["周日", "周一", "周二", "周三", "周四", "周五", "周六"][date.getDay()];
  return `${month}月${day}日 ${weekday}`;
}

function fmtTimeParts(value, precision = "datetime") {
  if (!value || precision === "unknown" || !Number.isFinite(Date.parse(value))) return { date: "日期未知", time: "" };
  const parts = new Intl.DateTimeFormat("zh-CN", {
    timeZone: DISPLAY_TIME_ZONE,
    month: "2-digit",
    day: "2-digit",
    ...(precision === "date" ? {} : { hour: "2-digit", minute: "2-digit" }),
    hour12: false,
  }).formatToParts(new Date(value));
  const month = parts.find((part) => part.type === "month")?.value;
  const day = parts.find((part) => part.type === "day")?.value;
  const date = `${month}-${day}`;
  if (precision === "date") return { date, time: "" };
  const hour = parts.find((part) => part.type === "hour")?.value;
  const minute = parts.find((part) => part.type === "minute")?.value;
  return { date, time: `${hour}:${minute}` };
}

function fmtTime(value, precision = "datetime") {
  const { date, time } = fmtTimeParts(value, precision);
  return [date, time].filter(Boolean).join(" ");
}

function eventTypeLabel(id) {
  const item = state.overview?.filters?.event_types?.find((entry) => entry.id === id);
  return item?.short_label || item?.label || id;
}

function resetPage() {
  state.page = 1;
}

function renderModeTabs() {
  modeButtons.forEach((button) => {
    button.classList.toggle("active", button.dataset.mode === state.mode);
    button.setAttribute("aria-pressed", String(button.dataset.mode === state.mode));
  });
  syncFilterState();
}

function syncFilterState() {
  if (!clearFiltersBtn) return;
  clearFiltersBtn.disabled = !state.activeCompanies.length
    && !state.eventGroup
    && !state.eventTag
    && !state.sourceTier
    && !state.keyword;
}

function renderCompanies(companies) {
  companyNav.replaceChildren();
  const columns = document.createElement("div");
  columns.className = "company-columns";
  [
    ["china", "中国企业"],
    ["global", "国外企业"],
  ].forEach(([region, label]) => {
    const groupCompanies = companies
      .filter((company) => company.region === region)
      .sort((a, b) => (a.priority_rank || 999) - (b.priority_rank || 999));
    const column = document.createElement("section");
    column.className = "company-column";

    const heading = document.createElement("div");
    heading.className = "nav-group-title";
    heading.innerHTML = `<span>${escapeHtml(label)}</span><small>${groupCompanies.length} 家</small>`;
    column.appendChild(heading);

    const list = document.createElement("div");
    list.className = "company-list";

    groupCompanies.forEach((company) => {
      const btn = document.createElement("button");
      const active = state.activeCompanies.includes(company.id);
      btn.className = `nav-item ${active ? "active" : ""}`;
      btn.setAttribute("aria-pressed", String(active));
      btn.title = active ? "从组合视图移除" : "加入组合视图";
      const companyName = company.display_name || company.name;
      btn.innerHTML = `
        ${companyLogoMarkup(company.id)}
        <span>${escapeHtml(companyName)}</span>
      `;
      btn.onclick = () => {
        const nextCompanies = active
          ? state.activeCompanies.filter((companyId) => companyId !== company.id)
          : [...state.activeCompanies, company.id];
        setActiveCompanies(nextCompanies);
      };
      list.appendChild(btn);
    });

    column.appendChild(list);
    columns.appendChild(column);
  });
  companyNav.appendChild(columns);
}

function renderSelects(filters) {
  eventTypeFilter.innerHTML = `<option value="">全部类型</option>` +
    (filters.event_groups || []).map((item) => `<option value="${escapeHtml(item.id)}">${escapeHtml(item.label)}</option>`).join("");

  sourceTierFilter.innerHTML = `<option value="">全部来源</option>` +
    filters.source_policy.map((item) => `<option value="${escapeHtml(item.tier)}">${escapeHtml(item.label)}</option>`).join("");
}

function renderSourcePolicy(policy) {
  sourcePolicy.innerHTML = policy.map((item) => `
    <div class="source-tier">
      <strong>${escapeHtml(item.tier)} · ${escapeHtml(item.label)}</strong>
      <span>${escapeHtml(item.categories.join(" / "))}</span>
      <p>${escapeHtml(item.use)}</p>
    </div>
  `).join("");
}

function renderEventTaxonomy(eventTypes) {
  const groups = [...new Set(eventTypes.map((item) => item.group || "其他"))];
  eventTaxonomy.innerHTML = groups.map((group) => {
    const items = eventTypes
      .filter((item) => (item.group || "其他") === group)
      .map((item) => `
        <div class="taxonomy-row">
          <strong>${escapeHtml(item.label)}</strong>
          <span>${escapeHtml(item.description || "")}</span>
        </div>
      `).join("");
    return `<div class="taxonomy-group"><h4>${escapeHtml(group)}</h4>${items}</div>`;
  }).join("");
}

function renderSourceCatalog(catalog) {
  sourceCatalog.innerHTML = catalog.map((group) => `
    <div class="catalog-group ${escapeHtml(group.status)}">
      <h4>${escapeHtml(group.group)}</h4>
      <ul>
        ${group.items.map((item) => `<li>${escapeHtml(item)}</li>`).join("")}
      </ul>
    </div>
  `).join("");
}

function sourceStatusLabel(source) {
  if (!Number(source.enabled)) return "待接入";
  if (source.last_status === "error") return "异常";
  if (source.last_status === "missing_ingestion") return "缺文章入口";
  if (source.last_status === "not_modified" || source.last_status === "same_hash") return "已监控";
  if (source.last_status === "ok") return "已接入";
  return "已启用";
}

function renderSourceInventory(data) {
  if (!sourceInventory) return;
  const items = data.items || [];
  const summary = data.summary || {};
  const policy = data.policy || [];
  const active = items.filter((item) => Number(item.enabled));
  const pending = items.filter((item) => !Number(item.enabled));
  const linkable = items.filter((item) => item.linkable);
  const scopeCounts = summary.scope_counts || {};
  const groups = [];
  ["china", "global", "public"].forEach((region) => {
    const regionItems = items.filter((item) => item.region === region);
    const companyNames = [...new Set(regionItems.map((item) => item.company_name))].sort();
    companyNames.forEach((company) => {
      groups.push({
        region,
        company,
        items: regionItems.filter((item) => item.company_name === company),
      });
    });
  });

  sourceInventory.innerHTML = `
    <div class="source-overview">
      <span>总计 ${summary.total || items.length}</span>
      <span>自动接入 ${summary.enabled || active.length}</span>
      <span>主干 ${Number(scopeCounts.core || 0) + Number(scopeCounts.core_wechat || 0)}</span>
      <span>监测 ${Number(scopeCounts.monitor || 0)}</span>
      <span>公共 ${Number(scopeCounts.public_monitor || 0)}</span>
      <span>线索池 ${Number(scopeCounts.signal || 0)}</span>
      <span>可打开 ${linkable.length}</span>
      <span>已检查 ${summary.checked || 0}</span>
      <span>已有事件 ${summary.with_events || 0}</span>
      <span>待接入 ${pending.length}</span>
    </div>
    <div class="source-list">
      ${groups.map((group) => `
        <details class="source-company">
          <summary>
            <strong>${escapeHtml(group.company)}</strong>
            <span>${group.region === "china" ? "中国企业" : group.region === "public" ? "公共平台" : "国外企业"} · ${group.items.filter((item) => Number(item.enabled)).length}/${group.items.length} 自动</span>
          </summary>
          ${group.items.map((source) => `
            <div class="source-row ${Number(source.enabled) ? "enabled" : "disabled"}">
              <div>
                <strong>${escapeHtml(source.name)}</strong>
                ${sourceLinkMarkup(source)}
              </div>
              <div class="source-meta">
                <span>${escapeHtml(sourceScopeLabel(source))}</span>
                <span>${escapeHtml(sourceTierLabel(source, policy))}</span>
                <span>${escapeHtml(sourceCategoryLabel(source.category))}</span>
                <span>${escapeHtml(sourceLinkLabel(source))}</span>
                <span>${escapeHtml(sourceStatusLabel(source))}</span>
                <span>事件 ${Number(source.event_count || 0)}</span>
                <span>${source.last_checked_at ? fmtDate(source.last_checked_at) : "未检查"}</span>
              </div>
            </div>
          `).join("")}
        </details>
      `).join("")}
    </div>
  `;
}

function wechatCapabilityLabel(wechat) {
  const werss = wechat.werss || {};
  if (werss.code === "ready") return `微信直连可用 · 线索 ${wechat.signal_events || 0}`;
  if (werss.code === "wechat_access_denied") return "微信直连：公众号后台权限不足";
  if (werss.code === "wechat_not_logged_in") return "微信直连：待扫码";
  if (werss.code === "service_offline") return "微信直连：本地服务离线";
  if (werss.configured) return `微信直连：${werss.code || "待验证"}`;
  return Number(wechat.missing_ingestion_sources || 0) > 0
    ? `微信入口缺失 ${wechat.missing_ingestion_sources}/${wechat.enabled_account_sources || wechat.account_sources || 0}`
    : `微信线索 ${wechat.signal_events || 0}`;
}

function renderRefreshStatus(refresh) {
  if (!refresh) return;
  const last = refresh.last_refresh;
  const wechat = refresh.wechat_ingestion || {};
  const health = refresh.source_health || {};
  const wechatStatus = wechatCapabilityLabel(wechat);
  const warningCount = Number(last?.errors?.length || 0);
  const repeatedFailures = Number(health.repeatedly_failing_sources || 0);
  const freshness = refresh.freshness || {};
  const refreshedAt = freshness.refreshed_at || last?.finished_at || "";
  const fallbackAgeHours = refreshedAt ? Math.max(0, (Date.now() - new Date(refreshedAt).getTime()) / 3600000) : null;
  const ageHours = Number.isFinite(Number(freshness.age_hours)) ? Number(freshness.age_hours) : fallbackAgeHours;
  const staleAfterHours = Number(freshness.stale_after_hours || 2);
  const isStale = typeof freshness.is_stale === "boolean"
    ? freshness.is_stale
    : ageHours === null || ageHours > staleAfterHours;
  const refreshMode = isStale
    ? `数据已过期 · ${ageHours === null ? "更新时间未知" : `${Math.floor(ageHours)} 小时未更新`}`
    : refresh.auto_refresh_enabled
    ? `${refresh.refresh_interval_minutes} 分钟自动更新`
    : "生产快照模式";
  refreshStatus.innerHTML = `
    <span class="status-primary ${isStale ? "status-warning" : ""}"><i aria-hidden="true"></i>${escapeHtml(refreshMode)}</span>
    <span><strong>${refresh.active_sources}</strong> / ${refresh.total_sources} 信源已接入</span>
    <span>${escapeHtml(wechatStatus)}</span>
    ${warningCount ? `<span class="status-warning">${warningCount} 项需复核</span>` : repeatedFailures || isStale || !last ? "" : `<span class="status-ok">信源运行正常</span>`}
    ${repeatedFailures ? `<span class="status-warning">${repeatedFailures} 个信源连续失败</span>` : ""}
  `;
  refreshDetail.innerHTML = `
    <p>生产站 API 只读访问持久数据库，由腾讯云调度器每小时自动执行抓取与 DeepSeek 内容压缩；上一轮未结束时不会并发启动下一轮。超过 ${staleAfterHours} 小时未完成刷新时，页面会显示数据过期警告。</p>
    <p>系统会抓取 RSS 条目并尝试读取原文正文，再由 DeepSeek V4 Flash 为每条事件生成信息压缩概括。未完成 AI 整理的事件停留在补写队列，不会截取原文开头冒充摘要或进入公开时间线。</p>
    <p>${escapeHtml(refresh.depends_on)}</p>
    ${last?.errors?.length ? `<p class="status-warning-text">本次失败：${last.errors.slice(0, 5).map((item) => escapeHtml(item.source || "未知信源")).join("、")}</p>` : ""}
  `;
}

function queryParams(extra = {}) {
  const params = new URLSearchParams();
  params.set("mode", state.mode);
  if (state.activeCompanies.length) params.set("company", state.activeCompanies.join(","));
  if (state.eventGroup) params.set("event_group", state.eventGroup);
  if (state.eventTag) params.set("tag", state.eventTag);
  if (state.sourceTier) params.set("source_tier", state.sourceTier);
  if (state.keyword) params.set("q", state.keyword);
  Object.entries(extra).forEach(([key, value]) => params.set(key, value));
  return params;
}

function normalizedImportance(item) {
  if (item.importance_score === null || item.importance_score === undefined) return null;
  const value = Number(item.importance_score);
  return Number.isFinite(value) ? Math.max(0, Math.min(100, value)) : null;
}

function unverifiedBadge(item) {
  return item.decision_state === "important_unverified"
    ? '<span class="decision-badge is-unverified">待核实</span>' : "";
}

function renderHotTopics(items) {
  state.hotItems = items;
  hotBoard?.classList.toggle("is-empty", !items.length);
  if (!items.length) {
    hotList.innerHTML = `<div class="hot-empty"><span aria-hidden="true">—</span> 今天暂无达到精选阈值的关键动态</div>`;
    return;
  }
  hotList.innerHTML = items.map((item, index) => {
    const href = safeHttpUrl(item.url);
    const readKey = favoriteKey(item);
    const title = escapeHtml(contentTitle(item));
    const company = escapeHtml(item.display_company_name || item.company_name || "科技行业");
    const type = escapeHtml(item.event_label || eventTypeLabel(item.event_type));
    const importance = normalizedImportance(item);
    const score = importance === null
      ? ""
      : `<div class="hot-score${importance > 85 ? " is-critical" : ""}" aria-label="重要性 ${importance} 分">
          <strong>${importance}</strong><span>重要性</span>
        </div>`;
    return `
      <article class="hot-item${isRead(readKey) ? " is-read" : ""}">
        <div class="hot-rank">${String(index + 1).padStart(2, "0")}</div>
        <div class="hot-copy">
          <p>${unverifiedBadge(item)}${company}<span>·</span>${type}</p>
          <h3>${href ? `<a href="${escapeHtml(href)}" target="_blank" rel="noopener noreferrer" data-event-read-key="${escapeHtml(readKey)}">${title}</a>` : title}</h3>
        </div>
        ${score}
        ${favoriteButtonMarkup(item, true)}
      </article>
    `;
  }).join("");
}

function eventDayKey(item) {
  if (item.published_precision === "unknown") return "unknown";
  return item.event_day || (item.published_at || "").slice(0, 10) || "unknown";
}

function eventImportance(item) {
  return normalizedImportance(item) ?? -1;
}

function eventPublishedTime(item) {
  const value = Date.parse(item.published_at || "");
  return Number.isFinite(value) ? value : 0;
}

function groupEventsByDay(items) {
  const groups = [];
  items.forEach((item) => {
    const key = eventDayKey(item);
    let group = groups.find((entry) => entry.key === key);
    if (!group) {
      group = { key, items: [] };
      groups.push(group);
    }
    group.items.push(item);
  });
  groups.forEach((group) => group.items.sort((left, right) => {
    if (state.importanceSortedDays.has(group.key)) {
      return eventImportance(right) - eventImportance(left)
        || eventPublishedTime(right) - eventPublishedTime(left)
        || Number(right.id || 0) - Number(left.id || 0);
    }
    return eventPublishedTime(right) - eventPublishedTime(left)
      || Number(right.id || 0) - Number(left.id || 0);
  }));
  return groups;
}

function renderEvents(items) {
  state.currentEvents = items;
  if (!items.length) {
    eventList.innerHTML = `<div class="event"><p class="summary">当前筛选下没有事件。</p></div>`;
    return;
  }

  const groups = groupEventsByDay(items);
  eventList.innerHTML = groups.map((group) => {
    const firstItem = group.items[0];
    const importanceSorted = state.importanceSortedDays.has(group.key);
    return `
      <details class="day-group" open>
        <summary class="day-header" data-day="${escapeHtml(group.key)}">
          <span class="day-marker"></span>
          <strong>${fmtDayKey(group.key, firstItem.published_precision === "unknown" ? "" : firstItem.published_at)}</strong>
          <span class="day-count">本页 ${group.items.length} 条</span>
          <button type="button" class="day-sort${importanceSorted ? " active" : ""}" data-day-sort="${escapeHtml(group.key)}"
            aria-pressed="${importanceSorted}" title="${importanceSorted ? "恢复当天按时间倒序" : "本页当天事件按重要性从高到低排列"}">
            ${importanceSorted ? "重要性 ↓" : "按重要性"}
          </button>
          <span class="day-toggle"></span>
        </summary>
        <div class="day-events">
          ${group.items.map(renderTimelineEvent).join("")}
        </div>
      </details>
    `;
  }).join("");
}

function renderTimelineEvent(item) {
  const eventTime = fmtTimeParts(item.published_at, item.published_precision);
  const timeLabel = eventTime.time || (item.published_precision === "date" ? "仅日期" : "未注明");
  const isHighlighted = state.mode === "all" && Number(item.is_selected ?? 0) === 1;
  return `
    <div class="timeline-entry${isHighlighted ? " is-highlighted" : ""}">
      <time class="timeline-event-time" datetime="${escapeHtml(item.published_at)}">${escapeHtml(timeLabel)}</time>
      <span class="timeline-event-marker" aria-hidden="true"></span>
      ${renderEventCard(item)}
    </div>
  `;
}

function eventTagsMarkup(item) {
  const tags = Array.isArray(item.tags) ? item.tags : [];
  return tags.map((tag) => `
    <button type="button" class="event-tag${state.eventTag === tag.id ? " active" : ""}" data-event-tag="${escapeHtml(tag.id)}"
      aria-label="查看所有 ${escapeHtml(tag.label)} 事件">${escapeHtml(tag.label)}</button>
  `).join("");
}

function evidenceMarkup(item, primary) {
  const links = new Map();
  for (const source of Array.isArray(item.evidence_sources) ? item.evidence_sources : []) {
    const url = safeHttpUrl(source?.url);
    if (url && url !== primary && !links.has(url)) links.set(url, source.source_name || new URL(url).hostname);
  }
  const count = links.size + (primary ? 1 : 0);
  if (!links.size) return Number(item.cluster_count) > 1
    ? `<span class="cluster-note">合并 ${Number(item.cluster_count)} 条 · 可追溯 ${count} 条</span>` : "";
  const originals = [...links].map(([url, name]) =>
    `<a href="${escapeHtml(url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(name)}</a>`
  ).join("");
  return `<details class="cluster-note evidence-links"><summary>${count} 个信源链接</summary>${originals}</details>`;
}

function renderEventCard(item) {
  const href = safeHttpUrl(item.url);
  const readKey = favoriteKey(item);
  const merged = evidenceMarkup(item, href);
  const title = escapeHtml(contentTitle(item));
  const importance = normalizedImportance(item);
  const isSelectedEvent = Number(item.is_selected ?? 0) === 1;
  const isExpanded = state.mode === "selected" || isSelectedEvent;
  const isHighlighted = state.mode === "all" && isSelectedEvent;
  const decisionBadge = item.decision_state === "important_unverified"
    ? `<span class="decision-badge is-unverified">重要线索 · 待核实</span>`
    : item.decision_state === "important_confirmed"
      ? `<span class="decision-badge is-confirmed">重要事件 · 已确认</span>`
      : "";
  const scores = importance === null
    ? ""
    : `<span class="event-score importance-score${importance > 85 ? " is-critical" : ""}" aria-label="重要性 ${importance} 分"><small>重要性</small><strong>${importance}</strong></span>`;
  const tags = eventTagsMarkup(item);
  const summary = String(contentSummary(item)).trim();
  const expandedSummary = summary && summary !== String(contentTitle(item)).trim()
    ? `<p class="summary">${escapeHtml(summary)}</p>` : "";
  return `
    <article class="event ${isExpanded ? `event-selected${isHighlighted ? " event-highlighted" : ""}` : "event-compact event-all"}${isRead(readKey) ? " is-read" : ""}">
      <div class="event-company-row">
        ${eventCompaniesMarkup(item)}
        ${favoriteButtonMarkup(item, !isExpanded)}
      </div>
      <h3>${href ? `<a href="${escapeHtml(href)}" target="_blank" rel="noopener noreferrer" data-event-read-key="${escapeHtml(readKey)}">${title}</a>` : title}</h3>
      ${isExpanded ? expandedSummary : ""}
      <div class="event-meta-row">
        <div class="event-tags" aria-label="事件标签">${tags}</div>
        ${decisionBadge}
        ${scores ? `<div class="event-score-group">${scores}</div>` : ""}
        ${merged}
      </div>
    </article>
  `;
}

function paginationMarkup(meta) {
  const start = meta.total ? (meta.page - 1) * meta.page_size + 1 : 0;
  const end = Math.min(meta.total, meta.page * meta.page_size);
  return `
    <div class="page-info">第 ${meta.page} / ${meta.total_pages} 页 · ${start}-${end} / ${meta.total} 条</div>
    <div class="page-actions">
      <label>
        <span>每页</span>
        <select data-page-size>
          <option value="10" ${meta.page_size === 10 ? "selected" : ""}>10</option>
          <option value="20" ${meta.page_size === 20 ? "selected" : ""}>20</option>
          <option value="50" ${meta.page_size === 50 ? "selected" : ""}>50</option>
        </select>
      </label>
      <button data-page-prev ${meta.page <= 1 ? "disabled" : ""}>上一页</button>
      <button data-page-next ${meta.page >= meta.total_pages ? "disabled" : ""}>下一页</button>
    </div>
  `;
}

function bindPagination(container) {
  const sizeSelect = container.querySelector("[data-page-size]");
  const prevBtn = container.querySelector("[data-page-prev]");
  const nextBtn = container.querySelector("[data-page-next]");
  if (sizeSelect) {
    sizeSelect.onchange = (event) => {
      state.pageSize = Number(event.target.value);
      resetPage();
      loadEvents();
    };
  }
  if (prevBtn) {
    prevBtn.onclick = () => {
      state.page = Math.max(1, state.page - 1);
      loadEvents();
    };
  }
  if (nextBtn) {
    nextBtn.onclick = () => {
      state.page += 1;
      loadEvents();
    };
  }
}

function renderPagination(meta) {
  if (!meta) {
    pagination.innerHTML = "";
    return;
  }

  pagination.innerHTML = paginationMarkup(meta);
  bindPagination(pagination);
}

function applyOverview(data) {
  state.overview = data;
  const normalized = normalizedCompanyIds(state.activeCompanies);
  if (normalized.join(",") !== state.activeCompanies.join(",")) {
    state.activeCompanies = normalized;
    syncFilterUrl("replace");
  }
  renderCompanies(data.companies);
  renderActiveCompanyFilters();
  renderActiveTagFilter();
  renderSelects(data.filters);
  matchFilterOptions();
  renderEventTaxonomy(data.filters.event_types);
  renderSourceCatalog(data.filters.source_catalog || []);
  renderSourcePolicy(data.filters.source_policy);
  renderRefreshStatus(data.refresh);
  renderModeTabs();
}

async function loadOverview() {
  try {
    const data = await fetchJson("/api/overview");
    const current = queryParams().toString();
    applyOverview(data);
    if (current !== queryParams().toString()) {
      syncFilterUrl();
      reloadStreams();
    }
  } catch {
    showRetry(companyNav, "公司与筛选条件加载失败", loadOverview);
  }
}

async function loadSources() {
  if (state.sourcesLoaded || state.sourcesLoading) return;
  state.sourcesLoading = true;
  sourceInventory.textContent = "正在加载信源目录…";
  try {
    const data = await fetchJson("/api/sources");
    renderSourceInventory(data);
    state.sourcesLoaded = true;
  } catch (error) {
    showRetry(sourceInventory, "信源目录加载失败", loadSources);
  } finally {
    state.sourcesLoading = false;
  }
}

function showRetry(container, message, retry) {
  const notice = document.createElement("div");
  notice.className = "loading-state";
  notice.setAttribute("role", "alert");
  notice.textContent = message;
  const button = document.createElement("button");
  button.type = "button";
  button.textContent = "重试";
  button.onclick = () => {
    button.disabled = true;
    retry();
  };
  notice.appendChild(button);
  container.replaceChildren(notice);
}

async function loadHotTopics() {
  const requestId = ++hotTopicsRequestId;
  const params = queryParams({ mode: "selected", sort: "hot", day: "today", page: 1, page_size: 5 });
  hotList.setAttribute("aria-busy", "true");
  try {
    const data = await fetchJson(`/api/events?${params.toString()}`);
    if (requestId === hotTopicsRequestId) applyHotTopics(data);
  } catch {
    if (requestId !== hotTopicsRequestId) return;
    state.hotItems = [];
    showRetry(hotList, "今日关键动态加载失败", loadHotTopics);
  } finally {
    if (requestId === hotTopicsRequestId) hotList.setAttribute("aria-busy", "false");
  }
}

function applyHotTopics(data) {
  renderHotTopics(data.items);
}

function applyEvents(data) {
  renderEvents(data.items);
  renderPagination(data.pagination);
  const total = data.pagination?.total ?? data.items.length;
  streamStatus.textContent = `${state.mode === "all" ? "全部事件" : "重点事件"} · 共 ${total} 条`;
}

const streamStatus = document.querySelector("#streamStatus");

async function loadEvents() {
  streamStatus.textContent = "正在更新事件…";
  pagination.inert = true;
  const requestId = ++eventsRequestId;
  eventList.setAttribute("aria-busy", "true");
  eventList.classList.add("is-loading");
  const params = queryParams({ sort: "time", page: state.page, page_size: state.pageSize });
  try {
    const data = await fetchJson(`/api/events?${params.toString()}`);
    if (requestId === eventsRequestId) applyEvents(data);
  } catch {
    if (requestId !== eventsRequestId) return;
    state.currentEvents = [];
    streamStatus.textContent = "";
    renderPagination(null);
    showRetry(eventList, "事件加载失败", loadEvents);
  } finally {
    if (requestId === eventsRequestId) {
      pagination.inert = false;
      eventList.setAttribute("aria-busy", "false");
      eventList.classList.remove("is-loading");
    }
  }
}

function reloadStreams() {
  loadHotTopics();
  loadEvents();
}

function debounce(fn, wait = 250) {
  let timer;
  return (...args) => {
    clearTimeout(timer);
    timer = setTimeout(() => fn(...args), wait);
  };
}

modeButtons.forEach((button) => {
  button.onclick = () => {
    state.mode = button.dataset.mode || "selected";
    syncFilterUrl();
    resetPage();
    renderModeTabs();
    reloadStreams();
  };
});

eventTypeFilter.onchange = () => {
  state.eventGroup = eventTypeFilter.value;
  state.eventTag = "";
  resetPage();
  renderActiveTagFilter();
  syncFilterUrl("replace");
  syncFilterState();
  reloadStreams();
};

sourceTierFilter.onchange = () => {
  state.sourceTier = sourceTierFilter.value;
  syncFilterUrl();
  resetPage();
  syncFilterState();
  reloadStreams();
};

keywordFilter.oninput = debounce(() => {
  state.keyword = keywordFilter.value.trim().slice(0, 120);
  syncFilterUrl();
  resetPage();
  syncFilterState();
  reloadStreams();
});

if (clearFiltersBtn) {
  clearFiltersBtn.onclick = () => {
    state.activeCompanies = [];
    state.eventGroup = "";
    state.eventTag = "";
    state.sourceTier = "";
    state.keyword = "";
    state.page = 1;
    eventTypeFilter.value = "";
    sourceTierFilter.value = "";
    keywordFilter.value = "";
    syncFilterUrl("push");
    renderModeTabs();
    if (state.overview) renderCompanies(state.overview.companies);
    renderActiveCompanyFilters();
    renderActiveTagFilter();
    reloadStreams();
  };
}

if (clearCompaniesBtn) {
  clearCompaniesBtn.onclick = () => setActiveCompanies([]);
}

window.addEventListener("popstate", () => {
  restoreFilters();
  setActiveCompanies(companyIdsFromUrl(), { historyMode: "", reload: false });
  renderActiveTagFilter();
  reloadStreams();
});

sideTabButtons.forEach((button, index) => {
  button.onkeydown = (event) => {
    const count = sideTabButtons.length;
    const next = { ArrowLeft: (index + count - 1) % count, ArrowRight: (index + 1) % count, Home: 0, End: count - 1 }[event.key];
    if (next === undefined) return;
    event.preventDefault();
    sideTabButtons[next].focus();
    sideTabButtons[next].click();
  };
  button.onclick = () => setSideTab(button.dataset.sideTab || "companies");
});

document.addEventListener("click", (event) => {
  const daySortButton = event.target.closest?.("[data-day-sort]");
  if (daySortButton) {
    event.preventDefault();
    event.stopPropagation();
    const day = daySortButton.dataset.daySort || "";
    if (state.importanceSortedDays.has(day)) state.importanceSortedDays.delete(day);
    else state.importanceSortedDays.add(day);
    const sorted = state.importanceSortedDays.has(day);
    const group = groupEventsByDay(state.currentEvents).find((entry) => entry.key === day);
    if (!group) return;
    daySortButton.classList.toggle("active", sorted);
    daySortButton.setAttribute("aria-pressed", String(sorted));
    daySortButton.title = sorted ? "恢复当天按时间倒序" : "本页当天事件按重要性从高到低排列";
    daySortButton.textContent = sorted ? "重要性 ↓" : "按重要性";
    daySortButton.closest("details").querySelector(".day-events").innerHTML = group.items.map(renderTimelineEvent).join("");
    return;
  }
  const readLink = event.target.closest?.("a[data-event-read-key]");
  if (readLink) markEventRead(readLink.dataset.eventReadKey || "");
  const tagButton = event.target.closest?.("[data-event-tag]");
  if (tagButton) {
    event.preventDefault();
    setActiveTag(tagButton.dataset.eventTag || "");
    return;
  }
  const button = event.target.closest?.("[data-favorite-key]");
  if (!button) return;
  event.preventDefault();
  const key = button.dataset.favoriteKey || "";
  const item = [...state.currentEvents, ...state.hotItems, ...state.favorites].find((entry) => favoriteKey(entry) === key);
  if (item) toggleFavorite(item);
});

if (feedbackForm) {
  feedbackForm.onsubmit = async (event) => {
    event.preventDefault();
    const submitButton = feedbackForm.querySelector("button[type='submit']");
    const payload = {
      email: document.querySelector("#feedbackEmail")?.value.trim() || "",
      message: document.querySelector("#feedbackMessage")?.value.trim() || "",
      company: document.querySelector("#feedbackCompany")?.value || "",
    };
    submitButton.disabled = true;
    feedbackStatus.className = "feedback-status";
    feedbackStatus.textContent = "正在发送…";
    try {
      const response = await fetch("/api/feedback", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.detail || "feedback_failed");
      feedbackForm.reset();
      feedbackStatus.classList.add("success");
      feedbackStatus.textContent = "反馈已发送，谢谢。";
    } catch (error) {
      feedbackStatus.classList.add("error");
      feedbackStatus.textContent = error.message === "feedback_not_configured"
        ? "反馈邮件通道尚未配置，请稍后再试。"
        : "发送失败，请稍后重试。";
    } finally {
      submitButton.disabled = false;
    }
  };
}

if (themeToggle) {
  themeToggle.onclick = () => {
    const next = document.body.dataset.theme === "dark" ? "light" : "dark";
    writePreference(THEME_KEY, next);
    applyTheme(next);
  };
}

if (sidebarToggle) {
  sidebarToggle.onclick = () => {
    const collapsed = !document.body.classList.contains("sidebar-collapsed");
    writePreference(SIDEBAR_KEY, collapsed ? "1" : "0");
    applySidebarState(collapsed);
  };
}

async function boot() {
  await Promise.all([loadOverview(), loadHotTopics(), loadEvents()]);
}

initPreferences();
boot();
