const state = {
  stationId: '',
  stations: [],
  station: null,
  points: [],
  images: [],
  selected: null,
  reviewId: null,
  settings: {},
  rubrics: {},
  result: null,
  pointPage: 1,
  map: null,
  markers: [],
  addPointMode: false,
  setCenterMode: false,
  transitStations: [],
  metroLayer: null,
  brtLayer: null,
  showMetroLayer: true,
  showBrtLayer: true,
  searchMarker: null,
  spatialResult: null,
  pointTextReport: null,
  captureMessages: new Map(),
  pointDraft: null
};

const $ = (selector) => document.querySelector(selector);
const esc = (text) => text == null ? '' : String(text).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const fa = (value) => value == null ? '' : String(value).replace(/[0-9]/g, d => '۰۱۲۳۴۵۶۷۸۹'[d]);

const labels = {
  AVAILABLE: 'دارای تصویر',
  NO_COVERAGE: 'فاقد تصویر',
  UNCHECKED: 'بررسی‌نشده',
  PENDING_REVIEW: 'در انتظار بازبینی',
  ACCEPTED: 'تأییدشده',
  REJECTED: 'ردشده',
  ACCESS_RESTRICTED: 'دسترسی محدود',
  NOT_CONFIGURED: 'تنظیم نشده',
  MANUAL_REVIEW: 'در انتظار بررسی دستی',
  ERROR: 'خطای دسترسی',
  COMPLETE: 'تکمیل',
  PARTIAL: 'ناقص',
  NO_IMAGERY: 'فاقد تصویر معتبر',
  NEEDS_COLLECTION: 'نیازمند تصویر',
  NOT_APPLICABLE: 'نامربوط',
  LOW_QUALITY: 'کیفیت پایین',
  MODERATE_QUALITY: 'کیفیت متوسط',
  HIGH_QUALITY: 'کیفیت بالا',
  INSUFFICIENT_DATA: 'داده ناکافی'
};

const sourceNames = {
  GOOGLE_STREETVIEW: 'نمای خیابان گوگل'
};

const datasetNames = {
  pilot: 'پایلوت',
  validation: 'اعتبارسنجی',
  main: 'دادهٔ اصلی'
};
const promptNames = {BASE: 'ساده', GUIDED: 'متوسط', EXPERT: 'پیشرفته'};

const cardinalMap = {
  0: 'شمال (۰°)',
  90: 'شرق (۹۰°)',
  180: 'جنوب (۱۸۰°)',
  270: 'غرب (۲۷۰°)',
  360: 'پانورامای ۳۶۰°'
};

const tone = (status) => ({
  AVAILABLE: 'tone-green',
  ACCEPTED: 'tone-green',
  COMPLETE: 'tone-green',
  HIGH_QUALITY: 'tone-green',
  PARTIAL: 'tone-green',
  PENDING_REVIEW: 'tone-amber',
  MODERATE_QUALITY: 'tone-amber',
  REJECTED: 'tone-amber',
  NO_COVERAGE: 'tone-red',
  NO_IMAGERY: 'tone-red',
  LOW_QUALITY: 'tone-red',
  NEEDS_COLLECTION: 'tone-blue'
}[status] || 'tone-blue');

const formatImageDate = (iso) => {
  if (!iso) return 'نامشخص';
  if (/^\d{4}(?:-\d{2})?$/.test(iso)) return fa(iso);
  const hasTime = iso.includes('T');
  try {
    const d = new Date(iso);
    if (isNaN(d.getTime())) return String(iso);
    return new Intl.DateTimeFormat('fa-IR', {
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
      timeZone: hasTime ? 'Asia/Tehran' : 'UTC',
      ...(hasTime ? {hour: '2-digit', minute: '2-digit'} : {})
    }).format(d);
  } catch (_) {
    return String(iso).slice(0, 16).replace('T', ' ');
  }
};

const pill = (status) => `<span class="pill ${tone(status)}">${esc(labels[status] || status)}</span>`;
const date = (value) => value ? esc(value) : 'نامشخص';
const metricValue = (value) => value == null ? '—' : fa(value);

async function api(path, options = {}) {
  const response = await fetch(path, options);
  let data;
  try {
    data = await response.json();
  } catch (_) {
    throw new Error('پاسخ سرور قابل خواندن نیست.');
  }
  if (!response.ok) {
    throw new Error(typeof data.detail === 'string' ? data.detail : 'اطلاعات ارسالی معتبر نیست.');
  }
  return data;
}

const post = (path, body) => api(path, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)});
const put = (path, body) => api(path, {method:'PUT', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)});

function notice(message, error = false) {
  const el = $('#notice');
  if (!el) return;
  el.innerHTML = `<span style="margin-left: 8px; font-size: 15px;">${error ? '⚠️' : '✓'}</span><span>${esc(message)}</span>`;
  el.hidden = false;
  el.classList.toggle('error', error);
  clearTimeout(notice._timer);
  notice._timer = setTimeout(() => { el.hidden = true; }, 4000);
}

function safeLink(url, text) {
  return /^https:\/\//.test(url || '') ? `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(text)} ↗</a>` : '';
}

async function busy(button, action) {
  if (!button) return;
  button.disabled = true;
  const origHtml = button.innerHTML;
  try {
    await action();
  } catch (error) {
    notice(error.message, true);
  } finally {
    button.disabled = false;
    button.innerHTML = origHtml;
  }
}

function switchTab(name) {
  document.querySelectorAll('.tab-panel').forEach(p => { p.hidden = p.id !== name; });
  document.querySelectorAll('[data-tab]').forEach(b => b.classList.toggle('active', b.dataset.tab === name));
  $('#page-title').textContent = {
    collection: 'گردآوری تصاویر نمونه و پیرامون ایستگاه',
    images: 'تصاویر و کنترل کیفیت',
    results: 'ارزیابی و اعتبارسنجی نتایج',
    method: 'روش و چارچوب پژوهش'
  }[name];
  if (name === 'collection' && state.map) state.map.invalidateSize();
  $('#metrics').hidden = name === 'results';
  if (name === 'results') {
    loadValidation().catch(e => notice(e.message, true));
  }
}

async function loadStation() {
  const sid = state.stationId;
  if (!sid) return;

  const stationPath = `/api/stations/${encodeURIComponent(sid)}`;
  const [data, images] = await Promise.all([
    api(stationPath + '/points'),
    api(`/api/images/list?station_id=${encodeURIComponent(sid)}`)
  ]);
  if (sid !== state.stationId) return;
  state.station = data.station;
  state.points = data.points;
  state.images = images.images;

  const bufferRad = state.station.buffer_radius_meters || 500;
  $('#station-description').textContent = `${data.station.station_name_fa} • حریم ${fa(bufferRad)} متری • ${fa(state.points.length)} نقطه ثبت‌شده`;
  $('#map-radius-legend').textContent = `حریم دایره‌ای ${fa(bufferRad)} متری`;
  $('#export-csv').href = `/api/stations/${encodeURIComponent(sid)}/export?format=csv`;
  $('#export-geo').href = `/api/stations/${encodeURIComponent(sid)}/export?format=geojson`;
  $('#survey-link').href = `/survey?station=${encodeURIComponent(sid)}`;
  $('#survey-link').hidden = !!data.station.archived;
  $('#geometry-note').textContent = state.points.length
    ? state.station.archived
      ? 'آرشیو جانمایی قبلی. برای گردآوری و ارزیابی، ایستگاه پایلوت را انتخاب کنید.'
      : state.station.pilot
        ? 'خطوط سبز مسیرهای نمونه‌برداری‌اند. حریم دایره‌ای برای نمایش موقعیت است.'
        : 'نقاط دستیِ بدون مشاهده را می‌توانید روی نقشه جابه‌جا کنید.'
    : 'نقطه‌ای وجود ندارد. دکمه «📍 افزودن نقطه با کلیک» را فعال کرده و روی نقشه کلیک کنید.';

  const s = data.summary;
  $('#metrics').innerHTML = `
    <div class="metric card-blue">
      <div class="metric-head">
        <span class="metric-label">نقاط نمونه‌برداری فعال</span>
        <span class="metric-icon">📍</span>
      </div>
      <strong>${fa(state.points.length)}</strong>
      <span class="metric-caption">حریم ${fa(bufferRad)} متری ایستگاه</span>
    </div>
    <div class="metric card-green">
      <div class="metric-head">
        <span class="metric-label">نقاط دارای تصویر معتبر</span>
        <span class="metric-icon">✅</span>
      </div>
      <strong>${fa(s.points_with_accepted_images ?? 0)}</strong>
      <span class="metric-caption">${fa(s.complete_points ?? 0)} نقطه با تمام زوایا</span>
    </div>
    <div class="metric card-amber">
      <div class="metric-head">
        <span class="metric-label">تصاویر در انتظار بازبینی</span>
        <span class="metric-icon">⏳</span>
      </div>
      <strong>${fa(s.pending_review ?? 0)}</strong>
      <span class="metric-caption">${fa(s.total_images ?? 0)} تصویر ثبت‌شده</span>
    </div>
  `;
  updateAddPointUi();

  $('#toggle-add-point').hidden = !!state.station.archived;
  const geometryFixed = state.station.archived || state.station.pilot || state.station.corridors?.length || s.total_images ||
    Object.values(s.sources).some(source => Object.keys(source.statuses).some(status => status !== 'UNCHECKED'));
  $('#toggle-set-center').hidden = !!geometryFixed;
  $('#btn-clear-points').hidden = !!state.station.archived || !state.points.some(p => p.segment_id === 'SEG_USER');
  $('#pilot-overview').hidden = !state.station.pilot;
  if (state.station.pilot) {
    const pilot = await api(stationPath + '/pilot');
    if (sid !== state.stationId) return;
    renderPilot(pilot);
  }


  renderPoints();
  renderMap();
  renderImages();
  renderPointTextBundle();
  renderPointTextResult();
  if (state.selected) selectPoint(state.selected);
}

function renderPilot(pilot) {
  $('#pilot-geometry').textContent =
    `${fa(pilot.corridors)} قطعه · ${fa(pilot.network_points)} نقطه · گام معمول ${fa(pilot.sampling_step_meters)} متر · بازبینی میدانی هندسه در انتظار`;
  $('#pilot-geometry-source').href = state.station.pilot.station_node;
  const accepted = pilot.accepted_by_split;
  const pairs = pilot.model_pairs_by_split;
  const steps = [
    [pilot.images, 'تصویر روی شبکه', `${fa(pilot.pending_review)} نیازمند بازبینی`],
    [accepted.pilot, 'تصویر پایلوت پذیرفته‌شده', `${fa(pilot.images_with_capture_date)} تصویر با تاریخ برداشت`],
    [pairs.pilot, 'اجرای جفتی پایلوت', state.settings.ai_model || state.station.pilot.candidate_model],
    [`${fa(pilot.validation_images_with_both_groups)} از ${fa(accepted.validation)}`, 'تصویر اعتبارسنجی با دو گروه کامل', '۳ شهروند و ۳ متخصص برای هر تصویر']
  ];
  $('#pilot-progress').innerHTML = steps.map(([count, label, caption]) => `
    <div class="pilot-stat"><strong>${fa(count)}</strong><span>${esc(label)}</span><small>${esc(caption)}</small></div>
  `).join('');
  $('#pilot-coverage').innerHTML = Object.entries(pilot.coverage).map(([source, counts]) => `
    <section class="pilot-source">
      <strong>${esc(sourceNames[source] || source)}</strong>
      <div>${Object.entries(counts).map(([status, count]) => `
        <span>${fa(count)} ${pill(status)}</span>
      `).join('')}</div>
    </section>
  `).join('');
}

