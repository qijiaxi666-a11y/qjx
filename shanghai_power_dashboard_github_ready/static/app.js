const MONTH_COLORS = {
  1: "#1d4ed8", 2: "#2563eb", 3: "#0284c7", 4: "#0d9488",
  5: "#16a34a", 6: "#ca8a04", 7: "#dc2626", 8: "#ea580c",
  9: "#d97706", 10: "#7c3aed", 11: "#4f46e5", 12: "#0f766e"
};

const VIEW_META = {
  overview: { title: "📊 统量与量价总览", sub: "上海市 96 点统调负荷、煤/气开机与日前/日内现货价差动态总览" },
  curves: { title: "📈 96点曲线与分月解剖", sub: "多月典型曲线叠加对比（支持直接点击曲线独显）与分月波动带/电价解剖" },
  compare: { title: "⚔️ 任意日期实战对比", sub: "任选多个历史交易日，同屏叠加 96 点负荷与日前电价曲线" },
  tables: { title: "🗓️ 节假日与月度明细", sub: "六大法定节假日退坡/价差实测表与全月核心量价指标明细" },
  datacenter: { title: "🔌 数据中心与自动补爬", sub: "缺失日期诊断、本地快速通道补爬（含实时充能进度条）与网页批量上传" }
};

let DATA = null;
let AUTH_REQUIRED = false;
let CRAWLER_AVAIL = false;
let crawlPollTimer = null;
let wasCrawlerRunning = false;
const charts = {};

function showToast(msg, ms = 3200) {
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.classList.add("show");
  clearTimeout(el._t);
  el._t = setTimeout(() => el.classList.remove("show"), ms);
}

function fmtNum(v, dec = 1) {
  if (v === null || v === undefined || Number.isNaN(v)) return "-";
  return Number(v).toLocaleString("zh-CN", { minimumFractionDigits: dec, maximumFractionDigits: dec });
}

function fmtSec(sec) {
  if (!sec || sec <= 0) return "即将完成";
  const m = Math.floor(sec / 60);
  const s = sec % 60;
  return m > 0 ? `${m} 分 ${s} 秒` : `${s} 秒`;
}

function destroyChart(key) {
  if (charts[key]) {
    charts[key].destroy();
    delete charts[key];
  }
}

// Sidebar View Switcher
window.switchView = function(viewKey) {
  document.querySelectorAll(".view-panel").forEach(p => p.classList.toggle("active", p.id === `view-${viewKey}`));
  document.querySelectorAll(".nav-item").forEach(b => b.classList.toggle("active", b.dataset.view === viewKey));
  const meta = VIEW_META[viewKey] || VIEW_META.overview;
  document.getElementById("topbarTitle").textContent = meta.title;
  document.getElementById("topbarSub").textContent = meta.sub;

  // Resize visible charts cleanly after display:block
  setTimeout(() => {
    Object.values(charts).forEach(ch => { try { ch.resize(); } catch (_) {} });
  }, 40);

  if (viewKey === "datacenter") {
    refreshMissingCountsUI();
    if (CRAWLER_AVAIL) {
      pollCrawlerStatus();
      clearInterval(crawlPollTimer);
      crawlPollTimer = setInterval(pollCrawlerStatus, 1800);
    } else {
      initPublicCrawlerDemoUI();
    }
  } else {
    clearInterval(crawlPollTimer);
  }
};

document.querySelectorAll(".nav-item").forEach(btn => {
  btn.onclick = () => switchView(btn.dataset.view);
});

// Seasonal Theme Engine (Auto-detect by current month + manual preview)
const SEASON_NAMES = {
  winter: "❄️ 凛冬雪霁",
  spring: "🌸 春和景明",
  summer: "☀️ 盛夏炽峰",
  autumn: "🍁 金秋稳波"
};
function detectSeasonByDate() {
  const m = new Date().getMonth() + 1;
  if (m === 12 || m <= 2) return "winter";
  if (m >= 3 && m <= 5) return "spring";
  if (m >= 6 && m <= 8) return "summer";
  return "autumn";
}
function applySeason(season) {
  document.body.dataset.season = season;
  const tag = document.getElementById("seasonNameTag");
  if (tag) tag.textContent = SEASON_NAMES[season] || SEASON_NAMES.winter;
  document.querySelectorAll(".season-btn").forEach(b => {
    b.classList.toggle("active", b.dataset.season === season);
  });
}
document.querySelectorAll(".season-btn").forEach(btn => {
  btn.onclick = () => applySeason(btn.dataset.season);
});
applySeason(detectSeasonByDate());

window.applyDatePreset = function(d1, d2, d3) {
  document.getElementById("cmpDate1").value = d1;
  document.getElementById("cmpDate2").value = d2;
  document.getElementById("cmpDate3").value = d3;
  runDateCompare();
};

async function fetchDashboard() {
  const hRes = await fetch("/api/health").then(r => r.json()).catch(() => ({}));
  AUTH_REQUIRED = !!hRes.auth_required;
  CRAWLER_AVAIL = !!hRes.crawler_available;
  if (AUTH_REQUIRED) document.getElementById("tokenBox").style.display = "block";
  // Always show crawler console + electric progress bar (real mode locally, interactive demo on public web)
  document.getElementById("crawlerSection").style.display = "block";
  if (!CRAWLER_AVAIL) {
    document.getElementById("btnSyncLocal").style.display = "none";
    initPublicCrawlerDemoUI();
  }

  const res = await fetch("/api/dashboard");
  DATA = await res.json();
  if (DATA.empty) {
    document.getElementById("sideCoverage").textContent = "数据库为空，请先同步";
    return;
  }
  renderMetaAndKPIs();
  renderDailyTrend();
  renderMonthlyUnitSpread();
  renderAllMonthsCompare();
  renderMonthDetailSection();
  renderHolidayTable();
  renderMonthlyTable();
  renderHealthCards();
  fillLatestRange();
  refreshMissingCountsUI();
  runDateCompare();
}

