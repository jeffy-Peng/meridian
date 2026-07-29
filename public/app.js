const state = {
  overview: null,
  mode: "all",
  activeCompany: "",
  contentLanguage: "zh",
  sideTab: "companies",
  favorites: [],
  visibleItems: new Map(),
  sourceTier: "",
  keyword: "",
  page: 1,
  pageSize: 20,
  eventGroup: "",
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
const hotBoard = document.querySelector(".hot-board");
const sourcePolicy = document.querySelector("#sourcePolicy");
const sourceCatalog = document.querySelector("#sourceCatalog");
const sourceInventory = document.querySelector("#sourceInventory");
const eventTaxonomy = document.querySelector("#eventTaxonomy");
const refreshStatus = document.querySelector("#refreshStatus");
const refreshDetail = document.querySelector("#refreshDetail");
const themeToggle = document.querySelector("#themeToggle");
const sidebarToggle = document.querySelector("#sidebarToggle");
const languageButtons = document.querySelectorAll("[data-content-language]");
const sideTabButtons = document.querySelectorAll("[data-side-tab]");
const sidePanels = document.querySelectorAll("[data-side-panel]");
const favoriteList = document.querySelector("#favoriteList");
const favoriteCount = document.querySelector("#favoriteCount");
const feedbackForm = document.querySelector("#feedbackForm");
const feedbackStatus = document.querySelector("#feedbackStatus");
const DISPLAY_TIME_ZONE = "Asia/Shanghai";
const THEME_KEY = "meridian-theme";
const SIDEBAR_KEY = "meridian-sidebar-collapsed";
const CONTENT_LANGUAGE_KEY = "meridian-content-language";
const SIDE_TAB_KEY = "meridian-side-tab";
const FAVORITES_KEY = "meridian-favorites-v1";

function preferredTheme() {
  const saved = localStorage.getItem(THEME_KEY);
  if (saved === "dark" || saved === "light") return saved;
  return window.matchMedia?.("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

function applyTheme(theme) {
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
  applyContentLanguage(localStorage.getItem(CONTENT_LANGUAGE_KEY) === "original" ? "original" : "zh");
  state.favorites = loadFavorites();
  setSideTab(localStorage.getItem(SIDE_TAB_KEY) || "companies");
  renderFavorites();
  const savedSidebar = localStorage.getItem(SIDEBAR_KEY);
  const mobileDefault = window.matchMedia?.("(max-width: 760px)").matches;
  applySidebarState(savedSidebar === null ? mobileDefault : savedSidebar === "1");
}

function applyContentLanguage(language) {
  state.contentLanguage = language === "original" ? "original" : "zh";
  languageButtons.forEach((button) => {
    const active = button.dataset.contentLanguage === state.contentLanguage;
    button.classList.toggle("active", active);
    button.setAttribute("aria-pressed", String(active));
  });
}

function contentTitle(item) {
  return state.contentLanguage === "original" ? item.original_title || item.title : item.title;
}

function contentSummary(item) {
  return state.contentLanguage === "original" ? item.original_summary || item.summary : item.summary;
}

function setSideTab(tab) {
  const allowed = new Set(["companies", "favorites", "feedback", "method", "version"]);
  state.sideTab = allowed.has(tab) ? tab : "companies";
  localStorage.setItem(SIDE_TAB_KEY, state.sideTab);
  sideTabButtons.forEach((button) => {
    const active = button.dataset.sideTab === state.sideTab;
    button.classList.toggle("active", active);
    button.setAttribute("aria-selected", String(active));
  });
  sidePanels.forEach((panel) => {
    const active = panel.dataset.sidePanel === state.sideTab;
    panel.classList.toggle("active", active);
    panel.hidden = !active;
  });
  if (state.sideTab === "favorites") renderFavorites();
  if (state.sideTab === "method") loadSources();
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
    title: item.title || "",
    summary: item.summary || "",
    original_title: item.original_title || item.title || "",
    original_summary: item.original_summary || item.summary || "",
    event_type: item.event_type || "general",
    event_label: item.event_label || "综合",
    url: safeHttpUrl(item.url),
    published_at: item.published_at || "",
    published_precision: item.published_precision || "datetime",
    saved_at: new Date().toISOString(),
  };
}

function rememberItems(items) {
  items.forEach((item) => state.visibleItems.set(favoriteKey(item), item));
}

function persistFavorites() {
  localStorage.setItem(FAVORITES_KEY, JSON.stringify(state.favorites.slice(0, 200)));
}

function toggleFavorite(item) {
  const key = favoriteKey(item);
  if (isFavorite(key)) {
    state.favorites = state.favorites.filter((entry) => entry.favorite_key !== key);
  } else {
    state.favorites = [favoritePayload(item), ...state.favorites].slice(0, 200);
  }
  persistFavorites();
  renderFavorites();
  refreshFavoriteButtons();
}

function favoriteButtonMarkup(item, compact = false) {
  const key = favoriteKey(item);
  const active = isFavorite(key);
  return `
    <button type="button" class="favorite-toggle ${compact ? "compact" : ""} ${active ? "active" : ""}"
      data-favorite-key="${escapeHtml(key)}" aria-pressed="${active}" title="${active ? "取消收藏" : "收藏事件"}">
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
    const title = escapeHtml(contentTitle(item));
    const summary = escapeHtml(contentSummary(item) || "暂无摘要。");
    return `
      <article class="favorite-card">
        <div class="favorite-card-meta">
          <span>${escapeHtml(item.display_company_name || item.company_name || "科技行业")}</span>
          <time>${escapeHtml(fmtTime(item.published_at, item.published_precision))}</time>
        </div>
        <h3>${href ? `<a href="${escapeHtml(href)}" target="_blank" rel="noopener noreferrer">${title}</a>` : title}</h3>
        <p>${summary}</p>
        ${favoriteButtonMarkup(item, true)}
      </article>
    `;
  }).join("");
}

async function fetchJson(url, options) {
  const res = await fetch(url, options);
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

function safeHttpUrl(value) {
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
  if (!value) return "暂无日期";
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
  if (!key || key === "unknown") return fmtDay(fallbackValue);
  const [year, month, day] = key.split("-").map(Number);
  const date = new Date(year, month - 1, day);
  const weekday = ["周日", "周一", "周二", "周三", "周四", "周五", "周六"][date.getDay()];
  return `${month}月${day}日 ${weekday}`;
}

function fmtTime(value, precision = "datetime") {
  if (!value) return "--:--";
  const parts = new Intl.DateTimeFormat("zh-CN", {
    timeZone: DISPLAY_TIME_ZONE,
    month: "2-digit",
    day: "2-digit",
    ...(precision === "date" ? {} : { hour: "2-digit", minute: "2-digit" }),
    hour12: false,
  }).formatToParts(new Date(value));
  const month = parts.find((part) => part.type === "month")?.value;
  const day = parts.find((part) => part.type === "day")?.value;
  if (precision === "date") return `${month}-${day}`;
  const hour = parts.find((part) => part.type === "hour")?.value;
  const minute = parts.find((part) => part.type === "minute")?.value;
  return `${month}-${day} ${hour}:${minute}`;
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
  clearFiltersBtn.disabled = !state.activeCompany
    && !state.eventGroup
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
      btn.className = `nav-item ${state.activeCompany === company.id ? "active" : ""}`;
      btn.innerHTML = `
        <span>${escapeHtml(company.display_label || company.display_name || company.name)}</span>
        <strong>${Number(company.today_event_count || 0)}</strong>
      `;
      btn.onclick = () => {
        state.activeCompany = state.activeCompany === company.id ? "" : company.id;
        resetPage();
        renderCompanies(state.overview.companies);
        syncFilterState();
        loadHotTopics();
        loadEvents();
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
  const staleAfterHours = Number(freshness.stale_after_hours || 6);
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
    ${warningCount ? `<span class="status-warning">${warningCount} 项需复核</span>` : `<span class="status-ok">信源运行正常</span>`}
    ${repeatedFailures ? `<span class="status-warning">${repeatedFailures} 个信源连续失败</span>` : ""}
  `;
  refreshDetail.innerHTML = `
    <p>生产站采用只读数据库快照。Windows 定时任务每小时执行一次抓取、DeepSeek 内容压缩和 Vercel 发布；任务采用单实例模式，上一轮未结束时不会并发启动下一轮。超过 ${staleAfterHours} 小时未完成刷新时，页面会显示数据过期警告。</p>
    <p>系统会抓取 RSS 条目并尝试读取原文正文，再由 DeepSeek V4 Flash 为每条事件生成信息压缩概括。未完成 AI 整理的事件停留在补写队列，不会截取原文开头冒充摘要或进入公开时间线。</p>
    <p>${escapeHtml(refresh.depends_on)}</p>
    ${last?.errors?.length ? `<p class="status-warning-text">本次失败：${last.errors.slice(0, 5).map((item) => escapeHtml(item.source || "未知信源")).join("、")}</p>` : ""}
  `;
}

function queryParams(extra = {}) {
  const params = new URLSearchParams();
  params.set("mode", state.mode);
  if (state.activeCompany) params.set("company", state.activeCompany);
  if (state.eventGroup) params.set("event_group", state.eventGroup);
  if (state.sourceTier) params.set("source_tier", state.sourceTier);
  if (state.keyword) params.set("q", state.keyword);
  Object.entries(extra).forEach(([key, value]) => params.set(key, value));
  return params;
}

function renderHotTopics(items) {
  rememberItems(items);
  hotBoard?.classList.toggle("is-empty", !items.length);
  if (!items.length) {
    hotList.innerHTML = `<div class="hot-empty"><span aria-hidden="true">—</span> 今天暂无达到精选阈值的关键动态</div>`;
    return;
  }
  hotList.innerHTML = items.map((item, index) => {
    const href = safeHttpUrl(item.url);
    const title = escapeHtml(contentTitle(item));
    const company = escapeHtml(item.display_company_name || item.company_name || "科技行业");
    const type = escapeHtml(item.event_label || eventTypeLabel(item.event_type));
    const importance = item.importance_score !== null && item.importance_score !== undefined
      && Number.isFinite(Number(item.importance_score))
      ? Math.max(0, Math.min(100, Number(item.importance_score)))
      : null;
    const scoreLabel = importance === null ? "待评审" : `${importance} 分`;
    return `
      <article class="hot-item">
        <div class="hot-rank">${String(index + 1).padStart(2, "0")}</div>
        <div class="hot-copy">
          <p>${company}<span>·</span>${type}</p>
          <h3>${href ? `<a href="${escapeHtml(href)}" target="_blank" rel="noopener noreferrer">${title}</a>` : title}</h3>
        </div>
        <div class="hot-score${importance === null ? " is-pending" : ""}" aria-label="重要性 ${scoreLabel}">
          <strong>${importance === null ? "—" : importance}</strong><span>${importance === null ? "待评审" : "重要性"}</span>
        </div>
        ${favoriteButtonMarkup(item, true)}
      </article>
    `;
  }).join("");
}

function eventDayKey(item) {
  return item.event_day || (item.published_at || "").slice(0, 10) || "unknown";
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
  return groups;
}

function renderEvents(items) {
  rememberItems(items);
  if (!items.length) {
    eventList.innerHTML = `<div class="event"><p class="summary">当前筛选下没有事件。</p></div>`;
    return;
  }

  const groups = groupEventsByDay(items);
  eventList.innerHTML = groups.map((group) => {
    const firstItem = group.items[0];
    return `
      <details class="day-group" open>
        <summary class="day-header" data-day="${escapeHtml(group.key)}">
          <span class="day-marker"></span>
          <strong>${fmtDayKey(group.key, firstItem.published_at)}</strong>
          <span class="day-count">${group.items.length} 条事件</span>
          <span class="day-toggle"></span>
        </summary>
        <div class="day-events">
          ${group.items.map(renderEventCard).join("")}
        </div>
      </details>
    `;
  }).join("");
}

function renderEventCard(item) {
  const href = safeHttpUrl(item.url);
  const merged = Number(item.cluster_count) > 1 ? `<span class="cluster-note">${Number(item.cluster_count)} 条信源合并</span>` : "";
  const timeLabel = item.published_precision === "unknown"
    ? "发现时间（原文未标注）"
    : item.published_precision === "date" ? "新闻日期" : "新闻时间";
  const originLabel = item.assessment_label || "待结构化评审";
  const evidence = (item.evidence_sources || []).map((source) => {
    const sourceUrl = safeHttpUrl(source.url);
    const sourceName = escapeHtml(source.source_name || "未命名信源");
    return `<li>
      ${sourceUrl ? `<a href="${escapeHtml(sourceUrl)}" target="_blank" rel="noopener noreferrer">${sourceName}</a>` : sourceName}
      <span>${escapeHtml(source.source_tier || "C")} 类 · ${escapeHtml(fmtDate(source.published_at))}</span>
    </li>`;
  }).join("");
  const title = escapeHtml(contentTitle(item));
  const importance = item.importance_score !== null && item.importance_score !== undefined
    && Number.isFinite(Number(item.importance_score))
    ? Math.max(0, Math.min(100, Number(item.importance_score)))
    : null;
  const evidenceScore = item.evidence_score !== null && item.evidence_score !== undefined
    && Number.isFinite(Number(item.evidence_score))
    ? Math.max(0, Math.min(100, Number(item.evidence_score)))
    : null;
  const impactLabel = escapeHtml(item.impact_label || "待评审");
  const evidenceLabel = escapeHtml(item.evidence_label || "待评审");
  const readinessLabel = escapeHtml(item.readiness_label || "待处理");
  const evidenceCount = Number(item.evidence_sources?.length || item.cluster_count || 1);
  const isSelected = Number(item.is_selected ?? (state.mode === "selected" ? 1 : 0)) === 1;
  const streamLabel = escapeHtml(item.selection_label || (isSelected ? "精选" : "观察"));
  const streamClass = escapeHtml(item.selection_status || (isSelected ? "selected" : "observed"));
  const numericAudit = importance !== null && evidenceScore !== null
    ? ""
    : `<p class="assessment-audit">结构化评审未完成，不展示规则分。</p>`;
  const structuredAudit = item.impact_components && item.evidence_components
    ? `<p class="assessment-audit">结构化子分已校验：影响五项合计 ${importance}，证据四项合计 ${evidenceScore}；主要主张类型为 ${escapeHtml(item.claim_type || "fact")}。</p>`
    : "";
  const signals = `
    <div class="event-signals">
      <div class="signal-score importance-score${importance === null ? " is-pending" : ""}">
        <span>重要性 · ${impactLabel}</span><strong>${importance === null ? "—" : importance}</strong>
        ${importance === null
          ? `<span class="score-pending">待评审</span>`
          : `<progress value="${importance}" max="100" aria-label="重要性 ${importance} 分"></progress>`}
      </div>
      <div class="signal-score evidence-score${evidenceScore === null ? " is-pending" : ""}">
        <span>证据置信 · ${evidenceLabel}</span><strong>${evidenceScore === null ? "—" : evidenceScore}</strong>
        ${evidenceScore === null
          ? `<span class="score-pending">待评审</span>`
          : `<progress value="${evidenceScore}" max="100" aria-label="证据置信 ${evidenceScore} 分"></progress>`}
      </div>
      <div class="decision-axis readiness-axis">
        <span>处理</span><strong>${readinessLabel}</strong>
      </div>
      <span class="origin-label">${escapeHtml(originLabel)}</span>
    </div>
  `;
  const evidenceBody = `
    <div class="evidence-body">
      <p class="decision-explanation">${escapeHtml(item.selection_explanation || "")}</p>
      <p>${escapeHtml(item.evidence_explanation || "暂无证据说明。")}</p>
      ${item.assessment_origin === "pending" ? "" : `<p>${escapeHtml(item.why_it_matters || "")}</p>`}
      ${numericAudit}
      ${structuredAudit}
      <ul>${evidence}</ul>
    </div>
  `;
  if (!isSelected) {
    return `
      <article class="event event-compact event-all">
        <div class="event-compact-grid">
          <time class="event-time compact-time" datetime="${escapeHtml(item.published_at)}">
            <strong>${fmtTime(item.published_at, item.published_precision)}</strong>
          </time>
          <span class="stream-tier ${streamClass}">${streamLabel}</span>
          <div class="compact-event-copy">
            <div class="event-kicker">
              <span class="event-company">${escapeHtml(item.display_company_name || item.company_name)}</span>
              <span aria-hidden="true">/</span>
              <span>${escapeHtml(item.event_label || eventTypeLabel(item.event_type))}</span>
              ${merged}
            </div>
            <h3>${href ? `<a href="${escapeHtml(href)}" target="_blank" rel="noopener noreferrer">${title}</a>` : title}</h3>
          </div>
          <span class="compact-state${importance === null || evidenceScore === null ? " is-pending" : ""}"
                aria-label="${importance === null || evidenceScore === null
                  ? "重要性与证据置信待评审"
                  : `重要性 ${importance} 分，证据置信 ${evidenceScore} 分`}">
            ${importance === null || evidenceScore === null
              ? `<span class="compact-pending">待评审</span>`
              : `<span><strong>${importance}</strong><small>重要</small></span><span><strong>${evidenceScore}</strong><small>置信</small></span>`}
          </span>
          ${favoriteButtonMarkup(item, true)}
          <details class="compact-detail">
            <summary><span>详情</span></summary>
            <div class="compact-detail-body">
              <p class="summary">${escapeHtml(contentSummary(item) || "暂无摘要。")}</p>
              ${signals}
              ${evidenceBody}
            </div>
          </details>
        </div>
      </article>
    `;
  }
  return `
    <article class="event event-selected">
      <div class="event-head">
        <time class="event-time" datetime="${escapeHtml(item.published_at)}">
          <span>${escapeHtml(timeLabel)}</span>
          <strong>${fmtTime(item.published_at, item.published_precision)}</strong>
        </time>
        <div class="event-content">
          <div class="event-kicker">
            <span class="stream-tier ${streamClass}">${streamLabel}</span>
            <span class="event-company">${escapeHtml(item.display_company_name || item.company_name)}</span>
            <span aria-hidden="true">/</span>
            <span>${escapeHtml(item.event_label || eventTypeLabel(item.event_type))}</span>
            ${merged}
          </div>
          ${favoriteButtonMarkup(item)}
          <h3>${href ? `<a href="${escapeHtml(href)}" target="_blank" rel="noopener noreferrer">${title}</a>` : title}</h3>
          <p class="summary">${escapeHtml(contentSummary(item) || "暂无摘要。")}</p>
          ${signals}
          <details class="evidence-panel">
            <summary><span>证据链与判断依据</span><small>${evidenceCount} 条可追溯证据</small></summary>
            ${evidenceBody}
          </details>
        </div>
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
  renderCompanies(data.companies);
  renderSelects(data.filters);
  renderEventTaxonomy(data.filters.event_types);
  renderSourceCatalog(data.filters.source_catalog || []);
  renderSourcePolicy(data.filters.source_policy);
  renderRefreshStatus(data.refresh);
  renderModeTabs();
}

async function loadOverview() {
  applyOverview(await fetchJson("/api/overview"));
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
    sourceInventory.textContent = `信源目录加载失败：${error.message}`;
  } finally {
    state.sourcesLoading = false;
  }
}

async function loadHotTopics() {
  const params = queryParams({ mode: "selected", sort: "hot", day: "today", page: 1, page_size: 5 });
  applyHotTopics(await fetchJson(`/api/events?${params.toString()}`));
}

function applyHotTopics(data) {
  renderHotTopics(data.items);
}

function applyEvents(data) {
  renderEvents(data.items);
  renderPagination(data.pagination);
  eventList.setAttribute("aria-busy", "false");
  eventList.classList.remove("is-loading");
}

async function loadEvents() {
  eventList.setAttribute("aria-busy", "true");
  eventList.classList.add("is-loading");
  const params = queryParams({ sort: "time", page: state.page, page_size: state.pageSize });
  try {
    applyEvents(await fetchJson(`/api/events?${params.toString()}`));
  } finally {
    eventList.setAttribute("aria-busy", "false");
    eventList.classList.remove("is-loading");
  }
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
    resetPage();
    renderModeTabs();
    loadHotTopics();
    loadEvents();
  };
});

eventTypeFilter.onchange = () => {
  state.eventGroup = eventTypeFilter.value;
  resetPage();
  syncFilterState();
  loadHotTopics();
  loadEvents();
};

sourceTierFilter.onchange = () => {
  state.sourceTier = sourceTierFilter.value;
  resetPage();
  syncFilterState();
  loadHotTopics();
  loadEvents();
};

keywordFilter.oninput = debounce(() => {
  state.keyword = keywordFilter.value.trim();
  resetPage();
  syncFilterState();
  loadHotTopics();
  loadEvents();
});

if (clearFiltersBtn) {
  clearFiltersBtn.onclick = () => {
    state.activeCompany = "";
    state.eventGroup = "";
    state.sourceTier = "";
    state.keyword = "";
    state.page = 1;
    eventTypeFilter.value = "";
    sourceTierFilter.value = "";
    keywordFilter.value = "";
    renderModeTabs();
    renderCompanies(state.overview.companies);
    loadHotTopics();
    loadEvents();
  };
}

languageButtons.forEach((button) => {
  button.onclick = () => {
    const language = button.dataset.contentLanguage === "original" ? "original" : "zh";
    localStorage.setItem(CONTENT_LANGUAGE_KEY, language);
    applyContentLanguage(language);
    renderFavorites();
    loadHotTopics();
    loadEvents();
  };
});

sideTabButtons.forEach((button) => {
  button.onclick = () => setSideTab(button.dataset.sideTab || "companies");
});

document.addEventListener("click", (event) => {
  const button = event.target.closest?.("[data-favorite-key]");
  if (!button) return;
  event.preventDefault();
  const key = button.dataset.favoriteKey || "";
  const item = state.visibleItems.get(key) || state.favorites.find((entry) => entry.favorite_key === key);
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
    localStorage.setItem(THEME_KEY, next);
    applyTheme(next);
  };
}

if (sidebarToggle) {
  sidebarToggle.onclick = () => {
    const collapsed = !document.body.classList.contains("sidebar-collapsed");
    localStorage.setItem(SIDEBAR_KEY, collapsed ? "1" : "0");
    applySidebarState(collapsed);
  };
}

async function boot() {
  try {
    const data = await fetchJson("/bootstrap.json?v=20260729-4");
    if (!data.overview || !data.hot_topics || !data.events) throw new Error("invalid bootstrap");
    applyOverview(data.overview);
    applyHotTopics(data.hot_topics);
    applyEvents(data.events);
    return;
  } catch {
    await Promise.all([loadOverview(), loadHotTopics(), loadEvents()]);
  }
}

initPreferences();
boot().catch((error) => {
  const card = document.createElement("div");
  card.className = "event";
  const message = document.createElement("p");
  message.className = "summary";
  message.textContent = `加载失败：${error.message}`;
  card.appendChild(message);
  eventList.replaceChildren(card);
  eventList.setAttribute("aria-busy", "false");
});
