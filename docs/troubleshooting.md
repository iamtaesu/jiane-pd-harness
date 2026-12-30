# 문제 해결

무언가 되지 않으면 먼저 저장소 폴더에서 점검을 돌려 봅니다.

```sh
uv run jiane-pd doctor
```

항목, 상태, 내용 세 칸의 표가 나옵니다. 상태는 `OK`, `없음`, `끔`(쓰지 않는 기능) 가운데 하나이고, 표 아래에 "빠진 항목"이 정리됩니다. 아래에서 그 항목을 찾아 해결합니다. 에이전트에게 "doctor 돌려서 고쳐 줘"라고 말해도 됩니다.

| 항목 | 없으면 |
| --- | --- |
| ffmpeg, ffprobe, 자막 필터, 글꼴, 스티커, 에이전트 CLI, 아이 정보 | **영상을 만들 수 없습니다.** 꼭 해결해야 합니다. |
| 인코더, HDR 변환, 작업 폴더, 텔레그램 | 만들 수는 있습니다. 느려지거나 일부 기능이 빠집니다. |
| 유튜브 | 업로드를 켰을 때만 필요합니다. |

## doctor 항목별 해결

### ffmpeg, ffprobe

"찾지 못함"이면 설치되지 않았거나 설치한 뒤 터미널을 새로 열지 않은 것입니다.

- Windows: `winget install --id Gyan.FFmpeg -e`를 실행하고 **터미널을 새로 엽니다**([install-windows.md](install-windows.md)).
- Mac: [install-mac.md](install-mac.md)의 4번대로 자막 필터가 든 ffmpeg를 설치합니다.
- 설치했는데도 찾지 못하면 실행 파일의 전체 경로를 설정 `[tools]`의 `ffmpeg`와 `ffprobe`에 적습니다([settings.md](settings.md)).

### 자막 필터

"subtitles 필터 없음"이면 설치된 ffmpeg에 자막을 입히는 기능(libass)이 빠져 있습니다. 이 상태로는 마지막 렌더 단계에서 실패합니다.

- Mac: Homebrew의 기본 ffmpeg에는 이 필터가 없습니다. 기본 ffmpeg를 지우고 다른 빌드를 설치합니다.

  ```sh
  brew uninstall ffmpeg
  brew tap homebrew-ffmpeg/ffmpeg
  brew install homebrew-ffmpeg/ffmpeg/ffmpeg
  ```

- Windows: `winget install --id Gyan.FFmpeg -e`로 설치한 빌드에는 들어 있습니다. 다른 ffmpeg가 PATH의 앞쪽에 있으면 그것이 먼저 잡힙니다. `doctor`의 ffmpeg 줄에 나온 경로를 보고, 다른 프로그램에 딸린 ffmpeg라면 설정 `[tools]`에 Gyan 빌드의 경로를 적습니다.

### HDR 변환

아이폰 등 최근 폰은 영상을 HDR로 찍습니다. HDR 원본을 일반 화면용 색으로 바꾸려면 ffmpeg에 `zscale`과 `tonemap` 필터가 있어야 합니다. 없어도 영상은 만들어지지만 HDR로 찍은 장면의 **색이 뿌옇고 바래 보일 수 있습니다.**

- HDR 원본을 쓰지 않으면(액션캠이나 일반 카메라, HDR을 끈 폰) 이 항목은 무시해도 됩니다.
- Windows: Gyan.FFmpeg 빌드에는 보통 들어 있습니다. 없다고 나오면 `winget upgrade --id Gyan.FFmpeg -e`로 올려 봅니다.
- Mac: homebrew-ffmpeg 탭의 ffmpeg를 `zimg` 옵션과 함께 다시 설치합니다. 옵션 이름은 바뀔 수 있으니 `brew options homebrew-ffmpeg/ffmpeg/ffmpeg`로 확인합니다. 이 글을 쓸 때는 아래와 같았습니다.

  ```sh
  brew uninstall ffmpeg
  brew install homebrew-ffmpeg/ffmpeg/ffmpeg --with-zimg
  ```

- 폰에서 HDR 촬영을 끄는 방법도 있습니다(아이폰은 설정 → 카메라 → 비디오 녹화의 "HDR 비디오").
- 필터를 갖춘 뒤 이미 만든 주차를 다시 만들려면 `uv run jiane-pd start "<폴더>" --from proxy --no-cache`로 처음부터 다시 돌립니다.

### 인코더

