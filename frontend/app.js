const $ = id => document.getElementById(id);
const navigation = [...document.querySelectorAll('nav a')];
let qualityRequested = false;
function showView() {
  const current = navigation.find(link => link.hash === location.hash) || navigation[0];
  if (current.hash === '#quality-view' && !qualityRequested) {
    qualityRequested = true;
    queueMicrotask(loadQuality);
  }
  for (const link of navigation) {
    $(link.hash.slice(1)).hidden = link !== current;
    if (link === current) link.setAttribute('aria-current', 'page');
    else link.removeAttribute('aria-current');
  }
}
window.addEventListener('hashchange', showView);
showView();
const target = new URLSearchParams(location.search);
const official = target.get('basis') !== 'kcr' &&
  (target.has('official_complex') || !target.has('complex'));
const catalogPath = official ? '/official-complexes' : '/complexes';
const complexId = complex => complex?.[official ? 'official_id' : 'kcr_apt_idx'];
const complexPath = complex => `${official ? catalogPath : '/complexes/kcr'}/${encodeURIComponent(complexId(complex))}`;
const areaId = area => official ? area.exclusive_area_m2 : area.source_area_id;
const areaParams = area => {
  const params = new URLSearchParams();
  if (area) params.set('area_m2', area.exclusive_area_m2);
  if (!official) params.set('source_area_id', area.source_area_id);
  return params;
};
const displayAddress = complex => complex.address || complex.road_address;
const state = {region: '', complex: null, areas: [], range: null, days: 365, request: 0, dayRequest: 0};
const number = value => Number(value).toLocaleString('ko-KR');
const money = value => value == null ? '—' : `${number(value)}원`;
const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
async function api(path) {
  const start = performance.now();
  const response = await fetch('/api/v2' + path);
  const data = await response.json().catch(() => null);
  const elapsed = Math.round(performance.now() - start);
  if (elapsed >= 1000) console.info(`[제주 부동산] API ${path.split('?')[0]}: ${elapsed}ms`);
  if (!response.ok) { const error = new Error('API 요청 실패 (' + response.status + ')'); error.status = response.status; error.detail = data?.detail; throw error; }
  return data;
}
let chartData;
function clearAnalysis(message) {
  chartData = null;
  $('chart').className = 'chart empty'; $('chart').textContent = message;
  $('coverage-summary').textContent = '';
  $('asking-date-control').hidden = true;
  $('asking-date').replaceChildren();
  $('day-detail').textContent = '그래프의 점이나 호가 수집일을 선택하세요.';
  $('comparison-detail').hidden = $('price-summary').hidden = $('detail-panel').hidden = true;
}
const catalog = [];
let housingGroup = 'apartment';
let groupItems = [];
const housingTypes = {apartment: ['1'], lowrise: ['2', '3']};
const duplicateLabels = new Set();
const catalogLabel = item => JSON.stringify([item.name, displayAddress(item)]);
let askingAvailability;
const availabilityPath = official ? catalogPath + '/asking-availability' : '/asking-availability';
function periodAvailability() {
  return state.range ? state.range.availability : askingAvailability;
}
$('all-period').hidden = !official;
document.querySelectorAll('#period [data-days]').forEach(button => {
  const active = (button.dataset.days === 'all' ? null : Number(button.dataset.days)) === state.days;
  button.classList.toggle('active', active);
  button.setAttribute('aria-pressed', String(active));
});
function hasAskingData(complex, key) {
  const areas = periodAvailability()?.[complexId(complex)] || {};
  const limit = state.days ?? Infinity;
  return key === undefined
    ? Object.values(areas).some(age => age < limit)
    : areas[key] < limit;
}
const noRegion = '지역 정보 없음';
function clearComplex(message) {
  state.complex = null;
  state.areas = [];
  ++state.request;
  $('selection').hidden = true;
  $('area').replaceChildren();
  clearAnalysis(message);
}
function complexRegion(item) {
  return displayAddress(item)?.match(/(?:^|\s)[가-힣]+시\s+([^\s]+[읍면동])(?:\s|$)/)?.[1] || noRegion;
}
$('region').onchange = () => {
  state.region = $('region').value;
  $('query').value = '';
  if (state.complex && state.region && complexRegion(state.complex) !== state.region) {
    clearComplex('단지와 면적형을 선택하세요.');
  }
  renderCatalog();
};
$('housing-types').hidden = !official;
for (const button of $('housing-types').children) {
  button.onclick = () => {
    if (housingGroup === button.dataset.group) return;
    housingGroup = button.dataset.group;
    clearComplex('목록에서 단지를 선택하세요.');
    updateHousingGroup();
    renderCatalog();
  };
}
$('query').oninput = renderCatalog;
$('catalog-retry').onclick = loadCatalog;
$('basis-official').hidden = official;
$('basis-kcr').hidden = !official;
$('catalog-basis').textContent = official ? '한국부동산원 공적 단지' : '제주교차로 단지';
$('area-label').textContent = official ? '전용면적' : '원천 면적형';
$('quality-policy').textContent = official
  ? '공적 단지에 연결된 매매 광고의 호가를 집계합니다. 전용면적은 수집 당시의 광고 상세 또는 검증된 단지 면적형에서 확인합니다. 같은 날짜에 두 수집본이 있으면 V2 정상 수집본을 사용합니다.'
  : '중복 검증을 통과한 완료 수집일의 매물 중 출처와 원천 면적형이 확인되며, 원천에서 파싱한 양수 매매 호가가 있는 관측을 포함합니다.';
