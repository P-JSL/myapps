/** Allowlisted diagnostic data; never persist raw errors, URLs or credentials. */
const PHASES = ['offscreen-open','source-bind','prepare-request','prepare-validate','storage-open','direct-fetch','manifest-fetch','manifest-parse','worker-start','worker-validate','worker-storage','segment-fetch','engine-init','merge','inspect','save','browser-download'] as const;
const CODES = ['HTTP_ERROR','NETWORK_ERROR','SOURCE_PAGE_ERROR','INVALID_MANIFEST','UNSUPPORTED_ENCRYPTION','VOD_REQUIRED','INVALID_RANGE','LIMIT_EXCEEDED','INVALID_MEDIA','STORAGE_ERROR','WORKER_ERROR','ABORTED','TIMEOUT','INTERNAL_SCAN','UNKNOWN'] as const;
const TYPES = ['Error','TypeError','RangeError','AbortError','NotAllowedError','NotFoundError','QuotaExceededError','NetworkError','InvalidStateError','SecurityError','TimeoutError','OperationError','NoModificationAllowedError','DataError','EncodingError','NotSupportedError'] as const;
export type FailurePhase = typeof PHASES[number];
export type FailureDetails = { failurePhase: FailurePhase; errorCode: typeof CODES[number]; errorType: typeof TYPES[number]; httpStatus?: number };
function member<T extends string>(values: readonly T[], value: unknown): value is T { return typeof value === 'string' && (values as readonly string[]).includes(value); }
export function readFailureDetails(value: unknown): FailureDetails | undefined {
  if (!value || typeof value !== 'object') return undefined;
  const f = value as Record<string, unknown>;
  if (!member(PHASES, f.failurePhase) || !member(CODES, f.errorCode) || !member(TYPES, f.errorType)) return undefined;
  const details: FailureDetails = { failurePhase: f.failurePhase, errorCode: f.errorCode, errorType: f.errorType };
  if (f.errorCode === 'HTTP_ERROR' && typeof f.httpStatus === 'number' && Number.isInteger(f.httpStatus) && f.httpStatus >= 400 && f.httpStatus <= 599) details.httpStatus = f.httpStatus;
  return details;
}
export function describeFailure(error: unknown, failurePhase: FailurePhase): FailureDetails {
  const name = error instanceof Error ? error.name : 'Error';
  const errorType = member(TYPES, name) ? name : 'Error';
  const message = error instanceof Error ? error.message : '';
  const match = /^미디어(?: 조각)? 요청 실패 \(([45][0-9]{2})\)(?:$| ·)/.exec(message);
  if (match) return { failurePhase, errorType, errorCode: 'HTTP_ERROR', httpStatus: Number(match[1]) };
  let errorCode: FailureDetails['errorCode'] = 'UNKNOWN';
  if (name === 'AbortError' || message === '작업을 취소했습니다.') errorCode = 'ABORTED';
  else if (name === 'TimeoutError' || ['재생 페이지의 응답을 기다리는 시간이 초과됐습니다.', '미디어 조각 응답 대기 시간이 초과되었습니다.'].includes(message)) errorCode = 'TIMEOUT';
  else if (message === '암호화·DRM 스트림은 지원하지 않습니다.') errorCode = 'UNSUPPORTED_ENCRYPTION';
  else if (message === '현재 로컬 버전은 완료된 VOD 목록만 지원합니다.') errorCode = 'VOD_REQUIRED';
  else if (/^원본 재생 페이지의 미디어 요청에 실패했습니다\.|^페이지 미디어 연결|^원본 페이지|^원본 재생 페이지와 연결이 끊겼습니다\.|^페이지 미디어 요청 실패/.test(message)) errorCode = 'SOURCE_PAGE_ERROR';
  else if (/바이트 범위|미디어 구간|조각 범위/.test(message)) errorCode = 'INVALID_RANGE';
  else if (/한도|허용 범위를 초과/.test(message)) errorCode = 'LIMIT_EXCEEDED';
  else if (/내부 검사|내부 위험 검사/.test(message)) errorCode = 'INTERNAL_SCAN';
  else if (['QuotaExceededError','NoModificationAllowedError'].includes(name) || ['storage-open','worker-storage'].includes(failurePhase)) errorCode = 'STORAGE_ERROR';
  else if (failurePhase === 'manifest-parse') errorCode = 'INVALID_MANIFEST';
  else if (failurePhase === 'worker-start' || failurePhase === 'engine-init') errorCode = 'WORKER_ERROR';
  else if (failurePhase === 'inspect') errorCode = 'INVALID_MEDIA';
  else if (['manifest-fetch','segment-fetch','direct-fetch'].includes(failurePhase) && ['TypeError','NetworkError'].includes(name)) errorCode = 'NETWORK_ERROR';
  return { failurePhase, errorType, errorCode };
}