내용에 `시도: hevc_nvenc 실패, hevc_qsv 성공 → 선택: hevc_qsv`처럼 시도한 순서와 고른 것이 나옵니다. "선택: libx265(그래픽 인코더 없음, 느림)"이면 그래픽 카드의 인코더를 쓰지 못해 CPU로 인코딩합니다. 아래 "렌더가 너무 느릴 때"를 보세요.

### 에이전트 CLI

"에이전트 CLI(claude)" 또는 "에이전트 CLI(codex)"로 나옵니다. "실행 파일을 찾지 못함"이면:

- 그 CLI를 설치하고 로그인합니다(각 공식 안내). 설치한 뒤 터미널을 새로 엽니다.
- 터미널에서 `claude --version`(또는 `codex --version`)이 되는데도 찾지 못하면 실행 파일의 전체 경로를 설정 `[tools]`의 `claude`(또는 `codex`)에 적습니다.
- 다른 에이전트로 바꾸려면 에이전트에게 "편집 에이전트를 Codex로 바꿔 줘"처럼 말합니다(설정 `[agent] backend`). 끝난 단계는 다시 만들지 않습니다.
- Codex는 0.180 이상이어야 합니다. "ChatGPT 구독으로 로그인되어 있지 않아"가 나오면 아래 "codex가 ChatGPT 구독으로 로그인되어 있지 않아 멈췄습니다"를 보세요.

### 글꼴, 스티커

지안해PD에 들어 있는 파일입니다. "빠짐"이나 "PNG 없음"이면 파일이 지워진 것입니다. 저장소 폴더에서 `git restore assets`를 실행하면 되살아납니다. 그래도 같으면 `jiane-pd-harness` 폴더의 이름을 바꿔 두고 설치 문서의 "지안해PD 받기"부터 다시 합니다. 설정과 원본, 완성본, 음원은 다른 폴더에 있어 그대로 남습니다.

### 아이 정보(이름·출생일)

"아이 정보가 없습니다"면 설치 인터뷰를 하지 않은 것입니다. 저장소 폴더에서 에이전트를 열고 "설치해 줘"라고 말합니다. 인터뷰를 했는데도 나오면 `uv run jiane-pd setup status`의 "설정 파일" 경로에 파일이 있는지 확인합니다.

### 작업 폴더

"없음"이면 설정한 작업 폴더가 이 기기에 없습니다(외장 디스크가 연결되지 않았거나 폴더를 옮긴 경우). 폴더를 만들거나 에이전트에게 "작업 폴더 바꿔 줘"라고 말합니다. 내용에 "BGM 0곡" 경고가 있으면 먼저 `uv run jiane-pd setup music`을 실행해 기본 음원을 넣어 봅니다. 기본 음원이 없다고 나오면 [music-library.md](music-library.md)대로 직접 넣습니다. "남은 용량"이 적으면 렌더 중에 실패할 수 있으니 지난 주차의 `_jianepd` 폴더를 지워 비웁니다(완성본 파일을 먼저 다른 곳에 옮겨 둡니다).

### 텔레그램

선택 사항입니다. 없어도 영상은 똑같이 만들어집니다.

- "없음": 알림을 받으려면 [telegram.md](telegram.md)대로 봇을 만들고 터미널에서 `uv run jiane-pd setup telegram`을 실행합니다. 에이전트에게 "텔레그램 알림 설정해 줘"라고 하면 순서를 안내해 줍니다. 봇 토큰은 에이전트와의 대화에 붙여 넣지 않습니다.
- "설정됨"인데 메시지가 오지 않음: `uv run jiane-pd setup telegram --test`로 시험 메시지를 보내 봅니다. 실패하면 나온 글과 [telegram.md](telegram.md)의 "문제가 있을 때"를 봅니다.
- 알림을 끄려면 `uv run jiane-pd setup telegram --off`를 실행합니다.

### 유튜브

- "끔": 업로드를 쓰지 않는 상태입니다. 정상입니다.
- "토큰 없음", "권한 부족", "토큰을 읽지 못함": `uv run jiane-pd youtube-login`을 다시 하고 권한을 모두 허용합니다. 처음이면 [youtube-setup.md](youtube-setup.md)를 1번부터 따라 합니다.
- 급하면 `uv run jiane-pd start "<폴더>" --no-upload`로 업로드 없이 만들 수 있습니다.

## Codex가 모델을 지원하지 않는다고 할 때

에이전트를 Codex로 골랐는데 아래와 비슷한 오류로 실패하는 경우입니다.

```text
The 'gpt-6-luna' model is not supported when using Codex with a ChatGPT account.
```