function renderStatusBadge(status, acceptedCount) {
  if (status === 'COMPLETE') {
    return `<span class="status-pill status-complete" title="تکمیل - هر ۴ جهت اصلی تأیید شده‌اند">
      <span class="status-pulse-dot"></span>
      <span class="status-icon">✓</span>
      <span class="status-label">تکمیل (۴ جهت)</span>
    </span>`;
  }
  if (status === 'PENDING_REVIEW') {
    return `<span class="status-pill status-pending" title="در انتظار بازبینی و کنترل کیفیت">
      <span class="status-pulse-dot"></span>
      <span class="status-icon">⏳</span>
      <span class="status-label">در انتظار بازبینی</span>
    </span>`;
  }
  if (status === 'PARTIAL') {
    return `<span class="status-pill status-partial" title="ناقص - برخی از جهات ثبت شده‌اند">
      <span class="status-pulse-dot"></span>
      <span class="status-icon">◐</span>
      <span class="status-label">ناقص (${fa(acceptedCount || 0)} از ۴)</span>
    </span>`;
  }
  if (status === 'NEEDS_COLLECTION') {
    return `<span class="status-pill status-needs" title="نیازمند دریافت تصویر از نمای خیابان">
      <span class="status-icon">📥</span>
      <span class="status-label">نیازمند تصویر</span>
    </span>`;
  }
  if (status === 'NO_IMAGERY' || status === 'NO_COVERAGE') {
    return `<span class="status-pill status-no-imagery" title="فاقد پوشش استریت‌ویو در این نقطه">
      <span class="status-icon">✕</span>
      <span class="status-label">فاقد پوشش معتبر</span>
    </span>`;
  }
  return `<span class="status-pill status-muted">
    <span class="status-label">${esc(labels[status] || status || 'نامشخص')}</span>
  </span>`;
}

function renderGoogleStatusBadge(status) {
  if (status === 'AVAILABLE') {
    return `<span class="status-pill status-google-available" title="نمای خیابان گوگل در این نقطه فعال و در دسترس است">
      <span class="status-icon">🌐</span>
      <span class="status-label">دارای تصویر</span>
    </span>`;
  }
  if (status === 'NO_COVERAGE') {
    return `<span class="status-pill status-google-none" title="پوشش تصویری در این مختصات یافت نشد">
      <span class="status-icon">✕</span>
      <span class="status-label">فاقد پوشش</span>
    </span>`;
  }
  return `<span class="status-pill status-google-unchecked" title="این منبع هنوز بررسی نشده است">
    <span class="status-icon">○</span>
    <span class="status-label">بررسی‌نشده</span>
  </span>`;
}

function renderAcceptedCounterBadge(accepted, total) {
  if (accepted >= 4) {
    return `<span class="counter-badge counter-complete" title="تمام ۴ جهت اصلی ثبت و تأیید شده‌اند">
      <span class="counter-dot"></span>
      <span class="counter-val"><b>${fa(accepted)}</b> / ۴</span>
      <span class="counter-tag">کامل ✓</span>
    </span>`;
  }
  if (accepted > 0) {
    return `<span class="counter-badge counter-partial" title="${fa(accepted)} جهت تأییدشده از کل ${fa(total)} تصویر">
      <span class="counter-dot"></span>
      <span class="counter-val"><b>${fa(accepted)}</b> / ۴</span>
      <span class="counter-tag">${fa(total)} ثبت</span>
    </span>`;
  }
  if (total > 0) {
    return `<span class="counter-badge counter-waiting" title="${fa(total)} تصویر در انتظار بازبینی انسانی">
      <span class="counter-dot pulse"></span>
      <span class="counter-val">۰ / ۴</span>
      <span class="counter-tag">⏳ ${fa(total)} در انتظار</span>
    </span>`;
  }
  return `<span class="counter-badge counter-zero" title="هنوز تصویری ثبت نشده است">
    <span class="counter-val muted">۰ / ۴ تصویر</span>
  </span>`;
}

function renderPointCell(p) {
  return `
    <button class="point-cell-btn point-select" data-select="${esc(p.point_id)}" title="انتخاب نقطه ${esc(p.point_id)} روی نقشه">
      <div class="point-chip-row">
        <span class="point-chip-id"><span class="pin-icon">📍</span><code>${esc(p.point_id)}</code></span>
      </div>
      <div class="point-chip-sub">
        <span class="point-street-label">${esc(p.street_name || 'بدون نام معبر')}</span>
      </div>
    </button>
  `;
}

function updateStatusFilterCounts() {
  const sel = $('#status-filter');
  if (!sel || !state.points) return;
  const currentVal = sel.value;
  const total = state.points.length;
  const complete = state.points.filter(p => p.status === 'COMPLETE').length;
  const pending = state.points.filter(p => p.status === 'PENDING_REVIEW' || (state.images || []).some(img => img.point_id === p.point_id && img.review_status === 'PENDING_REVIEW')).length;
  const partial = state.points.filter(p => p.status === 'PARTIAL').length;
  const needs = state.points.filter(p => p.status === 'NEEDS_COLLECTION').length;

  if (sel.options[0]) sel.options[0].text = `✨ همه وضعیت‌ها (${fa(total)})`;
  const optComplete = sel.querySelector('option[value="COMPLETE"]');
  if (optComplete) optComplete.text = `🟢 تکمیل (${fa(complete)})`;
  const optPending = sel.querySelector('option[value="PENDING_REVIEW"]');
  if (optPending) optPending.text = `🟡 در انتظار بازبینی (${fa(pending)})`;
  const optPartial = sel.querySelector('option[value="PARTIAL"]');
  if (optPartial) optPartial.text = `🔵 ناقص (${fa(partial)})`;
  const optNeeds = sel.querySelector('option[value="NEEDS_COLLECTION"]');
  if (optNeeds) optNeeds.text = `🟣 نیازمند تصویر (${fa(needs)})`;
  sel.value = currentVal;

  const totalBadge = $('#table-total-badge');
  if (totalBadge) totalBadge.textContent = `${fa(total)} نقطه تعریف‌شده`;
}

function filteredPoints() {
  const term = $('#search').value.trim().toLowerCase();
  const status = $('#status-filter').value;
  return state.points.filter(p => {
    const matchTerm = !term || `${p.point_id} ${p.street_name}`.toLowerCase().includes(term);
    if (!matchTerm) return false;
    if (!status) return true;
    if (status === 'PENDING_REVIEW') {
      return p.status === 'PENDING_REVIEW' || (state.images || []).some(img => img.point_id === p.point_id && img.review_status === 'PENDING_REVIEW');
    }
    return p.status === status;
  });
}


function updateAddPointUi() {
  const toggleBtn = $('#toggle-add-point');
  const banner = $('#map-mode-banner');
  const mapEl = $('#map');
  if (toggleBtn) {
    toggleBtn.classList.toggle('btn-active-mode', Boolean(state.addPointMode));
    toggleBtn.classList.toggle('active-tool', Boolean(state.addPointMode));
    const label = toggleBtn.querySelector('.tool-label');
    const icon = toggleBtn.querySelector('.tool-icon');
    if (state.addPointMode) {
      if (icon) icon.textContent = '✓';
      if (label) label.textContent = 'در حال افزودن (اتمام)';
    } else {
      if (icon) icon.textContent = '📍';
      if (label) label.textContent = 'افزودن نقطه با کلیک';
    }
  }
  if (banner) {
    banner.hidden = !state.addPointMode && !state.setCenterMode;
    if (state.addPointMode) {
      banner.innerHTML = `
        <div style="display:flex; align-items:center; gap:8px;">
          <span>📍</span>
          <span>روی پیاده‌رو در نقشه کلیک کنید تا نمای گوگل پیش از ثبت نقطه بررسی شود.</span>
        </div>
        <button type="button" id="btn-finish-add" style="background:#059669; color:#fff; border:1px solid #34d399; padding:5px 14px; border-radius:6px; font-weight:700; cursor:pointer;">
          اتمام افزودن و تأیید ✓
        </button>
      `;
    }
  }
  if (mapEl) {
    mapEl.classList.toggle('crosshair-cursor', Boolean(state.addPointMode || state.setCenterMode));
  }
}

function canMovePoint(point) {
  return !state.station.archived && point.segment_id === 'SEG_USER' &&
    !point.images_collected_count && Object.values(point.sources).every(source => source.status === 'UNCHECKED');
}

async function previewPoint(latitude, longitude, pointId = null, streetName = null) {
  const dialog = $('#point-preview-dialog');
  if (dialog.open) return;
  const draft = {stationId: state.stationId, pointId, latitude, longitude, streetName, panoramaId: null};
  state.pointDraft = draft;
  const status = $('#point-preview-status');
  const photo = $('#point-preview-photo');
  const confirmPoint = $('#save-previewed-point');
  const keepUnverified = $('#save-unverified-point');
  $('#point-preview-title').textContent = pointId ? 'پیش‌بررسی موقعیت نقطه' : 'پیش‌بررسی نقطهٔ تازه';
  $('#point-preview-coordinates').textContent = `${latitude}, ${longitude}`;
  $('#point-preview-error').textContent = '';
  $('#point-preview-source').replaceChildren();
  photo.hidden = true;
  photo.removeAttribute('src');
  confirmPoint.hidden = true;
  keepUnverified.hidden = true;
  status.textContent = 'در حال بررسی پانورامای نمای خیابان گوگل…';
  dialog.showModal();
  try {
    const result = await post(`/api/stations/${encodeURIComponent(draft.stationId)}/google-point-preview`,
      {latitude, longitude, point_id: pointId});
    if (state.pointDraft !== draft || !dialog.open) return;
    if (result.status === 'DISTINCT') {
      draft.panoramaId = result.panorama_id;
      photo.src = 'data:image/jpeg;base64,' + result.preview_jpeg;
      photo.hidden = false;
      $('#point-preview-source').innerHTML = safeLink(result.source_url, 'باز کردن نما در گوگل');
      const location = result.camera_offset_meters == null ? 'مختصات دقیق دوربین در دسترس نیست.'
        : `فاصلهٔ دوربین از نقطه ${fa(result.camera_offset_meters)} متر است.`;
      status.textContent = `این پانوراما برای نقطهٔ دیگری ثبت یا انتخاب نشده است. نمای شمال را ببینید و سمت پیاده‌رو را بررسی کنید. ${location}`;
      confirmPoint.hidden = false;
    } else {
      const next = pointId ? 'نشانگر را چند متر در امتداد همین پیاده‌رو جابه‌جا کنید.'
        : 'روی محل دیگری در امتداد همین پیاده‌رو کلیک کنید.';
      status.textContent = result.status === 'SHARED'
        ? `گوگل همان پانورامای نقطهٔ ${result.existing_point_id} را برگرداند. برای یافتن نمای مستقل، ${next}`
        : result.message;
      keepUnverified.hidden = false;
    }
  } catch (error) {
    if (state.pointDraft !== draft || !dialog.open) return;
    status.textContent = error.message;
    keepUnverified.hidden = false;
  }
}

async function savePointDraft(withPreview) {
  const draft = state.pointDraft;
  const dialog = $('#point-preview-dialog');
  if (!draft || draft.saving || (withPreview && !draft.panoramaId)) return;
  const buttons = [...dialog.querySelectorAll('button')];
  draft.saving = true;
  buttons.forEach(button => { button.disabled = true; });
  $('#point-preview-error').textContent = '';
  try {
    const base = `/api/stations/${encodeURIComponent(draft.stationId)}/custom-points`;
    const fields = {
      latitude: draft.latitude, longitude: draft.longitude, street_name: draft.streetName,
      checked_google_panorama_id: withPreview ? draft.panoramaId : null
    };
    const result = draft.pointId
      ? await put(`${base}/${encodeURIComponent(draft.pointId)}`, fields)
      : await post(base, fields);
    if (draft.pointId) state.captureMessages.delete(`${draft.stationId}/${draft.pointId}`);
    dialog.close();
    if (draft.stationId !== state.stationId) return;
    await loadStation();
    selectPoint(result.point.point_id);
    notice(withPreview ? 'نقطه و پانورامای بررسی‌شده ثبت شدند. برای ثبت عکس‌ها، دریافت ۴ جهت را بزنید.'
      : 'موقعیت نمونه بدون نمای تأییدشده ثبت شد.');
  } catch (error) {
    if (dialog.open) $('#point-preview-error').textContent = error.message;
    else notice(error.message, true);
  } finally {
    draft.saving = false;
    buttons.forEach(button => { button.disabled = false; });
  }
}

