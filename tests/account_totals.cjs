// Run with node tests/account_totals.cjs. Optional arguments are a normalized
// accounts cache and a JSON array of dashboard daily_by_model records.
const fs = require('node:fs');
const assert = require('node:assert/strict');
const source = fs.readFileSync(__dirname + '/../dashboard.py', 'utf8');
function section(start, end) {
  const a = source.indexOf(start), b = source.indexOf(end, a);
  assert(a >= 0 && b > a);
  return source.slice(a, b);
}
const row = {day:'2026-12-01', input:0, output:0, cache_read:0, cache_creation:0, turns:0};
const local = {...row, model:'deepseek-v4-pro', input:7, cost:1};
const direct = {...row, provider:'deepseek', model:'deepseek (account)', unclassified:20, cost:2};
const routed = {...row, provider:'openrouter', model:'deepseek/deepseek-v4-pro', output:4, cost:0.5};
const calculate = new Function('lastAccounts', 'rawData', 'selectedModels', 'getRangeBounds', `
  const selectedRange = 'all';
  ${section('const PRICING = {', 'function fmt(n)')}
  ${section('function accountChartRows', 'function accountModelNames')}
  ${section('function totalTokens', '  // Hourly aggregation (filtered')}
    return {totals, daily, byModel, filteredDaily};
  }
  ${section('function exportDailyCSV', 'function exportModelCSV')}
  const {totals, daily, byModel, filteredDaily:lastDailyUsage} = applyFilter();
  let csv;
  function downloadCSV(name, header, rows) { csv = rows; }
  exportDailyCSV();
  return {tokens:totalTokens(totals), cost:totals.cost, csv, daily, byModel};
`);
function check(accounts, records, tokens, cost, select, bounds={}) {
  const models = select || [...accounts,...records].map(r => r.model);
  const result = calculate({providers:[{chart_rows:accounts}]},
    {daily_by_model:records,sessions_all:[]}, new Set(models), () => bounds);
  assert.equal(result.tokens,tokens);
  assert.equal(result.csv.reduce((n,r) => n+r[8],0), tokens);
  for (const values of [result.daily,result.byModel,result.csv.map(r=>({cost:r[9]||0}))]) {
    assert(Math.abs(values.reduce((n,r) => n+r.cost,0)-cost)<1e-7);
  }
  assert(Math.abs(result.cost-cost)<1e-7);
  return result.byModel;
}
check([direct,routed],[local],24,2.5);
check([direct,routed],[local],7,1,[local.model]);
check([direct,routed],[local],4,0.5,[routed.model]);
check([direct],[local],0,0,null,{start:'2026-12-02'});
check([{...direct,unclassified:0,cost:0}],[local],7,1);
check([{...direct,unclassified:0,cost:3}],[local],7,3);
const bill = {...direct, unclassified:0, input:20};
check([bill],[{...local,day:'2026-12-02',billing_day:bill.day}],20,2);
check([bill],[{...local,billing_day:'2026-11-30'}],27,3);
assert.equal(local.cost,1);

// Exercise the same model sorting and CSV export as the dashboard.
const exportModels = new Function('lastByModel', 'modelSortCol', 'modelSortDir', `
  ${section('function modelEstCost', 'function renderModelCostTable')}
  ${section('function exportModelCSV', 'function exportSessionsCSV')}
  let csv;
  function downloadCSV(name, header, rows) { csv = {name, header, rows}; }
  exportModelCSV();
  return csv;
`);
const cached = {...row, model:'claude-opus-5-5', input:2, cache_read:2100000000,
  cache_creation:100, output:50, turns:1, cost:1.25};
const next = {...cached, day:'2026-12-02', cache_read:200, cache_creation:10};
const plain = {...row, model:'other', input:500, output:900, turns:1, cost:0};
const models = check([direct], [cached, next, plain], 2100001834, 4.5);
const modelCSV = exportModels(models, 'total_input', 'desc');
assert.equal(modelCSV.name, 'cost_by_model');
assert.deepEqual(modelCSV.header, ['Model', 'Turns', 'Total Input', 'Uncached Input',
  'Cache Read', 'Cache Creation', 'Output', 'Provider Total (Unsplit)', 'Est. Cost']);
const modelTable = section('id="sec-cost-model"', '<tbody id="model-cost-body"');
const headings = [...modelTable.matchAll(/<th\b[^>]*>([^<]+)/g)].map(m => m[1].trim());
assert.deepEqual(headings, modelCSV.header);
assert.deepEqual(modelCSV.rows, [
  [cached.model, 2, 2100000314, 4, 2100000200, 110, 100, 0, '2.5000'],
  [plain.model, 1, 500, 500, 0, 0, 900, 0, '0.0000'],
  [direct.model, 0, '', 0, 0, 0, 0, 20, '2.0000'],
]);
assert.deepEqual(exportModels(models, 'total_input', 'asc').rows.map(r => r[0]),
  [plain.model, cached.model, direct.model]);
assert.equal(exportModels(models, 'input', 'desc').rows[0][0], plain.model);
const filtered = check([direct], [cached, next, plain], 262, 1.25, [cached.model], {start:next.day});
assert.equal(exportModels(filtered, 'total_input', 'desc').rows[0][2], 212);

if (process.argv[2]) {
  const accounts=JSON.parse(fs.readFileSync(process.argv[2])).providers.flatMap(p=>p.chart_rows);
  const records=JSON.parse(fs.readFileSync(process.argv[3]));
  const days=new Set(accounts.filter(r=>r.provider==='deepseek' && r.unclassified).map(r=>r.day));
  const bills=new Set(accounts.filter(r=>r.provider==='deepseek' && r.input+r.output+r.cache_read>0).map(r=>r.day));
  const included=accounts.concat(records.filter(r=>!r.model.includes('deepseek') || (!days.has(r.day) && !bills.has(r.billing_day))));
  const tokens=included.reduce((n,r)=>n+r.input+r.output+r.cache_read+r.cache_creation+(r.unclassified||0),0);
  const cost=included.reduce((n,r)=>n+(r.cost||0),0);
  check(accounts,records,tokens,cost);
  console.log('Verified',included.length,'daily records');
}
