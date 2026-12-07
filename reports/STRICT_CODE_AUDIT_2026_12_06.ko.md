# myapps 전체 점검 및 최적화 계획 — 2026-12-06

## 기준과 범위

- 기준: 공개 v1.20.13, 커밋 a26956fa1bba1ca3b9a8f3c29459b490a4c38282.
- 대상: Chrome 일반/추가 지원판, Windows 데스크톱, 네이티브 백신, 로컬 데이터, 빌드/배포.
- 첫 단계는 저장/메시지 경쟁 및 불필요한 관측 처리에 한정한다. 전체 파일 인벤토리를 확인했으나 모든 구현과 외부 런타임을 완전 검증한 상태가 아니다.
- 공개 릴리스와 태그, 의존성 버전, URL 접근 정책, 해시 검사, 백신, 다운로드 병렬 수 및 저장 포맷은 유지한다. 변경 검증 전 새 릴리스를 게시하지 않는다.

## 확인된 문제와 조치

| ID | 위치 | 원인 | 수정 | 검증 |
| --- | --- | --- | --- | --- |
| A01 | 두 background의 preparing-progress | 잠금 전 전체 history 조회 후 update에서 다시 조회, 이전 스냅샷으로 전체 행 교체 | change 잠금 내부 최신 행에 진행 정보만 적용; 동일 스냅샷은 저장하지 않음 | 진행률/종료/낡은 단계/동일 행 테스트 |
| A02 | 두 background의 준비 완료 | entry 원본을 다시 쓰면 준비 진행률이 초기화될 수 있음 | 최신 준비 행에 확정된 entry 필드 병합 | 실제 설치 UI 단계 및 저장 결과 확인 |
| A03 | offscreen | plan count가 heartbeat에 남아 반복 기록될 수 있음 | 최초 계획 보고에만 count 유지 | 동일 상태 갱신, 장시간 정체 및 로그 개수 확인 |
| A04 | network, assets | manifest의 프로토콜 결과 미사용; 페이지 경유 요청의 local resource timing은 그 요청의 실제 관측이 아님 | 해당 요청만 observer 생략, 직접 미디어 관측 유지 | observer 호출 수 0/1, 출력 bytes, redirect, HTTP 오류, 취소 비교 |
| A05 | UI | 같은 로그 문자열을 매 polling 때 textarea에 대입 | 동일 문자열 DOM 대입 생략; 기존 표시/복사/갱신 주기 유지 | 로그 보기, 필터, 복사와 실제 설치 UI |
| A06 | download-diagnostic | disk inactivity 메시지가 TIMEOUT으로 분류되지 않음 | 기존 메시지를 안전한 timeout 코드로 분류 | 회귀 테스트 |

A01의 기존 비변경 heartbeat당 history 조회 2회 및 저장 1회는 수정 후 조회 1회, 저장 0회이다. 변경된 progress는 조회 1회, 저장 1회이다. 로그 샘플링은 유지한다. 이 수치는 제어 흐름 기준이며 실제 I/O 시간 측정이 아니다. A04는 관측치가 없어 최대 50ms 대기하는 분기만 제거한다. 기존 요청 재시도/범위/크기/해시 검사는 유지한다.

## 추가 검토 및 검증 순서

1. 기준 고정: 현재 v1.20.13 소스, 패키지 락, 빌드 해시, 실제 검증 결과 보존. 모든 테스트와 벤치마크는 동일 커밋을 기준으로 기록.
2. 컴파일/소스 감사: TypeScript strict, Python 구문, 소스 그래프, 두 확장의 사이트 전용 분리, 의존성/무결성.
3. 단위 회귀: history/queue, 진단, 일반 다운로드, HLS/DASH, HTTP 오류 및 취소, Range/ETag, 2GiB 경계, 해시, 검증 입력, 개인정보/시크릿 모드, 저장소 마이그레이션. Windows/Linux에서 실패 목록을 남기고 실제 오류와 역사적 테스트 계약 차이를 구분한다.
4. Windows: 실제 내장 Python/yt-dlp/EJS/Deno/FFmpeg, 경로 공백·한글, SQLite, 재시도와 종료, 실제 GUI, 백신 설치/연동/제거 및 두 Chrome 확장 실제 설치. 기존 릴리스 게이트를 건너뛰지 않는다.
5. 성능: 현재 공개 버전과 후보를 같은 머신/브라우저/런타임, 동일 소유 합성 파일, 새 프로필, 동일 디스크와 네트워크 조건에서 교대로 비교한다. 준비/목록/조각/병합/검사/저장, p50/p95, peak RSS, I/O 횟수, 결과 SHA-256 및 재생 결과를 비교한다.
6. 호환성: manifest 최소 Chrome 120, 현재 Chromium, 지원 OS/Windows x64 실제 환경. AbortSignal/OPFS/메시지 직렬화 기능 탐지와 실패 경로를 점검한다. 테스트가 없는 환경은 지원을 새로 주장하지 않는다.
7. 구조 간소화: 두 background 공통 로직의 중복을 검토하되 사이트 전용 코드와 권한 혼입을 방지하고 현 public 메시지/상태 전이를 유지한다. 새 공용 모듈 추출 전 양쪽 출력/부작용의 비교 검증부터 진행한다.
8. 후속 후보: IndexedDB 전체 replace의 비용, 활동 로그 1,000행 재직렬화, UI polling, Python 작업 상태/DB/프로세스/취소/리소스 gate, 대용량 disk extents/FFmpeg WASM 메모리, 보안 검사 경계 및 구형 테스트 정합성. 계측과 재현 후 개별 작은 커밋으로 수정한다. 보안 제한을 속도 개선의 대상으로 제거하지 않는다.

