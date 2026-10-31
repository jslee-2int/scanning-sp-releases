# <img src="docs/icon.png" width="40" align="top"> Scanning SP — 배포

카메라 실시간 영상과 원 측정 도구, Thorlabs uMC3 스테이지 제어를 합친 Windows 프로그램의 **설치 파일 배포 저장소**입니다.
(소스 코드는 비공개입니다.)

| Live camera (demo image) | Spectrum and background (demo data) | Mapping heatmap (demo data) |
|---|---|---|
| ![Live camera view](docs/main.png) | ![Spectrum and background subtraction](docs/spectrum.png) | ![Mapping heatmap and intensity scale](docs/mapping.png) |

Screenshots use synthetic demo data. No device or license screens are included.

## 다운로드
**[최신 버전 받기 → Releases](../../releases/latest)** 에서 `ScanningSP-Setup-<버전>.exe`를 받아 실행하세요.

- 설치 위치: `C:\Program Files\ScanningSP`
- 설치 후 처음 실행할 때 **라이선스 키**로 활성화해야 합니다. (키 문의: 관리자)
- 한 번 설치하면 이후에는 프로그램이 시작할 때 새 버전을 확인하고 **자동으로 업데이트**합니다.
  (도움말 → 업데이트 확인…)

## 사전 설치 필요
설치 파일에 포함되어 있지 않습니다. 장비 드라이버와 함께 먼저 설치하세요.

| 장비 | 소프트웨어 | 다운로드 |
|---|---|---|
| HuaTeng GigE 카메라 | HuaTeng Vision SDK for Windows | https://www.huatengvision.com/download/1/ |
| Thorlabs uMC3 스테이지 | Thorlabs XA (x64) | https://www.thorlabs.com/software-pages/XA |

## 무결성 확인
각 릴리스에는 `ScanningSP-Setup-<버전>.exe.sha256` 파일이 함께 있습니다. 프로그램 내 업데이트는 이 값을 자동으로 검증합니다.
직접 확인하려면:
```powershell
Get-FileHash .\ScanningSP-Setup-1.1.0.exe -Algorithm SHA256
```

## 요구 사항
Windows 10/11 64-bit