async function loadCatalog() {
  $('catalog-retry').hidden = true;
  $('region-message').textContent = '단지 목록을 불러오는 중…';
  const items = [];
  const pageSize = official ? 500 : 100;
  const availabilityRequest = api(availabilityPath).catch(() => null);
  try {
    for (let offset = 0; ; offset += pageSize) {
      const page = await api(`${catalogPath}?limit=${pageSize}&offset=${offset}`);
      if (offset && page.items.some(item => complexId(item) === complexId(items[0]))) {
        throw new Error('단지 목록을 끝까지 불러올 수 없습니다. 로컬 API 업데이트를 확인하세요.');
      }
      items.push(...page.items);
      if (page.items.length < pageSize) break;
    }
    const uniqueItems = new Map(items.map(item => [complexId(item), item]));
    catalog.splice(0, catalog.length, ...uniqueItems.values());
    const requested = target.get(official ? 'official_complex' : 'complex');
    const linked = requested && catalog.find(item => String(complexId(item)) === requested);
    if (official && linked) housingGroup = housingTypes.lowrise.includes(linked.housing_type) ? 'lowrise' : 'apartment';
    updateHousingGroup();
    renderCatalog();
    const availability = await availabilityRequest;
    if (!availability?.asking_area_age_days) throw new Error('호가 데이터 상태를 확인할 수 없습니다. 다시 불러오세요.');
    askingAvailability = availability.asking_area_age_days;
    renderCatalog();
    const complex = requested ? (groupItems.includes(linked) && (!state.region || complexRegion(linked) === state.region) && linked) :
      official && !state.complex && !state.region && !$('query').value && groupItems.find(item => hasAskingData(item));
    if (complex && hasAskingData(complex)) {
      await selectComplex(complex, target.get('area'));
      renderCatalog();
    } else if (requested && complex && !state.complex && periodAvailability()) {
      clearAnalysis('이 단지는 선택한 기간에 호가가 없습니다. 다른 단지를 선택하세요.');
    }
    if (official) {
      $('last-day').textContent = `마지막 정상 수집일 ${availability.latest_complete_list_day || '없음'}`;
      $('quality').textContent = `공적 단지 ${number(catalog.length)}개 · 검증 호가가 있는 단지 ${number(Object.keys(askingAvailability).length)}개`;
    } else {
      $('quality').textContent = `교차로 단지 ${number(catalog.length)}개`;
    }
  } catch (error) {
    $('region-message').textContent = error.message;
    $('catalog-retry').hidden = false;
    $('last-day').textContent = '마지막 정상 수집일 확인 실패';
    $('quality').textContent = '품질 요약을 불러오지 못했습니다.';
  }
}
function updateHousingGroup() {
  groupItems = official ? catalog.filter(item => housingTypes[housingGroup].includes(item.housing_type)) : catalog;
  for (const button of $('housing-types').children) {
    button.setAttribute('aria-pressed', String(button.dataset.group === housingGroup));
  }
  const seenLabels = new Set();
  duplicateLabels.clear();
  const counts = new Map();
  for (const item of groupItems) {
    const label = catalogLabel(item);
    if (seenLabels.has(label)) duplicateLabels.add(label);
    seenLabels.add(label);
    const region = complexRegion(item);
    counts.set(region, (counts.get(region) || 0) + 1);
  }
  const regions = [...counts].sort(([a], [b]) => a.localeCompare(b, 'ko'));
  $('region').innerHTML = `<option value="">전체 지역 · ${number(groupItems.length)}개</option>` + regions.map(([region, count]) =>
    `<option value="${esc(region)}">${esc(region)} · ${number(count)}개</option>`
  ).join('');
  if (!counts.has(state.region)) state.region = '';
  $('region').value = state.region;
  $('region').disabled = $('query').disabled = !groupItems.length;
}
function setCatalogOpen(open) {
  $('catalog-body').hidden = !open;
  $('catalog-toggle').setAttribute('aria-expanded', String(open));
  $('catalog-toggle').textContent = open ? '접기' : '단지 변경';
}
$('catalog-toggle').onclick = () => setCatalogOpen($('catalog-body').hidden);
$('available-only').onchange = renderCatalog;
function renderCatalog() {
  const query = $('query').value.trim().toLowerCase();
  const matches = groupItems.filter(item => (!state.region || complexRegion(item) === state.region) &&
    (!query || [item.name, item.address, item.road_address, ...(item.aliases || [])]
      .some(value => value?.toLowerCase().includes(query))));
  const period = state.range ? '지정 기간' : state.days ? `최근 ${state.days}일` : '전체 기간';
  $('available-only').disabled = !periodAvailability();
  const available = matches.filter(item => hasAskingData(item));
  const items = $('available-only').checked && periodAvailability() ? available : matches;
  const availabilityLabel = periodAvailability()
    ? `${period} 호가 있음 ${number(available.length)}개`
    : state.range?.error ? '호가 확인 실패 · 날짜 지정에서 다시 적용하세요.'
    : '호가 데이터 확인 중';
  $('region-message').textContent = `${state.region || '전체 지역'} · 단지 ${number(matches.length)}개${availabilityLabel ? ` · ${availabilityLabel}` : ''}`;
  $('results').innerHTML = items.map((item, i) => {
    const identifier = duplicateLabels.has(catalogLabel(item)) ? ` · 단지 ID ${esc(complexId(item))}` : '';
    const areaCount = official ? '' : ` · 면적형 ${item.verified_area_type_count}개`;
    const available = hasAskingData(item);
    const availability = available ? '' : periodAvailability() ? ' · 기간 내 호가 없음' : ' · 호가 미확인';
    return `<button type="button" class="result" ${available ? '' : 'disabled'} aria-pressed="${available && complexId(item) === complexId(state.complex)}" data-index="${i}"><strong>${esc(item.name || '이름 없음')}</strong><span>${esc(displayAddress(item) || '주소 없음')}${identifier}${areaCount}${availability}</span></button>`;
  }).join('') || '조건에 맞는 단지가 없습니다.';
  $('results').scrollTop = 0;
  $('results').querySelectorAll('button:enabled').forEach(button => button.onclick = () => {
    $('results').querySelector('[aria-pressed="true"]')?.setAttribute('aria-pressed', 'false');
    button.setAttribute('aria-pressed', 'true');
    selectComplex(items[button.dataset.index]);
    if (matchMedia('(max-width: 720px)').matches) {
      setCatalogOpen(false);
      $('catalog-toggle').focus();
    }
  });
}
loadCatalog();
async function selectComplex(complex, requestedArea = null) {
  if (!hasAskingData(complex)) return;
  state.complex = complex; state.areas = []; ++state.request;
  $('selection').hidden = false; $('complex-name').textContent = complex.name || '이름 없음'; $('complex-address').textContent = displayAddress(complex) || '주소 없음';
  $('area').innerHTML = ''; $('area').disabled = true; $('area-message').textContent = '면적형을 불러오는 중…'; clearAnalysis('면적형을 선택하세요.');
  try {
    const range = state.range;
    const query = official && range ? `?as_of=${range.end}` : '';
    const data = await api(`${complexPath(complex)}/areas${query}`);
    if (state.complex !== complex || state.range !== range) return;
    state.areas = data.items;
    renderAreaOptions();
    const index = state.areas.findIndex(area => String(areaId(area)) === requestedArea);
    if (index >= 0 && (official || hasAskingData(complex, requestedArea))) $('area').value = String(index);
    if (official || index >= 0) loadAnalysis();
  } catch (error) { if (state.complex === complex) $('area-message').textContent = error.message; }
}
function renderAreaOptions() {
  const select = $('area');
  const previous = select.value;
  select.innerHTML = (official ? '<option value="all">전체 면적</option>' : '<option value="">면적형 선택</option>') + state.areas.map((area, i) => {
    const available = official || hasAskingData(state.complex, areaId(area));
    const label = official ? `전용 ${esc(area.exclusive_area_m2)}㎡` :
      `${esc(area.name || '면적형')} · 전용 ${esc(area.exclusive_area_m2)}㎡ · ID ${esc(area.source_area_id)}`;
    return `<option value="${i}" ${available ? '' : 'disabled'}>${label}${available ? '' : ' · 기간 내 호가 없음'}</option>`;
  }).join('');
  const selected = [...select.options].find(option => option.value === previous && !option.disabled);
  if (selected) select.value = previous;
  select.disabled = official ? !state.areas.length : !state.areas.some(area => hasAskingData(state.complex, areaId(area)));
  $('area-message').textContent = select.disabled ? '조회 가능한 면적 기록이 없습니다.' : '';
}
$('area').onchange = loadAnalysis;
function setRangeEditor(open) {
  $('date-range').hidden = !open;
  $('custom-period').setAttribute('aria-expanded', String(open));
}
async function applyPeriod(button, range = null) {
  state.range = range;
  state.days = range || button.dataset.days === 'all' ? null : Number(button.dataset.days);
  setRangeEditor(Boolean(range));
  document.querySelectorAll('#period button').forEach(b => {
    b.classList.toggle('active', b === button);
    b.setAttribute('aria-pressed', String(b === button));
  });
  if (range) {
    ++state.request;
    $('selection').hidden = true;
    clearAnalysis('지정 기간의 호가를 확인하는 중…');
    renderCatalog();
    const params = new URLSearchParams({start_date: range.start, as_of: range.end});
    try {
      const data = await api(`${availabilityPath}?${params}`);
      if (state.range !== range) return;
      range.availability = data.asking_area_age_days;
    } catch (error) {
      if (state.range !== range) return;
      range.error = true;
      clearComplex(error.message);
      renderCatalog();
      return;
    }
  }
  if (state.complex && !hasAskingData(state.complex)) {
    clearComplex('선택한 단지는 이 기간에 호가가 없습니다. 다른 단지를 선택하세요.');
    renderCatalog();
    return;
  }
  $('selection').hidden = !state.complex;
  renderCatalog();
  if (official && state.complex) {
    const selected = state.areas[Number($('area').value)];
    return selectComplex(state.complex, selected ? String(areaId(selected)) : null);
  }
  if (state.complex && state.areas.length) renderAreaOptions();
  loadAnalysis();
}
document.querySelectorAll('#period [data-days]').forEach(button => {
  button.onclick = () => applyPeriod(button);
});
$('custom-period').onclick = () => {
  const open = $('date-range').hidden;
  setRangeEditor(open);
  if (open) $('range-start').focus();
};
$('range-start').oninput = () => { $('range-end').min = $('range-start').value; };
$('date-range').onsubmit = event => {
  event.preventDefault();
  const start = $('range-start').value, end = $('range-end').value;
  $('range-end').min = start;
  if ($('date-range').reportValidity()) applyPeriod($('custom-period'), {start, end});
};
async function loadAnalysis() {
  const request = ++state.request;
  if (state.complex && !hasAskingData(state.complex)) return;
  if ($('area').value === '') {
    clearAnalysis(state.complex ? '면적형을 선택하세요.' : '단지와 면적형을 선택하세요.');
    return;
  }
  const area = state.areas[Number($('area').value)], complex = state.complex;
  const params = areaParams(area);
  clearAnalysis('분석 데이터를 불러오는 중…');
  try {
    const base = complexPath(complex);
    const {days, range} = state;
    const allHistory = days === null && !range;
    if (range) {
      params.set('start_date', range.start);
      params.set('as_of', range.end);
    } else if (allHistory) {
      params.set('all_history', 'true');
    }
    const comparisonParams = new URLSearchParams(params);
    if (days !== null) comparisonParams.set('window_days', days);
    const comparison = await api(`${base}/comparison?${comparisonParams}`);
    if (request !== state.request) return;
    if (days !== null) params.set('days', days);
    if (comparison.reference_date) params.set('as_of', comparison.reference_date);
    if (official && !range) params.set('mode', 'latest');
    const daily = await api(`${base}/asking-days?${params}`);
    if (request !== state.request) return;
    renderDays(daily.days, comparison.transaction_points ?? [], allHistory, range);
    renderComparison(comparison);
  } catch (error) {
    if (request !== state.request) return;
    if (error.status === 409 && error.detail?.reason === 'AMBIGUOUS_AREA_TYPE') {
      const ids = error.detail.source_area_ids || [];
      $('area').value = ''; $('area-message').textContent = `같은 면적에 여러 원천 면적형이 있습니다. ID ${ids.join(', ')} 중 선택하세요.`; clearAnalysis('원천 면적형을 다시 선택하세요.');
    } else clearAnalysis(error.message);
  }
}
let chartWidth;
new ResizeObserver(([entry]) => {
  const width = Math.floor(entry.contentRect.width);
  if (width !== chartWidth) {
    chartWidth = width;
    if (chartData) renderDays(...chartData);
  }
}).observe($('chart'));
// 계약일과 호가 관측일은 각각의 날짜를 사용한다. 결측일을 가격 0으로 채우지 않는다.
function chartDate(value) {
  const date = String(value ?? '').slice(0, 10);
  return /^\d{4}-\d{2}-\d{2}$/.test(date) ? date : null;
}
function validChartPrice(value) {
  return value != null && value !== '' && Number.isFinite(Number(value)) && Number(value) > 0;
}
function renderDays(days, transactions, allHistory, range) {
  chartData = [days, transactions, allHistory, range];
  const datedDays = days.filter(day => chartDate(day.date));
  const trades = transactions
    .filter(trade => chartDate(trade.date) && validChartPrice(trade.amount_krw))
    .map(trade => ({...trade, chart_date: chartDate(trade.date)}))
    .sort((a, b) => a.chart_date.localeCompare(b.chart_date));
  const start = range ? range.start : allHistory
    ? [trades[0]?.chart_date, datedDays[0]?.date].filter(Boolean).sort()[0]
    : datedDays[0]?.date;
  const end = range?.end ?? datedDays.at(-1)?.date ?? trades.at(-1)?.chart_date;
  if (!start || !end) {
    $('chart').className = 'chart empty';
    $('chart').textContent = '표시할 날짜 자료가 없습니다.';
    $('coverage-summary').textContent = '';
    return;
  }
  const askingDays = datedDays.filter(day => validChartPrice(day.median_krw));
  const picker = $('asking-date');
  const selected = picker.value;
  picker.innerHTML = '<option value="">날짜 선택</option>' + [...askingDays].reverse().map(day => {
    const source = day.source === 'V1_ARCHIVE' ? ' · V1 보존분' : '';
    return `<option value="${esc(day.date)}">${esc(day.date)} · ${number(day.sample_size)}건${source}</option>`;
  }).join('');
  if (askingDays.some(day => day.date === selected)) picker.value = selected;
  $('asking-date-control').hidden = !askingDays.length;
  picker.onchange = () => {
    const day = askingDays.find(item => item.date === picker.value);
    if (day) {
      markAskingDay(picker.value);
      showDay(day);
    } else {
      ++state.dayRequest;
      markAskingDay('');
      $('day-detail').textContent = '호가 수집일을 선택하세요.';
    }
  };
  const visibleTrades = trades.filter(trade => trade.chart_date >= start && trade.chart_date <= end);
  const values = [...askingDays.map(day => Number(day.median_krw)),
    ...visibleTrades.map(trade => Number(trade.amount_krw))];
  const collected = datedDays.filter(day => day.observed).length;
  const tradeCount = visibleTrades.reduce((sum, trade) => sum + (Number(trade.sample_count) || 1), 0);
  const totalDays = Math.round((Date.parse(end) - Date.parse(start)) / 86400000) + 1;
  const coverage = `호가 ${askingDays.length}일 · 실거래 ${number(tradeCount)}건`;
  $('coverage-summary').textContent = allHistory ? `전체 기록 · ${coverage}` :
    `${range ? start + ' ~ ' + end + ' · ' : ''}조회 ${totalDays}일 · ${coverage} · 수집 완료·포함 0건 ${collected - askingDays.length}일 · 수집 없음 ${totalDays - collected}일`;

  if (!values.length) {
    $('chart').className = 'chart empty';
    $('chart').textContent = '선택한 기간에 표시할 호가·실거래 가격이 없습니다.';
    return;
  }

  const min = Math.min(...values), max = Math.max(...values);
  const pad = Math.max((max - min) * .15, max * .02, 1);
  const low = min - pad, high = max + pad;
  const width = Math.max(160, $('chart').clientWidth);
  const left = 62, right = width - 15;
  // UTC 기준으로 일수 차이를 계산해 호가 수집 누락일과 실거래 계약일을 같은 시간축에 배치한다.
  const dateMs = date => Date.parse(`${date}T00:00:00Z`);
  const startMs = dateMs(start), duration = Math.max(dateMs(end) - startMs, 1);
  const x = date => start === end ? (left + right) / 2 : left + (dateMs(date) - startMs) / duration * (right - left);
  const top = 40, bottom = 190;
  const y = value => bottom - (Number(value) - low) / (high - low) * (bottom - top);

  // 호가 선은 관측일이 연속된 구간만 연결한다.
  let askingPaths = '', segment = [];
  const flush = () => {
    if (segment.length > 1) askingPaths += `<polyline points="${segment.join(' ')}" fill="none" stroke="#1c8065" stroke-width="3"/>`;
    segment = [];
  };
  datedDays.forEach((day, index) => {
    if (index && dateMs(day.date) - dateMs(datedDays[index - 1].date) > 86400000) flush();
    if (!validChartPrice(day.median_krw)) flush();
    else if (day.source === 'V1_ARCHIVE') flush();
    else segment.push(`${x(chartDate(day.date))},${y(day.median_krw)}`);
  });
  flush();
  const askingDots = datedDays.map((day, i) => !validChartPrice(day.median_krw) ? '' :
    `<circle class="day-point" data-index="${i}" data-date="${esc(day.date)}" tabindex="0" role="button" aria-label="${esc(day.date)} 호가 중앙값 ${money(day.median_krw)}, ${number(day.sample_size)}건" cx="${x(chartDate(day.date))}" cy="${y(day.median_krw)}" r="4.5" fill="#1c8065"/>`).join('');

  // 실거래는 호가 수집 여부와 관계없이 계약일에 각각 표시한다. 점을 선으로 이어 시세가 연속된 듯 보이지 않게 한다.
  const tradeDots = visibleTrades.map((trade, i) => {
    const cx = x(trade.chart_date), cy = y(trade.amount_krw);
    const label = `${trade.chart_date} 실거래 ${money(trade.amount_krw)} · ${number(trade.sample_count ?? 1)}건`;
    return `<path class="transaction-point" data-index="${i}" fill="#dc7047" stroke="#fff" stroke-width="1.5" tabindex="0" role="button" aria-label="${esc(label)}" d="M ${cx} ${cy-7} l 7 7 -7 7 -7 -7 Z"/>`;
  }).join('');
  const maxSamples = Math.max(1, ...datedDays.map(day => Number(day.sample_size) || 0));
  const barWidth = Math.min(12, Math.max(1, (right - left) / totalDays));
  const samples = datedDays.map(day => {
    if (!day.observed) return '';
    const cx = x(chartDate(day.date));
    const count = Number(day.sample_size) || 0;
    const height = count / maxSamples * 26;
    return count
      ? `<rect class="sample-bar" x="${cx - barWidth / 2}" y="${233 - height}" width="${barWidth}" height="${height}"><title>${esc(day.date)} · ${count}건</title></rect>`
      : `<circle cx="${cx}" cy="231" r="2" fill="none" stroke="#59756b"><title>${esc(day.date)} · 0건</title></circle>`;
  }).join('');
  const notice = !visibleTrades.length
    ? '<p class="muted chart-notice">이 기간에 연결된 실거래 자료가 없습니다.</p>'
    : '';
  const axisPrice = amount => `${(amount / 100000000).toLocaleString('ko-KR', {maximumFractionDigits: 2})}억`;
  const dateLabels = start === end
    ? `<text x="${x(start)}" y="255" text-anchor="middle">${esc(start)}</text>`
    : `<text x="6" y="255">${esc(start)}</text><text x="${right}" y="255" text-anchor="end">${esc(end)}</text>`;
  $('detail-panel').hidden = false;
  $('chart').className = 'chart';
  $('chart').innerHTML = `<div class="chart-plot"><svg viewBox="0 0 ${width} 265" preserveAspectRatio="none"
      role="group" aria-label="날짜별 호가 중앙값과 계약일별 실거래가">
      <line x1="${left}" y1="190" x2="${right}" y2="190" stroke="#cbdcd4"/>
      <g fill="#617770" font-size="12">
        <text x="5" y="42">${axisPrice(high)}</text><text x="5" y="190">${axisPrice(low)}</text>
        <text x="5" y="229">표본 수</text>${dateLabels}
      </g>${askingPaths}${askingDots}${tradeDots}${samples}</svg></div>${notice}`;
  attachChartInspection($('chart').querySelector('.chart-plot'), {left, right, top, bottom, low, high}, point => {
    if (point.classList.contains('day-point')) {
      const day = datedDays[point.dataset.index];
      return {kind: '호가 중앙값', price: money(day.median_krw),
        detail: `수집일 ${day.date} · 표본 ${number(day.sample_size)}건`};
    }
    const trade = visibleTrades[point.dataset.index];
    return {kind: '실거래가', price: money(trade.amount_krw),
      detail: `계약일 ${trade.chart_date} · 거래 ${number(trade.sample_count ?? 1)}건`};
  });
  $('chart').querySelectorAll('.transaction-point').forEach(point => {
    point.onclick = () => {
      ++state.dayRequest;
      picker.value = '';
      markAskingDay('');
      $('day-detail').textContent = point.getAttribute('aria-label');
    };
    point.onkeydown = event => {
      if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); point.onclick(); }
    };
  });
  $('chart').querySelectorAll('.day-point').forEach(point => {
    point.onclick = () => {
      const day = datedDays[Number(point.dataset.index)];
      picker.value = day.date;
      markAskingDay(day.date);
      return showDay(day);
    };
    point.onkeydown = event => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); point.onclick(); } };
  });
  markAskingDay(picker.value);
}