function renderPoints() {
  updateStatusFilterCounts();
  const points = filteredPoints();
  const pages = Math.max(1, Math.ceil(points.length / 20));
  state.pointPage = Math.max(1, Math.min(state.pointPage, pages));
  const visible = points.slice((state.pointPage - 1) * 20, state.pointPage * 20);

  if (visible.length === 0) {
    $('#points-body').innerHTML = '<tr><td colspan="4" style="text-align:center; padding: 36px; color: var(--text-muted); font-size: 13px;">موردی با این فیلتر یا جستجو یافت نشد. برای افزودن نقطه جدید از ابزار بالای نقشه استفاده کنید.</td></tr>';
  } else {
    $('#points-body').innerHTML = visible.map(p => {
      return `
      <tr data-point="${esc(p.point_id)}" class="${state.selected === p.point_id ? 'selected' : ''}">
        <td>${renderPointCell(p)}</td>
        <td>${renderGoogleStatusBadge(p.sources['GOOGLE_STREETVIEW']?.status)}</td>
        <td>${renderAcceptedCounterBadge(p.accepted_images_count, p.images_collected_count)}</td>
        <td>${renderStatusBadge(p.status, p.accepted_images_count)}</td>
      </tr>`;
    }).join('');
  }

  $('#table-count').innerHTML = `
    <span class="table-count-label">نمایش <b>${fa(visible.length)}</b> از کل <b>${fa(points.length)}</b> نقطه • صفحه <b>${fa(state.pointPage)}</b> از <b>${fa(pages)}</b></span>
    <span class="actions table-page-actions">
      <button class="page-nav-btn" data-page="-1" ${state.pointPage===1?'disabled':''}>قبلی ‹</button>
      <button class="page-nav-btn" data-page="1" ${state.pointPage===pages?'disabled':''}>› بعدی</button>
    </span>`;
}

function pointColor(p) {
  return ['COMPLETE','PARTIAL'].includes(p.status) ? '#10b981' : p.status === 'PENDING_REVIEW' ? '#f59e0b' : p.status === 'NO_IMAGERY' ? '#ef4444' : '#38bdf8';
}

function loadMapLibrary() {
  if (typeof L !== 'undefined') {
    if (state.station) renderMap();
    return;
  }
  const css = document.createElement('link');
  css.rel = 'stylesheet';
  css.href = '/static/vendor/leaflet.css';
  document.head.append(css);

  const script = document.createElement('script');
  script.src = '/static/vendor/leaflet.js';
  script.async = true;
  script.onload = () => { if (state.station) renderMap(); };
  script.onerror = () => { $('#map-fallback-note').hidden = false; };
  document.head.append(script);
}

function renderMap() {
  if (!state.station) return;
  if (typeof L === 'undefined') return;

  if (!state.map) {
    $('#map').innerHTML = '';
    state.map = L.map('map', {scrollWheelZoom: true}).setView(
      [state.station.center_lat, state.station.center_lon], state.station.pilot ? 17 : 16
    );

    // Standard OpenStreetMap ONLY
    L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
      maxZoom: 19,
      attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>'
    }).addTo(state.map);

    // Map click handler for interactive actions
    state.map.on('click', async (e) => {
      const lat = Number(e.latlng.lat.toFixed(7));
      const lon = Number(e.latlng.lng.toFixed(7));

      // 1. Move Center & Buffer Mode
      if (state.setCenterMode) {
        notice('در حال انتقال مرکز ایستگاه و بافر...', false);
        try {
          const radius = state.station.buffer_radius_meters || 500;
          await post(`/api/stations/${encodeURIComponent(state.stationId)}/center`, {
            center_lat: lat,
            center_lon: lon,
            radius: radius
          });
          notice(`مرکز ایستگاه و حریم ${fa(radius)} متری به مختصات ${lat}, ${lon} منتقل شد.`);
          state.setCenterMode = false;
          $('#toggle-set-center')?.classList.remove('active-tool');
          $('#map-mode-banner').hidden = true;
          $('#map').classList.remove('crosshair-cursor');
          await loadStation();
        } catch (err) {
          notice(err.message, true);
        }
        return;
      }

      // 2. Add Point Mode
      if (state.addPointMode) {
        await previewPoint(lat, lon);
      }
    });
  }

  // Clear previous markers
  if (!state.markers) state.markers = [];
  state.markers.forEach(m => m.remove());
  state.markers = [];

  // 1. Station Catchment Buffer Circle
  const stationRadius = state.station.buffer_radius_meters || 500;
  const catchmentBuffer = L.circle([state.station.center_lat, state.station.center_lon], {
    radius: stationRadius,
    color: '#10b981',
    weight: 2,
    dashArray: '6, 8',
    fillColor: '#10b981',
    fillOpacity: 0.08
  }).addTo(state.map);
  catchmentBuffer.bindTooltip(`حریم دایره‌ای ${fa(stationRadius)} متری ایستگاه ${esc(state.station.station_name_fa)}`);
  state.markers.push(catchmentBuffer);

  // 2. Station Center Marker Pin
  const stationIcon = L.divIcon({
    className: 'station-div-icon',
    html: `<div class="station-marker-pin" title="${esc(state.station.station_name_fa)}">📍 ${esc(state.station.station_name_fa)}</div>`,
    iconSize: [160, 36],
    iconAnchor: [80, 18]
  });
  const stationMarker = L.marker([state.station.center_lat, state.station.center_lon], {icon: stationIcon}).addTo(state.map);
  stationMarker.bindPopup(`<b>${esc(state.station.station_name_fa)}</b><br><small>مرکز حریم پیاده‌روی (${fa(stationRadius)} متر)</small>`);
  state.markers.push(stationMarker);

  for (const corridor of state.station.corridors || []) {
    const line = L.polyline(corridor.vertices || [corridor.start, corridor.end], {
      color: '#0d9488', weight: 5, opacity: 0.85
    }).addTo(state.map);
    line.bindTooltip(esc(corridor.street_name));
    state.markers.push(line);
  }

  // Sample points and local review buffers.
  state.points.forEach((p, idx) => {
    const pointSeq = p.point_id.split('-').pop() || String(idx + 1);
    const isSelected = state.selected === p.point_id;
    const canMove = canMovePoint(p);
    // Color Hierarchy:
    // 1. GREEN if at least 1 image is accepted
    // 2. YELLOW if has images collected in pending review
    // 3. BLUE by default when newly created / waiting for images
    const isAccepted = (p.accepted_images_count > 0) || (p.status === 'COMPLETE') || (p.status === 'ACCEPTED');
    const isPending = !isAccepted && ((p.images_collected_count > 0) || (p.status === 'PENDING_REVIEW'));
    const pointColor = isAccepted ? '#10b981' : (isPending ? '#f59e0b' : '#2563eb');
    const markerToneClass = isAccepted ? 'tone-green' : (isPending ? 'tone-amber' : 'tone-blue');
    const statusLabel = isAccepted ? 'تأییدشده' : (isPending ? 'در انتظار بررسی' : 'پیش‌فرض (فاقد تصویر)');

    // 10-meter Buffer Circle around each sample point
    const pointBuffer = L.circle([p.latitude, p.longitude], {
      radius: 10, // Exactly 10 meters buffer!
      color: isSelected ? '#38bdf8' : pointColor,
      weight: isSelected ? 2.5 : 1.5,
      dashArray: '3, 4',
      fillColor: isSelected ? '#38bdf8' : pointColor,
      fillOpacity: isSelected ? 0.35 : 0.2
    }).addTo(state.map);
    pointBuffer.bindTooltip(`بافر ۱۰ متری نقطه شماره ${fa(pointSeq)} (${isAccepted ? 'تأییدشده' : 'در انتظار'})`);
    state.markers.push(pointBuffer);

    // Draggable Marker with Sequence Badge (Green if accepted, Yellow if pending/new)
    const markerIcon = L.divIcon({
      className: 'point-marker-div',
      html: `<div class="point-drag-marker ${markerToneClass} ${isSelected ? 'selected' : ''}" style="background: ${pointColor};" title="نقطه ${pointSeq} (${isAccepted ? 'تأییدشده' : 'در انتظار'})">${fa(pointSeq)}</div>`,
      iconSize: [26, 26],
      iconAnchor: [13, 13]
    });

    const marker = L.marker([p.latitude, p.longitude], {
      draggable: canMove,
      icon: markerIcon
    }).addTo(state.map);

    marker._pointId = p.point_id;
    marker._bufferCircle = pointBuffer;

    marker.on('click', () => selectPoint(p.point_id));

    // Move 10m buffer circle in real-time as marker is dragged
    marker.on('drag', (e) => {
      const pos = e.target.getLatLng();
      pointBuffer.setLatLng(pos);
    });

    // Keep the saved marker in place until the user confirms the candidate.
    marker.on('dragend', (e) => {
      const pos = e.target.getLatLng();
      const newLat = Number(pos.lat.toFixed(7));
      const newLon = Number(pos.lng.toFixed(7));
      marker.setLatLng([p.latitude, p.longitude]);
      pointBuffer.setLatLng([p.latitude, p.longitude]);
      previewPoint(newLat, newLon, p.point_id);
    });

    state.markers.push(marker);
  });

  // Fit bounds if points exist; otherwise center on station
  if (state.points.length > 0) {
    const latlngs = state.points.map(p => [p.latitude, p.longitude]);
    latlngs.push([state.station.center_lat, state.station.center_lon]);
    state.map.fitBounds(latlngs, {padding: [48, 48]});
  } else {
    state.map.setView([state.station.center_lat, state.station.center_lon], 16);
  }

  // Render Metro & BRT transit stations layer
  renderTransitLayer();
  initMapSearch();
}

async function loadTransitStations() {
  if (state.transitStations && state.transitStations.length > 0) return;
  try {
    const res = await api('/api/transit/stations');
    state.transitStations = res || [];
    renderTransitLayer();
  } catch (err) {
    console.warn('Could not load transit stations:', err);
  }
}

function renderTransitLayer() {
  if (!state.map || typeof L === 'undefined') return;

  if (state.metroLayer) {
    state.metroLayer.clearLayers();
  } else {
    state.metroLayer = L.layerGroup();
  }

  if (state.brtLayer) {
    state.brtLayer.clearLayers();
  } else {
    state.brtLayer = L.layerGroup();
  }

  (state.transitStations || []).forEach(st => {
    const isMetro = st.type === 'metro';
    if (isMetro && !state.showMetroLayer) return;
    if (!isMetro && !state.showBrtLayer) return;

    const line = isMetro ? st.line : st.line.replace(/\s+BRT$/i, '');
    const iconHtml = `<div class="transit-marker ${isMetro ? 'metro-marker' : 'brt-marker'}" title="${esc(st.name_fa)} (${esc(line)})"><span>${isMetro ? '🚇' : '🚌'}</span></div>`;
    const icon = L.divIcon({
      className: 'transit-div-icon',
      html: iconHtml,
      iconSize: isMetro ? [22, 22] : [20, 20],
      iconAnchor: isMetro ? [11, 11] : [10, 10]
    });

    const marker = L.marker([st.lat, st.lon], { icon });
    const popupHtml = `
      <div class="transit-popup">
        <h4>${isMetro ? '🚇' : '🚌'} ایستگاه ${esc(st.name_fa)}</h4>
        <p class="transit-line">${esc(line)}</p>
        <div class="transit-actions">
          <button type="button" class="btn-set-station-from-transit" data-name="${esc(st.name_fa)}" data-lat="${st.lat}" data-lon="${st.lon}">🎯 تنظیم به عنوان ایستگاه مطالعه</button>
          <button type="button" class="btn-add-point-at-transit" data-name="${esc(st.name_fa)}" data-lat="${st.lat}" data-lon="${st.lon}">📍 افزودن نقطه نمونه‌برداری اینجا</button>
        </div>
      </div>
    `;
    marker.bindPopup(popupHtml);
    if (isMetro) {
      state.metroLayer.addLayer(marker);
    } else {
      state.brtLayer.addLayer(marker);
    }
  });

  if (state.showMetroLayer) {
    if (!state.map.hasLayer(state.metroLayer)) state.metroLayer.addTo(state.map);
  } else {
    if (state.map.hasLayer(state.metroLayer)) state.map.removeLayer(state.metroLayer);
  }

  if (state.showBrtLayer) {
    if (!state.map.hasLayer(state.brtLayer)) state.brtLayer.addTo(state.map);
  } else {
    if (state.map.hasLayer(state.brtLayer)) state.map.removeLayer(state.brtLayer);
  }
}

