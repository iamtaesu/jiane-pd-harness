# 함께 들어 있는 다른 저작물

지안해PD의 코드와 문서는 MIT 라이선스다([LICENSE](LICENSE)). 저장소에는 아래 글꼴, 이미지, 음원이 함께 들어 있으며, 각자의 라이선스와 이용 조건을 따른다.

## 글꼴

| 글꼴 | 파일 | 쓰는 곳 | 출처 | 라이선스 |
| --- | --- | --- | --- | --- |
| Pretendard | `assets/fonts/Pretendard-ExtraBold.otf`, `Pretendard-Bold.otf`, `Pretendard-SemiBold.otf` | 대사 자막, D-Day, 인트로·아웃트로 카드 | https://github.com/orioncactus/pretendard | SIL Open Font License 1.1 ([전문](assets/fonts/Pretendard-OFL.txt)) |
| Jua | `assets/fonts/Jua-Regular.ttf` | 포인트 자막, 말풍선, 장소 카드 | https://fonts.google.com/specimen/Jua | SIL Open Font License 1.1 ([전문](assets/fonts/Jua-OFL.txt)) |

- Pretendard: Copyright (c) 2021, Kil Hyung-jin, with Reserved Font Name Pretendard.
- Jua: Copyright 2018 The Jua Project Authors.

글꼴 파일은 고치지 않고 그대로 넣었다.

## 스티커 이미지

| 저작물 | 파일 | 쓰는 곳 | 출처 | 라이선스 |
| --- | --- | --- | --- | --- |
| Noto Emoji 이미지 | `assets/stickers/*.png` | 가림 스티커, 카드 장식 | https://github.com/googlefonts/noto-emoji | Apache License 2.0 (https://www.apache.org/licenses/LICENSE-2.0) |

파일마다의 이모지 코드는 [assets/stickers/LICENSE.md](assets/stickers/LICENSE.md)에 있다. 이미지는 고치지 않고 그대로 넣었다.

## 배경음악과 효과음

| 저작물 | 파일 | 만든 방법 | 이용 조건 |
| --- | --- | --- | --- |
| 배경음악 15곡 | `music/bgm/` | AI 모델 ACE Music V1 Flash(TimeDomain, Inc.)로 만든 연주곡 | MIT 라이선스가 아니라 아래 조건을 따른다 |
| 효과음 2개 | `music/sfx/` | 코드로 합성 | 이 프로젝트의 MIT 라이선스 |

배경음악은 [ACE Music v1 Flash Community License Agreement](https://huggingface.co/ACE-Music/ACE-Music-V1-Flash/blob/24af681c6be59f85cca8213a898de2e0b854ea04/LICENSE)에 따라 만든 결과물이다. 영상에 쓰거나 파일째 나눠 줄 수 있고 출처를 적을 의무는 없다. 다음은 지켜야 한다.

- 이 곡들로 다른 AI 모델을 학습시키거나 개선하지 않는다(AI가 만든 소리를 가려내는 모델은 예외).
- 실제 음악가의 작품이나 연주인 것처럼 내놓지 않고, 법을 어기거나 남의 권리를 침해하는 데 쓰지 않는다.
- 곡은 있는 그대로 제공하며 보증이 없다.

곡 목록과 라이선스 근거는 [music/README.md](music/README.md)에 있다.

`music/` 폴더에 위 목록에 없는 곡이 있으면 이 저장소를 고쳐 나눠 준 사람이 더 넣은 것이다. 그 곡은 이 프로젝트의 MIT 라이선스가 아니라 각 곡의 이용 조건을 따른다. 크레딧이 있으면 곡 옆의 `.credit.txt`에 있다.

## 들어 있지 않은 것

- 사용자가 직접 받아 음원 폴더에 넣은 음원([docs/music-library.md](docs/music-library.md))의 이용 조건은 받은 곳의 안내를 따른다.
- 실행에 필요한 Python 패키지와 FFmpeg는 설치할 때 따로 받으며 각자의 라이선스를 따른다.