function renderMetaAndKPIs() {
  const m = DATA.meta;
  const o = DATA.overall;
  document.getElementById("sideCoverage").innerHTML =
    `${m.start_date} ~ ${m.end_date}<br/>负荷 ${m.load_days}天 · 日前 ${m.da_days}天 · 日内 ${m.rt_days}天`;

  const todayIso = new Date().toISOString().slice(0, 10);
  const missTotal =
    (m.missing_load || []).filter(d => d < todayIso).length +
    (m.missing_da || []).filter(d => d < todayIso).length;
  const badge = document.getElementById("sideMissingBadge");
  if (missTotal > 0) {
    badge.style.display = "inline-block";
    badge.textContent = `缺${missTotal}`;
  } else {
    badge.style.display = "none";
  }

  const spSign = o.spread_mean >= 0 ? "+" : "";
  document.getElementById("kpiGrid").innerHTML = `
    <div class="kpi-card">
      <div class="kpi-label">累计统调电量（${m.load_days}天）</div>
      <div class="kpi-value">${fmtNum(o.total_energy_yi_kwh, 2)}<span class="kpi-unit">亿kWh</span></div>
      <div class="kpi-sub">日均负荷 ${fmtNum(o.avg_load, 1)} MW · 负荷率 ${o.avg_load_factor}%</div>
    </div>
    <div class="kpi-card rose">
      <div class="kpi-label">最高系统负荷</div>
      <div class="kpi-value">${fmtNum(o.max_load, 0)}<span class="kpi-unit">MW</span></div>
      <div class="kpi-sub">${o.max_load_date}</div>
    </div>
    <div class="kpi-card emerald">
      <div class="kpi-label">最低系统负荷</div>
      <div class="kpi-value">${fmtNum(o.min_load, 0)}<span class="kpi-unit">MW</span></div>
      <div class="kpi-sub">${o.min_load_date}</div>
    </div>
    <div class="kpi-card amber">
      <div class="kpi-label">最大单日峰谷差</div>
      <div class="kpi-value">${fmtNum(o.max_pv_diff, 0)}<span class="kpi-unit">MW</span></div>
      <div class="kpi-sub">${o.max_pv_date} · 日均 ${fmtNum(o.avg_pv_diff, 0)} MW (${o.avg_pv_ratio}%)</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-label">日前 / 日内出清均价</div>
      <div class="kpi-value">${fmtNum(o.da_mean, 1)} / ${fmtNum(o.rt_mean, 1)}<span class="kpi-unit">元</span></div>
      <div class="kpi-sub">均价差 ${spSign}${fmtNum(o.spread_mean, 2)} 元 · 正胜率 ${fmtNum(o.spread_pos_pct, 1)}%</div>
    </div>
  `;
}

function renderHealthCards() {
  const m = DATA.meta;
  const todayIso = new Date().toISOString().slice(0, 10);
  const items = [
    { title: "⚡ 系统实际负荷", days: m.load_days, miss: (m.missing_load || []).filter(d => d < todayIso), color: "#2563eb" },
    { title: "📘 日前时段出清统计", days: m.da_days, miss: (m.missing_da || []).filter(d => d < todayIso), color: "#10b981" },
    { title: "📕 日内时段出清统计", days: m.rt_days, miss: (m.missing_rt || []).filter(d => d < todayIso), color: "#f59e0b" },
  ];
  document.getElementById("healthCardsGrid").innerHTML = items.map(it => `
    <div class="card" style="margin-bottom:0; border-top:3px solid ${it.color};">
      <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:6px;">
        <strong style="font-size:14.5px; color:var(--navy);">${it.title}</strong>
        <span style="font-size:12px; font-weight:700; color:${it.miss.length ? 'var(--rose)' : 'var(--emerald)'};">
          ${it.miss.length ? `截至昨日缺 ${it.miss.length} 天` : '✅ 已全部补齐'}
        </span>
      </div>
      <div style="font-size:22px; font-weight:800; color:var(--navy); margin-bottom:6px;">已入库 ${it.days} 天</div>
      <div style="font-size:11.5px; color:var(--text-muted); max-height:58px; overflow-y:auto; line-height:1.5;">
        ${it.miss.length ? it.miss.slice(0, 18).join("、") + (it.miss.length > 18 ? ` ...等共${it.miss.length}天` : "") : "区间内无缺失日期"}
      </div>
    </div>
  `).join("");
}