let searchDebounceTimer = null;
function initMapSearch() {
  const searchInput = $('#map-search-input');
  const clearBtn = $('#clear-map-search');
  const resultsDropdown = $('#map-search-results');
  if (!searchInput || searchInput._initialized) return;
  searchInput._initialized = true;

  searchInput.addEventListener('input', () => {
    const q = searchInput.value.trim().toLowerCase();
    if (clearBtn) clearBtn.hidden = !q;

    if (!q) {
      if (resultsDropdown) resultsDropdown.hidden = true;
      return;
    }

    clearTimeout(searchDebounceTimer);
    searchDebounceTimer = setTimeout(async () => {
      // 1. Local search in Metro & BRT stations
      const localMatches = (state.transitStations || []).filter(s => {
        return (s.name_fa && s.name_fa.toLowerCase().includes(q)) ||
               (s.name_en && s.name_en.toLowerCase().includes(q)) ||
               (s.line && s.line.toLowerCase().includes(q));
      }).slice(0, 8);

      let items = localMatches.map(st => ({
        title: st.name_fa,
        subtitle: st.line,
        type: st.type === 'metro' ? 'مترو' : 'BRT',
        badgeClass: st.type === 'metro' ? 'badge-metro' : 'badge-brt',
        icon: st.type === 'metro' ? '🚇' : '🚌',
        lat: st.lat,
        lon: st.lon
      }));

      // 2. OpenStreetMap Nominatim search for streets/neighborhoods if query is longer
      if (q.length >= 2 && items.length < 8) {
        try {
          const osmUrl = `https://nominatim.openstreetmap.org/search?format=json&q=${encodeURIComponent(q + ' تهران')}&viewbox=51.1,35.5,51.6,35.9&bounded=1&countrycodes=ir&limit=5`;
          const res = await fetch(osmUrl, {headers: {'Accept-Language': 'fa'}});
          if (res.ok) {
            const data = await res.json();
            data.forEach(p => {
              const displayName = p.display_name.split(',')[0];
              if (!items.some(it => it.title === displayName)) {
                items.push({
                  title: displayName,
                  subtitle: p.display_name.split(',').slice(1, 3).join('، '),
                  type: 'معبر / مکان',
                  badgeClass: 'badge-osm',
                  icon: '📍',
                  lat: parseFloat(p.lat),
                  lon: parseFloat(p.lon)
                });
              }
            });
          }
        } catch (_) {}
      }

      if (resultsDropdown) {
        if (items.length === 0) {
          resultsDropdown.innerHTML = '<div class="search-item"><span class="search-item-title">موردی یافت نشد</span></div>';
        } else {
          resultsDropdown.innerHTML = items.map(it => `
            <div class="search-item" data-search-lat="${it.lat}" data-search-lon="${it.lon}" data-search-title="${esc(it.title)}">
              <div class="search-item-info">
                <span>${it.icon}</span>
                <span class="search-item-title">${esc(it.title)}</span>
                <small class="search-item-sub">${esc(it.subtitle)}</small>
              </div>
              <span class="search-item-badge ${it.badgeClass}">${it.type}</span>
            </div>
          `).join('');
        }
        resultsDropdown.hidden = false;
      }
    }, 280);
  });

  if (clearBtn) {
    clearBtn.addEventListener('click', () => {
      searchInput.value = '';
      clearBtn.hidden = true;
      if (resultsDropdown) resultsDropdown.hidden = true;
    });
  }

  // Click on search item
  if (resultsDropdown) {
    resultsDropdown.addEventListener('click', (e) => {
      const item = e.target.closest('.search-item');
      if (item && item.dataset.searchLat) {
        const lat = parseFloat(item.dataset.searchLat);
        const lon = parseFloat(item.dataset.searchLon);
        const title = item.dataset.searchTitle;

        resultsDropdown.hidden = true;
        searchInput.value = title;

        state.map.flyTo([lat, lon], 17, {duration: 1.2});

        // Drop temporary search marker with actions
        if (state.searchMarker) state.searchMarker.remove();
        const sIcon = L.divIcon({
          className: 'search-target-icon',
          html: `<div class="search-target-pulse">📍</div>`,
          iconSize: [30, 30],
          iconAnchor: [15, 15]
        });
        state.searchMarker = L.marker([lat, lon], {icon: sIcon}).addTo(state.map);
        state.searchMarker.bindPopup(`
          <div class="transit-popup">
            <h4>📍 ${esc(title)}</h4>
            <div class="transit-actions">
              <button type="button" class="btn-set-station-from-transit" data-name="${esc(title)}" data-lat="${lat}" data-lon="${lon}">🎯 تنظیم به عنوان مرکز ایستگاه مطالعه</button>
              <button type="button" class="btn-add-point-at-transit" data-name="${esc(title)}" data-lat="${lat}" data-lon="${lon}">📍 افزودن نقطه نمونه‌برداری اینجا</button>
            </div>
          </div>
        `).openPopup();
      }
    });
  }

  // Hide search dropdown on click outside
  document.addEventListener('click', (e) => {
    if (!e.target.closest('#map-search-container')) {
      if (resultsDropdown) resultsDropdown.hidden = true;
    }
  });
}

function selectPoint(id) {
  const point = state.points.find(p => p.point_id === id);
  if (!point) { state.selected = null; return; }
  state.selected = id;

  const pointIndex = state.points.findIndex(p => p.point_id === id);
  const pointSeq = point.point_id.split('-').pop() || String(pointIndex + 1);

  const pointImages = (state.images || []).filter(img => img.point_id === point.point_id);
    const cardinalNames = {
    0: 'شمال (۰°)',
    90: 'شرق (۹۰°)',
    180: 'جنوب (۱۸۰°)',
    270: 'غرب (۲۷۰°)',
    360: 'پانورامای ۳۶۰° (کامل)'
  };

  const imageGalleryHtml = pointImages.length ? `
    <div class="point-images-preview" style="margin: 14px 0;">
      <div class="preview-title" style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px;">
        <span style="font-weight: 700;">تصاویر ثبت‌شده این نقطه (${fa(pointImages.length)})</span>
        <small style="color: var(--text-muted);">جهت‌ها و وضعیت بررسی</small>
      </div>
      <div class="preview-grid" style="display: grid; grid-template-columns: repeat(auto-fill, minmax(130px, 1fr)); gap: 10px;">
        ${pointImages.map(img => {
          const hRound = Math.round(img.azimuth_heading || 0) % 360;
          const hLabel = cardinalNames[hRound] || `${fa(img.azimuth_heading)}°`;
          const isAccepted = img.review_status === 'ACCEPTED';
          const isRejected = img.review_status === 'REJECTED';
          const statusBg = isAccepted ? '#059669' : isRejected ? '#dc2626' : '#d97706';
          const statusText = isAccepted ? 'تأییدشده' : isRejected ? 'ردشده' : 'در انتظار';
          return `
          <div class="preview-card" style="background: var(--surface-2, #182232); border-radius: 8px; overflow: hidden; border: 1px solid var(--border); display: flex; flex-direction: column;">
            <div class="preview-img-wrap" data-review="${esc(img.image_id)}" style="cursor: pointer; position: relative; height: 95px; background: #000;" title="کلیک جهت مشاهده بزرگ و بازبینی تصویر (تاریخ و زمان ثبت: ${formatImageDate(img.captured_at)})">
              <img src="${esc(img.file_url)}" alt="${esc(img.street_name)}" loading="lazy" style="width: 100%; height: 100%; object-fit: cover;">
              <span style="position: absolute; top: 4px; right: 4px; background: rgba(0,0,0,0.8); color: #fff; font-size: 10px; padding: 2px 6px; border-radius: 4px; font-weight: 600; box-shadow: 0 1px 4px rgba(0,0,0,0.5);">
                🧭 ${hLabel}
              </span>
              <span style="position: absolute; bottom: 4px; left: 4px; background: ${statusBg}; color: #fff; font-size: 10px; padding: 1px 6px; border-radius: 4px; font-weight: 700; box-shadow: 0 1px 4px rgba(0,0,0,0.5);">
                ${statusText}
              </span>
            </div>
            <div style="padding: 3px 6px; font-size: 9.5px; color: var(--text-muted, #94a3b8); display: flex; align-items: center; justify-content: space-between; background: rgba(0,0,0,0.25); border-bottom: 1px solid rgba(255,255,255,0.06);">
              <span>برداشت:</span>
              <span style="color: #cbd5e1; font-weight: 600;">${formatImageDate(img.captured_at)}</span>
            </div>
          </div>`;
        }).join('')}
      </div>
    </div>
  ` : '';

  const sourceRows = Object.entries(point.sources).map(([source, info]) => `
    <div class="point-source">
      <div class="point-source-head"><strong>${esc(info.name_fa)}</strong>${pill(info.status)}</div>
      <p>${esc(info.reason)}</p>
      <div class="actions">
        ${safeLink(point.remote_links[source], 'باز کردن منبع')}
        ${!state.station.archived ? `<button type="button" class="quiet" data-coverage-source="${esc(source)}">ثبت وضعیت پوشش</button>` : ''}
      </div>
    </div>
  `).join('');
  const capture = state.captureMessages.get(`${state.stationId}/${id}`);
  const intake = state.station.archived ? '' : `
    <div class="google-fetch-box">
      <button type="button" id="btn-fetch-google-4dirs" class="google-fetch-btn" ${capture?.pending ? 'disabled' : ''}>دریافت ۴ جهت از نمای خیابان گوگل</button>
      <p class="hint">شمال ۰°، شرق ۹۰°، جنوب ۱۸۰°، غرب ۲۷۰°</p>
      <p id="point-capture-result" class="point-capture-result" role="status" data-error="${!!capture?.error}" ${capture ? '' : 'hidden'}>${esc(capture?.message)}</p>
      ${point.checked_google_panorama_id ? '<p class="hint">دریافت از پانورامای پیش‌بررسی‌شده انجام می‌شود.</p>' : ''}
    </div>
    <div class="point-actions">
      <button type="button" id="open-upload" class="secondary">ثبت تصویر گوگل</button>
      ${canMovePoint(point) ? '<button type="button" id="preview-existing-point" class="secondary">پیش‌بررسی نمای گوگل</button>' : ''}
      ${state.settings.google_configured ? '<button type="button" id="check-google" class="secondary">بررسی فراداده گوگل</button>' : ''}
    </div>`;

  $('#point-inspector').innerHTML = `
    <div class="point-header-row">
      <div>
        <span class="eyebrow">نقطه منتخب</span>
        <span class="point-number-badge">شماره: ${fa(pointSeq)}</span>
      </div>
      ${!state.station.archived && point.segment_id === 'SEG_USER' ? `<button class="delete-point-btn" data-delete-point="${esc(point.point_id)}">حذف نقطه دستی</button>` : ''}
    </div>
    ${intake}

    <!-- پنل اطلاعات و مختصات نقطه -->
    <div class="point-edit-box">
      <div class="field-group">
        <label for="edit-street-name" class="field-label">نام معبر / یادداشت نقطه:</label>
        <input id="edit-street-name" class="modern-input" type="text" value="${esc(point.street_name || '')}" readonly>
      </div>

      <div class="coords-card">
        <div class="coord-item">
          <div class="coord-item-header">
            <span class="coord-tag lat-tag">🌐 عرض جغرافیایی (Latitude)</span>
            <button type="button" class="mini-copy-btn" data-copy-coords="${point.latitude}" title="کپی عرض جغرافیایی">
              <span class="copy-icon">📋</span>
              <span class="copy-label">کپی</span>
            </button>
          </div>
          <input id="edit-lat" class="modern-input coord-input" type="text" inputmode="decimal" dir="ltr" value="${point.latitude}" readonly>
        </div>

        <div class="coord-item">
          <div class="coord-item-header">
            <span class="coord-tag lon-tag">📍 طول جغرافیایی (Longitude)</span>
            <button type="button" class="mini-copy-btn" data-copy-coords="${point.longitude}" title="کپی طول جغرافیایی">
              <span class="copy-icon">📋</span>
              <span class="copy-label">کپی</span>
            </button>
          </div>
          <input id="edit-lon" class="modern-input coord-input" type="text" inputmode="decimal" dir="ltr" value="${point.longitude}" readonly>
        </div>
      </div>

      <div class="point-edit-actions" style="margin-top: 10px;">
        <button type="button" class="copy-all-btn" data-copy-coords="${point.latitude}, ${point.longitude}" title="کپی هر دو مختصات برای چسباندن" style="width: 100%; justify-content: center; padding: 9px 14px; font-weight: 600;">
          <span class="copy-icon">📋</span>
          <span class="copy-label">کپی جفت مختصات (Lat, Lon)</span>
        </button>
      </div>
    </div>


    <p class="hint">جهت‌های برنامه‌ریزی‌شده در این نقطه <bdi>${point.recommended_headings.map(h => fa(h) + '°').join(' · ')}</bdi></p>

    ${imageGalleryHtml}
    ${sourceRows}

    `;

  renderPoints();

  // Highlight marker
  if (state.map) {
    state.markers.forEach(m => {
      if (m instanceof L.Marker && m._pointId) {
        const el = m.getElement();
        if (el) {
          const badge = el.querySelector('.point-drag-marker');
          if (badge) {
            badge.classList.toggle('selected', m._pointId === point.point_id);
          }
        }
      }
    });
    state.map.panTo([point.latitude, point.longitude], {animate: true});
    setTimeout(() => {
      try { state.map.invalidateSize(); } catch (_) {}
    }, 60);
  }
}