내 계정(요금제)이나 Codex 버전에서 쓸 수 없는 모델이면 지안해PD가 `default` 모델(기본 `gpt-6-luna`), 그다음 Codex CLI의 기본 모델로 바꿔 이어 갑니다. 기록(`run.log`)에 "계정이 지원하지 않는 모델"이라고 남으며, 영상이 만들어지고 있으면 할 일이 없습니다. 세 가지가 모두 안 되면 멈춥니다. 그때는 Codex를 업데이트해 보고, 그래도 같으면 설정 `[models.codex]`의 두 값을 바꿉니다.

1. `uv run jiane-pd setup status`로 설정 파일 경로를 확인하고 그 `settings.toml`을 텍스트 편집기로 엽니다.
2. 파일 끝에 아래를 더합니다. 두 값을 **빈 값**으로 두면 모델을 지정하지 않아 Codex CLI의 기본 모델을 씁니다. 가장 쉬운 방법입니다.

   ```toml
   [models.codex]
   preview = ""
   default = ""
   ```

   특정 모델을 쓰고 싶으면 빈 값 대신 내 계정에서 쓸 수 있는 모델 이름을 두 값에 적습니다. 쓸 수 있는 이름은 Codex CLI의 모델 선택 화면이나 공식 안내에서 확인합니다.

3. 저장하고 `uv run jiane-pd start "<폴더>"`로 이어서 합니다.

`preview`는 장면 사진을 보는 역할(프리뷰어)이 쓰므로 이미지를 읽을 수 있는 모델이어야 합니다. 설정 파일을 고치는 법은 [settings.md](settings.md)의 "설정을 바꾸는 법"에 있습니다.

## "구독이 아닌 인증으로 claude를 부르려 해 멈췄습니다"

지안해PD는 Claude를 구독 로그인으로만 부릅니다. API 키 등으로 요금이 따로 나가는 일을 막으려는 것입니다. 구독이 아닌 인증으로 연결되면 요청을 보내기 전에 멈춥니다.

- **구독으로 쓰려면**: 터미널에서 `claude`를 열고 `/login`을 입력해 구독 계정으로 로그인합니다. 그다음 `uv run jiane-pd start "<폴더>"`로 이어서 합니다.
- **API 키나 다른 제공자로 쓰려면**: 설정 `[claude] subscription_only`를 끕니다. 에이전트에게 "Claude 구독 전용 설정을 꺼 줘"라고 말하면 됩니다. 직접 하려면 `{"subscription_only": false}`를 적은 JSON 파일을 만들어 `uv run jiane-pd setup apply --answers <JSON 파일>`을 실행합니다. 그 뒤로는 쓴 만큼 요금이 나올 수 있습니다.

Codex에는 따로 `[codex] subscription_only`가 있습니다(바로 아래).

## "codex가 ChatGPT 구독으로 로그인되어 있지 않아 멈췄습니다"

Codex도 구독 로그인으로만 부릅니다. API 키 환경 변수(`OPENAI_API_KEY` 등)가 있어도 쓰지 않습니다.

- **구독으로 쓰려면**: 터미널에서 `codex login`으로 ChatGPT 계정에 로그인합니다. `codex login status`가 "Logged in using ChatGPT"를 보여 주면 `uv run jiane-pd start "<폴더>"`로 이어서 합니다.
- **API 키로 쓰려면**: 에이전트에게 "Codex 구독 전용 설정을 꺼 줘"라고 말합니다. 직접 하려면 `{"codex_subscription_only": false}`를 적은 JSON 파일을 만들어 `uv run jiane-pd setup apply --answers <JSON 파일>`을 실행합니다. 그 뒤로는 쓴 만큼 요금이 나올 수 있습니다.

## 렌더가 너무 느릴 때

4K 15~20분 한 편은 그래픽 인코더가 있어도 몇 시간 걸릴 수 있습니다. 그보다 훨씬 느리면(하룻밤이 지나도 render 단계) 아래를 봅니다.

1. **그래픽 인코더를 쓰는지 확인합니다.** `doctor`의 "인코더" 줄이 "선택: libx265"면 CPU로 인코딩하는 중입니다.
   - Windows: 그래픽 드라이버를 제조사의 최신 판으로 올리고 `doctor`를 다시 돌립니다. 다시 돌릴 때마다 인코더를 새로 시험합니다.
   - 그래픽 카드가 아예 없거나 오래된 기기는 방법이 없으니 2번으로 갑니다.
