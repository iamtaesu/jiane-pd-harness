---
name: event-video
description: 지안해PD와 함께 예능 영상·이벤트 영상을 만든다. 키즈카페·키즈펜션·여행·모임·생일처럼 하루 이틀 있었던 일을 찍은 원본 폴더를 3~5분짜리 예능 스타일(제목 화면, 출연진 소개, 예능 자막, 아이 속마음 말풍선, 효과음·배경음악)로 편집한다. "예능 영상 만들어 줘", "이벤트 영상 만들어 줘", "예능 스타일로 편집해 줘", "이벤트 영상으로 편집해 줘", "예능 자막 넣어서 만들어 줘", "/event-video"처럼 예능 영상이나 이벤트 영상을 말하면 이 스킬을 쓴다. 그렇게 만든 영상을 고치거나 비공개로 올려 달라는 말에도 쓴다. 한 주치를 모으는 주간 영상은 jiane-video가 맡는다.
---

# event-video — 예능 영상·이벤트 영상

절차서 `docs/agent/make-event.md`를 처음부터 끝까지 읽고 그 순서대로 따른다. 분석, 편집표(`plan.py`) 형식, 문구와 장면 규칙, 미리보기, 완성본, 고치기, 업로드는 모두 절차서에 있고 이 파일에는 Claude Code에서만 다른 점만 적는다.

설정이 아직 없으면(`uv run jiane-pd setup status --json`의 `configured`가 거짓) 영상을 만들지 않고 `jiane-setup` 스킬(절차서 `docs/agent/setup-interview.md`)로 먼저 간다.

사용자에게 말할 때는 `AGENTS.md`의 "지안해PD에게 맡기는 말투"를 따른다.

## Claude Code에서 다른 점

- 장면 시트(jpg)는 Read 도구로 연다. 여러 장을 한 번에 열고, 한 장도 건너뛰지 않는다.
- 제목이나 아이 이름처럼 고르거나 확인할 것은 AskUserQuestion 도구로 한 번에 묻는다. 자유롭게 적는 답은 대화로 받는다.
- 오래 걸리는 `stage signals`와 `event build`는 Bash의 `run_in_background`로 돌린다. 끝나면 알림이 오므로 기다리는 동안 장면을 보거나 편집표를 쓴다.
- 편집표는 Write 도구로 원본 폴더 안(`_jianepd/event/plan.py`)에 쓴다. 저장소에는 쓰지 않는다.