function openUpload() {
  const p = state.points.find(p => p.point_id === state.selected);
  if (!p) return;
  const form = $('#upload-form'); form.reset(); form.querySelector('.form-error').textContent = '';
  form.elements.station_id.value = state.stationId; form.elements.point_id.value = p.point_id;
  form.elements.azimuth_heading.value = (p.missing_headings && p.missing_headings[0]) ?? (p.recommended_headings && p.recommended_headings[0]) ?? 0;
  $('#upload-point').textContent = `${p.point_id} • ${p.street_name}`;
  $('#upload-dialog').showModal();
}

function openCoverage(source) {
  const p = state.points.find(p => p.point_id === state.selected);
  if (!p) return;
  const form = $('#coverage-form'); form.reset(); form.querySelector('.form-error').textContent = '';
  $('#coverage-point').textContent = `${p.point_id} • ${p.latitude}, ${p.longitude}`;
  form.elements.point_id.value = p.point_id;
  form.elements.source.value = source;
  form.elements.evidence_url.value = p.remote_links[source] || '';
  $('#coverage-dialog').showModal();
}

function renderImages() {
  const images = state.images.filter(image => image.review_status === 'ACCEPTED');
  $('#stat-accepted-val').textContent = `(${fa(images.length)})`;
  const cardinalMap = {0: 'شمال (۰°)', 90: 'شرق (۹۰°)', 180: 'جنوب (۱۸۰°)', 270: 'غرب (۲۷۰°)', 360: 'پانورامای ۳۶۰° (کامل)'};

  $('#image-grid').innerHTML = images.map(i => {
    const hRound = Math.round(i.azimuth_heading || 0) % 360;
    const isPano = Math.round(i.azimuth_heading || 0) === 360 || i.width >= i.height * 1.8;
    const author = (i.attribution || '').replace('Google Maps / ', '').trim();

    return `
    <article class="image-card ${isPano ? 'is-pano-card' : ''}" data-img-id="${esc(i.image_id)}">
      <!-- Thumbnail & Overlays -->
      <div class="image-card-thumb-wrap" data-review="${esc(i.image_id)}" title="مشاهدهٔ تصویر">
        <img src="${esc(i.file_url)}" alt="${esc(i.street_name || i.point_id)}" loading="lazy">
        <div class="thumb-gradient-scrim"></div>

        <!-- Top Right: Direction Badge -->
        <div class="thumb-top-badges">
          ${isPano ? `
            <span class="badge-tag pano-tag">
              <span class="tag-icon">🌐</span>
              <span>پانورامای ۳۶۰°</span>
            </span>
          ` : `
            <span class="badge-tag compass-tag">
              <span class="tag-icon">🧭</span>
              <span>${cardinalMap[hRound] || `زاویه ${fa(i.azimuth_heading)}°`}</span>
            </span>
          `}
        </div>

        <!-- Top Left: Date/Time Badge -->
        <div class="thumb-top-left-badge">
          <span class="badge-tag date-tag">
            <span class="tag-icon">🕒</span>
            <span>${formatImageDate(i.captured_at)}</span>
          </span>
        </div>

        <!-- Bottom Right: Resolution Chip -->
        <div class="thumb-res-badge">
          <span class="badge-tag res-tag">📐 ${fa(i.width)} × ${fa(i.height)}</span>
        </div>
      </div>

      <!-- Card Content -->
      <div class="image-card-body">
        <!-- Point Identity Row -->
        <div class="image-card-header">
          <div class="point-badge-group">
            <span class="point-chip">📍 ${esc(i.point_id)}</span>
            <span class="street-name-text" title="${esc(i.street_name)}">${esc(i.street_name || 'نقطه نمونه‌برداری')}</span>
          </div>
        </div>

        <!-- Meta Tags Row -->
        <div class="image-meta-chips">
          <span class="meta-chip chip-source" title="منبع برداشت">🌐 ${esc(sourceNames[i.source] || i.source)}</span>
          ${author ? `<span class="meta-chip chip-author" title="عکاس: ${esc(i.attribution)}">👤 ${esc(author)}</span>` : ''}
          <span class="meta-chip chip-source">${esc(datasetNames[i.dataset_split] || 'پایلوت')}</span>
        </div>

        <!-- Source View Link -->
        <div class="card-link-container">
          ${safeLink(i.source_url, 'مشاهده منشأ تصویر')}
        </div>

        <!-- Action Buttons Bar (Sleek, Prominent, Full-Width) -->
        <div class="image-card-action-bar">
          <button type="button" class="btn-card-review-action" data-review="${esc(i.image_id)}">
            <span class="btn-icon">🔍</span>
            <span>مشاهدهٔ تصویر</span>
          </button>

        </div>
      </div>
    </article>
    `;
  }).join('') || '<div class="empty-state"><h2>هنوز تصویری تأیید نشده است.</h2><p>در گردآوری، یک نقطه و تصویر آن را باز کنید و بازبینی را ثبت کنید.</p><button class="secondary" data-tab="collection">رفتن به گردآوری</button></div>';
}

async function openReview(imageId, readOnly = false) {
  if (!imageId) return;
  state.reviewId = imageId;
  const image = state.images.find(i => i.image_id === imageId);
  if (!image) return;

  const dialog = $('#review-dialog');
  if (!dialog) return;

  const form = $('#review-form');
  if (form) {
    form.reset();
    const errEl = form.querySelector('.form-error');
    if (errEl) errEl.textContent = '';
    const review = image.review || {};
    form.elements.status.value = image.review_status === 'REJECTED' ? 'REJECTED' : 'ACCEPTED';
    form.elements.dataset_split.value = image.dataset_split || 'pilot';
    for (const key of ['sidewalk_visible', 'location_verified', 'privacy_checked', 'rights_confirmed']) {
      form.elements[key].checked = review[key] === true;
    }
    form.elements.notes.value = review.notes || '';
    $('#review-fields').hidden = readOnly || !!state.station.archived;
  }

  const imgEl = dialog.querySelector('#review-image') || dialog.querySelector('#review-img');
  if (imgEl) {
    const fileSrc = image.file_url || (image.file_name ? '/uploads/' + image.file_name : '');
    imgEl.src = fileSrc;
    imgEl.alt = image.street_name || image.point_id || 'تصویر تحت بازبینی کیفیت';
  }

  const titleEl = dialog.querySelector('#review-title') || dialog.querySelector('h2');
  if (titleEl) {
    const title = readOnly ? 'تصویر تأییدشده' : 'بازبینی و کنترل کیفیت تصویر';
    titleEl.textContent = `${title} • ${image.point_id}`;
  }

  const statusEl = dialog.querySelector('#review-status');
  if (statusEl) {
    const isAcc = image.accepted || image.review_status === 'ACCEPTED';
    const stClass = isAcc ? 'status-complete' : 'status-pending';
    const stLabel = labels[image.review_status];
    statusEl.innerHTML = `<span class="status-pill ${stClass}">${stLabel}</span>`;
  }

  const metaEl = dialog.querySelector('#review-meta');
  if (metaEl) {
    const h = Math.round(image.azimuth_heading ?? image.heading ?? 0) % 360;
    const hLabel = (typeof cardinalMap !== 'undefined' && cardinalMap[h]) ? cardinalMap[h] : `زاویه ${fa(h)}°`;
    metaEl.innerHTML = `
      <div style="display: flex; flex-wrap: wrap; gap: 10px; align-items: center; justify-content: space-between; font-size: 11px; background: rgba(255,255,255,0.03); padding: 8px 12px; border-radius: 8px; border: 1px solid var(--border);">
        <div style="display: flex; flex-wrap: wrap; gap: 8px; align-items: center;">
          <span>📍 <strong style="color: var(--teal);">${esc(image.point_id)}</strong> ${image.street_name ? `(${esc(image.street_name)})` : ''}</span>
          <span style="opacity: 0.3;">|</span>
          <span>🧭 <strong>${esc(hLabel)}</strong></span>
          <span style="opacity: 0.3;">|</span>
          <span>📐 <strong>${fa(image.width)} × ${fa(image.height)}</strong></span>
          <span style="opacity: 0.3;">|</span>
          <span>🕒 <strong>برداشت ${formatImageDate(image.captured_at)}</strong></span>
        </div>
        ${safeLink(image.source_url, 'مشاهده منشأ تصویر')}
      </div>
      <div class="review-provenance">
        <span>${esc(sourceNames[image.source] || image.source)} · ${esc(image.attribution)}</span>
        <span>${esc(image.license_note)}</span>
        <span>${image.camera_location_source === 'sample_point'
          ? 'مختصات ثبت‌شده مربوط به نقطهٔ نمونه است. مختصات دقیق دوربین در دسترس نبود.'
          : `فاصلهٔ دوربین از نقطه ${fa(image.coordinate_offset_meters)} متر`}</span>
        <span>${(image.quality_warnings || []).map(esc).join(' · ')}</span>
      </div>
    `;
  }

  $('#review-dialog').showModal();
}

async function loadValidation() {
  const stationId = state.stationId;
  if (!stationId) return;
  const experiment = $('#experiment').value;
  const data = await api(`/api/stations/${encodeURIComponent(stationId)}/validation${experiment ? '?experiment_id='+encodeURIComponent(experiment) : ''}`);
  if (stationId !== state.stationId || experiment !== $('#experiment').value) return;
  state.result = data;
  state.spatialResult = null;
  $('#spatial-results').replaceChildren();
  const select = $('#experiment');
  select.replaceChildren(new Option('انتخاب آزمایش مدل', ''));
  for (const id of data.experiments) {
    select.add(new Option(`${data.experiment_models[id] || 'مدل'} · ${id.slice(0, 10)}`, id));
  }
  select.value = data.experiment_id || '';
  select.disabled = data.experiments.length === 0;
  for (const option of $('#spatial-prompt').options) {
    option.disabled = !!option.value && !data.prompt_levels.includes(option.value);
  }
  renderValidation();
}

function renderPointTextBundle() {
  const form = $('#point-text-export-form');
  const former = new Set();
  if (form.dataset.stationId === state.stationId) {
    for (const row of form.querySelectorAll('[data-bundle-point]')) {
      if (row.querySelector('input[type=checkbox]').checked) former.add(row.dataset.bundlePoint);
    }
  }
  form.dataset.stationId = state.stationId;
  const counts = new Map();
  for (const image of state.images) {
    if (image.review_status === 'ACCEPTED' && image.review?.rights_confirmed === true) {
      counts.set(image.point_id, (counts.get(image.point_id) || 0) + 1);
    }
  }
  $('#point-text-points').innerHTML = state.points.filter(point => counts.has(point.point_id)).map(point => {
    return `<div class="point-text-row" data-bundle-point="${esc(point.point_id)}">
      <label><input type="checkbox" ${former.has(point.point_id) ? 'checked' : ''}>
        <span><bdi>${esc(point.point_id)}</bdi> · ${fa(counts.get(point.point_id))} نمای تأییدشده</span>
      </label>
    </div>`;
  }).join('') || '<p class="hint">پس از تأیید عکس در گردآوری، نقطهٔ آن در این فهرست دیده می‌شود.</p>';
  updatePointTextSelection();
}

