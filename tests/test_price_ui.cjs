const { test } = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const source = fs.readFileSync('frontend/app.js', 'utf8');
function screen() {
  const elements = new Map();
  function $(id) {
    if (!elements.has(id)) elements.set(id, {replaceChildren() {}});
    return elements.get(id);
  }
  const ctx = { $, state: {}, esc: String, money: String, number: String };
  vm.runInNewContext(source.slice(source.indexOf('function renderComparison'), source.indexOf('async function loadQuality')), ctx);
  vm.runInNewContext(source.slice(source.indexOf('let chartData;'), source.indexOf('const catalog =')), ctx);
  return {ctx, $};
}
test('empty, estimated, and failed comparison displays', () => {
  const {ctx, $} = screen();
  const data = {asking:{sample_count:0}, transactions:{sample_count:0}, mapping:{status:'UNMAPPED'},
    status:'NO_LINK_EVIDENCE'};
  ctx.renderComparison(data);
  assert.match($('comparison').innerHTML, /연결 근거 없음/);
  assert.match($('comparison').innerHTML, /계약일 자료 없음/);
  ctx.renderComparison({...data, status:'ESTIMATED', estimate_reasons:['SMALL_SAMPLE'],
    transaction_refresh:{failed_months:1,latest_success_at:null}, transaction_points:[{date:'2026-11-30'}]});
  assert.match($('price-summary').innerHTML, /표본 3건 미만/);
  assert.match($('comparison').innerHTML, /최근 계약일 2026-11-30/);
  assert.match($('comparison').innerHTML, /중복/);
  assert.match($('comparison').innerHTML, /최근 갱신 실패 1개월/);
  ctx.clearAnalysis('API 요청 실패 (503)');
  assert.equal($('price-summary').hidden, true);
  assert.match($('chart').textContent, /503/);
});
