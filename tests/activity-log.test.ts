import test from 'node:test';
import assert from 'node:assert/strict';
import { activityRow, progressDue, actionTracked } from '../src/local/activity.ts';
test('diagnostic schema excludes private text', () => {
  const row=activityRow('download.progress',{jobId:'12345678-1234-1234-1234-123456789abc',stage:'fetching',percent:12.34,loaded:120,url:'https://private.invalid/?token=secret',title:'secret',errorType:'secret'},'1.20.10');
  assert.ok(row); assert.equal(row.percent,12.3); assert.equal(row.stage,'fetching');
  assert.ok(!JSON.stringify(row).includes('secret'));
  assert.equal(activityRow('secret',{},'1.20.10'),undefined);
  assert.equal(actionTracked('list'),false); assert.equal(actionTracked('download'),true);
});
test('progress sampling keeps milestones and phase transitions',()=>{
  assert.equal(progressDue('fixture','fetching',0,1000),true);
  assert.equal(progressDue('fixture','fetching',1,1001),false);
  assert.equal(progressDue('fixture','fetching',10,1002),true);
  assert.equal(progressDue('fixture','fetching',10,6002),true);
  assert.equal(progressDue('fixture','processing',10,6003),true);
});