function updatePointTextSelection() {
  const form = $('#point-text-export-form');
  const eligible = form.querySelectorAll('input[type=checkbox]').length;
  const count = form.querySelectorAll('input[type=checkbox]:checked').length;
  $('#select-all-point-text').disabled = !eligible || count === eligible;
  $('#download-point-text').disabled = !count || form.dataset.downloading === 'true';
  $('#point-text-bundle-status').textContent = `${fa(count)} از ${fa(eligible)} نقطهٔ قابل بسته‌بندی انتخاب شده`;
}

$('#select-all-point-text').addEventListener('click', () => {
  for (const checkbox of $('#point-text-points').querySelectorAll('input[type=checkbox]')) checkbox.checked = true;
  updatePointTextSelection();
});
$('#point-text-export-form').addEventListener('change', updatePointTextSelection);
$('#point-text-export-form').addEventListener('submit', async event => {
  event.preventDefault();
  const form = event.currentTarget;
  const stationId = state.stationId;
  const points = Object.fromEntries([...form.querySelectorAll('[data-bundle-point]')]
    .filter(row => row.querySelector('input[type=checkbox]').checked)
    .map(row => [row.dataset.bundlePoint, '']));
  if (!Object.keys(points).length || form.dataset.downloading === 'true') return;
  form.dataset.downloading = 'true';
  updatePointTextSelection();
  try {
    const response = await fetch(`/api/stations/${encodeURIComponent(stationId)}/point-text-bundle`, {
      method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({points})
    });
    if (!response.ok) {
      const failure = await response.json();
      throw new Error(typeof failure.detail === 'string' ? failure.detail : 'ساخت بستهٔ تصاویر ممکن نشد.');
    }
    const url = URL.createObjectURL(await response.blob());
    const link = document.createElement('a');
    link.href = url;
    link.download = `${stationId}-point-text.zip`;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  } catch (error) {
    notice(error.message, true);
  } finally {
    delete form.dataset.downloading;
    updatePointTextSelection();
  }
});

function pointTextPhoto(imageId, direction, view, image) {
  const label = direction ? `نمای ${direction}` : imageId;
  const verified = image?.file_url && (!view?.sha256 || view.sha256 === image.stored_sha256);
  return `<figure class="point-result-photo" title="${esc(imageId)}">
    ${verified ? `<a href="${esc(image.file_url)}" target="_blank" rel="noopener">
      <img src="${esc(image.file_url)}" alt="${esc(label)}" loading="lazy">
    </a>` : ''}
    <span class="point-result-photo-unavailable" ${verified ? 'hidden' : ''}>تصویر در دسترس نیست</span>
    <figcaption><bdi>${esc(label)}</bdi></figcaption>
  </figure>`;
}

function renderPointTextResult() {
  const report = state.pointTextReport;
  const selector = $('#point-text-result-point');
  const status = $('#point-text-load-status');
  const output = $('#point-text-result-output');
  if (!report) {
    selector.hidden = true;
    selector.replaceChildren();
    status.textContent = 'فایل point-text-results.json را انتخاب کنید.';
    output.replaceChildren();
    return;
  }

  const partial = report.partial_points || {};
  const ids = [...new Set([...Object.keys(report.points), ...Object.keys(partial), ...Object.keys(report.errors)])]
    .sort((a, b) => a.localeCompare(b, 'en', {numeric: true}));
  const previous = selector.value;
  selector.replaceChildren(...ids.map(id => new Option(
    Object.hasOwn(report.errors, id) ? `${id} · خطا` : Object.hasOwn(partial, id) ? `${id} · ناتمام` : id, id)));
  if (ids.includes(previous)) selector.value = previous;
  selector.hidden = !ids.length;
  const done = Object.keys(report.points).length;
  const failed = Object.keys(report.errors).length;
  const incomplete = ids.length - done - failed;
  const total = Number.isSafeInteger(report.bundle_point_count) && report.bundle_point_count >= ids.length
    ? report.bundle_point_count : null;
  const pending = total === null ? '' : ` · ${fa(total - ids.length)} نقطهٔ پردازش‌نشده از ${fa(total)} نقطهٔ بسته`;
  status.textContent = `${fa(done)} نقطهٔ کامل · ${fa(failed)} نقطهٔ دارای خطا${incomplete ? ` · ${fa(incomplete)} نقطهٔ ناتمام` : ''}${pending}`;
  if (!ids.length) {
    output.textContent = 'در این فایل هنوز نتیجه یا خطایی برای هیچ نقطه ثبت نشده است.';
    return;
  }

  const id = selector.value;
  const point = Object.hasOwn(report.points, id) ? report.points[id] : Object.hasOwn(partial, id) ? partial[id] : null;
  const error = Object.hasOwn(report.errors, id) ? report.errors[id] : null;
  const level = Object.hasOwn(promptNames, error?.prompt_level) ? promptNames[error.prompt_level] : '';
  const errorMessages = new Map([
    ['The model did not return complete text in Persian script.', 'پاسخ مدل از بررسی زبان فارسی عبور نکرد.'],
    ['The model response was cut off.', 'پاسخ مدل پیش از کامل شدن به سقف تولید رسید.'],
    ['The model must cite a view or explain the limits of what is visible.', 'مدل عکس شاهد یا محدودیت مشاهده را ثبت نکرده است.'],
  ]);
  const errorDetail = error?.kind === 'ollama_request'
    ? 'ارتباط با Ollama یا اجرای درخواست مدل دچار خطا شد. برای ادامه وضعیت مدل را در کولب بررسی کنید.'
    : errorMessages.get(error?.detail) || error?.detail;
  const model = typeof report.run?.model?.name === 'string' ? report.run.model.name : '';
  const views = new Map((point?.views || []).map(view => [view.image_id, view]));
  const images = new Map(state.images.filter(image => image.point_id === id).map(image => [image.image_id, image]));
  const headingLabel = heading => heading == null ? '' : cardinalMap[heading] ?? fa(heading) + '°';
  const imageDirection = imageId => headingLabel(views.get(imageId)?.azimuth_heading ?? images.get(imageId)?.azimuth_heading);
  const photo = imageId => pointTextPhoto(imageId, imageDirection(imageId), views.get(imageId), images.get(imageId));
  const withViewDirections = value => value.replace(/\bV([1-9]\d*)\b/gi,
    (ref, index) => headingLabel(point?.views?.[Number(index) - 1]?.azimuth_heading) || ref);
  output.innerHTML = `
    <div class="point-result-meta">
      <strong><bdi>${esc(id)}</bdi></strong>
      ${model ? `<span>مدل <bdi>${esc(model)}</bdi></span>` : ''}
    </div>
    ${error ? `<div class="point-result-error">
      <strong>${level ? `خطا در پرامپت ${level}` : 'خطای پردازش نقطه'}</strong>
      <p dir="auto">${esc(errorDetail)}</p>
      ${error.kind === 'ollama_request' ? `<details><summary>جزئیات فنی</summary><p dir="auto">${esc(error.detail)}</p></details>` : ''}
      ${error.raw_response ? `<details><summary>پاسخ خام مدل</summary><pre dir="auto">${esc(error.raw_response)}</pre></details>`
        : '<p>متن خام پاسخ در این فایل ذخیره نشده است.</p>'}
    </div>` : ''}
    ${views.size ? `<details class="point-result-inputs">
      <summary>همهٔ نماهای ورودی این نقطه (${fa(views.size)})</summary>
      <div class="point-result-evidence">${[...views.keys()].map(photo).join('')}</div>
    </details>` : ''}
    ${point ? `<div class="point-result-grid">
      ${Object.entries(promptNames).map(([key, label]) => {
        const record = point.texts[key];
        if (!record) return `<article class="point-result-card"><h3>پرامپت ${label}</h3>
          <p>خروجی این سطح هنوز ذخیره نشده است.</p></article>`;
        const evidence = [...new Set(record.evidence_image_ids || [])].map(photo).join('');
        const suggestions = record.recommendations && [
          ['physical', 'کالبدی'], ['visual', 'بصری'],
        ].map(([category, name]) => {
          const item = record.recommendations[category][0];
          const criterion = item && Object.hasOwn(state.rubrics || {}, item.criterion) ? state.rubrics[item.criterion].name_fa : '';
          const direction = item && imageDirection(item.evidence_image_id);
          return `<div><dt>${name}${criterion ? ` · ${esc(criterion)}` : ''}</dt>
            <dd dir="auto">${item ? esc(withViewDirections(item.text_fa)) : 'شاهد کافی برای پیشنهاد ثبت نشده است.'}
            ${direction ? `<small>نمای شاهد ${esc(direction)}</small>` : ''}</dd></div>`;
        }).join('');
        return `<article class="point-result-card">
          <h3>پرامپت ${label}</h3>
          <p dir="auto">${esc(withViewDirections(record.description_fa))}</p>
          ${record.unjudgeable_fa ? `<p><strong>محدودیت مشاهده</strong><br><span dir="auto">${esc(withViewDirections(record.unjudgeable_fa))}</span></p>` : ''}
          <h4>عکس‌های شاهد</h4>
          ${evidence ? `<div class="point-result-evidence">${evidence}</div>` : '<p>مدل برای این سطح عکس شاهد ثبت نکرده است.</p>'}
          <h4>پیشنهادهای مدل</h4>
          ${suggestions ? `<dl class="point-result-suggestions">${suggestions}</dl>` : '<p>این نسخهٔ خروجی بخش پیشنهادها را ندارد.</p>'}
        </article>`;
      }).join('')}
    </div>` : ''}`;
}

