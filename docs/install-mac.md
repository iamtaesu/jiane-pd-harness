# Mac에서 설치하기

Apple Silicon Mac(M1 이후), macOS 14 이상에서 지안해PD를 쓸 준비를 하는 순서입니다. Intel Mac은 지원하지 않습니다. 30분쯤 걸리며 대부분은 내려받고 빌드하는 시간입니다.

내 Mac이 Apple Silicon인지는 화면 왼쪽 위 사과 메뉴 → "이 Mac에 관하여"에서 봅니다. "칩" 줄에 Apple M1, M2처럼 적혀 있으면 됩니다. "프로세서" 줄에 Intel이 적혀 있으면 쓸 수 없습니다.

보통은 에이전트에게 한 문장만 말하면 이 순서를 대신 해 줍니다([README](../README.md)의 "빠른 시작"). 직접 설치하거나, 에이전트가 하다 멈춘 곳을 이어 갈 때 이 문서를 봅니다.

설치 명령과 화면 글은 시간이 지나면 바뀔 수 있습니다. 아래와 다르게 보이면 각 도구의 공식 안내를 따르세요.

## 1. 터미널 열기

Spotlight(⌘ + 스페이스)에 `터미널`을 입력하고 Enter를 누릅니다. 아래 명령은 한 줄씩 붙여 넣고 Enter를 누릅니다.

## 2. Homebrew 설치

Homebrew는 Mac에서 도구를 설치해 주는 프로그램입니다. 이미 있는지 먼저 확인합니다.

```sh
brew --version
```

버전이 나오면 3번으로 갑니다. "command not found"가 나오면 https://brew.sh 첫 화면에 있는 설치 명령을 복사해 터미널에 붙여 넣습니다(명령이 바뀔 수 있어 여기에 옮겨 적지 않습니다). 설치 중에 Mac 로그인 암호를 묻습니다. 입력해도 글자가 보이지 않는 것이 정상입니다.

설치가 끝나면 화면 마지막의 "Next steps"에 적힌 명령 두세 줄을 그대로 실행한 뒤, 터미널을 새로 열어 `brew --version`이 되는지 확인합니다.

## 3. uv 설치

uv는 Python과 필요한 패키지를 받아 주는 도구입니다.

```sh
brew install uv
```

끝나면 확인합니다.

```sh
uv --version
```

## 4. 자막 필터가 든 ffmpeg 설치

Homebrew의 기본 ffmpeg에는 자막을 입히는 필터(libass)가 들어 있지 않아 영상을 끝까지 만들 수 없습니다. 자막 필터가 든 ffmpeg를 따로 설치합니다.

기본 ffmpeg가 이미 있으면 먼저 지웁니다(없으면 "No such keg" 같은 글이 나오며, 그냥 넘어가면 됩니다).

```sh
brew uninstall ffmpeg
```

이어서 설치합니다.

```sh
brew tap homebrew-ffmpeg/ffmpeg
brew install homebrew-ffmpeg/ffmpeg/ffmpeg
```

소스에서 빌드하므로 10~30분 걸릴 수 있습니다. 끝나면 확인합니다.

```sh
ffmpeg -hide_banner -filters | grep subtitles
```

`subtitles`가 든 줄이 한 줄 나오면 됩니다. 아무것도 나오지 않으면 [troubleshooting.md](troubleshooting.md)의 "자막 필터"를 보세요.

## 5. 지안해PD 받기

홈 폴더 아래 `jiane-pd-harness` 폴더에 받습니다. **클라우드 동기화 폴더(iCloud Drive, OneDrive 등) 밖**이어야 합니다. "데스크탑"과 "문서" 폴더를 iCloud에 올리도록 설정한 Mac이 많으니 홈 폴더 바로 아래가 무난합니다.

```sh
git clone https://github.com/iamtaesu/jiane-pd-harness.git ~/jiane-pd-harness
```

`git`은 Homebrew를 설치할 때 함께 들어옵니다. "명령어 라인 개발자 도구"를 설치하라는 창이 뜨면 "설치"를 누르고, 끝난 뒤 다시 실행합니다.

받은 폴더로 들어갑니다.

```sh
cd ~/jiane-pd-harness
```

**확인:** `ls`를 실행했을 때 `README.md`가 보이면 됩니다.

## 6. 패키지 받기

```sh
uv sync
```

Python과 필요한 패키지를 받습니다. 몇 GB를 내려받으므로 10분 넘게 걸릴 수 있습니다. 오류 없이 프롬프트가 돌아오면 끝난 것입니다.

## 7. 점검

```sh
uv run jiane-pd doctor
```

항목, 상태, 내용 세 칸으로 된 표가 나옵니다. 지금은 아래처럼 보이면 정상입니다.

| 항목 | 지금 보여야 하는 상태 |
| --- | --- |
| ffmpeg, ffprobe, 자막 필터, 글꼴, 스티커 | OK |
| 인코더 | OK(`hevc_videotoolbox`) |
| 에이전트 CLI | 쓰는 에이전트를 설치했으면 OK |
| 아이 정보, 작업 폴더 | 없음(설치 인터뷰를 하면 채워집니다) |
| HDR 변환, 텔레그램 | 없어도 됩니다 |
| 유튜브 | 끔 |

아이폰으로 찍은 HDR 영상을 많이 쓴다면 "HDR 변환"도 OK인 것이 좋습니다. [troubleshooting.md](troubleshooting.md)의 "HDR 변환"을 보세요.

## 8. 에이전트 준비

Claude Code(`claude`)나 Codex CLI(`codex`) 가운데 쓰는 것을 설치하고 로그인해 둡니다. 설치 방법은 각 공식 안내를 따르세요(자주 바뀌므로 여기에 적지 않습니다). 설치했으면 새 터미널에서 `claude --version` 또는 `codex --version`이 버전을 보여 주는지 확인합니다.

## 9. 설치 인터뷰

저장소 폴더에서 에이전트를 엽니다.

```sh
cd ~/jiane-pd-harness
claude
```

(Codex를 쓰면 `claude` 대신 `codex`.) 에이전트에게 "**설치해 줘**"라고 말하면 인터뷰가 시작됩니다. 끝나면 [README](../README.md)의 "빠른 시작" 4번으로 이어 가세요.

## 알아 둘 것

- 설정은 `~/Library/Application Support/jianepd`에 저장됩니다.
- 원본을 넣는 작업 폴더의 기본 위치는 `~/Movies/jiane-pd`(Finder의 "동영상" 폴더 아래)입니다. 인터뷰에서 바꿀 수 있습니다. 작업 폴더도 클라우드 동기화 폴더 밖, 용량이 넉넉한 디스크를 권합니다.
- 영상을 만드는 동안 Mac이 잠자기에 들어가면 멈춥니다. 노트북은 전원을 연결하고, 긴 작업 전에 시스템 설정에서 잠자기를 막아 두세요.
