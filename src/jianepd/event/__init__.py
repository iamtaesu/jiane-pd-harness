"""이벤트 영상: 하루 이틀 찍은 원본을 3~5분짜리 예능 영상으로 만든다(`jiane-pd event …`).

주간 영상과 달리 역할별 에이전트를 부르지 않는다. 사용자와 대화하는 에이전트가 장면을 직접 보고 편집표
(`<폴더>/_jianepd/event/plan.py`)를 쓰고, 이 패키지가 그대로 만든다. 절차와 편집표 형식은
`docs/agent/make-event.md`가 원본이다.

- `plan`: 편집표 읽기와 검사
- `prep`: 소리(wav)와 장면 시트
- `draw`, `cards`: 그림 조각과 제목·날짜·마무리 화면
- `build`, `audio`: 구간 렌더와 소리
- `sheets`: 만든 영상의 확인 시트
- `publish`: 유튜브 비공개 업로드
- `commands`: 명령줄
"""