function markAskingDay(date) {
  $('chart').querySelectorAll('.day-point').forEach(point => {
    const selected = point.dataset.date === date;
    point.classList.toggle('is-selected', selected);
    point.setAttribute('aria-pressed', String(selected));
  });
}

async function showDay(day) {
  const request = state.request, area = state.areas[Number($('area').value)];
  const params = areaParams(area);
  params.set('day', day.date);
  if (official && state.range) params.set('as_of', state.range.end);
  const detail = $('day-detail');
  const selection = ++state.dayRequest;
  detail.textContent = `${day.date} 매물을 불러오는 중…`;
  try {
    const data = await api(`${complexPath(state.complex)}/asking-listings?${params}`);
    if (request !== state.request || selection !== state.dayRequest) return;
    const prices = data.items.map(item => Number(item.price_amount_krw));
    const range = prices.length ? `${money(Math.min(...prices))} ~ ${money(Math.max(...prices))}` : '—';
    detail.innerHTML = `
      <div class="day-tools"><strong>${esc(day.date)} · ${number(data.sample_size)}건</strong>
        <label>정렬 <select id="listing-sort"><option value="asc">낮은 호가순</option><option value="desc">높은 호가순</option></select></label></div>
      <p>중앙값 ${money(day.median_krw)} · 범위 ${range}</p>
      <p class="muted">${day.source === 'V1_ARCHIVE' ? 'V1 보존 원문에서 매매가 확인된 매물입니다.' : '수집 시점에 관측한 매매 호가입니다.'}</p>
      <div id="listing-results" class="listing-results"></div>`;
    const renderListings = () => {
      const direction = $('listing-sort').value === 'desc' ? -1 : 1;
      const sorted = [...data.items].sort((a, b) => direction * (a.price_amount_krw - b.price_amount_krw));
      $('listing-results').innerHTML = sorted.map(item => `
        <div class="listing"><span>매물번호 ${esc(item.source_offer_id)}
          ${day.source === 'V1_ARCHIVE' ? '' : `<button class="ad-toggle" data-offer="${esc(item.source_offer_id)}" aria-expanded="false">광고 이력</button>`}</span>
          <strong>${money(item.price_amount_krw)}</strong><span>전용 ${number(item.exclusive_area_m2)}㎡${item.area_basis === 'DETAIL_EXCLUSIVE' ? ' · 상세 확인' : item.area_basis === 'KCR_AREA_TYPE' ? ' · 단지 면적형' : ''}</span>
          ${item.mapping_note ? '<span>' + esc(item.mapping_note) + '</span>' : ''}</div>
      `).join('') || '통계에 포함된 매물이 없습니다.';
    };
    $('listing-results').onclick = event => {
      const button = event.target.closest('.ad-toggle');
      if (button) showHistory(button, day.date);
    };
    $('listing-sort').onchange = renderListings;
    renderListings();
  } catch (error) { if (request === state.request && selection === state.dayRequest) detail.textContent = error.message; }
}
function renderComparison(data) {
  $('price-summary').hidden = $('comparison-detail').hidden = false;
  const mapping = data.mapping;
  const descriptions = {
    CONFIRMED: '국토부 단지번호 확정 연결',
    ADDRESS_NAME_MATCH: '법정동·지번·단지명 일치',
    CONFLICT: '지역 또는 실거래 단지번호가 충돌해 연결 보류',
    UNMAPPED: '실거래 연결 근거 없음',
    GRAPH_LINKED: '그래프 기반 실거래 연결'
  };
  const description = descriptions[mapping.status] || '실거래 단지 연결 검증 필요';
  const keys = (mapping.source_keys ?? (mapping.status === 'GRAPH_LINKED' ? mapping.graph_source_keys : mapping.confirmed_source_keys)) || [];
  const identifiers = keys.map(key => [key.region_code, key.apt_seq].filter(Boolean).map(esc).join(' / '));
  const counts = mapping.total_transaction_count == null ? '' :
    `<p>전체 유효 거래 ${number(mapping.total_transaction_count)}건 · 선택 조건 ${number(mapping.selected_transaction_count)}건</p>`;
  const empty = {AREA_UNMATCHED: '기간 내 거래와 선택한 전용면적이 대응하지 않습니다.',
    INCOMPLETE_COLLECTION: '일부 월의 수집이 불완전해 거래 건수가 잠정치입니다.',
    NO_LINK_EVIDENCE: '연결된 실거래 단지가 없습니다.', NO_VALID_TRANSACTIONS: '확정 단지번호에 유효 거래가 없습니다.',
    NO_TRANSACTIONS_IN_SELECTION: '선택한 기간·면적에 거래가 없습니다.'}[mapping.empty_reason];
  const buildings = (mapping.reported_buildings || []).map(esc).join(', ');
  const sources = (buildings ? `<p>거래 원문에 기재된 동 ${buildings}</p>` : '') + (identifiers.length ? `<p>실거래 ID ${identifiers.join(', ')}</p>` : '') + counts +
    (empty ? `<p>${empty}</p>` : '');
  const status = {
    NO_CONFIRMED_MOLIT_MAPPING: '연결된 국토부 실거래 없음',
    NO_LINK_EVIDENCE: '비교할 실거래 단지를 찾지 못했습니다.',
    NO_TRANSACTIONS_IN_SELECTION: empty || '선택 조건에 실거래가 없습니다.',
    MAPPING_CONFLICT: '단지 연결 충돌',
    INCOMPLETE_COLLECTION: '거래 자료 수집 불완전',
    COMPARABLE: '가격 비교 가능',
    NO_COMPLETE_LIST_RUN_ON_DATE: '기준일 수집 자료 없음',
    NO_VERIFIED_ASKING: '검증된 호가 없음',
    INSUFFICIENT_ASKING_SAMPLES: '호가 3건 미만',
    INSUFFICIENT_TRANSACTION_SAMPLES: '실거래 3건 미만',
    GRAPH_SCOPE_REVIEW_REQUIRED: '거래 범위 재검토 필요'
  }[data.status] || data.status;
  const period = state.range ? `${state.range.start} ~ ${state.range.end}` : data.transaction_window_days ? `최근 ${data.transaction_window_days}일` : '전체 기간';
  const tolerance = data.area_tolerance_m2 ? `<p>전용면적 허용 범위 ±${esc(data.area_tolerance_m2)}㎡</p>` : '';
  const reasons = {ADDRESS_NAME_MATCH: '주소·단지명 일치', ALL_AREAS: '전체 면적 혼합', SMALL_SAMPLE: '표본 3건 미만'};
  const estimated = data.status === 'ESTIMATED';
  const gap = data.gap_percent == null ? '—' :
    Number(data.gap_percent).toLocaleString('ko-KR', {maximumFractionDigits: 1, signDisplay: 'exceptZero'}) + '%';
  const metrics = [
    ['호가 중앙값', money(data.asking.median_krw), `기준일 ${data.reference_date || '없음'} · ${number(data.asking.sample_count)}건`],
    ['실거래 중앙값', money(data.transactions.median_krw), `${period} · ${number(data.transactions.sample_count)}건`],
    [estimated ? '호가 괴리율 (참고)' : '호가 괴리율', gap,
      estimated ? data.estimate_reasons.map(reason => reasons[reason]).join(' · ') : status]
  ];
  $('price-summary').innerHTML = metrics.map(([label, value, note]) =>
    `<div><span>${esc(label)}</span><strong>${esc(value)}</strong><small>${esc(note)}</small></div>`
  ).join('');
  const latestContract = (data.transaction_points || []).reduce((day, point) =>
    point.date > day ? point.date : day, '');
  const freshness = latestContract ? '최근 계약일 ' + esc(latestContract) : '선택 기간의 계약일 자료 없음';
  const refresh = data.transaction_refresh;
  const updated = refresh?.latest_success_at ? new Intl.DateTimeFormat('ko-KR', {
    dateStyle: 'medium', timeStyle: 'short', timeZone: 'Asia/Seoul'
  }).format(new Date(refresh.latest_success_at)) + ' KST' : '기록 없음';
  const refreshNote = refresh ? `<p>선택 기간 지역 자료의 마지막 갱신 ${esc(updated)} · 최근 갱신 실패 ${number(refresh.failed_months)}개월</p>` : '';
  $('comparison').innerHTML = `<strong>${description}</strong>${sources}${tolerance}${refreshNote}<p>${freshness}</p><p>호가 표본은 광고 수이며 같은 세대의 광고가 중복될 수 있습니다.</p>`;

}
async function loadQuality() {
  const panel = $('quality-stats');
  try {
    const q = await api('/data-quality');
    if (!official) $('last-day').textContent = `마지막 정상 수집일 ${q.latest_complete_list_day || '없음'}`;
    const included = q.asking_decisions.INCLUDED || 0;
    const ratio = q.asking_observation_count
      ? (100 * included / q.asking_observation_count).toFixed(1) + '%' : '—';
    panel.innerHTML = `<div class="metrics">
      <div><span>정상 수집일</span><strong>${number(q.observed_days)}일</strong><small>검증 면적형 ${number(q.verified_source_area_types)}개</small></div>
      <div><span>호가 통계 포함률</span><strong>${ratio}</strong><small>전체 ${number(q.asking_observation_count)}건 중 ${number(included)}건</small></div>
      <div><span>실거래 · 취소 제외</span><strong>${number(q.uncancelled_current_transactions)}건</strong><small>확정 원천 키 ${number(q.confirmed_molit_source_keys)}개</small></div>
    </div>
    <p class="muted">호가 제외 사유 중 출처 미확인 ${number(q.asking_decisions.SOURCE_UNVERIFIED || 0)}건 · 면적형 미검증 ${number(q.asking_decisions.AREA_UNVERIFIED || 0)}건</p>
    <details><summary>수집일별 호가 통계</summary>
      <div class="table-wrap"><table><thead><tr><th>수집일</th><th>관측</th><th>포함</th><th>제외</th></tr></thead>
      <tbody>${[...q.asking_days].reverse().map(d => `<tr><td>${esc(d.date)}</td><td>${number(d.observation_count)}</td><td>${number(d.included)}</td><td>${number(d.observation_count - d.included)}</td></tr>`).join('')}</tbody></table></div>
    </details>`;
  } catch (error) {
    if (!official) $('last-day').textContent = '마지막 정상 수집일 확인 실패';
    panel.textContent = error.message;
    const retry = document.createElement('button');
    retry.textContent = '다시 불러오기';
    retry.onclick = loadQuality;
    panel.append(retry);
  }
}