function isPointTextObject(value) {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

function validPointTextEntry(entry) {
  return typeof entry?.description_fa === 'string' &&
    (entry.unjudgeable_fa == null || typeof entry.unjudgeable_fa === 'string') &&
    (entry.evidence_image_ids === undefined || Array.isArray(entry.evidence_image_ids) &&
      entry.evidence_image_ids.every(id => typeof id === 'string')) &&
    (entry.recommendations === undefined || isPointTextObject(entry.recommendations) &&
      ['physical', 'visual'].every(category => {
        const items = entry.recommendations[category];
        return Array.isArray(items) && items.length <= 1 && items.every(item =>
          typeof item?.criterion === 'string' && typeof item.text_fa === 'string' &&
          typeof item.evidence_image_id === 'string' && entry.evidence_image_ids?.includes(item.evidence_image_id));
      }));
}

function validPointTextPoint(point, complete) {
  return isPointTextObject(point?.texts) &&
    (point.target_sidewalk == null || typeof point.target_sidewalk === 'string') &&
    (point.views === undefined || Array.isArray(point.views) && point.views.every(view =>
      typeof view?.image_id === 'string' && (view.azimuth_heading == null || Number.isFinite(view.azimuth_heading)) &&
      (view.sha256 == null || typeof view.sha256 === 'string'))) &&
    Object.keys(promptNames).every(level => (!complete && !Object.hasOwn(point.texts, level)) ||
      validPointTextEntry(point.texts[level]));
}

$('#point-text-result-output').addEventListener('error', event => {
  const image = event.target;
  if (!image.matches('.point-result-photo img')) return;
  image.closest('figure').querySelector('.point-result-photo-unavailable').hidden = false;
  image.closest('a').hidden = true;
}, true);

$('#load-point-text').addEventListener('click', () => $('#point-text-result-file').click());
$('#point-text-result-point').addEventListener('change', renderPointTextResult);
$('#point-text-result-file').addEventListener('change', async event => {
  const input = event.currentTarget;
  const file = input.files[0];
  input.value = '';
  if (!file) return;
  const stationId = state.stationId;
  try {
    let report;
    try {
      report = JSON.parse((await file.text()).replace(/^\uFEFF/, ''));
    } catch (_) {
      throw new Error('این فایل JSON قابل خواندن نیست.');
    }
    if (stationId !== state.stationId) return;
    if (report?.schema_version !== 1 || !isPointTextObject(report.points) || !isPointTextObject(report.errors)) {
      throw new Error('فایل خروجی point-text-results.json را انتخاب کنید.');
    }
    if (report.station_id !== stationId) {
      throw new Error(`این فایل برای ایستگاه ${report.station_id || 'نامشخص'} است.`);
    }
    const complete = Object.values(report.points).every(point => validPointTextPoint(point, true));
    const partial = report.partial_points === undefined || isPointTextObject(report.partial_points) &&
      Object.entries(report.partial_points).every(([id, point]) =>
        !Object.hasOwn(report.points, id) && validPointTextPoint(point, false));
    if (!complete || !partial || !Object.values(report.errors).every(error => typeof error?.detail === 'string' &&
      (error.raw_response == null || typeof error.raw_response === 'string'))) {
      throw new Error('ساختار نتیجه یا خطاهای این فایل معتبر نیست.');
    }
    state.pointTextReport = report;
    $('#point-text-result-point').value = '';
    renderPointTextResult();
  } catch (error) {
    if (stationId === state.stationId) $('#point-text-load-status').textContent = error.message;
  }
});

function renderValidation() {
  const data = state.result;
  if (!data) return;
  const key = $('#indicator').value;
  $('#validation-status').textContent = data.validation_images
    ? `${fa(data.validation_images)} تصویر اعتبارسنجی پذیرفته‌شده. ${data.message}`
    : 'پس از تعیین عکس‌های اعتبارسنجی و ثبت ارزیابی مستقل کارشناسان، مقایسهٔ امتیازها اینجا نمایش داده می‌شود.';
  const rows = Object.entries(data.groups).map(([group,metrics]) => {
    const m = metrics[key];
    return data.prompt_levels.map(level => {
      const values = m[level.toLowerCase()];
      return `<tr><td>${group === 'CITIZEN' ? 'شهروندان' : 'کارشناسان'}</td>
        <td>${promptNames[level]}</td><td>${fa(values.sample_count)}</td>
        <td>${fa(m.model_judgeable_counts[level])} از ${fa(m.complete_run_images)}</td>
        <td>${metricValue(values.mae)}</td><td>${metricValue(values.rmse)}</td>
        <td>${metricValue(values.qwk)}</td><td>${metricValue(m.ordinal_alpha)}</td></tr>`;
    }).join('');
  }).join('');
  $('#group-metrics').innerHTML = rows;
}

async function loadSpatial() {
  const stationId = state.stationId;
  const experiment = $('#experiment').value;
  const prompt = $('#spatial-prompt').value;
  const params = new URLSearchParams({experiment_id: experiment, prompt_type: prompt});
  const result = await api(`/api/stations/${encodeURIComponent(stationId)}/spatial?${params}`);
  if (stationId !== state.stationId || experiment !== $('#experiment').value || prompt !== $('#spatial-prompt').value) return;
  state.spatialResult = result;
  const score = result.station_weighted_quality;
  const moran = result.spatial_autocorrelation;
  const rows = result.segments.map(segment => `<tr>
    <td>${esc(segment.street_name)}</td><td>${fa(segment.valid_images_count)}</td>
    <td>${metricValue(segment.mean_overall_quality)}</td><td>${pill(segment.quality_class)}</td>
  </tr>`).join('');
  $('#spatial-results').innerHTML = `
    <section class="panel">
      <h3>کیفیت قطعات نمونه</h3>
      <p>${result.status === 'OK' ? esc(result.message) : 'داده ناکافی برای انتشار امتیاز مکانی. آزمایش و پرامپت را پس از اعتبارسنجی انتخاب کنید.'}</p>
      <p>امتیاز وزنی ${metricValue(score.station_score)} · پوشش طولی ${fa(Math.round(score.length_coverage_fraction * 100))}٪ · Moran’s I ${metricValue(moran.morans_i)} · p ${metricValue(moran.p_value)} · ${fa(moran.sample_count)} نقطه</p>
      <div class="table-wrap"><table><thead><tr><th>قطعه</th><th>تصاویر</th><th>میانگین</th><th>رده</th></tr></thead>
        <tbody>${rows || '<tr><td colspan="4">داده ناکافی</td></tr>'}</tbody></table></div>
      ${result.status === 'OK' ? '<button id="export-quality-map" class="secondary" type="button">خروجی لایه کیفیت (GeoJSON)</button>' : ''}
    </section>`;
}

function downloadJson(filename, data) {
  const link = document.createElement('a');
  link.href = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], {type: 'application/json'}));
  link.download = filename;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

function initTheme() {
  const saved = localStorage.getItem('didehrah-theme') || 'dark';
  applyTheme(saved);
  const btn = $('#theme-toggle');
  if (btn) {
    btn.addEventListener('click', () => {
      const current = document.documentElement.getAttribute('data-theme') || 'dark';
      const next = current === 'dark' ? 'light' : 'dark';
      applyTheme(next);
      localStorage.setItem('didehrah-theme', next);
    });
  }
}

function applyTheme(theme) {
  document.documentElement.setAttribute('data-theme', theme);
  if (theme === 'dark') {
    document.body.classList.add('dark-theme');
  } else {
    document.body.classList.remove('dark-theme');
  }
  const icon = document.querySelector('.theme-icon');
  const label = document.querySelector('.theme-label');
  if (icon) icon.textContent = theme === 'dark' ? '☀️' : '🌙';
  if (label) label.textContent = theme === 'dark' ? 'حالت روشن' : 'حالت تیره';
}

// Global click event handlers
document.addEventListener('click', async (event) => {
  // Toggle Metro transit layer
  const toggleMetroBtn = event.target.closest('#toggle-metro-layer');
  if (toggleMetroBtn) {
    state.showMetroLayer = !state.showMetroLayer;
    toggleMetroBtn.classList.toggle('active-tool', state.showMetroLayer);
    renderTransitLayer();
    notice(state.showMetroLayer ? 'لایه ایستگاه‌های مترو فعال شد.' : 'لایه ایستگاه‌های مترو پنهان شد.');
    return;
  }

  // Toggle BRT transit layer
  const toggleBrtBtn = event.target.closest('#toggle-brt-layer');
  if (toggleBrtBtn) {
    state.showBrtLayer = !state.showBrtLayer;
    toggleBrtBtn.classList.toggle('active-tool', state.showBrtLayer);
    renderTransitLayer();
    notice(state.showBrtLayer ? 'لایه خطوط و ایستگاه‌های BRT فعال شد.' : 'لایه خطوط و ایستگاه‌های BRT پنهان شد.');
    return;
  }

  // Set station from transit marker or search result
  const setStationFromTransitBtn = event.target.closest('.btn-set-station-from-transit');
  if (setStationFromTransitBtn) {
    const lat = parseFloat(setStationFromTransitBtn.dataset.lat);
    const lon = parseFloat(setStationFromTransitBtn.dataset.lon);
    const name = setStationFromTransitBtn.dataset.name;
    busy(setStationFromTransitBtn, async () => {
      const radius = state.station.buffer_radius_meters || 500;
      await post(`/api/stations/${encodeURIComponent(state.stationId)}/center`, {
        center_lat: lat,
        center_lon: lon,
        radius: radius
      });
      notice(`مرکز ایستگاه مطالعه بر روی «${name}» تنظیم شد.`);
      if (state.searchMarker) state.searchMarker.remove();
      state.map.closePopup();
      await loadStation();
    });
    return;
  }

  // Add point at transit marker or search result
  const addPointAtTransitBtn = event.target.closest('.btn-add-point-at-transit');
  if (addPointAtTransitBtn) {
    const lat = parseFloat(addPointAtTransitBtn.dataset.lat);
    const lon = parseFloat(addPointAtTransitBtn.dataset.lon);
    const name = addPointAtTransitBtn.dataset.name;
    state.map.closePopup();
    await previewPoint(lat, lon, null, `پیرامون ${name}`);
    return;
  }

  if (event.target.closest('#open-upload')) {
    openUpload();
    return;
  }
  const coverage = event.target.closest('[data-coverage-source]');
  if (coverage) {
    openCoverage(coverage.dataset.coverageSource);
    return;
  }
  const checkGoogle = event.target.closest('#check-google');
  if (checkGoogle) {
    busy(checkGoogle, async () => {
      const data = await post(`/api/stations/${encodeURIComponent(state.stationId)}/collect`, {point_ids: [state.selected]});
      notice(data.results[0].outcomes.find(result => result.source === 'GOOGLE_STREETVIEW').reason);
      await loadStation();
    });
    return;
  }
  if (event.target.closest('#preview-existing-point')) {
    const point = state.points.find(point => point.point_id === state.selected);
    if (point) await previewPoint(point.latitude, point.longitude, point.point_id);
    return;
  }
  const fetchGoogle = event.target.closest('#btn-fetch-google-4dirs');
  if (fetchGoogle) {
    const {stationId, selected} = state;
    const key = `${stationId}/${selected}`;
    const path = `/api/stations/${encodeURIComponent(stationId)}/points/${encodeURIComponent(selected)}/capture-google`;
    const showCapture = (message, error = false, pending = false) => {
      state.captureMessages.set(key, {message, error, pending});
      if (state.stationId !== stationId || state.selected !== selected) return;
      const result = $('#point-capture-result');
      result.textContent = message;
      result.dataset.error = error;
      result.hidden = false;
      $('#btn-fetch-google-4dirs').disabled = pending;
    };
    showCapture('در حال دریافت چهار جهت از گوگل…', false, true);
    try {
      const data = await post(path, {cardinal_directions: true});
      const failures = data.failed.map(item => `${cardinalMap[item.heading] || fa(item.heading) + '°'} — ${item.reason}`);
      showCapture(failures.length ? `${fa(data.images.length)} جهت ثبت شده است. ${failures.join(' ')}`
        : 'تصاویر هر چهار جهت در فهرست این نقطه ثبت شده‌اند.', !!failures.length);
      if (state.stationId === stationId) await loadStation();
    } catch (error) {
      showCapture(error.message, true);
    }
    return;
  }

    // Copy coordinates
  const copyBtn = event.target.closest('[data-copy-coords]');
  if (copyBtn) {
    navigator.clipboard.writeText(copyBtn.dataset.copyCoords);
    copyBtn.classList.add('copied');
    const label = copyBtn.querySelector('.copy-label');
    if (label) {
      const orig = label.dataset.origText || label.textContent;
      label.dataset.origText = orig;
      label.textContent = 'کپی شد ✓';
      setTimeout(() => {
        copyBtn.classList.remove('copied');
        label.textContent = orig;
      }, 2000);
    }
  }

  // Delete point
  const delBtn = event.target.closest('[data-delete-point]');
  if (delBtn) {
    const pid = delBtn.dataset.deletePoint;
    if (confirm(`آیا از حذف نقطه ${pid} اطمینان دارید؟`)) {
      busy(delBtn, async () => {
        await api(`/api/stations/${encodeURIComponent(state.stationId)}/custom-points/${encodeURIComponent(pid)}`, {method: 'DELETE'});
        notice('نقطه با موفقیت حذف شد.');
        state.selected = null;
        await loadStation();
      });
    }
    return;
  }

  // Save point details edit
  const savePointBtn = event.target.closest('#btn-save-point-details');
  if (savePointBtn && state.selected) {
    busy(savePointBtn, async () => {
      const streetName = $('#edit-street-name')?.value;
      const lat = parseFloat($('#edit-lat')?.value);
      const lon = parseFloat($('#edit-lon')?.value);
      await put(`/api/stations/${encodeURIComponent(state.stationId)}/custom-points/${encodeURIComponent(state.selected)}`, {
        latitude: lat,
        longitude: lon,
        street_name: streetName
      });
      notice('مشخصات نقطه با موفقیت به‌روزرسانی شد.');
      await loadStation();
      selectPoint(state.selected);
    });
    return;
  }

  // Toggle center placement
  const setCenterBtn = event.target.closest('#toggle-set-center');
  if (setCenterBtn) {
    state.setCenterMode = !state.setCenterMode;
    state.addPointMode = false;
    $('#toggle-add-point')?.classList.remove('active-tool');
    setCenterBtn.classList.toggle('active-tool', state.setCenterMode);
    const banner = $('#map-mode-banner');
    if (banner) {
      banner.hidden = !state.setCenterMode;
      banner.innerHTML = '<span>🎯</span> <span><b>حالت تنظیم مرکز و بافر فعال است:</b> روی هر نقطه از نقشه کلیک کنید تا مرکز ایستگاه و بافر به آنجا منتقل شود.</span>';
    }
    $('#map')?.classList.toggle('crosshair-cursor', state.setCenterMode);
    notice(state.setCenterMode ? 'روی نقشه کلیک کنید تا مرکز ایستگاه تنظیم شود.' : 'حالت تنظیم مرکز غیرفعال شد.');
    return;
  }

  // Finish add button in banner
  const finishAddBtn = event.target.closest('#btn-finish-add');
  if (finishAddBtn) {
    state.addPointMode = false;
    updateAddPointUi();
    notice('حالت افزودن نقطه به پایان رسید.');
    return;
  }

  // Toggle add point
  const toggleBtn = event.target.closest('#toggle-add-point');
  if (toggleBtn) {
    state.addPointMode = !state.addPointMode;
    state.setCenterMode = false;
    $('#toggle-set-center')?.classList.remove('active-tool');
    updateAddPointUi();
    notice(state.addPointMode ? 'روی پیاده‌رو کلیک کنید تا نمای گوگل بررسی شود.' : 'حالت افزودن نقطه به پایان رسید.');
    return;
  }

  // Clear all points
  const clearBtn = event.target.closest('#btn-clear-points');
  if (clearBtn) {
    if (confirm('آیا از پاکسازی تمام نقاط نمونه این ایستگاه اطمینان دارید؟')) {
      busy(clearBtn, async () => {
        await api(`/api/stations/${encodeURIComponent(state.stationId)}/custom-points`, {method: 'DELETE'});
        notice('تمام نقاط این ایستگاه پاکسازی شدند.');
        state.selected = null;
        $('#point-inspector').innerHTML = '<div class="empty-state"><h2>نقاط پاکسازی شدند</h2><p>از دکمه «📍 افزودن نقطه با کلیک» برای ثبت نقاط جدید استفاده کنید.</p></div>';
        await loadStation();
      });
    }
    return;
  }

  // Open add station modal
  const openAddStationBtn = event.target.closest('#btn-add-station');
  if (openAddStationBtn) {
    $('#station-dialog')?.showModal();
    return;
  }



  const pagination = event.target.closest('[data-page]');
  if (pagination) {
    state.pointPage += Number(pagination.dataset.page);
    renderPoints();
  }

  const tab = event.target.closest('[data-tab]');
  if (tab) switchTab(tab.dataset.tab);

  const point = event.target.closest('[data-point]');
  if (point) selectPoint(point.dataset.point);

  const mapPoint = event.target.closest('[data-map-point]');
  if (mapPoint) selectPoint(mapPoint.dataset.mapPoint);

  if (event.target.closest('.close-dialog')) event.target.closest('dialog').close();

  const review = event.target.closest('[data-review]');
  if (review) openReview(review.dataset.review, !!review.closest('#image-grid'));

  if (event.target.closest('#export-quality-map') && state.spatialResult?.status === 'OK') {
    const features = state.spatialResult.segments.map(({geometry, ...properties}) => ({
      type: 'Feature',
      geometry: {type: 'LineString', coordinates: geometry.vertices.map(([lat, lon]) => [lon, lat])},
      properties
    }));
    downloadJson(state.stationId + '-quality.geojson', {type: 'FeatureCollection', features});
  }
});