// Daily Trend
function renderDailyTrend() {
  const allDaily = DATA.daily;
  const totalN = allDaily.length;
  let viewStart = 0, viewEnd = totalN - 1, activeMonth = 0, mode = "load";
  const statusEl = document.getElementById("dailyZoomStatus");
  const filterWrap = document.getElementById("dailyMonthFilter");
  const canvas = document.getElementById("dailyTrendChart");

  destroyChart("daily");
  charts.daily = new Chart(canvas.getContext("2d"), {
    type: "line",
    data: { labels: [], datasets: [] },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      animation: { duration: 150 },
      interaction: { mode: "index", intersect: false },
      plugins: {
        legend: { position: "top" },
        tooltip: {
          callbacks: {
            title: (items) => {
              const d = allDaily[viewStart + items[0].dataIndex];
              if (!d) return "";
              const wds = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"];
              return `${d.date} (${wds[d.weekday]})`;
            }
          }
        }
      },
      scales: { x: { ticks: { maxTicksLimit: 12 } }, y: { title: { display: true, text: "负荷 (MW)" } } }
    }
  });

  function updateView() {
    viewStart = Math.max(0, Math.min(viewStart, Math.max(0, totalN - 7)));
    viewEnd = Math.min(totalN - 1, Math.max(viewEnd, Math.min(totalN - 1, viewStart + 6)));
    const slice = allDaily.slice(viewStart, viewEnd + 1);
    const ptR = slice.length <= 65 ? 2.5 : 0;
    charts.daily.data.labels = slice.map(d => d.date.slice(5));
    if (mode === "load") {
      charts.daily.options.scales.y.title.text = "系统负荷 (MW)";
      charts.daily.data.datasets = [
        { label: "日最高负荷", data: slice.map(d => d.max_load), borderColor: "#e11d48", borderWidth: 1.8, pointRadius: ptR, tension: 0.2, spanGaps: true },
        { label: "日平均负荷", data: slice.map(d => d.mean_load), borderColor: "#2563eb", backgroundColor: "rgba(37,99,235,0.10)", borderWidth: 2.2, pointRadius: ptR, tension: 0.2, fill: true, spanGaps: true },
        { label: "日最低负荷", data: slice.map(d => d.min_load), borderColor: "#10b981", borderWidth: 1.5, borderDash: [4, 3], pointRadius: ptR, tension: 0.2, spanGaps: true },
      ];
    } else {
      charts.daily.options.scales.y.title.text = "现货均价 (元/MWh)";
      charts.daily.data.datasets = [
        { label: "日前出清均价", data: slice.map(d => d.da_price), borderColor: "#2563eb", borderWidth: 2, pointRadius: ptR, tension: 0.2, spanGaps: true },
        { label: "日内(实时)均价", data: slice.map(d => d.rt_price), borderColor: "#e11d48", borderWidth: 1.8, borderDash: [4, 3], pointRadius: ptR, tension: 0.2, spanGaps: true },
      ];
    }
    charts.daily.update();
    statusEl.textContent = (viewStart === 0 && viewEnd === totalN - 1) ? `全部（${totalN}天）` : `${slice[0].date} ~ ${slice[slice.length - 1].date}（${slice.length}天）`;
    filterWrap.querySelectorAll(".tool-btn").forEach(b => b.classList.toggle("active", Number(b.dataset.m) === activeMonth));
  }

  filterWrap.innerHTML = "";
  const allBtn = document.createElement("button");
  allBtn.className = "tool-btn active"; allBtn.dataset.m = "0"; allBtn.textContent = "全部";
  allBtn.onclick = () => { activeMonth = 0; viewStart = 0; viewEnd = totalN - 1; updateView(); };
  filterWrap.appendChild(allBtn);

  DATA.monthly.forEach(m => {
    const btn = document.createElement("button");
    btn.className = "tool-btn"; btn.dataset.m = m.month; btn.textContent = `${m.month}月`;
    btn.onclick = () => {
      const fIdx = allDaily.findIndex(d => d.month === m.month);
      let lIdx = fIdx;
      for (let i = fIdx; i < totalN; i++) { if (allDaily[i].month === m.month) lIdx = i; else break; }
      if (fIdx >= 0) { activeMonth = m.month; viewStart = fIdx; viewEnd = lIdx; updateView(); }
    };
    filterWrap.appendChild(btn);
  });

  function zoomBy(factor) {
    activeMonth = -1;
    const len = viewEnd - viewStart + 1, center = (viewStart + viewEnd) / 2;
    const newLen = Math.max(7, Math.min(totalN, Math.round(len * factor)));
    viewStart = Math.round(center - newLen / 2); viewEnd = viewStart + newLen - 1;
    if (viewStart < 0) { viewStart = 0; viewEnd = Math.min(totalN - 1, newLen - 1); }
    if (viewEnd >= totalN) { viewEnd = totalN - 1; viewStart = Math.max(0, totalN - newLen); }
    if (viewStart === 0 && viewEnd === totalN - 1) activeMonth = 0;
    updateView();
  }
  function panBy(dir) {
    const len = viewEnd - viewStart + 1;
    if (len >= totalN) return;
    activeMonth = -1;
    const step = Math.max(3, Math.round(len * 0.35)) * dir;
    if (viewStart + step < 0) { viewStart = 0; viewEnd = len - 1; }
    else if (viewEnd + step >= totalN) { viewEnd = totalN - 1; viewStart = totalN - len; }
    else { viewStart += step; viewEnd += step; }
    updateView();
  }

  document.getElementById("modeLoad").onclick = () => { mode = "load"; document.getElementById("modeLoad").classList.add("active"); document.getElementById("modePrice").classList.remove("active"); updateView(); };
  document.getElementById("modePrice").onclick = () => { mode = "price"; document.getElementById("modePrice").classList.add("active"); document.getElementById("modeLoad").classList.remove("active"); updateView(); };
  document.getElementById("btnZoomIn").onclick = () => zoomBy(0.6);
  document.getElementById("btnZoomOut").onclick = () => zoomBy(1.6);
  document.getElementById("btnPanLeft").onclick = () => panBy(-1);
  document.getElementById("btnPanRight").onclick = () => panBy(1);
  document.getElementById("btnZoomReset").onclick = () => { activeMonth = 0; viewStart = 0; viewEnd = totalN - 1; updateView(); };
  canvas.onwheel = (e) => { e.preventDefault(); zoomBy(e.deltaY < 0 ? 0.78 : 1.28); };
  updateView();
}