## 승인 목표 (측정 전, 달성 주장 아님)

- 모든 현재 기능/보안 및 지원 환경 회귀 0건; 결과 파일 SHA-256/트랙/재생 정합성 100%.
- 일반/대용량 다운로드 p50 및 p95 기준판보다 느려지지 않는 것 목표. 반복 측정 변동이 3% 이내라면 통계적으로 구분되지 않는 결과로 별도 표시하고, 지속적인 악화는 차단한다.
- 준비 상태 중복 history 조회 50% 감소, 변경 없는 heartbeat history 쓰기 100% 감소; 정체/취소/재개 시 정확한 상태.
- protocol 결과를 사용하지 않는 manifest 관측 호출 0회, 페이지 경유 조각 local 관측 호출 0회; 직접 미디어 실제 관측 유지.
- 메모리 peak RSS 및 임시 디스크 사용량 기준 이하 목표; 대용량 2GiB+는 기존 disk-backed 경로 유지.
- v1.20.6의 34.5% 과거 측정값은 현 후보의 성능 증거로 사용하지 않는다.
- 실패하면 원인/재현/수정/동일 조건 재시험을 기록한다. 실패한 테스트 삭제, skip으로 전환, 해시 임의 갱신, 속도 수치 조작 금지.

## 이번 검증 상태

첫 단계 수정 커밋 cf7fc4382e3f638e8e65b0ee86574027ee019899. 별도 읽기 전용 CI에서 Windows/Linux 코드/테스트를 수행한다. 실제 설치 ZIP 성능 비교와 전체 수동 소스 검토는 아직 미완료이며, 게시된 v1.20.13은 변경하지 않는다.

## 후속 검증 — 2026-12-06

