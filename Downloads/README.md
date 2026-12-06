# My Video App 다운로드

v1.20.12은 일반판 확장, MissAV판 확장, Windows 통합 앱을 제공합니다. MissAV판은 재생 탭에서 성공한 재생목록 주소를 우선 사용합니다. [통합 릴리즈](https://github.com/P-JSL/myapps/releases/tag/v1.20.12)

| 파일 | 용도 |
| --- | --- |
| **[my-video-app-desktop-windows-x64.zip](https://github.com/P-JSL/myapps/releases/download/v1.20.12/my-video-app-desktop-windows-x64.zip)** | **Windows 10/11 x64 앱.** 일반 미디어·YouTube·MissAV 지원. Python·yt-dlp·Deno·FFmpeg·Qt 포함 |
| **[my-video-app-extension-missav.zip](https://github.com/P-JSL/myapps/releases/download/v1.20.12/my-video-app-extension-missav.zip)** | **MissAV 감지 추가판.** 재생 탭에서 성공한 재생목록 주소를 우선 사용 |
| **[my-video-app-extension-standard.zip](https://github.com/P-JSL/myapps/releases/download/v1.20.12/my-video-app-extension-standard.zip)** | **일반판.** 일반 미디어 감지·다운로드. 팝업에서 재생 탭 연결 복구 |
| [my-video-app-source.zip](https://github.com/P-JSL/myapps/releases/download/v1.20.12/my-video-app-source.zip) | 현재 커밋의 전체 프로젝트 소스와 점검 보고서 |
| [my-video-app-antivirus-setup-windows-x64.exe](https://github.com/P-JSL/myapps/releases/download/v1.20.12/my-video-app-antivirus-setup-windows-x64.exe) | Windows용 Chrome 백신 도우미 설치 프로그램 |
| [my-video-app-antivirus-helper.zip](https://github.com/P-JSL/myapps/releases/download/v1.20.12/my-video-app-antivirus-helper.zip) | Python으로 도우미를 수동 설치하는 ZIP |
| [SHA256SUMS-RELEASE.txt](https://github.com/P-JSL/myapps/releases/download/v1.20.12/SHA256SUMS-RELEASE.txt) | 통합 릴리즈 파일들의 SHA-256 확인값 |

## Windows 앱 실행

1. **my-video-app-desktop-windows-x64.zip**을 다운로드합니다.
2. ZIP **전체를 새 폴더에 압축 해제**합니다. 새 통신 구성요소가 포함되므로 기존 폴더에 덮어쓰지 마세요. 실행 파일과 `runtime`·`desktop` 폴더를 함께 유지하세요.
3. **My Video App.exe**를 실행하고 최초 다운로드 전에 저장 폴더를 선택합니다.

**데스크톱 ZIP은 GitHub 일반 Git 파일 제한(100MiB)을 넘습니다.** 따라서 ZIP 자체는 Release에 보관하고, 이 폴더에서 바로 내려받도록 연결합니다. 저장소의 **Code → Download ZIP**에는 데스크톱 실행 패키지가 포함되지 않습니다.

[통합 릴리즈](https://github.com/P-JSL/myapps/releases/tag/v1.20.12) · [정식 Windows Release](https://github.com/P-JSL/myapps/releases/latest) · [v1.20.6 속도 비교](../reports/RELEASE_1_20_6.ko.md) · [Windows 앱 사용법](../desktop/README.ko.md) · [Chrome 확장 설치법](../README.md#chrome-확장-설치)

**참고:** 두 Chrome ZIP을 동시에 설치하지 마세요. 사용할 유형 하나만 선택하세요. MissAV판의 콘텐츠 감지 성공은 CDN 접근 허용·다운로드 성공을 보장하지 않습니다.

기본판 ZIP은 `my-video-app-standard/`, MissAV판 ZIP은 `my-video-app-missav/` 폴더로 풀립니다. 저장소에서는 각각 [extensions/standard](../extensions/standard/)와 [extensions/missav](../extensions/missav/)를 사용할 수 있습니다.