function renderMonthlyUnitSpread() {
  const ms = DATA.monthly;
  destroyChart("unitSpread");
  charts.unitSpread = new Chart(document.getElementById("monthlyUnitSpreadChart").getContext("2d"), {
    type: "bar",
    data: {
      labels: ms.map(m => `${m.month}月`),
      datasets: [
        { label: "日前-日内均价差 (元/MWh)", data: ms.map(m => m.spread_mean ?? null), backgroundColor: ms.map(m => (m.spread_mean ?? 0) >= 0 ? "rgba(16,185,129,0.75)" : "rgba(225,29,72,0.75)"), borderRadius: 6, yAxisID: "y" },
        { label: "燃煤日均开机台数", data: ms.map(m => m.coal_units ?? null), type: "line", borderColor: "#1e40af", backgroundColor: "#1e40af", borderWidth: 2.5, pointRadius: 4, tension: 0.25, yAxisID: "y1" }
      ]
    },
    options: {
      responsive: true, maintainAspectRatio: false, interaction: { mode: "index", intersect: false },
      scales: {
        y: { position: "left", title: { display: true, text: "价差 (元/MWh)" } },
        y1: { position: "right", grid: { drawOnChartArea: false }, title: { display: true, text: "燃煤开机 (台)" }, min: 12, max: 22 }
      }
    }
  });
}

// Multi-Month 96-pt Comparison
function renderAllMonthsCompare() {
  const ms = DATA.monthly.filter(m => m.avg_curve);
  const labels = DATA.meta.time_labels;
  const legendWrap = document.getElementById("allMonthsLegend");
  const hintEl = document.getElementById("curveCompareHint");
  const resetBtn = document.getElementById("btnAllMonthsReset");
  const canvas = document.getElementById("allMonthsCurveChart");
  let selectedSet = new Set(ms.map(m => m.month));
  let hoveredIdx = null;

  const endLabelPlugin = {
    id: "monthEndLabels",
    afterDatasetsDraw(chart) {
      const { ctx, chartArea } = chart;
      if (!chartArea) return;
      const items = [];
      chart.data.datasets.forEach((ds, i) => {
        if (!chart.isDatasetVisible(i)) return;
        const meta = chart.getDatasetMeta(i);
        const lastPt = meta.data[meta.data.length - 1];
        if (!lastPt) return;
        items.push({ y: lastPt.y, x: lastPt.x + 6, text: ds.label, color: ds.borderColor, isHover: hoveredIdx === i });
      });
      items.sort((a, b) => a.y - b.y);
      for (let i = 1; i < items.length; i++) {
        if (items[i].y - items[i - 1].y < 13) items[i].y = items[i - 1].y + 13;
      }
      ctx.save();
      items.forEach(it => {
        ctx.font = it.isHover ? "700 12.5px Microsoft YaHei, sans-serif" : "600 11px Microsoft YaHei, sans-serif";
        ctx.fillStyle = it.color; ctx.textBaseline = "middle";
        ctx.fillText(it.text, it.x, it.y);
      });
      ctx.restore();
    }
  };

  function toggleMonth(mNum) {
    if (selectedSet.size === ms.length) selectedSet = new Set([mNum]);
    else if (selectedSet.has(mNum)) {
      selectedSet.delete(mNum);
      if (selectedSet.size === 0) selectedSet = new Set(ms.map(x => x.month));
    } else selectedSet.add(mNum);
    hoveredIdx = null;
    sync();
  }

  destroyChart("allMonths");
  charts.allMonths = new Chart(canvas.getContext("2d"), {
    type: "line",
    plugins: [endLabelPlugin],
    data: {
      labels,
      datasets: ms.map(m => ({
        label: `${m.month}月`, data: m.avg_curve,
        borderColor: MONTH_COLORS[m.month] || "#2563eb", backgroundColor: MONTH_COLORS[m.month] || "#2563eb",
        borderWidth: 2, pointRadius: 0, pointHoverRadius: 4, tension: 0.25
      }))
    },
    options: {
      responsive: true, maintainAspectRatio: false, layout: { padding: { right: 44 } },
      interaction: { mode: "nearest", axis: "xy", intersect: false },
      onHover: (event, elements, chart) => {
        canvas.style.cursor = elements.length ? "pointer" : "default";
        const newHover = elements.length ? elements[0].datasetIndex : null;
        if (newHover !== hoveredIdx) {
          hoveredIdx = newHover;
          const isAll = selectedSet.size === ms.length;
          chart.data.datasets.forEach((ds, i) => {
            ds.borderWidth = hoveredIdx === null ? ((!isAll && selectedSet.has(ms[i].month)) ? 3.2 : 1.9) : (i === hoveredIdx ? 4.0 : 1.2);
          });
          chart.update("none");
        }
      },
      onClick: (event, elements) => { if (elements.length) toggleMonth(ms[elements[0].datasetIndex].month); },
      plugins: {
        legend: { display: false },
        tooltip: {
          mode: "nearest", intersect: false,
          callbacks: {
            title: (items) => items.length ? `${items[0].dataset.label} · ${items[0].label}` : "",
            label: (it) => ` 典型日负荷: ${fmtNum(it.parsed.y, 1)} MW（点击独显/退出）`
          }
        }
      },
      scales: { x: { ticks: { maxTicksLimit: 16 } }, y: { title: { display: true, text: "典型日负荷 (MW)" } } }
    }
  });

  function sync() {
    const isAll = selectedSet.size === ms.length;
    ms.forEach((m, i) => {
      const vis = selectedSet.has(m.month);
      charts.allMonths.setDatasetVisibility(i, vis);
      charts.allMonths.data.datasets[i].borderWidth = (!isAll && vis) ? 3.2 : 1.9;
    });
    charts.allMonths.update();
    legendWrap.querySelectorAll(".m-chip").forEach(c => c.classList.toggle("inactive", !selectedSet.has(Number(c.dataset.m))));
    resetBtn.classList.toggle("active", isAll);
    if (isAll) {
      hintEl.textContent = "💡 直接点曲线或下方标签独显单月，再点退出，点多个标签多月对比";
      hintEl.style.background = "var(--primary-light)"; hintEl.style.color = "#1d4ed8";
    } else {
      const list = Array.from(selectedSet).sort((a, b) => a - b).map(x => `${x}月`).join("、");
      hintEl.textContent = `📌 当前显示（${selectedSet.size}个月）：${list}`;
      hintEl.style.background = "var(--amber-light)"; hintEl.style.color = "#b45309";
    }
  }

  legendWrap.innerHTML = "";
  ms.forEach(m => {
    const chip = document.createElement("button");
    chip.className = "m-chip"; chip.dataset.m = m.month;
    chip.innerHTML = `<span class="m-chip-dot" style="background:${MONTH_COLORS[m.month] || '#2563eb'}"></span><span>${m.month}月</span>`;
    chip.onclick = () => toggleMonth(m.month);
    legendWrap.appendChild(chip);
  });
  resetBtn.onclick = () => { selectedSet = new Set(ms.map(x => x.month)); hoveredIdx = null; sync(); };
  sync();
}