const molit = {sources: [], request: 0};
function resetMolitSelect(id, label) {
  $(id).innerHTML = `<option value="">${label}</option>`;
  $(id).disabled = true;
}
$('molit-form').onsubmit = async event => {
  event.preventDefault();
  const query = $('molit-query').value.trim();
  if (!query) return;
  const request = ++molit.request;
  resetMolitSelect('molit-source', '단지 선택');
  resetMolitSelect('molit-area', '단지 선택 후 선택');
  $('molit-history').innerHTML = '';
  $('molit-status').textContent = '국토교통부 단지를 검색하는 중…';
  try {
    const data = await api('/molit/complexes?limit=100&query=' + encodeURIComponent(query));
    if (request !== molit.request) return;
    molit.sources = data.items;
    $('molit-source').innerHTML += data.items.map((item, i) =>
      `<option value="${i}">${esc(item.name || '이름 없음')} · ${esc(item.dong || '동 정보 없음')} · ${esc(item.apt_seq)}</option>`
    ).join('');
    $('molit-source').disabled = !data.items.length;
    $('molit-status').textContent = data.items.length === 100
      ? '최대 100개까지 표시합니다. 단지명으로 검색 범위를 좁힐 수 있습니다.'
      : data.items.length ? `검색 결과 ${data.items.length}개` : '검색 결과가 없습니다.';
  } catch (error) {
    if (request === molit.request) $('molit-status').textContent = error.message;
  }
};
function molitPath() {
  const source = molit.sources[Number($('molit-source').value)];
  return `/molit/complexes/${encodeURIComponent(source.region_code)}/${encodeURIComponent(source.apt_seq)}`;
}
$('molit-source').onchange = async () => {
  const request = ++molit.request;
  resetMolitSelect('molit-area', '면적 선택');
  $('molit-history').innerHTML = '';
  $('molit-status').textContent = '단지를 선택하세요.';
  if (!$('molit-source').value) return;
  $('molit-status').textContent = '면적을 불러오는 중…';
  try {
    const data = await api(molitPath() + '/areas');
    if (request !== molit.request) return;
    $('molit-area').innerHTML += data.items.map(item =>
      `<option value="${esc(item.exclusive_area_m2)}">${number(item.exclusive_area_m2)}㎡ · 전체 기록 ${number(item.transaction_count)}건</option>`
    ).join('');
    $('molit-area').disabled = !data.items.length;
    $('molit-status').textContent = data.items.length ? '전용면적을 선택하세요.' : '조회 가능한 매매 면적이 없습니다.';
  } catch (error) {
    if (request === molit.request) $('molit-status').textContent = error.message;
  }
};
$('molit-area').onchange = async () => {
  const request = ++molit.request;
  $('molit-history').innerHTML = '';
  $('molit-status').textContent = '전용면적을 선택하세요.';
  if (!$('molit-area').value) return;
  $('molit-status').textContent = '월별 실거래를 불러오는 중…';
  try {
    const data = await api(molitPath() + '/history?days=1825&area_m2=' + encodeURIComponent($('molit-area').value));
    if (request !== molit.request) return;
    if (!data.sample_count) {
      $('molit-status').textContent = '조회 기간에 해당 면적의 매매 기록이 없습니다.';
      return;
    }
    $('molit-status').textContent = `${data.start_date} ~ ${data.end_date} · 전용 ${number(data.area_m2)}㎡ ±${data.area_tolerance_m2}㎡ · ${number(data.sample_count)}건`;
    const months = [...data.items].reverse();
    const active = months.filter(item => item.sample_count > 0);
    const latest = active[0];
    $('molit-history').innerHTML = `<div class="day-tools">
      <strong>최근 거래월 ${esc(latest.month)} · 중앙값 ${money(latest.median_krw)}</strong>
      <label class="check"><input type="checkbox" id="empty-months"> 거래 없는 달 포함</label></div>
      <div class="table-wrap"><table>
      <thead><tr><th scope="col">계약월</th><th scope="col">실거래 중앙값</th><th scope="col">매매 건수</th></tr></thead>
      <tbody id="month-rows"></tbody></table></div>`;
    const renderMonths = () => {
      const rows = $('empty-months').checked ? months : active;
      $('month-rows').innerHTML = rows.map(item => `<tr><td>${esc(item.month)}</td><td>${money(item.median_krw)}</td><td>${number(item.sample_count)}건</td></tr>`).join('');
    };
    $('empty-months').onchange = renderMonths;
    renderMonths();
  } catch (error) {
    if (request === molit.request) $('molit-status').textContent = error.message;
  }
};

