# Windows에서 설치하기

Windows 10 또는 11(x64)에서 지안해PD를 쓸 준비를 하는 순서입니다. Windows ARM 기기는 지원하지 않습니다. 30분쯤 걸리며 대부분은 내려받는 시간입니다.

보통은 에이전트에게 한 문장만 말하면 이 순서를 대신 해 줍니다([README](../README.md)의 "빠른 시작"). 직접 설치하거나, 에이전트가 하다 멈춘 곳을 이어 갈 때 이 문서를 봅니다.

설치 프로그램의 화면 글이나 패키지 이름은 시간이 지나면 바뀔 수 있습니다. 아래와 다르게 보이면 각 도구의 공식 안내를 따르세요.

## 1. PowerShell 열기

1. 시작 버튼을 누르고 `PowerShell`을 입력합니다.
2. "Windows PowerShell"(또는 "터미널")을 눌러 엽니다. 관리자 권한은 필요 없습니다.

검은(또는 파란) 창에 `PS C:\Users\...>`처럼 보이면 됩니다. 아래 명령은 한 줄씩 붙여 넣고 Enter를 누릅니다.

## 2. 도구 세 가지 설치

`winget`은 Windows에 들어 있는 설치 도구입니다. 아래 세 줄을 차례로 실행합니다.

```powershell
winget install --id astral-sh.uv -e
winget install --id Gyan.FFmpeg -e
winget install --id Git.Git -e
```

- `uv`: Python과 필요한 패키지를 받아 주는 도구
- `FFmpeg`: 영상을 자르고 합치는 도구
- `Git`: 지안해PD와 새 버전을 받는 도구. 에이전트가 Windows에서 명령을 실행할 때도 씁니다

처음 실행하면 약관에 동의하는지 묻습니다. `Y`를 누릅니다. 줄마다 "설치 성공"(영어 화면이면 "Successfully installed")이 보이면 됩니다. "이미 설치되어 있습니다"가 나와도 괜찮습니다.

`winget`을 찾을 수 없다고 나오면 Microsoft Store에서 "앱 설치 관리자"를 설치하거나 업데이트한 뒤 다시 합니다.

## 3. 새 터미널 열기

**PowerShell 창을 닫고 새로 엽니다.** 방금 설치한 도구는 새 창에서만 보입니다. 새 창에서 확인합니다.

```powershell
uv --version
ffmpeg -version
git --version
```

세 줄 모두 버전 글이 나오면 됩니다. "용어가 인식되지 않습니다"가 나오면 창을 한 번 더 새로 열어 보고, 그래도 같으면 2번의 그 줄을 다시 실행합니다.

## 4. 지안해PD 받기

사용자 폴더 아래 `jiane-pd-harness` 폴더에 받습니다. **클라우드 동기화 폴더(OneDrive 등) 밖**이어야 합니다. 동기화 폴더 안에 두면 파일이 많아 동기화가 느려지고 실행 중에 파일이 잠길 수 있습니다. 바탕 화면과 문서 폴더가 OneDrive에 연결된 기기가 많으니 사용자 폴더 바로 아래가 무난합니다.

```powershell
git clone https://github.com/iamtaesu/jiane-pd-harness.git "$HOME\jiane-pd-harness"
```

`C:\Users\<사용자 이름>\jiane-pd-harness` 폴더가 생깁니다. 그 폴더로 들어갑니다.

```powershell
cd $HOME\jiane-pd-harness
```

**확인:** `dir`을 실행했을 때 `README.md`가 보이면 됩니다.

## 5. 패키지 받기

```powershell
uv sync
```

Python과 필요한 패키지를 받습니다. 몇 GB를 내려받으므로 인터넷 속도에 따라 10분 넘게 걸릴 수 있습니다. 오류 없이 프롬프트가 돌아오면 끝난 것입니다.

## 6. 점검

```powershell
uv run jiane-pd doctor
```

항목, 상태, 내용 세 칸으로 된 표가 나옵니다. 지금은 아래처럼 보이면 정상입니다.

| 항목 | 지금 보여야 하는 상태 |
| --- | --- |
| ffmpeg, ffprobe, 자막 필터, 글꼴, 스티커 | OK |
| 인코더 | OK(그래픽 인코더를 찾음) 또는 없음(CPU로 인코딩, 느림) |
| 에이전트 CLI | 쓰는 에이전트를 설치했으면 OK |
| 아이 정보, 작업 폴더 | 없음(설치 인터뷰를 하면 채워집니다) |
| HDR 변환, 텔레그램 | 없어도 됩니다 |
| 유튜브 | 끔 |

ffmpeg나 자막 필터가 "없음"이면 [troubleshooting.md](troubleshooting.md)를 보세요.

## 7. 그래픽 드라이버

렌더 속도는 그래픽 카드의 영상 인코더를 쓸 수 있는지에 크게 달려 있습니다. `doctor`의 "인코더" 줄은 시도한 순서(NVIDIA `hevc_nvenc` → Intel `hevc_qsv` → AMD `hevc_amf`)와 고른 것을 보여 줍니다.

- 그래픽 카드가 있는데 "없음"으로 나오면 그래픽 드라이버를 제조사(NVIDIA, Intel, AMD)의 최신 판으로 올린 뒤 `uv run jiane-pd doctor`를 다시 실행합니다.
- 쓸 수 있는 그래픽 인코더가 없으면 CPU(`libx265`)로 인코딩합니다. 만들 수는 있지만 4K는 매우 오래 걸립니다. 설치 인터뷰에서 화질을 1080p로 고르면 훨씬 빨라집니다.

## 8. 에이전트 준비

Claude Code(`claude`)나 Codex CLI(`codex`) 가운데 쓰는 것을 설치하고 로그인해 둡니다. 설치 방법은 각 공식 안내를 따르세요(자주 바뀌므로 여기에 적지 않습니다). 설치했으면 새 터미널에서 `claude --version` 또는 `codex --version`이 버전을 보여 주는지 확인합니다.

## 9. 설치 인터뷰

저장소 폴더에서 에이전트를 엽니다.

```powershell
cd $HOME\jiane-pd-harness
claude
```

(Codex를 쓰면 `claude` 대신 `codex`.) 에이전트에게 "**설치해 줘**"라고 말하면 인터뷰가 시작됩니다. 끝나면 [README](../README.md)의 "빠른 시작" 4번으로 이어 가세요.

## 알아 둘 것

- 설정은 `%APPDATA%\jianepd`(보통 `C:\Users\<사용자 이름>\AppData\Roaming\jianepd`)에 저장됩니다.
- 원본을 넣는 작업 폴더의 기본 위치는 `C:\Users\<사용자 이름>\Videos\jiane-pd`입니다. 인터뷰에서 바꿀 수 있습니다. 작업 폴더도 클라우드 동기화 폴더 밖, 용량이 넉넉한 디스크를 권합니다.
- 영상을 만드는 동안 PC가 절전 상태로 들어가면 멈춥니다. 긴 작업 전에 전원 설정에서 절전 시간을 늘려 두세요.