function renderMonthDetailSection() {
  const pillsWrap = document.getElementById("detailMonthPills");
  pillsWrap.innerHTML = "";
  const ms = DATA.monthly;

  function selectM(mNum) {
    const m = ms.find(x => x.month === mNum);
    if (!m) return;
    pillsWrap.querySelectorAll(".tool-btn").forEach(b => b.classList.toggle("active", Number(b.dataset.m) === mNum));
    document.getElementById("detailLoadTitle").textContent = `${m.month}月典型日负荷（P10-P90带宽 ${fmtNum(m.band_width, 0)} MW）`;
    document.getElementById("detailPriceTitle").textContent = `${m.month}月 96 点日前 vs 日内均价（价差 ${m.spread_mean >= 0 ? '+' : ''}${fmtNum(m.spread_mean, 2)} 元）`;

    const labels = DATA.meta.time_labels;
    destroyChart("detailLoad");
    if (m.avg_curve) {
      charts.detailLoad = new Chart(document.getElementById("detailLoadChart").getContext("2d"), {
        type: "line",
        data: {
          labels,
          datasets: [
            { label: "P90上沿", data: m.p90_curve, borderColor: "rgba(37,99,235,0.25)", backgroundColor: "rgba(37,99,235,0.10)", borderWidth: 1, borderDash: [3, 3], pointRadius: 0, fill: "+1", tension: 0.25 },
            { label: "P10下沿", data: m.p10_curve, borderColor: "rgba(37,99,235,0.25)", borderWidth: 1, borderDash: [3, 3], pointRadius: 0, fill: false, tension: 0.25 },
            { label: "全月均值", data: m.avg_curve, borderColor: MONTH_COLORS[m.month] || "#2563eb", borderWidth: 2.8, pointRadius: 0, tension: 0.25 },
            { label: "工作日均值", data: m.wkday_curve, borderColor: "#dc2626", borderWidth: 1.6, borderDash: [5, 3], pointRadius: 0, tension: 0.25 },
            { label: "周末均值", data: m.wkend_curve, borderColor: "#10b981", borderWidth: 1.6, borderDash: [5, 3], pointRadius: 0, tension: 0.25 },
          ]
        },
        options: { responsive: true, maintainAspectRatio: false, interaction: { mode: "index", intersect: false }, scales: { x: { ticks: { maxTicksLimit: 12 } }, y: { title: { display: true, text: "负荷 (MW)" } } } }
      });
    }

    destroyChart("detailPrice");
    charts.detailPrice = new Chart(document.getElementById("detailPriceChart").getContext("2d"), {
      type: "line",
      data: {
        labels,
        datasets: [
          { label: "日前出清均价", data: m.da_curve || [], borderColor: "#2563eb", borderWidth: 2.4, pointRadius: 0, tension: 0.25 },
          { label: "日内(实时)均价", data: m.rt_curve || [], borderColor: "#e11d48", borderWidth: 2, borderDash: [4, 3], pointRadius: 0, tension: 0.25 },
        ]
      },
      options: { responsive: true, maintainAspectRatio: false, interaction: { mode: "index", intersect: false }, scales: { x: { ticks: { maxTicksLimit: 12 } }, y: { title: { display: true, text: "电价 (元/MWh)" } } } }
    });
  }

  ms.forEach(m => {
    const btn = document.createElement("button");
    btn.className = "tool-btn"; btn.dataset.m = m.month; btn.textContent = `${m.month}月`;
    btn.onclick = () => selectM(m.month);
    pillsWrap.appendChild(btn);
  });
  selectM(ms.some(x => x.month === 7) ? 7 : ms[ms.length - 1].month);
}

async function runDateCompare() {
  const dates = [document.getElementById("cmpDate1").value, document.getElementById("cmpDate2").value, document.getElementById("cmpDate3").value].filter(Boolean);
  if (!dates.length) return;
  const res = await fetch(`/api/dates?dates=${encodeURIComponent(dates.join(","))}`).then(r => r.json());
  const palette = ["#dc2626", "#2563eb", "#10b981"];

  destroyChart("cmpLoad");
  charts.cmpLoad = new Chart(document.getElementById("cmpLoadChart").getContext("2d"), {
    type: "line",
    data: {
      labels: res.time_labels,
      datasets: dates.map((d, i) => ({ label: `${d} 负荷`, data: (res.dates[d] && res.dates[d].load) || [], borderColor: palette[i % palette.length], borderWidth: 2.4, pointRadius: 0, tension: 0.25 }))
    },
    options: { responsive: true, maintainAspectRatio: false, interaction: { mode: "index", intersect: false }, scales: { x: { ticks: { maxTicksLimit: 12 } }, y: { title: { display: true, text: "负荷 (MW)" } } } }
  });

  destroyChart("cmpPrice");
  charts.cmpPrice = new Chart(document.getElementById("cmpPriceChart").getContext("2d"), {
    type: "line",
    data: {
      labels: res.time_labels,
      datasets: dates.map((d, i) => ({ label: `${d} 日前电价`, data: (res.dates[d] && res.dates[d].da_price) || [], borderColor: palette[i % palette.length], borderWidth: 2.2, pointRadius: 0, tension: 0.25 }))
    },
    options: { responsive: true, maintainAspectRatio: false, interaction: { mode: "index", intersect: false }, scales: { x: { ticks: { maxTicksLimit: 12 } }, y: { title: { display: true, text: "日前电价 (元/MWh)" } } } }
  });
}

