/** Local bounded diagnostic records; never accepts URLs, titles, paths or raw error messages. */
import type { HistoryItem } from './model.ts';
import { readFailureDetails, type FailureDetails } from './download-diagnostic.ts';
export const ACTIVITY_KEY = 'my_video_app_activity_v1';
export const ACTIVITY_LIMIT = 1000;
const EVENTS = ['app.start','action.begin','action.end','action.failed','download.state','download.progress','download.failed','download.prepare','processing.stage','processing.progress','processing.failed'] as const;
const ACTIONS = ['download','download-url','retry','cancel','rescan','security-keep','security-delete','security-rescan','security-connect','review-chrome','clear-history','upscale','prepare-output-save','confirm-download-folder','open-download-folder-settings','set-antivirus-enabled','show-file'] as const;
const STAGES = ['preparing','downloading','scanning','review','discarded','complete','cancelled','error','queued','fetching','processing','saving','requested','checking','engine','metadata','finished','saved','timeout','worker-error'] as const;
const LEVELS = ['INFO','WARNING','ERROR'] as const;
const KINDS = ['file','hls','dash','youtube'] as const;
const MODES = ['upscale','convert','audio','merge'] as const;
const ERRORS = ['Error','TypeError','RangeError','AbortError','NotAllowedError','NotFoundError','QuotaExceededError','NetworkError','InvalidStateError','SecurityError','TimeoutError','OperationError'] as const;
type Event = typeof EVENTS[number];
type Row = { timestamp:string; version:string; event:Event; level:typeof LEVELS[number]; jobId?:string; action?:string; stage?:string; kind?:string; mode?:string; errorType?:string; percent?:number; loaded?:number; total?:number; durationMs?:number; resultJobId?:string; outcome?:'queued'|'setup-required'|'completed'|'rejected'; sourceMode?:'page'|'extension'; assetCount?:number; inputCount?:number } & Partial<Omit<FailureDetails,'errorType'>>;
const memory: Row[] = [];
const milestones = new Map<string,{stage:string; bucket:number; time:number}>();
let storageFailed = false;
function member<T extends string>(values:readonly T[], value:unknown): value is T {
  return typeof value === 'string' && (values as readonly string[]).includes(value);
}
function number(value:unknown, max=Number.MAX_SAFE_INTEGER): value is number {
  return typeof value === 'number' && Number.isFinite(value) && value >= 0 && value <= max;
}
export function activityRow(event:unknown, fields:unknown, version:unknown, timestamp=new Date().toISOString()): Row | undefined {
  if (!member(EVENTS,event) || !fields || typeof fields !== 'object') return undefined;
  const f = fields as Record<string,unknown>;
  const row:Row = {timestamp,version:typeof version === 'string' && /^\d{1,3}\.\d{1,3}\.\d{1,3}$/.test(version)?version:'unknown',event,level:member(LEVELS,f.level)?f.level:'INFO'};
  if (typeof f.jobId === 'string' && /^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/.test(f.jobId)) row.jobId=f.jobId;
  if (typeof f.resultJobId === 'string' && /^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/.test(f.resultJobId)) row.resultJobId=f.resultJobId;
  if (f.outcome==='queued' || f.outcome==='setup-required' || f.outcome==='completed' || f.outcome==='rejected') row.outcome=f.outcome;
  if (f.sourceMode==='page' || f.sourceMode==='extension') row.sourceMode=f.sourceMode;
  if (number(f.assetCount,100000) && Number.isInteger(f.assetCount)) row.assetCount=f.assetCount;
  if (number(f.inputCount,2) && Number.isInteger(f.inputCount)) row.inputCount=f.inputCount;
  Object.assign(row,readFailureDetails(f));
  if (member(ACTIONS,f.action)) row.action=f.action;
  if (member(STAGES,f.stage)) row.stage=f.stage;
  if (member(KINDS,f.kind)) row.kind=f.kind;
  if (member(MODES,f.mode)) row.mode=f.mode;
  if (member(ERRORS,f.errorType)) row.errorType=f.errorType;
  if (number(f.percent,100)) row.percent=Math.round(f.percent*10)/10;
  if (number(f.loaded)) row.loaded=Math.floor(f.loaded);
  if (number(f.total)) row.total=Math.floor(f.total);
  if (number(f.durationMs)) row.durationMs=Math.round(f.durationMs);
  return row;
}
function retained(value:unknown):Row[] {
  if (!Array.isArray(value)) return [];
  return value.slice(-ACTIVITY_LIMIT).flatMap(entry=>{
    if (!entry || typeof entry !== 'object' || typeof entry.timestamp !== 'string' || !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$/.test(entry.timestamp)) return [];
    const row=activityRow(entry.event,entry,entry.version,entry.timestamp);
    return row?[row]:[];
  });
}
function remember(row:Row) { memory.push(row); if(memory.length>ACTIVITY_LIMIT) memory.shift(); }
export function actionTracked(value:unknown):value is typeof ACTIONS[number] { return member(ACTIONS,value); }
export function activityError(error:unknown):string { return error instanceof Error && member(ERRORS,error.name)?error.name:'Error'; }
export async function logActivity(event:Event,fields:unknown={},privateJob=false):Promise<void> {
  try {
    const row=activityRow(event,fields,chrome.runtime.getManifest?.().version);
    if(!row) return;
    if(privateJob || chrome.extension.inIncognitoContext) { remember(row); return; }
    try {
      await navigator.locks.request('my-video-app-activity',async()=>{
        const rows=retained((await chrome.storage.local.get(ACTIVITY_KEY))[ACTIVITY_KEY]);
        await chrome.storage.local.set({[ACTIVITY_KEY]:[...rows,row].slice(-ACTIVITY_LIMIT)});
      });
    } catch { storageFailed=true; remember(row); }
  } catch { /* Logging must not change the original operation result. */ }
}
export async function readActivity() {
  if(chrome.extension.inIncognitoContext) return {rows:memory.slice(),storageFailed:false,privateMode:true};
  try {
    const rows=await navigator.locks.request('my-video-app-activity',async()=>retained((await chrome.storage.local.get(ACTIVITY_KEY))[ACTIVITY_KEY]));
    return {rows:[...rows,...memory].sort((a,b)=>a.timestamp.localeCompare(b.timestamp)).slice(-ACTIVITY_LIMIT),storageFailed,privateMode:false};
  } catch { return {rows:memory.slice(),storageFailed:true,privateMode:false}; }
}
/** Keep phase changes, ten-percent milestones and five-second samples. */
export function progressDue(id:string,stage:string,percent:number|undefined,now=Date.now()):boolean {
  const bucket=percent===undefined?-1:Math.floor(percent/10);
  const last=milestones.get(id);
  if(last && last.stage===stage && last.bucket===bucket && now-last.time<5000) return false;
  milestones.delete(id); milestones.set(id,{stage,bucket,time:now});
  if(milestones.size>ACTIVITY_LIMIT) { const oldest=milestones.keys().next().value; if(oldest!==undefined) milestones.delete(oldest); }
  return true;
}
export async function logHistory(next:HistoryItem,previous?:HistoryItem):Promise<void> {
  try {
    if(next.incognito!==chrome.extension.inIncognitoContext) return;
    const stage=next.state==='preparing'?next.preparation?.stage??'queued':next.state;
    const prior=previous?.state==='preparing'?previous.preparation?.stage??'queued':previous?.state;
    const preparation=next.state==='preparing'?next.preparation:next.state==='error'&&previous?.state==='preparing'?previous.preparation:undefined;
    const loaded=preparation?.loaded??next.receivedBytes;
    const total=preparation?.total??next.totalBytes;
    const percent=preparation?.progress!==undefined?preparation.progress*100:typeof loaded==='number'&&typeof total==='number'&&total>0?Math.min(100,loaded/total*100):undefined;
    const fields={jobId:next.id,stage,kind:next.kind,loaded,total,percent,durationMs:Math.max(0,Date.now()-next.createdAt),level:next.state==='error'?'ERROR':['review','discarded','cancelled'].includes(next.state)?'WARNING':'INFO'};
    if(!previous || previous.state!==next.state || prior!==stage) { progressDue(next.id,stage,percent); await logActivity('download.state',fields,next.incognito); }
    else if(['preparing','downloading'].includes(next.state)&&progressDue(next.id,stage,percent)) await logActivity('download.progress',fields,next.incognito);
  } catch { /* Preserve history behavior. */ }
}