2. **화질을 1080p로 낮춥니다.** 에이전트에게 "화질을 1080p로 바꿔 줘"라고 말합니다. 4K보다 몇 배 빠릅니다.
3. **영상 길이를 줄입니다.** "영상 길이를 5~10분으로 바꿔 줘".
4. **다른 무거운 프로그램을 닫고**, 노트북은 전원을 연결합니다. 절전(잠자기)에 들어가면 그동안 멈춥니다.
5. 작업 폴더가 외장 하드나 네트워크 드라이브, 클라우드 동기화 폴더에 있으면 느립니다. 내장 디스크로 옮깁니다.

참고로 렌더 말고도 오래 걸리는 단계가 있습니다. 처음 실행할 때는 받아쓰기 모델 등을 내려받느라 앞 단계가 오래 걸리고, 에이전트가 장면을 보고 글을 쓰는 단계(preview, story, edit)는 원본이 많을수록 길어집니다. 지금 어느 단계인지는 `uv run jiane-pd status "<폴더>"`로 봅니다.

## 그 밖의 문제

### 멈춘 것 같을 때, 실패했을 때

- `uv run jiane-pd status "<폴더>"`로 상태를 봅니다. "사용 한도 대기"면 에이전트 서비스의 사용 한도에 걸린 것으로, 적힌 시각에 스스로 이어서 합니다. 그대로 두면 됩니다.
- 실패나 중단이면 같은 명령을 다시 실행합니다: `uv run jiane-pd start "<폴더>"`. 끝난 단계는 건너뛰고 멈춘 곳부터 이어 갑니다.
- 같은 곳에서 계속 실패하면 `status`가 알려 주는 로그 파일(주차 폴더의 `_jianepd` 안)을 에이전트에게 보여 주고 원인을 물어봅니다.

### 유튜브 업로드가 중간에 끊겼을 때

`uv run jiane-pd start "<폴더>"`를 다시 실행합니다. 완성본이 그대로면 끊긴 곳부터 이어 올립니다. 시간이 많이 지나 이어 올릴 수 없으면 스스로 처음부터 다시 올립니다.

### "아이 정보가 없습니다. 설치 인터뷰를 먼저 진행하세요"

위 "아이 정보" 항목과 같습니다.

### 주차나 날짜가 이상할 때

- 주차와 D+N은 폴더 이름이 아니라 **영상 파일에 적힌 촬영 시각**으로 계산합니다. 메신저로 받은 영상이나 편집 앱에서 다시 저장한 영상은 촬영 시각이 지워져 파일을 받은 날로 계산될 수 있습니다. 되도록 폰이나 카메라에서 원본 파일을 그대로 옮깁니다.
- 카메라의 시계가 틀리면 날짜도 틀립니다. 카메라의 날짜와 시간을 맞춰 둡니다.
- 한 주의 시작 요일이 생각과 다르면 에이전트에게 "주 시작 요일 바꿔 줘"라고 말합니다.

### 자막의 이름이나 사실이 틀릴 때

- 한 번 틀린 것은 주차 폴더의 `메모.txt`에 바른 사실을 적고 다시 만들거나, 그 자막만 `uv run jiane-pd caption`으로 고칩니다([README](../README.md)의 "완성한 뒤 고치기").
- 주변 사람의 이름이나 호칭이 늘 틀리면 에이전트에게 "○○ 이모 이름 추가해 줘"처럼 말해 설정을 고칩니다.
- 받아쓰기가 이름을 늘 같은 꼴로 잘못 들으면 설정 `[whisper] name_fixes`에 적습니다([settings.md](settings.md)).

### `uv sync`가 실패할 때

- 인터넷 연결을 확인하고 다시 실행합니다. 받다가 끊긴 곳부터 이어 받습니다.
- Intel Mac이나 Windows ARM 기기에서는 필요한 패키지가 없어 설치할 수 없습니다. `doctor`가 맨 위에 경고를 보여 줍니다.
- 디스크 여유가 모자라면 실패합니다. 패키지만 몇 GB이니 넉넉히 비워 둡니다.

### 배경음악이 나오지 않을 때

음원 폴더에 곡이 없거나 배경음악을 꺼 둔 것입니다. `uv run jiane-pd setup show`의 "배경음악" 줄과 `doctor`의 "작업 폴더" 줄(곡 수)을 확인합니다. 곡 수가 0이면 `uv run jiane-pd setup music`으로 기본 음원을 넣어 보고, 기본 음원이 없다고 나오면 [music-library.md](music-library.md)를 따라 직접 넣습니다.