function renderHolidayTable() {
  document.querySelector("#holidayTbl tbody").innerHTML = DATA.holidays.map(h => `
    <tr>
      <td><strong>${h.name}</strong></td>
      <td>${h.period}</td>
      <td>${fmtNum(h.base_avg, 1)}</td>
      <td class="tag-down">${h.max_drop_pct !== null ? h.max_drop_pct + "%" : "-"} <span style="color:#64748b;font-size:11px;">(${h.min_date ? h.min_date.slice(5) : ""})</span></td>
      <td>${fmtNum(h.da_mean, 1)} / ${fmtNum(h.rt_mean, 1)}</td>
      <td class="${(h.spread_mean ?? 0) >= 0 ? 'tag-down' : 'tag-up'}">${h.spread_mean !== null ? (h.spread_mean >= 0 ? '+' : '') + fmtNum(h.spread_mean, 2) : '-'} (${fmtNum(h.spread_pos_pct, 1)}%)</td>
      <td style="text-align:left; white-space:normal;">${h.note}</td>
    </tr>
  `).join("");
}

function renderMonthlyTable() {
  document.querySelector("#monthlyTbl tbody").innerHTML = DATA.monthly.map(m => {
    const trCls = (m.trend_pct ?? 0) >= 5 ? "tag-up" : ((m.trend_pct ?? 0) <= -5 ? "tag-down" : "");
    const spCls = (m.spread_mean ?? 0) < 0 ? "tag-up" : "tag-down";
    return `
      <tr>
        <td><strong>${m.month}月</strong></td>
        <td>${m.load_days} / ${m.da_days} / ${m.rt_days}</td>
        <td>${fmtNum(m.avg_load, 1)}</td>
        <td>${fmtNum(m.max_load, 0)} / ${fmtNum(m.min_load, 0)}</td>
        <td>${fmtNum(m.avg_pv_diff, 0)} (${fmtNum(m.avg_pv_ratio, 2)}%)</td>
        <td>${fmtNum(m.avg_load_factor, 2)}%</td>
        <td>${fmtNum(m.band_width, 0)}</td>
        <td class="${trCls}">${m.trend_pct !== undefined ? (m.trend_pct >= 0 ? '+' : '') + m.trend_pct + '%' : '-'}</td>
        <td>${fmtNum(m.coal_units, 2)} / ${fmtNum(m.gas_units, 2)}</td>
        <td>${fmtNum(m.da_mean, 1)} / ${fmtNum(m.rt_mean, 1)}</td>
        <td class="${spCls}">${m.spread_mean !== undefined ? (m.spread_mean >= 0 ? '+' : '') + fmtNum(m.spread_mean, 2) : '-'} (${fmtNum(m.spread_pos_pct, 1)}%)</td>
      </tr>
    `;
  }).join("");
}

// Sync, Upload & Animated Crawler Progress
function getAdminHeaders() {
  const tok = document.getElementById("adminTokenInput")?.value?.trim();
  return tok ? { "X-Admin-Token": tok } : {};
}

document.getElementById("btnSyncLocal").onclick = async () => {
  const btn = document.getElementById("btnSyncLocal");
  btn.disabled = true; btn.textContent = "⏳ 同步中...";
  try {
    const res = await fetch("/api/sync", { method: "POST", headers: getAdminHeaders() });
    const j = await res.json();
    if (!res.ok) throw new Error(j.detail || "同步失败");
    showToast(`同步完成：新增/更新 ${j.stats.updated} 个，跳过 ${j.stats.skipped} 个`);
    await fetchDashboard();
  } catch (err) {
    showToast("❌ " + err.message, 4000);
  } finally {
    btn.disabled = false; btn.textContent = "🔄 增量同步目录";
  }
};

document.getElementById("btnRunDateCmp").onclick = runDateCompare;

function fillLatestRange() {
  if (!DATA || !DATA.meta || !DATA.meta.end_date) return;
  const endD = new Date(DATA.meta.end_date + "T00:00:00");
  endD.setDate(endD.getDate() + 1);
  const startStr = endD.toISOString().slice(0, 10);
  const yest = new Date(); yest.setDate(yest.getDate() - 1);
  const yestStr = yest.toISOString().slice(0, 10);
  document.getElementById("crawlStart").value = startStr <= yestStr ? startStr : yestStr;
  document.getElementById("crawlEnd").value = yestStr;
}

function refreshMissingCountsUI() {
  if (!DATA || !DATA.meta) return;
  const todayIso = new Date().toISOString().slice(0, 10);
  const ml = (DATA.meta.missing_load || []).filter(d => d < todayIso);
  const md = (DATA.meta.missing_da || []).filter(d => d < todayIso);
  const mr = (DATA.meta.missing_rt || []).filter(d => d < todayIso);
  document.getElementById("missBadgeLoad").textContent = `(缺${ml.length}天)`;
  document.getElementById("missBadgeDa").textContent = `(缺${md.length}天)`;
  document.getElementById("missBadgeRt").textContent = `(缺${mr.length}天)`;
  document.getElementById("missingCountsSummary").textContent =
    `截至昨日缺失：系统负荷 ${ml.length} 天 · 日前出清 ${md.length} 天 · 日内出清 ${mr.length} 天`;
}

