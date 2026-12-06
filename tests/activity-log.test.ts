import test from 'node:test';
import assert from 'node:assert/strict';
import { activityRow, progressDue, actionTracked } from '../src/local/activity.ts';
import { describeFailure, readFailureDetails } from '../src/local/download-diagnostic.ts';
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

test('failure diagnostics preserve HTTP status and phase without raw private text', () => {
  const details=describeFailure(new Error('미디어 요청 실패 (403)'), 'manifest-fetch');
  assert.deepEqual(details,{failurePhase:'manifest-fetch',errorCode:'HTTP_ERROR',errorType:'Error',httpStatus:403});
  assert.equal(describeFailure(new Error('미디어 조각 요청 실패 (404)'), 'segment-fetch').httpStatus,404);
  assert.equal(describeFailure(new Error('올바른 HLS 목록이 아닙니다.'), 'manifest-parse').errorCode,'INVALID_MANIFEST');
  assert.equal(describeFailure(new Error('암호화·DRM 스트림은 지원하지 않습니다.'), 'manifest-parse').errorCode,'UNSUPPORTED_ENCRYPTION');
  assert.equal(describeFailure(new TypeError('https://private.invalid/?token=secret'), 'manifest-fetch').errorCode,'NETWORK_ERROR');
  assert.equal(describeFailure(new Error('원본 재생 페이지와 연결이 끊겼습니다. 페이지를 열어 재생한 뒤 다시 시도하세요.'), 'segment-fetch').errorCode,'SOURCE_PAGE_ERROR');
  assert.equal(describeFailure(new Error('재생 페이지의 응답을 기다리는 시간이 초과됐습니다.'), 'manifest-fetch').errorCode,'TIMEOUT');
  assert.equal(readFailureDetails({...details,errorCode:'https://private.invalid'}),undefined);
  const row=activityRow('download.failed',{...details,sourceMode:'page',level:'ERROR',error:'https://private.invalid/?token=secret'},'1.20.13');
  assert.equal(row?.httpStatus,403); assert.equal(row?.failurePhase,'manifest-fetch'); assert.equal(row?.sourceMode,'page');
  assert.ok(!JSON.stringify(row).includes('secret'));
  assert.equal(activityRow('download.failed',{...details,httpStatus:999},'1.20.13')?.httpStatus,undefined);
});
test('action result distinguishes folder setup and queued job identity',()=>{
  const id='12345678-1234-1234-1234-123456789abc';
  assert.equal(activityRow('action.end',{outcome:'setup-required'},'1.20.13')?.outcome,'setup-required');
  assert.equal(activityRow('action.end',{outcome:'queued',resultJobId:id},'1.20.13')?.resultJobId,id);
  assert.equal(activityRow('action.end',{outcome:'queued',resultJobId:'private address'},'1.20.13')?.resultJobId,undefined);
});


test('disk inactivity is diagnosed as timeout without raw message persistence', () => {
  const details=describeFailure(new Error('미디어 조각 응답 대기 시간이 초과되었습니다.'),'segment-fetch');
  assert.equal(details.errorCode,'TIMEOUT');
  assert.equal(details.failurePhase,'segment-fetch');
});
