import { record } from '../security/validation.ts';
import { SCOPE } from './model.ts';

const RELOAD_EXTENSION = '확장 프로그램에 연결할 수 없습니다. chrome://extensions에서 확장을 다시 로드한 뒤 이 화면을 다시 열어 주세요.';

export function isMissingReceiver(error: unknown): boolean {
  return error instanceof Error && /^Could not establish connection\. Receiving end does not exist\.?$/.test(error.message);
}

export async function requestLocal(type: string, data: Record<string, unknown> = {}): Promise<Record<string, unknown>> {
  let result: unknown;
  try { result = await chrome.runtime.sendMessage({ scope: SCOPE, type, ...data }); }
  catch (error) {
    if (isMissingReceiver(error) || (error instanceof Error && error.message === 'Extension context invalidated.')) throw new Error(RELOAD_EXTENSION);
    throw error;
  }
  if (!record(result) || result.ok !== true) throw new Error(record(result) && typeof result.error === 'string' ? result.error : RELOAD_EXTENSION);
  return result;
}
