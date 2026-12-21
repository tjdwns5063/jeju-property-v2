const assert = require('node:assert/strict');
const {execFileSync} = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {pathToFileURL} = require('node:url');
const {test} = require('node:test');

test('browser clears estimates on refresh error and distinguishes an unmapped complex', () => {
  const temp = fs.mkdtempSync(path.join(os.tmpdir(), 'jeju-browser-'));
  try {
    const url = pathToFileURL(path.resolve('frontend') + path.sep).href;
    const markup = fs.readFileSync('frontend/index.html','utf8')
      .replace('<head>', `<head><base href="${url}"><script>window.fetch=()=>new Promise(()=>{});</script>`)
      .replace('</body>', `<script>
        (async () => {
          const result = {asking:{sample_count:0}, transactions:{sample_count:0},
            mapping:{status:'UNMAPPED'}, status:'NO_LINK_EVIDENCE'};
          renderComparison(result);
          const empty = $('comparison').textContent.includes('연결 근거 없음');
          renderComparison({...result,status:'ESTIMATED', estimate_reasons:['SMALL_SAMPLE']});
          const small = $('price-summary').textContent.includes('표본 3건 미만');
          state.complex={official_id:'123'};
          askingAvailability={'123':{'84':0}};
          state.areas=[{exclusive_area_m2:'84'}];
          $('area').replaceChildren(new Option('84','0'));
          window.fetch=async()=>new Response('{}',{status:503});
          await loadAnalysis();
          groupItems = [state.complex, {official_id:'456'}];
          $('available-only').click();
          if ($('results').children.length !== 1 || $('results').firstElementChild.disabled) return;
          window.fetch = async () => Response.json({
            asking_decisions:{INCLUDED:3}, asking_observation_count:4,
            asking_days:[{date:'2026-12-20', observation_count:4, included:3}],
            observed_days:1, verified_source_area_types:1, uncancelled_current_transactions:9,
            confirmed_molit_source_keys:1
          });
          await loadQuality();
          if (!$('quality-stats').textContent.includes('75.0%')) return;
          molit.sources = [{region_code:'1', apt_seq:'2'}];
          $('molit-area').replaceChildren(new Option('84','84'));
          window.fetch = async () => Response.json({sample_count:1, items:[
            {month:'2026-10',sample_count:1,median_krw:'100000000'},
            {month:'2026-11',sample_count:0,median_krw:null}
          ]});
          await $('molit-area').onchange();
          if ($('month-rows').rows.length !== 1 || !$('molit-history').textContent.includes('최근 거래월 2026-10')) return;
          $('empty-months').click();
          if ($('month-rows').rows.length !== 2) return;
          if (empty && small && $('chart').textContent.includes('503') && $('price-summary').hidden)
            document.body.setAttribute('data-regression','passed');
        })();
      </script></body>`);
    const file = path.join(temp, 'fixture.html');
    fs.writeFileSync(file,markup);
    const browser = process.env.CHROME_BIN || (process.platform === 'darwin' ?
      '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome' : 'google-chrome');
    const html = execFileSync(browser, ['--headless','--disable-gpu','--disable-background-networking',
      '--allow-file-access-from-files', '--user-data-dir='+path.join(temp,'profile'),
      '--virtual-time-budget=2000','--dump-dom',pathToFileURL(file).href],
      {encoding:'utf8',timeout:30000,stdio:['ignore','pipe','pipe']});
    assert.ok(html.includes('<body data-regression="passed">'));
  } finally {
    fs.rmSync(temp,{recursive:true,force:true});
  }
});