- CI [47645278947](https://github.com/P-JSL/myapps/actions/runs/47645278947), 후보 7ba698c8bb8257e92d6dec38fa2fe25d4cd8935e: Ubuntu 전체 회귀 및 마이크로벤치마크 성공. Windows Desktop regression 실패 1건: test_options_keep_v18_retries_and_cancellable_keyword_callback, 기대 [1,1,1], 실제 [1,1]. Windows의 동일 시각·동일 내용 로그를 set으로 제거하는 구현이 원인으로 판단된다. 메모리와 디스크 간 중복만 개수 기반으로 제거하도록 수정하고 동일 시각/내용 3회, 부분 메모리 및 디스크 단독 회귀를 추가했다. 재검증 대기.
- 마이크로벤치마크 성공은 기준판 대비 다운로드 성능 향상 증거가 아니다. 2GiB 이상 실제 비교, CPU/RSS/I/O, 실제 Windows GUI 및 Chrome 120 검증과 전체 소스 감사 완료 여부는 미확정이다. 릴리스 보류.

## 4차 검증 — 2026-12-06

- 후보 15aca5c457bd042b56f5c2a091f1e24064d17f7e의 [CI 47649538153](https://github.com/P-JSL/myapps/actions/runs/47649538153)에서 Windows/Linux 전체 회귀와 마이크로벤치마크 3개 job 모두 성공을 재확인했다.
- 기준판과 후보의 package-lock.json, tests/browser.mjs, tests/large-download-audit.mjs blob 동일성을 확인했다. 동일 runner에서 각각 빌드하고 동일 Chromium/FFmpeg를 사용하여 기준→후보, 후보→기준 순으로 기존 소유 합성 미디어 통합 테스트를 실행하는 읽기 전용 CI job을 추가했다. 기존 2GiB 초과 해시 및 스트림 검증을 그대로 실행한다.
- GNU time의 전체 테스트 실행 시간, CPU, 최대 RSS 및 파일시스템 I/O를 보존한다. 이는 개별 다운로드 지연이나 브라우저 전체 프로세스 트리 합산 RSS가 아니며 2회 표본으로 p95를 주장하지 않는다. 실제 설치 확장, Windows GUI, Chrome 120 및 다운로드별 반복 계측은 별도 미완료 항목이다.
- 이번 변경은 검증 워크플로와 보고서에 한정한다. 결과 대기 중이며 릴리스 보류.

## 5차 검증 — 2026-12-07 (KST)

- [CI 47661212580](https://github.com/P-JSL/myapps/actions/runs/47661212580), 후보 cc4dc6c3508dabf5a2a02f19cca352ce7b683d4a: Windows/Linux 회귀와 마이크로벤치마크 성공. browser-comparison은 준비 단계에서 `ffmpeg: command not found` (exit 127)로 실패했다. Chromium 설치는 성공했으나 Playwright 번들 FFmpeg는 시스템 CLI를 제공하지 않는다.
- 비교 runner에 시스템 ffmpeg/ffprobe 및 GNU time 설치를 명시하고 버전 기록을 추가했다. 양쪽 동일 도구 사용 및 기존 검증 조건 유지. 제품 코드 변경 없음. 실제 비교 결과, Windows GUI, Chrome 120 및 전체 소스 감사는 여전히 미완료이며 릴리스 보류.

## 6차 검증 — 2026-12-07 (KST)

- [CI 47666896512](https://github.com/P-JSL/myapps/actions/runs/47666896512): Windows/Linux 회귀 및 마이크로벤치마크 성공. 비교 job 실패. [원본 artifact](https://github.com/P-JSL/myapps/actions/runs/47666896512/artifacts/15995486239)의 browser.log를 직접 확인했다. 기준판 download-folder-audit.mjs:242에서 `Cannot read properties of undefined (reading 'url')` 발생. 클릭 직후 비동기 tabs.create 기록을 읽는 테스트 경쟁 조건으로 판단한다. 동일 파일이 기준판과 후보에 존재함을 확인했다.
- 기존 다른 검사와 동일하게 탭 기록 증가를 기다린 후 기존 URL assertion을 그대로 수행하도록 수정했다. 비교 시 기준판의 임시 checkout에도 동일 테스트 파일을 적용하며 공개 태그/제품 소스는 변경하지 않는다. 실패 로그 마지막 80행을 CI에 출력하고 실패 코드를 유지한다. 수정 효과는 재검증 대기 중이다. 성능 수치 및 2GiB 검증은 아직 미확정이다.


### 7차 검증 (2026-12-07)

- CI [47675133823](https://github.com/P-JSL/myapps/actions/runs/47675133823): Windows/Ubuntu 회귀 및 마이크로벤치마크 성공, 브라우저 비교 실패.
- 기준판 `tests/popup-audit.mjs:82`에서 실제 버튼 9개 모두 크기/위치 조건을 만족했으나 기대 배열은 8개였다. 기준판과 후보판 HTML 모두 `activity` 버튼을 포함한다. 9개 ID의 정확한 집합 및 각 버튼의 기존 크기/위치 검증을 요구하도록 테스트 수정. 동일 테스트를 두 checkout에 적용하며 공개 기준판 소스/태그는 변경하지 않는다.
- 재검증 전 성능 개선율 및 2GiB 처리, CPU/RSS/I/O 비교, Windows 실제 GUI, Chrome 최소 버전, 전체 소스 감사는 미완료. 신규 릴리스 금지 유지.


## 9차 검증 — 2026-12-07 (KST)

- [CI 47678463877](https://github.com/P-JSL/myapps/actions/runs/47678463877) 성공 및 [원본 측정 artifact 16000661347](https://github.com/P-JSL/myapps/actions/runs/47678463877/artifacts/16000661347) ZIP 내부 4개 실행의 resources.txt, commit.txt, large-download.json을 직접 분석했다. 기준 a26956fa1bba1ca3b9a8f3c29459b490a4c38282, 후보 2870451cbd9c7444b40a4e30154bd264c68000d1, Chromium 156.0.8078.4.
- GNU time의 npm run test:browser 전체 실행 결과 (기준 1/2, 후보 1/2):

| 지표 | 기준 1 | 기준 2 | 후보 1 | 후보 2 | 평균 변화 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 경과 초 | 143.04 | 138.95 | 139.52 | 137.68 | -1.70% |
| CPU 초 (user+system) | 65.95 | 62.19 | 63.91 | 64.74 | +0.40% |
| 최대 RSS KiB | 433028 | 474716 | 464728 | 479180 | +3.98% |
| 파일시스템 출력 카운터 | 12626144 | 12625112 | 12624840 | 12624808 | -0.0064% |
| 파일시스템 입력 카운터 | 77400 | 0 | 0 | 0 | 비교 불가 (캐시 영향) |

- 전체 실행 시간은 3% 이내 차이로 개선 확정 불가. RSS 평균 증가가 관측되어 메모리 목표는 미충족/재측정 필요. GNU time 최대 RSS는 전체 브라우저 프로세스 합산 피크가 아니며 I/O 카운터는 실제 물리 디스크 바이트/임시 공간 피크가 아니다. 표본 2회로 p95 및 개별 다운로드 속도를 확정하지 않는다.
- 대용량 JSON의 2GiB 초과 병렬 MP4, 디스크 리먹싱, 취소, quota 오류, 장시간 영상 검증은 성공했다. 실제 Chromium fetch/OPFS를 사용하나 확장 API는 테스트 대역이며 설치 확장 검증으로 간주하지 않는다. 4시간 영상은 두 프레임 타임스탬프 보존 테스트이지 연속 4시간 처리량 검증이 아니다.
- 다음 단계: 개별 다운로드 시간 반복 측정 및 프로세스 트리 RSS/임시 디스크 피크 계측, 실제 설치 확장과 Windows GUI 및 Chrome 120, 전체 소스 감사. 신규 릴리스 보류. 이번 변경은 보고서만 갱신한다.

## 릴리스 준비 후속 검증

- 기존 CI 47678463877의 4개 job 성공을 확인했다. 공개 v1.20.13 태그 및 릴리스는 유지한다.
- 기존 release-missav.yml의 Windows 패키지/실제 GUI/두 설치 확장/백신 설치·제거/아카이브 검증 단계를 읽기 전용 audit의 독립 job으로 이식했다. publish job 및 --publish 호출은 포함하지 않는다. 기존 release workflow는 변경하지 않는다. 기존 v1.20.13 버전 표기는 비교용 패키지 검증에만 사용하며 새 릴리스가 아니다.
- 신규 job의 실제 실행 결과, Chrome 120, 개별 다운로드 처리량 및 메모리 회귀 재검증은 미완료. 과거 속도 증거 검증은 현재 성능 향상 증거가 아니다. 신규 릴리스는 필수 게이트 확인 전 보류한다.

## 릴리스 후보 검증 — 2026-12-08 (KST)

- [CI 47925761300](https://github.com/P-JSL/myapps/actions/runs/47925761300), 후보 fa3c366c68b18544d9596ea5b999b9f58f1d84a3: 5개 job 모두 성공. Windows 실제 GUI, 확장 2종 설치, 백신 설치·제거 및 아카이브 검증 단계 성공. [검증된 패키지 artifact](https://github.com/P-JSL/myapps/actions/runs/47925761300/artifacts/16106484704)는 v1.20.13 표기 후보이며 신규 공개 릴리스가 아니다.
- [비교 원본 ZIP 16108710907](https://github.com/P-JSL/myapps/actions/runs/47925761300/artifacts/16108710907)의 4개 resources.txt 및 commit.txt를 직접 읽었다. 기준 a26956fa1bba1ca3b9a8f3c29459b490a4c38282, 후보 fa3c366c68b18544d9596ea5b999b9f58f1d84a3, Chrome for Testing 156.0.8078.4. 4개 large-download.json 모두 passed.

| 지표 | 기준 1 | 기준 2 | 후보 1 | 후보 2 | 평균 변화 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 경과 초 | 148.70 | 145.33 | 145.48 | 150.00 | +0.49% |
| CPU 초 | 68.70 | 69.50 | 69.10 | 69.58 | +0.35% |
| 최대 RSS KiB | 465908 | 451440 | 470096 | 471688 | +2.66% |
| 파일시스템 출력 카운터 | 12626392 | 12625304 | 12625224 | 12625344 | -0.0045% |

- 전체 테스트 시간의 0.49% 증가를 유의미한 속도 저하로 확정하지 않으며, 추가 속도 개선 역시 입증되지 않았다. RSS는 재차 증가했다. 개별 다운로드 p50/p95, 전체 프로세스 트리 RSS, Chrome 120 및 전체 소스 감사 미완료. 기존 공개 태그/릴리스 유지 및 신규 게시 보류. 이 변경은 보고서만 갱신한다.