function getFunProgressTip(pct, running, stage) {
  if (stage === "done") return "🎉 满电充能完成！全部新数据已自动归类入库并刷新看板！";
  if (!running) return "💡 提示：已启用“日期直填快速通道” + “查询指纹防串日校验”，补爬速度提升约 2 倍！";
  if (pct < 15) return "🔌 正在握手上海电力交易平台，预热 96 点采集通道...";
  if (pct < 40) return "⚡ 正在高速搬运历史曲线，指纹校验全开防串日...";
  if (pct < 70) return "🚀 进度过半！去倒杯咖啡回来，数据马上齐活~";
  if (pct < 95) return "🔥 冲刺阶段！马上开始自动归类并刷新全站看板...";
  return "✨ 收尾中：正在归类 Excel 并执行 SQLite 增量入库...";
}

async function pollCrawlerStatus() {
  try {
    const st = await fetch("/api/crawler/status").then(r => r.json());
    const chromeEl = document.getElementById("chromeStatusText");
    chromeEl.innerHTML = st.chrome_ready
      ? '<span style="color:var(--emerald);font-weight:700;">🟢 调试版 Chrome（9222端口）已就绪，可直接启动补爬</span>'
      : '<span style="color:var(--amber);font-weight:700;">⚪ 未检测到调试 Chrome，请先点击右上角“启动登录 Chrome”并完成登录</span>';

    document.getElementById("btnStartCrawl").disabled = !!st.running;
    document.getElementById("btnStartCrawlMissing").disabled = !!st.running;

    // Update animated electric progress bar
    const pct = st.progress_pct || 0;
    const fill = document.getElementById("epFill");
    fill.style.width = `${pct}%`;
    fill.classList.toggle("done", st.stage === "done");
    document.getElementById("epPct").textContent = `${pct}%`;
    document.getElementById("epStatusLabel").textContent = st.running
      ? `正在采集中：${st.current_label || "连接中..."}`
      : (st.stage === "done" ? "✅ 本轮采集与入库已完成" : "电网数据采集引擎待命中");
    document.getElementById("epCountText").textContent =
      `进度：${st.done_items || 0} / ${st.total_items || 0} 文件（成功 ${st.ok_items || 0} · 跳过/失败 ${st.fail_items || 0}）`;
    document.getElementById("epEtaText").textContent = st.running
      ? `已耗时 ${fmtSec(st.elapsed_s)} · 预计剩余 ${fmtSec(st.eta_s)}`
      : (st.finished_at ? `完成时间：${st.finished_at}` : "预计剩余：--");
    document.getElementById("epFunMsg").textContent = getFunProgressTip(pct, st.running, st.stage);

    const logBox = document.getElementById("crawlLogBox");
    if (st.logs && st.logs.length) {
      logBox.textContent = st.logs.join("\n");
      logBox.scrollTop = logBox.scrollHeight;
    }

    if (wasCrawlerRunning && !st.running) {
      showToast(`补爬完成！归类 ${st.moved_files || 0} 个文件，看板已自动刷新`);
      await fetchDashboard();
    }
    wasCrawlerRunning = !!st.running;
  } catch (_) {}
}

document.getElementById("btnFillLatestRange").onclick = fillLatestRange;
document.getElementById("btnLaunchChrome").onclick = async () => {
  try {
    const res = await fetch("/api/crawler/launch-chrome", { method: "POST", headers: getAdminHeaders() });
    const j = await res.json();
    if (!res.ok) throw new Error(j.detail || "启动失败");
    showToast(j.message, 4500);
    setTimeout(pollCrawlerStatus, 2200);
  } catch (err) { showToast("❌ " + err.message, 4000); }
};

let demoTimer = null;

function initPublicCrawlerDemoUI() {
  const chromeEl = document.getElementById("chromeStatusText");
  if (chromeEl) {
    chromeEl.innerHTML =
      '<span style="color:var(--primary);font-weight:700;">🌐 公网展示模式：</span>真实采集需在本地内网登录交易平台；点击下方按钮可体验<strong>精准识别 + 指纹防串日 + 充能进度条</strong>全流程演示。';
  }
  const launchBtn = document.getElementById("btnLaunchChrome");
  if (launchBtn) {
    launchBtn.disabled = true;
    launchBtn.textContent = "🔒 仅本地内网可用";
  }
  const missBtn = document.getElementById("btnStartCrawlMissing");
  if (missBtn && !demoTimer) {
    missBtn.textContent = "🎬 演示：自动识别缺失日期并一键补爬";
  }
  const rangeBtn = document.getElementById("btnStartCrawl");
  if (rangeBtn && !demoTimer) {
    rangeBtn.textContent = "🎬 演示：按自定义区间补爬流程";
  }
}