window.addEventListener('paste', (e) => {
  const items = (e.clipboardData || e.originalEvent?.clipboardData)?.items;
  if (!items) return;
  for (let i = 0; i < items.length; i++) {
    if (items[i].type && items[i].type.indexOf('image') !== -1) {
      const file = items[i].getAsFile();
      if (!file) continue;

      const uploadDialog = $('#upload-dialog');
      if (uploadDialog && uploadDialog.open) {
        const dt = new DataTransfer();
        dt.items.add(file);
        const fileInput = document.querySelector('#upload-form input[type="file"]');
        if (fileInput) {
          fileInput.files = dt.files;
          notice(`تصویر در فرم قرار گرفت (${(file.size / 1024).toFixed(0)} کیلوبایت)`);
        }
        break;
      }


    }
  }
});

// Station creation form submit
$('#station-form')?.addEventListener('submit', async (e) => {
  e.preventDefault();
  const form = e.target;
  const button = form.querySelector('button[type=submit]');
  button.disabled = true;
  form.querySelector('.form-error').textContent = '';

  try {
    const data = Object.fromEntries(new FormData(form));
    const created = await post('/api/stations', {
      station_id: data.station_id.trim().toUpperCase(),
      station_name_fa: data.station_name_fa.trim(),
      center_lat: parseFloat(data.center_lat),
      center_lon: parseFloat(data.center_lon),
      buffer_radius_meters: parseFloat(data.buffer_radius_meters) || 500,
      point_prefix: data.point_prefix ? data.point_prefix.trim().toUpperCase() : undefined
    });

    notice(`ایستگاه جدید «${created.station.station_name_fa}» با موفقیت ایجاد شد.`);
    form.closest('dialog').close();

    // Reload stations list and select new station
    const stationsData = await api('/api/stations');
    state.stations = stationsData.stations;
    $('#station').innerHTML = state.stations.map(s => `<option value="${esc(s.station_id)}">${esc(s.station_name_fa)}</option>`).join('');
    state.stationId = created.station.station_id;
    $('#station').value = state.stationId;
    state.selected = null;
    await loadStation();
  } catch (err) {
    form.querySelector('.form-error').textContent = err.message;
  } finally {
    button.disabled = false;
  }
});

// Fixed Refresh Button with spinning animation
$('#refresh')?.addEventListener('click', async () => {
  const btn = $('#refresh');
  btn.disabled = true;
  btn.classList.add('spinning');
  try {
    await loadStation();
    notice('اطلاعات با موفقیت به‌روزرسانی شد.');
  } catch (err) {
    notice(err.message, true);
  } finally {
    btn.disabled = false;
    btn.classList.remove('spinning');
  }
});

$('#station')?.addEventListener('change', async e => {
  state.stationId = e.target.value;
  state.selected = null;
  state.pointPage = 1;
  $('#experiment').value = '';
  $('#spatial-prompt').value = '';
  $('#spatial-results').replaceChildren();
  state.spatialResult = null;
  state.result = null;
  state.pointTextReport = null;
  renderPointTextResult();
  state.setCenterMode = false;
  state.addPointMode = false;
  $('#point-inspector').innerHTML = '<div class="empty-state">نقطه‌ای را از روی نقشه انتخاب کنید.</div>';
  try {
    await loadStation();
    if (state.map && state.station) {
      state.map.setView([state.station.center_lat, state.station.center_lon], state.station.pilot ? 17 : 16);
    }
    if (!$('#results').hidden) await loadValidation();
  } catch(error) {
    notice(error.message, true);
  }
});

$('#search')?.addEventListener('input', () => { state.pointPage = 1; renderPoints(); });
$('#point-preview-dialog').addEventListener('cancel', event => {
  if (state.pointDraft?.saving) event.preventDefault();
});
$('#save-previewed-point').addEventListener('click', () => savePointDraft(true));
$('#save-unverified-point').addEventListener('click', () => savePointDraft(false));
$('#status-filter')?.addEventListener('change', () => { state.pointPage = 1; renderPoints(); });
$('#indicator').addEventListener('change', renderValidation);
$('#experiment').addEventListener('change', e => busy(e.target, loadValidation));
$('#load-results').addEventListener('click', e => busy(e.target, loadValidation));
$('#spatial-button').addEventListener('click', e => busy(e.target, loadSpatial));
$('#spatial-prompt').addEventListener('change', () => {
  $('#spatial-results').replaceChildren();
  state.spatialResult = null;
});
$('#export-results').addEventListener('click', async e => {
  const stationId = state.stationId;
  const spatial = state.spatialResult;
  if (!stationId) return;
  await busy(e.target, async () => {
    const modelRuns = await api('/api/evaluations/list?evaluator_type=MLLM&station_id=' + encodeURIComponent(stationId));
    if (stationId !== state.stationId) return;
    downloadJson(stationId + '-research.json', {station_id: stationId, validation: state.result, spatial, model_runs: modelRuns.evaluations});
  });
});

$('#upload-form')?.addEventListener('submit', e => {
  e.preventDefault();
  submitDialog(e.target, async () => {
    const r = await api('/api/images/upload', {method:'POST', body:new FormData(e.target)});
    notice(r.duplicate ? 'تصویر قبلاً ثبت شده است.' : 'تصویر با موفقیت ثبت شد.');
  });
});

$('#coverage-form')?.addEventListener('submit', e => {
  e.preventDefault();
  submitDialog(e.target, async () => {
    await post(`/api/stations/${encodeURIComponent(state.stationId)}/coverage-review`, {
      ...Object.fromEntries(new FormData(e.target))
    });
    notice('وضعیت پوشش با موفقیت ثبت شد.');
  });
});

$('#btn-quick-delete')?.addEventListener('click', async () => {
  if (!state.reviewId) return;
  if (!confirm('آیا از حذف کامل این تصویر اطمینان دارید؟ این عمل غیرقابل بازگشت است.')) return;
  const btn = $('#btn-quick-delete');
  btn.disabled = true;
  try {
    await api(`/api/images/${encodeURIComponent(state.reviewId)}`, { method: 'DELETE' });
    $('#review-dialog').close();
    notice('تصویر با موفقیت حذف شد.');
    await loadStation();
    if (state.selected) selectPoint(state.selected);
  } catch (err) {
    notice(`خطا در حذف تصویر: ${err.message}`, true);
  } finally {
    btn.disabled = false;
  }
});

$('#review-form')?.addEventListener('submit', e => {
  e.preventDefault();
  submitDialog(e.target, async () => {
    const data = Object.fromEntries(new FormData(e.target));
    ['sidewalk_visible','location_verified','privacy_checked','rights_confirmed'].forEach(k => data[k] = e.target.elements[k].checked);
    await post(`/api/images/${encodeURIComponent(state.reviewId)}/review`, data);
    notice('بازبینی تصویر ثبت شد.');
  });
});

async function submitDialog(form, action) {
  const button = form.querySelector('button[type=submit]');
  button.disabled = true;
  form.querySelector('.form-error').textContent = '';
  try {
    await action();
    form.closest('dialog').close();
    await loadStation();
  } catch(error) {
    form.querySelector('.form-error').textContent = error.message;
  } finally {
    button.disabled = false;
  }
}

(async function init() {
  initTheme();
  try {
    const [stationsData, settings, rubrics] = await Promise.all([
      api('/api/stations'),
      api('/api/settings/status'),
      api('/api/rubrics')
    ]);
    state.settings = settings;
    state.rubrics = rubrics;
    for (const [key, index] of Object.entries(rubrics)) {
      $('#indicator').add(new Option(index.name_fa, key));
    }
    $('#rubric-list').innerHTML = Object.values(rubrics).map(index => `
      <details class="panel"><summary>${esc(index.name_fa)}</summary>
        <ol>${Object.values(index.rubric).map(level => `<li>${esc(level)}</li>`).join('')}</ol>
      </details>
    `).join('');
    state.stations = stationsData.stations;

    if (state.stations.length > 0) {
      $('#station').innerHTML = state.stations.map(s => `<option value="${esc(s.station_id)}">${esc(s.station_name_fa)}</option>`).join('');
      state.stationId = state.stations[0].station_id;
      await loadTransitStations();
      await loadStation();
      if (state.station.primary_study && state.points.length === 1) selectPoint(state.points[0].point_id);
      loadMapLibrary();
    } else {
      $('#station').innerHTML = '<option value="">هیچ ایستگاهی وجود ندارد - ایستگاه جدید اضافه کنید</option>';
      $('#station-description').textContent = 'لطفاً با کلیک روی «➕ ایستگاه جدید»، اولین ایستگاه خود را تعریف کنید.';
      notice('هیچ ایستگاهی یافت نشد. لطفاً با کلیک روی «➕ ایستگاه جدید» یک ایستگاه تعریف کنید.');
    }
  } catch(error) {
    notice(error.message, true);
  }
})();
