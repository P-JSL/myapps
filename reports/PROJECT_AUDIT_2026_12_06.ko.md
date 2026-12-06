# My Video App 전체 점검

v1.20.9 설치 파일을 반영한 커밋 `b506d08`을 기준으로 Chrome 확장 두 종류, Windows 데스크톱 앱, 백신 도우미, 패키징을 점검했습니다. Windows 검증 오류를 수정한 v1.20.10은 `10c49b7`에서 빌드해 정식 릴리즈로 게시했습니다. [v1.20.10 릴리즈](https://github.com/P-JSL/myapps/releases/tag/v1.20.10)

## v1.20.9에 먼저 배포한 수정

1. Chrome에 다운로드 완료 기록이 남은 상태에서 파일을 다른 폴더로 옮기면, 백신 미연결 확인창의 **유지**가 Chrome 경고 메시지로 실패했습니다. 양쪽 확장이 저장 위치를 확인할 수 없다는 기록과 함께 검토를 마치도록 수정했습니다. 실제 Chromium에서 받은 MP4를 옮긴 뒤 버튼을 눌러 확인창이 닫히고 기록이 바뀌는 것을 확인했습니다.
2. Windows 백신 검사에서 읽기 핸들과 경로의 메타데이터를 비교할 때 동일한 파일을 변경된 것으로 표시했습니다. 같은 방식으로 열린 파일 핸들의 식별 정보를 비교하도록 수정했습니다. 수정된 설치 EXE로 연결한 뒤 테스트 영상의 전체 검사 결과와 SHA-256을 대조했습니다.
3. Windows x64 설치 EXE가 현재 사용자에게 등록할 Chrome 확장 ID를 받습니다. 설치 뒤 확장 설정의 **백신 연결**에서 권한을 허용합니다. Windows 설정의 **앱 → 설치된 앱 → My Video App 백신 도우미**에서 제거할 수 있습니다. 실제 Windows에서 지정한 확장 연결, 미등록 확장 연결 거부, 검사, 등록 제거를 확인했습니다. [설치 EXE](https://github.com/P-JSL/myapps/releases/download/v1.20.9/my-video-app-antivirus-setup-windows-x64.exe) · [Windows 릴리즈 검증](https://github.com/P-JSL/myapps/actions/runs/47600044236)

## 전체 점검에서 확인하고 수정한 항목

| 순서 | 재현 결과와 영향 | 수정 |
| --- | --- | --- |
| 1 | v1.20.9의 `npm run package`가 v1.19.4 검증 보고서를 읽으며 `Validation belongs to another release`로 중단됐습니다. | 일반판과 MissAV판을 빌드해 각각 ZIP으로 만드는 현재 경로를 연결했습니다. 소스 ZIP, 수동 백신 도우미 ZIP, SHA-256 목록을 함께 생성합니다. |
| 2 | 로컬 소스 ZIP을 만드는 테스트에서 Git이 추적하지 않는 가상의 `.env` 설정 파일이 포함됐습니다. | Git 작업 폴더의 소스 ZIP은 추적 중인 파일을 기준으로 구성합니다. 빌드·캐시·개인 설정을 제외하고, Git 정보 없이 풀어 놓은 소스는 프로젝트 파일과 디렉터리만 대상으로 삼습니다. |
| 3 | 수동 설치판의 `--uninstall`이 같은 Chrome 호스트 이름을 사용하는 EXE판의 등록까지 삭제했습니다. | 레지스트리의 현재 매니페스트 경로가 수동 설치판을 가리킬 때 해당 등록을 제거합니다. EXE판으로 교체한 상태에서도 수동 설치 파일을 정리할 수 있습니다. |
| 4 | 데스크톱 다운로드·활동 기록·동시 실행 테스트의 가짜 다운로드 객체에는 현재 엔진이 사용하는 `params`가 없었습니다. Windows 번들 테스트의 패키지 목록과 Qt 테스트의 오류 메시지·대기열 조건도 현재 구현과 달랐습니다. | 테스트 입력과 기대값을 수정했습니다. 대기열 검사는 동시 실행을 1개로 지정합니다. `npm run test:desktop`을 기본 검증과 릴리즈 워크플로에 연결했습니다. |
| 5 | 로컬 브라우저 검사는 Chrome API를 모의하는데도 관리자 정책이 실제 설치를 차단했다고 항상 기록했습니다. | 로컬 처리 검사와 실제 확장 설치 검사의 결과를 각각 해당 테스트에서 기록합니다. |
| 6 | Windows에서 데스크톱 테스트 뒤에 백신 도우미를 빌드하면 Python이 만든 `__pycache__` 파일 때문에 런타임 해시 검사에서 중단됐습니다. | 데스크톱 배포 매니페스트에 등록된 Python 파일을 복사하고 복사본의 SHA-256을 확인합니다. 검사 중 생긴 캐시는 설치본에 들어가지 않습니다. |
| 7 | Windows에서 EXE 컴파일은 끝났지만, 수동 도우미를 먼저 등록하는 테스트가 `runtime/python.exe`를 실행해 `spawnSync ENOENT`가 발생했습니다. [실패 로그](https://github.com/P-JSL/myapps/actions/runs/47622460926) | 데스크톱 ZIP의 `runtime/python/python.exe`를 사용하고 브라우저 기동 전에 경로를 확인합니다. 한글이 포함된 설치 경로에서 재검증했습니다. [수정 커밋](https://github.com/P-JSL/myapps/commit/e8516c9) |
| 8 | 팝업과 앱 화면에서 키보드로 주소 복사를 실행하면, 클립보드 응답을 기다리는 동안 버튼이 비활성화되어 초점이 사라졌습니다. 실제 Chromium에서 쓰기 응답 완료를 늦춰 재현했습니다. | 버튼이 초점을 유지하도록 하고 진행 중 중복 입력을 걸러냅니다. 같은 조건에서 두 화면 모두 원래 주소가 정확히 복사되고, Enter를 한 번 더 눌러도 쓰기가 중복되지 않는 것을 확인했습니다. |

## 검증 결과

| 실행 환경 | 통과한 검사와 확인 범위 |
| --- | --- |
| v1.20.10 Windows 릴리즈 | Windows Server 2025 x64에서 데스크톱 회귀 88개, 직접 HLS 4개, MissAV 런타임 12개, GUI 기본 검사 1개와 실제 앱 GUI 7개를 통과했습니다. 일반판과 MissAV판의 설치 UI 검사는 각 5개, MissAV 전용 설치 검사는 7개를 통과했습니다. [Actions 실행](https://github.com/P-JSL/myapps/actions/runs/47623004850) |
| Windows 백신 도우미 | 수동판 제거 후 EXE 연결 유지, Chrome에서 테스트 영상의 전체 검사와 SHA-256 일치, 미등록 확장의 연결 거부, EXE 제거 시 등록 해제 및 사용자 파일 보존을 확인했습니다. [설치 프로그램 검증 JSON](https://github.com/P-JSL/myapps/releases/download/v1.20.10/ANTIVIRUS-SETUP-VALIDATION.json) |
| 게시물 | GitHub에서 17개 파일을 다시 받아 SHA-256과 크기를 대조했습니다. `extensions/standard`와 `extensions/missav`의 파일은 각각 게시 ZIP과 일치합니다. [SHA-256 목록](https://github.com/P-JSL/myapps/releases/download/v1.20.10/SHA256SUMS-RELEASE.txt) |
| 주소 복사 수정 후 Linux | `npm run verify`의 Node 348개, 데스크톱 88개, 백신 호스트 70개와 Chromium 검사 91개를 통과했습니다. Chromium에서는 브라우저 내부 다운로드·저장·취소를 실행했습니다. 2 GiB 초과 HLS·DASH, 디스크 할당량 오류, 4시간 타임라인의 합성 DASH가 포함됩니다. |
| 로컬 패키징 | `npm run package`로 만든 일반판 50개 파일, MissAV판 51개 파일이 각각 설치 폴더와 일치했습니다. SHA-256 목록을 대조했고, 소스 ZIP에 가상의 로컬 설정 파일이 포함되지 않았음을 확인했습니다. `npm run check:dependencies`는 잠금 파일 기준 npm 보안 권고 0건을 보고했습니다. |
| 추가 검사 | Qt 대기열·기록 화면 회귀 29개와 로컬 HTTPS 서버의 실제 HTTP/3 검사 4개를 통과했습니다. |

8번은 v1.20.10 배포 이후의 소스 수정입니다. 클라우드 Linux의 시스템 Chromium은 개발용 확장 설치를 관리자 정책으로 거부했습니다. 주소 복사는 Chromium의 실제 클립보드로 검사했고, 두 확장판의 실제 설치 검사는 위 Windows 릴리즈에서 실행했습니다. [주소 복사 수정 커밋](https://github.com/P-JSL/myapps/commit/117bbae)

이전 전송 모듈이나 v1.19.4 고유 동작을 대상으로 작성된 테스트는 해당 버전 태그의 소스와 함께 사용합니다. 전체 영상 저장은 저장소의 테스트 영상으로 검증했습니다. 앞서 제공한 실사이트 주소는 클라우드에서 HTTP 403을 반환했습니다.
