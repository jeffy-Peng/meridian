// Only mounted on the frozen local benchmark shell.
const variant = new URLSearchParams(location.search).get("v") || "O";
document.body.dataset.variant = variant;
const renderOriginal = renderEvents;
const groupsBy = (items, key) => Array.from(new Set(items.map(key)), label =>
  [label, items.filter(item => key(item) === label)]);
const ranked = items => [...items].sort((a,b) => eventImportance(b) - eventImportance(a));

renderEvents = function(items) {
  if (!items.length || variant === "O") return renderOriginal(items);
  if (variant === "E") {
    renderOriginal(items);
    eventList.querySelectorAll(".event-compact").forEach(card => {
      const item = state.visibleItems.get(card.querySelector("a").dataset.eventReadKey);
      card.insertAdjacentHTML("beforeend", brief(item));
    });
    return;
  }
  state.currentEvents = items;
  rememberItems(items);
  function brief(item) {
    return '<details><summary>摘要</summary><p>'+escapeHtml(item.summary)+'</p></details>';
  }
  function row(item) {
    return `<article class="ticker">
      <time>${fmtTimeParts(item.published_at).time}</time>
      <b>${escapeHtml(item.company_name)}</b>
      <h3><a href="${escapeHtml(safeHttpUrl(item.url))}" target="_blank" rel="noopener"
       data-event-read-key="${escapeHtml(favoriteKey(item))}">${escapeHtml(item.title)}</a></h3>
      ${favoriteButtonMarkup(item, true)}
      <span>${item.decision_state==="important_unverified"?"待核实 · ":""}重要性 ${eventImportance(item)}</span>
      ${brief(item)}</article>`;
  }
  if (variant === "A") {
    eventList.innerHTML = '<h2>实时电讯 · 北京时间</h2>' + items.map(row).join("");
  } else if (variant === "B") {
    const [lead, ...rest] = ranked(items);
    eventList.innerHTML = '<h2>今日头条</h2><section class="lead">' + renderEventCard(lead) +
      '</section><h2>按重要性继续阅读</h2>' + rest.map(renderEventCard).join("");
  } else {
    const company = variant === "C";
    const groups = groupsBy(company ? items : ranked(items), item =>
      company ? item.company_name : item.story);
    eventList.innerHTML = '<div class="chapters">' + groups.map(([name, list]) =>
      `<details open><summary>${escapeHtml(name)} · ${list.length} 条</summary>
      ${list.map(company ? row : renderTimelineEvent).join("")}</details>`).join("") + '</div>';
  }
};