const adLabels = {NEW:'신규', REAPPEARED:'재관측', UNSEEN:'미관측', PRICE_UP:'인상', PRICE_DOWN:'인하', UNCHANGED:'유지'};

function historyChart(rows) {
  const prices = rows.map(row => row.price_krw).filter(Boolean);
  if (!prices.length) return '';
  const min = Math.min(...prices), max = Math.max(...prices);
  const start = Date.parse(rows[0].day), span = Date.parse(rows.at(-1).day) - start || 1;
  const dots = rows.map(row => {
    if (!row.price_krw) return '';
    const x = 10 + 300 * (Date.parse(row.day) - start) / span;
    const y = max === min ? 42 : 74 - 64 * (row.price_krw - min) / (max - min);
    return `<circle cx="${x}" cy="${y}" r="3" fill="currentColor"><title>${esc(row.day)} · ${money(row.price_krw)}</title></circle>`;
  });
  return `<div class="ad-chart"><small>${money(max)}</small>
    <svg viewBox="0 0 320 84" role="img" aria-label="날짜별 관측 호가">${dots.join('')}</svg>
    <small>${money(min)}</small><div>${esc(rows[0].day)} ~ ${esc(rows.at(-1).day)}</div></div>`;
}

async function showHistory(button, day) {
  const listing = button.closest('.listing');
  const existing = listing.querySelector('.ad-history');
  button.setAttribute('aria-expanded', String(!existing));
  if (existing) return existing.remove();
  const panel = document.createElement('section');
  panel.className = 'ad-history';
  panel.textContent = '관측 이력을 불러오는 중…';
  listing.append(panel);
  try {
    const data = await api(`/ads/${encodeURIComponent(button.dataset.offer)}/history?as_of=${day}`);
    const rows = data.timeline, current = rows.at(-1);
    const delta = current.cumulative_krw;
    const change = delta == null ? '비교 불가' :
      `누적 ${delta < 0 ? '인하' : delta > 0 ? '인상' : '유지'} ${money(Math.abs(delta))} (${Math.abs(Number(current.cumulative_pct)).toFixed(2)}%)`;
    const held = rows.some(row => row.conflicts?.length);
    panel.innerHTML = `<strong>최초 관측 ${esc(data.first_day)} · 마지막 관측 ${esc(data.last_day)}</strong>
      <p>최초 관측일은 실제 등록일과 다를 수 있습니다. 미관측은 거래 완료를 뜻하지 않습니다.</p>
      ${held ? '<p>광고 정보 충돌로 구간을 분리했습니다. 변동은 최근 구간 기준입니다.</p>' : ''}
      <p>첫 비교 가능 가격 ${money(current.first_krw)} · 현재 ${money(current.price_krw)} · ${change}</p>
      ${historyChart(rows)}
      <ol>${[...rows].reverse().map(row => `<li>${esc(row.day)} · ${row.conflicts?.length ? '연결 보류 · ' : ''}
        ${row.events.map(key => adLabels[key]).join(' · ') || '관측'} · ${money(row.price_krw)}
        ${row.missed && row.events.includes('REAPPEARED') ? `(${row.missed}회 공백)` : ''}</li>`).join('')}</ol>`;
  } catch (error) {
    panel.textContent = error.status === 404 ? '해당 날짜까지 확인된 정상 관측이 없습니다.' : error.message;
  }
}