function runPublicCrawlDemo(modeLabel) {
  if (demoTimer) return;
  const todayIso = new Date().toISOString().slice(0, 10);
  const ml = (DATA?.meta?.missing_load || []).filter(d => d < todayIso);
  const mr = (DATA?.meta?.missing_rt || []).filter(d => d < todayIso);
  const sampleDates = [...new Set([...ml, ...mr])].slice(0, 3);
  if (!sampleDates.length) sampleDates.push("2026-12-15", "2026-12-14");

  const steps = [
    { pct: 8,  done: 0, ok: 0, label: "连接本地调试 Chrome (CDP 9222)...", eta: 7, log: `[演示] 启动 ${modeLabel}，已自动识别待补日期：${sampleDates.join("、")}` },
    { pct: 22, done: 0, ok: 0, label: `系统实际负荷 · ${sampleDates[0]}`, eta: 6, log: `[演示] 1) 导航至省内现货信息 → 系统实际负荷` },
    { pct: 38, done: 0, ok: 0, label: `系统实际负荷 · ${sampleDates[0]}`, eta: 5, log: `[演示] ⚡ 快速通道直填日期成功：${sampleDates[0]}（0.2s，跳过翻月卡壳）` },
    { pct: 55, done: 1, ok: 1, label: `系统实际负荷 · ${sampleDates[0]}`, eta: 4, log: `[演示] 🔍 点击“查询”→ 表格前6行数据指纹校验通过（防串日）→ 导出 Excel 成功` },
    { pct: 74, done: 1, ok: 1, label: `日内出清统计 · ${sampleDates[sampleDates.length - 1]}`, eta: 3, log: `[演示] ⚡ 快速通道直填 ${sampleDates[sampleDates.length - 1]} → 指纹校验通过` },
    { pct: 90, done: 2, ok: 2, label: "归类文件并执行 SQLite 增量入库...", eta: 1, log: `[演示] ✓ 导出校验通过（9,485 bytes）→ 自动归类至目标目录` },
    { pct: 100, done: 2, ok: 2, label: "全部完成（公网演示）", eta: 0, log: `[演示] 🎉 SQLite 增量入库完成，看板已刷新！（注：公网演示不修改实际数据库）` },
  ];

  const missBtn = document.getElementById("btnStartCrawlMissing");
  const rangeBtn = document.getElementById("btnStartCrawl");
  const logBox = document.getElementById("crawlLogBox");
  const fill = document.getElementById("epFill");
  missBtn.disabled = true;
  rangeBtn.disabled = true;
  logBox.textContent = "";
  fill.classList.remove("done");

  let idx = 0;
  demoTimer = setInterval(() => {
    const s = steps[idx];
    const isLast = idx === steps.length - 1;
    fill.style.width = `${s.pct}%`;
    fill.classList.toggle("done", isLast);
    document.getElementById("epPct").textContent = `${s.pct}%`;
    document.getElementById("epStatusLabel").textContent = isLast ? "✅ 流程演示已完成（公网只读模式）" : `正在演示采集：${s.label}`;
    document.getElementById("epCountText").textContent = `演示进度：${s.done} / 2 文件（成功 ${s.ok} · 跳过/失败 0）`;
    document.getElementById("epEtaText").textContent = isLast ? "演示完成" : `预计剩余 ${s.eta} 秒`;
    document.getElementById("epFunMsg").textContent = getFunProgressTip(s.pct, !isLast, isLast ? "done" : "crawling");
    logBox.textContent += (logBox.textContent ? "\n" : "") + s.log;
    logBox.scrollTop = logBox.scrollHeight;

    idx++;
    if (idx >= steps.length) {
      clearInterval(demoTimer);
      demoTimer = null;
      missBtn.disabled = false;
      rangeBtn.disabled = false;
      showToast("🎬 补爬流程演示完成！真实采集请在本地内网环境运行");
    }
  }, 950);
}

document.getElementById("btnStartCrawlMissing").onclick = async () => {
  if (!CRAWLER_AVAIL) { runPublicCrawlDemo("精准缺失日期补爬"); return; }
  const kinds = Array.from(document.querySelectorAll(".crawl-miss-kind:checked")).map(el => el.value);
  try {
    const res = await fetch("/api/crawler/start-missing", {
      method: "POST", headers: { "Content-Type": "application/json", ...getAdminHeaders() },
      body: JSON.stringify({ kinds, include_today: false })
    });
    const j = await res.json();
    if (!res.ok) throw new Error(j.detail || "启动失败");
    wasCrawlerRunning = true;
    showToast(j.message);
    pollCrawlerStatus();
  } catch (err) { showToast("❌ " + err.message, 4500); }
};

document.getElementById("btnStartCrawl").onclick = async () => {
  if (!CRAWLER_AVAIL) { runPublicCrawlDemo("自定义区间补爬"); return; }
  const start_date = document.getElementById("crawlStart").value;
  const end_date = document.getElementById("crawlEnd").value;
  const kinds = Array.from(document.querySelectorAll(".crawl-kind:checked")).map(el => el.value);
  try {
    const res = await fetch("/api/crawler/start", {
      method: "POST", headers: { "Content-Type": "application/json", ...getAdminHeaders() },
      body: JSON.stringify({ start_date, end_date, kinds })
    });
    const j = await res.json();
    if (!res.ok) throw new Error(j.detail || "启动失败");
    wasCrawlerRunning = true;
    showToast(j.message);
    pollCrawlerStatus();
  } catch (err) { showToast("❌ " + err.message, 4500); }
};

// Drag-drop Upload
const dropzone = document.getElementById("dropzone");
const fileInput = document.getElementById("fileInput");
const uploadLog = document.getElementById("uploadLog");
dropzone.onclick = () => fileInput.click();
dropzone.ondragover = (e) => { e.preventDefault(); dropzone.classList.add("dragover"); };
dropzone.ondragleave = () => dropzone.classList.remove("dragover");
dropzone.ondrop = (e) => { e.preventDefault(); dropzone.classList.remove("dragover"); if (e.dataTransfer.files.length) handleFiles(e.dataTransfer.files); };
fileInput.onchange = () => { if (fileInput.files.length) handleFiles(fileInput.files); };

async function handleFiles(fileList) {
  const fd = new FormData();
  for (const f of fileList) fd.append("files", f);
  uploadLog.style.display = "block";
  uploadLog.innerHTML = `⏳ 正在上传并解析 ${fileList.length} 个文件...`;
  try {
    const res = await fetch("/api/upload", { method: "POST", body: fd, headers: getAdminHeaders() });
    const j = await res.json();
    if (!res.ok) throw new Error(j.detail || "上传失败");
    uploadLog.innerHTML = j.results.map(r => `<div style="color:${r.ok ? '#047857' : '#be123c'}">${r.ok ? '✅' : '❌'} ${r.filename} — ${r.message}</div>`).join("");
    showToast(`成功入库 ${j.uploaded}/${j.total} 个文件，看板已刷新！`);
    await fetchDashboard();
  } catch (err) {
    uploadLog.innerHTML = `<div style="color:#be123c">❌ ${err.message}</div>`;
  }
  fileInput.value = "";
}

fetchDashboard();
