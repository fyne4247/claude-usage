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
