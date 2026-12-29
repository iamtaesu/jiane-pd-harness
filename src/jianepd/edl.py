"""편집 목록(`edl.json`) 모델과 규칙 검증·보정.

편집자 에이전트의 초안을 코드가 검증(`validate`)하고, 코드가 고칠 수 있는 위반은 고친다(`fix`).

규칙:
- 이어지는 장면은 나누지 않고 한 컷으로 잇는다. 이웃한 두 구간이 같은 clip·같은 배속이고
  뒤 구간의 `src_in`이 앞 구간의 `src_out`에서 `JOIN_GAP_S`(0.5초) 안이면 한 구간으로 합친다(`merge_segments`:
  자막·말풍선·가림 시각은 합친 구간 기준, 점수는 큰 쪽, id·전환·D-Day는 앞 구간 것).
- 출력 한 컷(트랜지션 사이)은 최대 `max_take_s`(설정 `[edit]`, 15~120초). `transition_in = none`으로 이어진 구간들은 한 컷이다.
  `max_cut_s`(설정, `max_take_s`와 30초 이하)는 작가·편집자에게 알리는 권장 길이일 뿐 강제하지 않는다. 한 구간이 `max_take_s`를 넘을 때만
  말 사이 틈에서 거의 같은 길이로 나누고, 나눈 자리에서 원본 `SPLIT_SKIP_S`(2초)를 건너뛴 뒤(뒤 조각이 말
  한가운데에서 시작하면 그 말이 끝난 틈까지 더 건너뛴다) 잇는다(`split_take`, 같은 장소라 하드컷 + 확대).
- 전환(`_normalize_transitions`): 첫 구간 fade_black, 연속 체인 none, 그 밖에는 날이 바뀌면
  `day_transition_s`(1.2초) slide(새 화면이 오른쪽에서 들어와 왼쪽으로 미는 ffmpeg
  `xfade=transition=slideleft`, 소리는 crossfade와 같은 acrossfade. 겹침·시간표·최소 길이는 crossfade와 똑같이
  다룬다. 예전 edl.json의 날 경계 crossfade는 다음 `fix`에서 slide가 된다), 장소 카드가 바뀌면 `transition_s`(0.75초)
  crossfade, 같은 장소 안은 하드컷(`cut`, 겹침 없음). 장소는 `Rules.place_of`(편집 단계가 story.places로 정함)이다.
  장소가 같거나 어느 쪽이든 모르면 화면 변화율(`Rules.scene_change`, 편집 단계가 분석용 1fps 프레임으로 잰다)이
  `scene_change_ratio`(0.5) 이상이면 crossfade, 작으면 하드컷이다. 잴 수 없으면 장소를 모를
  때는 crossfade, 같을 때는 하드컷이다. 같은 clip·연속 체인은 화면 변화와 상관없이 디졸브하지 않는다. 같은 clip을
  하드컷으로 이으면 뒤 조각을 확대한다(`punch_in`, 번갈아). 편집자가 적은 전환은 코드가 이렇게 다시 정한다(편집자
  스키마에는 slide가 없다).
- crossfade·slide·하드컷으로 이어진 같은 clip의 이웃 구간은 원본에서 `SPLIT_SKIP_S`(2초) 이상 떨어져야 한다(crossfade는
  어긋난 같은 장면이 겹쳐 보이고, 하드컷은 화면이 살짝 튄다). 가까우면 위반(`same_scene`)이고, 고칠 때는 뒤 구간
  시작을 2초 뒤로 민다.
- 배속 구간의 출력 길이는 제한하지 않는다(이동 부분은 길이 제한 없이 `transit_speed`로 보여 준다).
- 연속 체인: 같은 clip에서 원본이 끊기지 않게(앞 `src_out`과 뒤 `src_in` 차 0.05초 이하, `continuous`)
  이어지는 이웃 구간은 배속이 달라도 `transition_in = none`으로 잇는다(같은 배속이면 한 구간으로 합친다). none으로
  이어진 구간들은 한 컷이다. 같은 clip 이웃의 배속이 다르고 원본 틈이 `SPEED_FILL_GAP_S`(3초) 이하이거나 겹치면 빠른
  쪽 구간의 경계를 옮겨 맞닿게 한다(4배속 0~10초 → 1배속 12~30초 사이에 crossfade가 들어갔다). 3초보다
  멀면 crossfade와 같은 장면 떼기를 따른다. 체인 안 구간의 출력이 (그 구간의 램프 수 × `RAMP_S` + `min_visible_s`)보다
  짧으면 빼지 않고 이웃의 배속으로 바꿔 합친다(빼면 같은 장면 안에서 화면이 튄다). 램프는 체인 경계 중 이 구간이 빠른
  쪽이고 배속이 `RAMP_MIN_SPEED`(2) 이상인 곳이다. 체인 경계에서 1배속 구간이 말 한가운데서 시작·끝나면 경계를 배속
  쪽으로 옮겨 말을 1배속에 담고, 길이 줄이기는 체인 가운데에 틈을 만들지 않으며(체인 바깥 끝만 줄이거나 체인 끝의
  배속 구간을 통째로 뺀다), 같은 장면 떼기는 체인을 떼지 않는다. 체인 한 컷이 `max_take_s`를 넘으면 체인 안 가장 긴
  1배속 구간을 `split_take`로 나눈다.
- 속도 램프: 체인 경계에서 배속이 다르고 빠른 쪽이 `RAMP_MIN_SPEED` 이상이면 빠른 쪽 구간 안에서
  `RAMP_S`초(출력) 동안 배속을 선형으로 바꾼다(빠른 → 느린은 빠른 구간 끝, 느린 → 빠른은 처음. `Segment.ramp_*` 칸,
  `fix`의 끝에서 `_fill_ramps`가 채우고 다른 경계의 램프는 지운다). 원본이 모자라면 램프 출력 길이를 같은 비율로
  줄인다. 구간 출력 시각 ↔ 원본 시각 환산은 `Segment.src_at`·`out_at`·`computed_out`에서만 한다.
- 구간 출력은 최소 "앞뒤 겹침 + 온전히 보이는 `min_visible_s`(1.5초)"다(`Rules.min_visible_need`, 겹침은 `overlap_in`:
  양쪽이 0.75초 crossfade면 3.0초, 하드컷 쪽은 0, 첫 구간은 앞 겹침 없음, 마지막 구간은 아웃트로 겹침 0.5초). 모자란
  배속 구간은 빼고, 아니면 원본이 허락하는 만큼 늘리고 안 되면 뺀다(4배속 1.5초 구간이 겹침에 전부 덮였다).
- 전체 길이 = 인트로 + 구간 출력 합 + 아웃트로(카드 길이는 `intro.card_duration`) − 트랜지션 겹침(crossfade 경계의 `overlap_in`, 마지막 컷→아웃트로 0.5초).
  첫 컷은 인트로 끝의 검은 화면에서 페이드인하므로 겹침이 없다. 목표 ± 허용치(`tolerance_s`)이되 설정 최소(`min_s`, 설정
  `target_min_s`)·최대(`max_s`, 설정 `target_max_s`) 밖으로 나가지 않는다(짧음 주는 최소를 보지 않는다).
  이 값들은 `config.length_settings`가 검증해 준다. 넘치면 점수 낮은 구간부터 줄이고(첫 구간과 마지막 구간, plan의 꼭 넣을 장면 `must_include`와 편집 필수
  지침의 반드시 넣을 순간 `must_moments`와 겹치는 구간은 줄이지 않는다), 그래도 최대를 넘으면 반드시 넣을 순간 구간을
  우선순위가 낮은 것(행동 → 대화 → 웃음 → 친구와 어울림)부터 줄인다. 작가 인트로 장면(story의 `intro_moment`,
  `Rules.intro_moment`)의 앞 2초~뒤 3초는 가장 높은 우선순위의 반드시 넣을 순간처럼 지킨다. PD의 꼭 넣을 장면·편집 요청 넣기는 끝까지 줄이지 않는다.
  모자라면 위반으로만 보고한다. 어느 구간과도 겹치지 않게 된 반드시 넣을 순간은 `warnings`에 남긴다.
  길이 줄이기 때문에 빠진 순간(줄이기 직전에는 어느 구간과 겹쳤고 보정이 끝난 뒤에는 겹치지 않는 순간)은 `EDL.dropped`에
  `{kind: moment, clip, src_in, src_out, reason: DROP_MOMENT_LENGTH}`로 남기고, 경고도 그 밖의 빠진 순간과 따로 낸다
  (`missing_moment_warnings`: 검수자는 길이 때문에 뺀 순간을 반려하지 않는다). 다시 고쳐도 순간이 여전히 빠져 있으면
  기록이 남고, 다시 들어왔으면 지운다.
- 마지막 구간 점수가 같은 clip에서 쓴 구간의 최고점보다 2점 이상 낮으면 `EDL.warnings`에 경고를 남긴다(순서는 그대로).
- 영상 리듬(`pace_warnings`, 막지 않음): 화면 글이 `pace_text_gap_s`(20초) 넘게 없는 곳과, `pace_long_take_s`(25초)
  이상 1배속 구간이 `pace_long_take_run`(3)개 넘게 이어진 곳을 `EDL.warnings`에 "영상 리듬" 머리말로 남긴다.
- 코드가 뺀 구간과, 구간을 자르다 밖으로 나가 사라진 자막·말풍선은 조용히 넘기지 않는다: `EDL.dropped`에
  `{kind: segment|caption|bubble, segment, clip, ..., reason}`으로 남기고 `warnings`에 한 줄로 요약한다.
- 순서는 촬영 시각 순(clip 촬영 시각, 같은 clip이면 src_in).
- 아이가 주인공인 구간만 D-Day(clip의 D+N), 어른 구간은 null.
- 꼭 넣을 장면(`must_include`)·반드시 넣을 순간(`must_moments`)은 배속하지 않는다. `speed`가 1보다 큰 구간이 그 범위와
  겹치면 겹친 범위만 1배속 구간으로 떼어 내고(앞뒤 나머지는 원래 배속, 조각은 `none`으로 잇는다. `_unspeed_musts`),
  `warnings`에 배속을 푼 구간 id를 남긴다. 그 뒤의 보정은 그대로 적용된다.
- 제외 구간(민감 장면 중 가리지 못한 곳, 편집 요청의 빼기 범위 `Rules.add_requests`)과 겹치는 부분은 잘라 낸다.
  편집 요청의 넣기 범위는 꼭 넣을 장면처럼 길이를 줄일 때 보호한다.
- 촬영한 날마다 점수 5 이상 소재가 1분 이상 있으면 그날은 최소 1분 들어간다.
- 말하는 중에 자르지 않는다(대화가 이어지고 너무 길지 않으면 그 부분을 남긴다).
  `rules.speech`(clip별 말소리 구간: `speech_align.spans_for`의 VAD 구간을 0.3초 이하 쉼에서 이은 것, `join_spans`.
  받아쓰기 발화 구간은 실제 말보다 길어 쓰지 않는다)가 있으면, 구간 시작·끝이 말 한가운데일 때
  그 말의 시작·끝(±0.2초)까지 한쪽 최대 `SPEECH_EXTEND_S`(4초) 늘린다(제외 구간·같은 clip 다른 구간과 겹치면 늘리지
  않고, 같은 clip 다른 구간에 2초 안으로 다가가도 늘리지 않는다). 구간 사이 crossfade 경계에서는 여유가
  `transition_s + 0.1`초이고, 말이 겹침 안에서 시작·끝나도 늘린다. `max_take_s` 나누기는 경계를 가까운 말 틈(±5초)으로
  옮기고, 길이 줄이기는 말 한가운데면 그 말 앞에서 끊는다.
- 컷 끝 다듬기(`_trim_bad_edges`, 말 늘리기 앞): `Rules.quality`(clip별 초 신호, edit 단계가 signals의 `per_second`로
  채운다)가 있으면 구간 처음·끝 `EDGE_TRIM_S`(3초) 안에서 휙 돌림(`pan` > 0.6이면서 `motion` > 0.6)·흐림(`blur` > 0.6)·
  어두움(`brightness` < 0.08)인 초를 가장자리부터 깎는다. 말소리·반드시 넣을 순간·꼭 넣을 장면·자막과 말풍선이 떠
  있는 초(`t` ~ `t + 표시 시간`), 연속 체인 쪽 끝, 배속 구간은 깎지 않고, 남는 길이가 최소 길이보다 짧아지면
  깎지 않는다. 깎은 것은 `EDL.dropped`에
  `kind: edge`로, 구간 한가운데 1.5초 넘게 이어지는 불량은 `warnings`에 시각과 함께 남긴다.
- 자막 유지(`_hold_screen_text`): 포인트·대사 자막과 말풍선은 다 보일 때까지 장면을 유지한다.
  글의 "다 보이는 끝"은 `t + 표시 시간`(자막 `graphics.caption_duration`, 말풍선 `BUBBLE_SHOW_S`)이고, 여기에 뒤 겹침
  (`overlap_in(segments, i+1)`, 마지막 구간은 아웃트로 겹침)을 더한 길이까지 구간 출력이 이어져야 한다. 모자라면
  1) 구간 끝을 원본이 허락하는 만큼 늘리고(원본 길이·제외 구간·같은 clip 원본 `SPLIT_SKIP_S` 간격·연속 체인·한 컷
  상한·전체 최대 길이를 지킴), 2) 그래도 모자라면 글을 `출력 길이 − 뒤 겹침 − 표시 시간`으로 앞당기고(같은 종류 앞
  글의 다 보이는 끝 + `CAPTION_GAP_S`, 0보다 앞서지 않게), 3) 그래도 안 되면 구간 끝에서 끊고 `warnings`에 남긴다.
  `fix`에서 길이 맞추기 앞에 한 번(늘리기 포함), 끝에서 한 번(앞당기기·경고만) 돈다. 길이 줄이기는 구간 끝을 글의
  다 보이는 끝 + 뒤 겹침보다 짧게 줄이지 않는다(덜 줄이고 다른 구간을 줄이거나, 글이 걸린 뒷부분을 글과 함께 뺀다).
  렌더는 자막을 구간 끝(`until`)에서 끊으므로, 이 맞춤이 없으면 장면 끝 가까이 뜬 자막이 잠깐 보이고 사라진다.

captions·bubbles·covers의 `t`는 구간 출력 기준 초(구간 시작이 0)다. 시간은 소수 셋째 자리까지 반올림한다.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Callable, Literal

from pydantic import BaseModel, Field

from . import config, graphics
from . import intro as intro_mod
from . import profile

TransitionKind = Literal["crossfade", "slide", "cut", "fade_black", "none"]
# 앞 구간과 겹치는 전환(겹침 `overlap_in`). slide는 날이 바뀌는 경계의 슬라이드다
OVERLAP_KINDS = ("crossfade", "slide")
# 렌더가 쓰는 ffmpeg xfade 전환 이름(여기 없는 종류는 fade)
XFADE_NAMES = {"crossfade": "fade", "slide": "slideleft"}

OUTRO_XFADE_S = 0.5  # 마지막 컷 → 아웃트로 crossfade
DAY_TRANSITION_S = 1.2  # 날이 바뀌는 경계의 slide(설정 edit.day_transition_s)
SCENE_CHANGE_RATIO = 0.5  # 화면 변화율이 이 값 이상이면 디졸브(설정 edit.scene_change_ratio)
SCENE_CHANGE_PIXEL_DIFF = 40.0  # 화면 변화율의 바뀐 화소 기준 밝기 차(설정 edit.scene_change_pixel_diff)
FIRST_FADE_S = 0.4  # 인트로 뒤 검은 화면에서 첫 컷 페이드인(겹침 없음)
DAY_MIN_S = 60.0  # 날마다 최소 길이
DAY_MIN_SCORE = 5  # 날마다 최소 규칙을 따지는 소재 점수
DEFAULT_SCORE = 5  # 점수를 모를 때
SPEECH_EXTEND_S = 4.0  # 말 한가운데서 시작·끝나면 이만큼까지 늘려 말을 다 담는다(그보다 길면 그대로)
SPEECH_PAD_S = 0.2
SPEECH_JOIN_GAP_S = 0.3  # 말소리 구간 사이 쉼이 이 이하면 이어지는 말로 본다
SPEECH_EDGE_S = 0.15  # 경계가 말 시작·끝에서 이만큼 안쪽이어야 "한가운데"
SPLIT_SNAP_S = 5.0  # max_take_s 나누기 경계를 옮길 수 있는 범위
SPLIT_SKIP_S = 2.0  # 나눈 자리에서 건너뛰는 원본 길이. crossfade로 이은 같은 clip 구간은 원본에서 이만큼 떨어져야 한다
JOIN_GAP_S = 0.5  # 같은 clip·배속의 이웃 구간 사이가 이 이하면 한 구간으로 합친다
INTRO_GUARD_BEFORE_S = 2.0  # 작가 인트로 장면 지점 앞으로 지킬 원본 초
INTRO_GUARD_AFTER_S = 3.0  # 그 지점 뒤로 지킬 원본 초
INTRO_PRIORITY = 5  # 인트로 장면 보호 범위의 우선순위(반드시 넣을 순간의 친구와 어울림 4보다 높아 마지막까지 남긴다)
INTRO_MOMENT_WHY = "작가 인트로 장면"
MIN_KEEP_S = 3.0  # 길이를 줄일 때 구간을 이보다 짧게 남기지 않는다(그보다 줄여야 하면 뺀다)
LENGTH_PASSES = 3  # 길이 줄이기와 최소 보이는 길이 맞추기를 되풀이하는 최대 횟수
MIN_VISIBLE_S = 1.5  # 구간이 앞뒤 겹침 밖에서 온전히 보여야 하는 최소 길이
CONTINUOUS_S = 0.05  # 같은 clip 이웃 구간의 원본 차가 이 이하면 끊기지 않고 이어진다(연속 체인)
SPEED_FILL_GAP_S = 3.0  # 같은 clip 이웃의 배속이 다르고 원본 틈이 이 이하면 빠른 쪽을 옮겨 트랜지션 없이 잇는다
RAMP_S = 1.0  # 체인 경계에서 빠른 쪽 구간 안에서 속도를 서서히 바꾸는 출력 길이
RAMP_MIN_SPEED = 2.0  # 빠른 쪽이 이 배속 이상일 때만 램프를 넣는다(2배 미만은 atempo로 소리를 살려 서서히 못 바꾼다)
LAST_CUT_DROP = 2  # 마지막 구간 점수가 같은 clip에서 쓴 구간 최고점보다 이만큼 이상 낮으면 경고
# 컷 끝 다듬기(`_trim_bad_edges`): 구간 처음·끝 이 초 안의 불량 초(휙 돌림·흐림·어두움)를 가장자리부터 깎는다
EDGE_TRIM_S = 3.0
BAD_PAN = 0.6  # pan > 이 값이면서 motion > BAD_MOTION이면 휙 돌림
BAD_MOTION = 0.6
BAD_BLUR = 0.6  # blur > 이 값이면 흐림
BAD_DARK = 0.08  # brightness < 이 값이면 어두움
BAD_MIDDLE_S = 1.5  # 구간 한가운데 불량이 이보다 길게 이어지면 경고
BUBBLE_SHOW_S = 2.5  # 말풍선이 떠 있는 시간(렌더 `render.BUBBLE_SHOW_S`가 이 값을 쓴다)
# 영상 리듬 경고(`pace_warnings`, 막지 않음): 화면 글이 이보다 오래 비는 곳(설정 edit.pace_text_gap_s),
# 이 길이 이상 1배속 구간(edit.pace_long_take_s)이 이 개수보다 많이 이어지는 곳(edit.pace_long_take_run)
PACE_TEXT_GAP_S = 20.0
PACE_LONG_TAKE_S = 25.0
PACE_LONG_TAKE_RUN = 3
PACE_WARNING = "영상 리듬"  # 리듬 경고 머리말(검수 단계가 이 머리말 줄을 검수자에게 준다)
EPS = 1e-6


def _r(x: float) -> float:
    return round(float(x) + 0.0, 3)


DROP_TOO_SHORT = "너무 짧음(앞뒤 겹침을 견디지 못함)"
DROP_EXCLUDED = "제외 구간(민감 장면·편집 요청 빼기)에 모두 들어감"
DROP_SAME_SCENE = "같은 장면 겹침을 떼니 너무 짧아짐"
DROP_MIN_VISIBLE = "온전히 보이는 길이가 모자라고 늘릴 수 없음"
DROP_LENGTH = "목표 길이를 넘어 점수 낮은 구간부터 뺌"
DROP_OUTSIDE = "구간을 자르며 구간 밖으로 나감"
DROP_MOMENT_LENGTH = "길이 상한을 넘어 우선순위 낮은 순간부터 뺌"  # `dropped`의 `kind: moment` 항목(반드시 넣을 순간)
MISSING_MOMENT_WARNING = "편집 지침 순간"  # 빠진 순간 경고의 앞말(검수 반려 사유). 뒤에 ` N곳이 영상에 없음: …`
LENGTH_MOMENT_WARNING = "길이 상한 때문에 뺀 순간"  # 길이 때문에 뺀 순간 경고의 앞말. 뒤에 ` N곳(반려 사유 아님): …`
UNSPEED_WARNING = "꼭 넣을 장면·순간과 겹쳐 배속을 푼 구간 "  # 뒤에 `N개: id, id`
DROP_EDGE = "구간 끝의 화면 불량(휙 돌림·흐림·어두움)"


def _drop(drops: list[dict[str, Any]] | None, seg: Any, reason: str) -> None:
    """코드가 뺀 구간 기록(`EDL.dropped`). `drops`가 None이면 기록하지 않는다."""
    if drops is not None:
        drops.append({"kind": "segment", "segment": seg.id, "clip": seg.clip, "src_in": _r(seg.src_in),
                      "src_out": _r(seg.src_out), "reason": reason})


# ---- 모델 ----
class Caption(BaseModel):
    t: float = Field(ge=0)
    text: str
    kind: Literal["point", "dialogue"] = "point"
    dur: float | None = Field(default=None, ge=0)  # 대사를 말한 길이(초, 선택 칸): 표시 시간에 쓴다
    # 대사를 말한 사람(선택 칸): child면 아이 대사 스타일(레몬색 띠), 없거나 adult면 흰 대사 스타일
    who: Literal["child", "adult"] | None = None


class Bubble(BaseModel):
    t: float = Field(ge=0)
    text: str
    anchor: int = Field(ge=1, le=9)
    sfx: str = ""
    who: Literal["child", "adult"] = "child"  # 말하는 사람(작가 선택 칸): 가운데 칸일 때 붙일 얼굴을 고른다


class Cover(BaseModel):
    t: float = Field(ge=0)
    x: float
    y: float
    w: float = Field(ge=0)
    h: float = Field(ge=0)
    sticker: str = ""  # 스티커 파일 이름, 또는 `pixel`(픽셀화)·`blur`(흐림)
    track: int | None = None  # 가림 줄 번호(`가림.txt`). 있으면 렌더가 트랙을 이것으로 나눈다


class Segment(BaseModel):
    id: str
    clip: str
    src_in: float = Field(ge=0)
    src_out: float = Field(ge=0)
    speed: float = Field(default=1.0, ge=1, le=8)
    out_duration: float = 0.0
    dday: int | None = None
    score: int | None = None
    captions: list[Caption] = Field(default_factory=list)
    bubbles: list[Bubble] = Field(default_factory=list)
    covers: list[Cover] = Field(default_factory=list)
    transition_in: TransitionKind = "crossfade"
    # 전환(`fix`가 채운다. 편집자 스키마에는 없다): crossfade 겹침 길이(None이면 설정 transition_s, 날이 바뀌는
    # 경계는 day_transition_s), 같은 clip을 하드컷으로 이은 뒤 조각의 확대(점프컷을 숨긴다)
    transition_s: float | None = Field(default=None, ge=0)
    punch_in: bool = False
    place: str = ""  # 좌측 상단 장소·상황 카드(코드가 story.places로 채운다)
    # 속도 램프(`fix`가 채운다. 편집자 스키마에는 없다): 구간 처음 `ramp_in_s`초(출력) 동안 `ramp_in_from`
    # 배속에서 `speed`로, 끝 `ramp_out_s`초 동안 `speed`에서 `ramp_out_to` 배속으로 선형으로 바뀐다
    ramp_in_s: float = Field(default=0.0, ge=0)
    ramp_in_from: float | None = Field(default=None, ge=1, le=8)
    ramp_out_s: float = Field(default=0.0, ge=0)
    ramp_out_to: float | None = Field(default=None, ge=1, le=8)

    def ramps(self) -> tuple[float, float, float, float]:
        """실제로 쓰는 램프 `(처음 출력 초, 처음 배속, 끝 출력 초, 끝 배속)`. 없는 램프는 길이 0·배속 `speed`.
        원본이 양쪽 램프에 모자라면 두 램프 출력 길이를 같은 비율로 줄인다(상수 배속 부분은 0 이상)."""
        v = self.speed
        ri, fi = (self.ramp_in_s, self.ramp_in_from) if self.ramp_in_s > EPS and self.ramp_in_from else (0.0, v)
        ro, fo = (self.ramp_out_s, self.ramp_out_to) if self.ramp_out_s > EPS and self.ramp_out_to else (0.0, v)
        need = (fi + v) / 2 * ri + (v + fo) / 2 * ro
        length = max(0.0, self.src_out - self.src_in)
        if need > length + EPS:
            k = length / need
            ri, ro = ri * k, ro * k
        return ri, fi, ro, fo

    def _ramp_parts(self) -> tuple[float, float, float, float, float, float, float]:
        """`(ri, fi, ro, fo, 처음 램프 원본 길이, 상수 부분 원본 길이, 상수 부분 출력 길이)`."""
        ri, fi, ro, fo = self.ramps()
        v = self.speed
        a_in = (fi + v) / 2 * ri
        a_out = (v + fo) / 2 * ro
        mid = max(0.0, (self.src_out - self.src_in) - a_in - a_out)
        return ri, fi, ro, fo, a_in, mid, mid / v

    @property
    def has_ramp(self) -> bool:
        ri, _, ro, _ = self.ramps()
        return ri > EPS or ro > EPS

    @property
    def computed_out(self) -> float:
        """램프를 반영한 출력 길이(램프가 없으면 `(src_out − src_in) / speed`)."""
        if not self.has_ramp:
            return _r((self.src_out - self.src_in) / self.speed)
        ri, _, ro, _, _, _, mid_out = self._ramp_parts()
        return _r(ri + mid_out + ro)

    def src_at(self, t: float) -> float:
        """구간 출력 `t`초(구간 시작이 0) → 원본 초. 램프 부분은 선형 배속의 적분. 구간 밖은 끝 배속으로 늘인다."""
        if not self.has_ramp:
            return self.src_in + t * self.speed
        v = self.speed
        ri, fi, ro, fo, a_in, mid, mid_out = self._ramp_parts()
        if t <= 0:
            return self.src_in + t * fi
        if t < ri:
            return self.src_in + fi * t + (v - fi) * t * t / (2 * ri)
        if t <= ri + mid_out:
            return self.src_in + a_in + (t - ri) * v
        tau = t - ri - mid_out
        base = self.src_in + a_in + mid
        if tau < ro:
            return base + v * tau + (fo - v) * tau * tau / (2 * ro)
        return base + (v + fo) / 2 * ro + (tau - ro) * fo

    def out_at(self, src: float) -> float:
        """원본 초 → 구간 출력 초(`src_at`의 역함수. 램프 부분은 2차식의 해)."""
        if not self.has_ramp:
            return (src - self.src_in) / self.speed
        v = self.speed
        ri, fi, ro, fo, a_in, mid, mid_out = self._ramp_parts()
        x = src - self.src_in
        if x <= 0:
            return x / fi
        if x < a_in:
            return _ramp_time(x, fi, (v - fi) / ri)
        if x <= a_in + mid:
            return ri + (x - a_in) / v
        y = x - a_in - mid
        a_out = (v + fo) / 2 * ro
        if y < a_out:
            return ri + mid_out + _ramp_time(y, v, (fo - v) / ro)
        return ri + mid_out + ro + (y - a_out) / fo

    def speed_at(self, t: float) -> float:
        """구간 출력 `t`초의 순간 배속."""
        v = self.speed
        ri, fi, ro, fo, _, _, mid_out = self._ramp_parts() if self.has_ramp else (0, v, 0, v, 0, 0, 0)
        if ri > EPS and t < ri:
            return fi + (v - fi) * max(0.0, t) / ri
        tau = t - ri - mid_out
        if ro > EPS and tau > 0:
            return v + (fo - v) * min(tau, ro) / ro
        return v


def _ramp_time(x: float, s0: float, a: float) -> float:
    """처음 배속 `s0`, 배속 변화율 `a`(출력 초당)로 원본 `x`초를 지나는 데 걸리는 출력 초: a/2·τ² + s0·τ = x의 해
    (a가 0에 가까워도 안정한 꼴)."""
    return 2 * x / (s0 + math.sqrt(max(0.0, s0 * s0 + 2 * a * x)))


class EDL(BaseModel):
    segments: list[Segment] = Field(default_factory=list)
    intro: str | None = "generated"
    outro: str | None = "generated"
    outro_s: float | None = None  # 편집할 때의 아웃트로 카드 길이. 없으면 예전 주차(`intro.settings_for_edl`)
    total_s: float = 0.0
    notes: str = ""
    warnings: list[str] = Field(default_factory=list)  # 코드가 남기는 경고(선택 칸, `fix`가 채운다)
    dropped: list[dict[str, Any]] = Field(default_factory=list)  # 코드가 뺀 구간·자막·말풍선과 이유(선택 칸, `fix`가 채운다)

    def to_json_dict(self) -> dict[str, Any]:
        return self.model_dump(mode="json")


_TIMING_KEYS = ("id", "clip", "src_in", "src_out", "speed", "ramp_in_s", "ramp_in_from", "ramp_out_s", "ramp_out_to")


def timing(seg: Segment | Mapping[str, Any]) -> Segment:
    """시간 환산(`src_at`·`out_at`·`computed_out`)만 쓰려고 구간을 `Segment`로 읽는다. dict이면 시간 칸만
    `Segment.model_validate`로 읽어 자막·트랜지션 같은 다른 칸의 형식에 걸리지 않는다."""
    if isinstance(seg, Segment):
        return seg
    data = {k: seg[k] for k in _TIMING_KEYS if seg.get(k) is not None}
    data.setdefault("src_in", 0.0)
    data.setdefault("src_out", data["src_in"])  # 끝을 모르면 램프 없는 환산만 한다
    return Segment.model_validate({"id": "", "clip": "", **data})


def transit_speedup(settings: Mapping[str, Any] | None) -> bool:
    """설정 `[edit] transit_speedup`(기본 true). false면 이동 구간을 배속하지 않는다."""
    return bool(((settings or {}).get("edit") or {}).get("transit_speedup", True))


def transit_speed(settings: Mapping[str, Any] | None) -> float:
    """프롬프트 규칙 값 `transit_speed`: 설정 `[edit] transit_speed`(기본 4), 이동 배속을 껐으면 1."""
    if not transit_speedup(settings):
        return 1.0
    return float(((settings or {}).get("edit") or {}).get("transit_speed", 4))


RAMP_FIELDS = ("ramp_in_s", "ramp_in_from", "ramp_out_s", "ramp_out_to")


def flatten_speed(edl: EDL | Mapping[str, Any]) -> dict[str, Any]:
    """모든 구간의 `speed`를 1로 만들고 램프 칸을 지운 새 dict(이동 배속 끔, `fix` 앞에서 부른다).
    `out_duration`은 `fix`가 다시 잰다."""
    data = edl.model_dump() if isinstance(edl, EDL) else dict(edl)
    segments = []
    for seg in data.get("segments") or []:
        if isinstance(seg, Mapping):
            seg = {k: v for k, v in seg.items() if k not in RAMP_FIELDS}
            seg["speed"] = 1.0
        segments.append(seg)
    data["segments"] = segments
    return data


def as_edl(edl: EDL | Mapping[str, Any]) -> EDL:
    """dict이면 모델로 읽는다. 모델이면 복사본."""
    if isinstance(edl, EDL):
        return edl.model_copy(deep=True)
    return EDL.model_validate(dict(edl))


# ---- 규칙 값 ----
@dataclass
class SceneWindow:
    start: float
    end: float
    child_main: bool
    adult_only: bool
    highlight: float


@dataclass
class Rules:
    """검증·보정 규칙 값과 이번 주 사실(제외 구간, 창 판정, 날마다 최소 규칙 대상)."""

    max_cut_s: float = config.MAX_CUT_DEFAULT_S  # 권장 장면 길이(작가·편집자에게 알릴 뿐 강제하지 않음)
    max_take_s: float = config.MAX_TAKE_DEFAULT_S  # 한 컷 상한: 이보다 긴 구간만 나눈다
    transition_s: float = 0.75
    day_transition_s: float = DAY_TRANSITION_S
    clip_dates: dict[str, str] = field(default_factory=dict)  # clip → 촬영일(날이 바뀌는 경계를 가린다)
    # 구간 → 장소 카드 글(같은 장소 안은 하드컷). None이면 `Segment.place`. 장소가 같거나 모르면 화면 변화율로 정한다
    place_of: Callable[[Segment], str] | None = None
    # (앞 구간, 뒤 구간) → 화면 변화율(0~1) 또는 None(잴 수 없음). 편집 단계가 분석용 프레임으로 채운다
    scene_change: Callable[[Segment, Segment], float | None] | None = None
    scene_change_ratio: float = SCENE_CHANGE_RATIO  # 화면 변화율이 이 값 이상이면 디졸브
    scene_change_pixel_diff: float = SCENE_CHANGE_PIXEL_DIFF  # 화소 밝기 차(0~255)가 이 값을 넘으면 바뀐 화소
    target_s: float | None = None
    tolerance_s: float = config.TARGET_TOLERANCE_DEFAULT_S
    intro_s: float = intro_mod.INTRO_S  # 기본 생성 카드 길이. from_settings는 설정의 실제 카드 길이를 쓴다
    outro_s: float = intro_mod.OUTRO_S
    outro_xfade_s: float = OUTRO_XFADE_S
    day_min_s: float = DAY_MIN_S
    min_visible_s: float = MIN_VISIBLE_S  # 앞뒤 겹침 밖에서 온전히 보이는 최소 길이
    child_name: str = ""  # 위반 메시지에 쓰는 아이 이름(빈 값이면 "아이")
    exclude: dict[str, list[tuple[float, float]]] = field(default_factory=dict)
    windows: dict[str, list[SceneWindow]] = field(default_factory=dict)
    day_min_dates: set[str] = field(default_factory=set)
    speech: dict[str, list[tuple[float, float]]] = field(default_factory=dict)  # clip별 말소리 구간(원본 초)
    must_include: dict[str, list[tuple[float, float]]] = field(default_factory=dict)  # clip별 꼭 넣을 범위(plan)
    # clip별 편집 필수 지침의 반드시 넣을 순간 `(시작, 끝, 우선순위, 까닭)`(plan의 must_moments)
    must_moments: dict[str, list[tuple[float, float, int, str]]] = field(default_factory=dict)
    # 작가 인트로 장면 `(clip, 원본 초)`(story의 intro_moment). 그 앞 `INTRO_GUARD_BEFORE_S`~뒤 `INTRO_GUARD_AFTER_S`초를
    # 가장 높은 우선순위의 반드시 넣을 순간처럼 지킨다
    intro_moment: tuple[str, float] | None = None
    min_s: float | None = None  # 전체 길이 하한(설정 target_min_s). 목표가 이보다 작으면(짧음) 보지 않는다
    max_s: float | None = None  # 전체 길이 상한(설정 target_max_s)
    # clip별 초 신호 `[{t, blur, brightness, motion, pan}]`(edit 단계가 signals의 per_second로 채운다. 없으면 컷 끝을
    # 다듬지 않는다)
    quality: dict[str, list[dict[str, float]]] = field(default_factory=dict)
    pace_text_gap_s: float = PACE_TEXT_GAP_S  # 화면 글이 이보다 오래 비면 리듬 경고
    pace_long_take_s: float = PACE_LONG_TAKE_S  # 이 길이 이상 1배속 구간이
    pace_long_take_run: int = PACE_LONG_TAKE_RUN  # 이 개수보다 많이 이어지면 리듬 경고

    def is_fixed_must(self, seg: Segment) -> bool:
        """구간이 꼭 넣을 장면(PD·편집 요청 넣기) 범위와 겹치는지. 이 구간은 끝까지 줄이지 않는다."""
        return any(_overlap(seg.src_in, seg.src_out, a, b) > EPS for a, b in self.must_include.get(seg.clip, []))

    def clip_moments(self, clip: str) -> list[tuple[float, float, int, str]]:
        """clip의 반드시 넣을 순간과 작가 인트로 장면 보호 범위(`intro_moment`, 우선순위 `INTRO_PRIORITY`)."""
        out = list(self.must_moments.get(clip, []))
        if self.intro_moment is not None and str(self.intro_moment[0]) == clip:
            t = float(self.intro_moment[1])
            out.append((_r(max(0.0, t - INTRO_GUARD_BEFORE_S)), _r(t + INTRO_GUARD_AFTER_S), INTRO_PRIORITY,
                        INTRO_MOMENT_WHY))
        return out

    def moment_ranges(self, seg: Segment) -> list[tuple[float, float, int, str]]:
        """구간과 겹치는 반드시 넣을 순간(작가 인트로 장면 보호 범위 포함)."""
        return [m for m in self.clip_moments(seg.clip) if _overlap(seg.src_in, seg.src_out, m[0], m[1]) > EPS]

    def moment_priority(self, seg: Segment) -> int:
        """구간과 겹치는 반드시 넣을 순간(작가 인트로 장면 포함)의 가장 높은 우선순위(없으면 0)."""
        return max((p for a, b, p, _ in self.moment_ranges(seg)), default=0)

    def is_must(self, seg: Segment) -> bool:
        """구간이 꼭 넣을 장면 범위나 반드시 넣을 순간과 겹치는지."""
        return self.is_fixed_must(seg) or self.moment_priority(seg) > 0

    def accept_bounds(self) -> tuple[float, float] | None:
        """통과 기준 전체 길이 `(하한, 상한)`: 설정 최소·최대(`target_min_s`~`target_max_s`). 목표 ±허용치는 맞추려는 목표일 뿐
        통과 기준이 아니다. 짧음 주(목표가 최소보다 작음)는 하한이 목표 −허용치다. 최소·최대가 없으면 목표 ±허용치."""
        if self.target_s is None:
            return None
        if self.min_s is None and self.max_s is None:
            return self.length_bounds()
        lo = self.min_s if self.min_s is not None and self.target_s >= self.min_s - EPS else self.target_s - self.tolerance_s
        hi = self.max_s if self.max_s is not None else self.target_s + self.tolerance_s
        return _r(lo), _r(hi)

    def length_bounds(self) -> tuple[float, float] | None:
        """맞추려는 전체 길이 `(하한, 상한)`: 목표 ±허용치를 설정 최소·최대 안으로(목표가 최소보다 작으면 하한은 그대로).
        길이 줄이기가 이 상한을 넘을 때 시작한다. 통과 여부는 `accept_bounds`가 정한다."""
        if self.target_s is None:
            return None
        lo = self.target_s - self.tolerance_s
        hi = self.target_s + self.tolerance_s
        if self.min_s is not None and self.target_s >= self.min_s - EPS:
            lo = max(lo, self.min_s)
        if self.max_s is not None:
            hi = min(hi, self.max_s)
        return _r(lo), _r(hi)

    def add_requests(self, exclude: Mapping[str, Sequence[tuple[float, float]]] | None = None,
                     must: Iterable[Mapping[str, Any]] = ()) -> Rules:
        """편집 요청(`edit_requests`)을 더한다: 빼기 범위는 제외 구간에, 넣기(`{clip, start, end}`)는 꼭 넣을
        장면에. 제외 구간은 `fix`가 잘라 내고 `validate`가 검사하며, 꼭 넣을 장면은 길이를 줄일 때 보호한다."""
        for clip, ranges in (exclude or {}).items():
            self.exclude.setdefault(str(clip), []).extend((float(a), float(b)) for a, b in ranges)
        for m in must:
            self.must_include.setdefault(str(m["clip"]), []).append((float(m["start"]), float(m["end"])))
        return self

    @property
    def min_segment_s(self) -> float:
        """crossfade 앞뒤 겹침을 견디는 최소 구간 길이."""
        return 2 * self.transition_s

    def min_visible_need(self, segments: Sequence[Segment], i: int, outro: bool = True) -> float:
        """`segments[i]`의 최소 출력 길이: 앞 겹침 + 온전히 보이는 `min_visible_s` + 뒤 겹침.

        앞 겹침은 crossfade로 들어올 때 `transition_s`(첫 구간의 fade_black·이어지는 none은 0), 뒤 겹침은 다음
        구간이 crossfade로 들어오면 `transition_s`, 마지막 구간이면 아웃트로 겹침 `outro_xfade_s`(아웃트로가 없으면 0).
        양쪽이 crossfade면 0.75 + 1.5 + 0.75 = 3.0초.
        """
        before = overlap_in(segments, i, self.transition_s)
        if i + 1 < len(segments):
            after = overlap_in(segments, i + 1, self.transition_s)
        else:
            after = self.outro_xfade_s if outro else 0.0
        return _r(before + self.min_visible_s + after)

    @classmethod
    def from_settings(
        cls,
        settings: Mapping[str, Any] | None = None,
        *,
        target_s: float | None = None,
        plan: Mapping[str, Any] | None = None,
        scenes: Mapping[str, Any] | Sequence[Mapping[str, Any]] | None = None,
        sensitive: Mapping[str, Mapping[str, Any]] | None = None,
        manifest: Mapping[str, Any] | None = None,
        story: Mapping[str, Any] | None = None,
        **overrides: Any,
    ) -> Rules:
        """설정의 `edit` 값, plan의 `target_s`, scenes 창 판정, sensitive의 `exclude`로 규칙을 만든다.

        인트로·아웃트로 길이는 `intro.card_duration`(설정 `[style]` 카드 파일 길이, `generated`면 만든 카드 길이)이다.

        `manifest`와 `scenes`가 있으면 날마다 최소 규칙 대상 날짜도 계산한다. `story`의 `intro_moment`(`{clip, t}`,
        선택 칸)는 줄이기에서 지킬 작가 인트로 장면이 된다.
        """
        edit = dict((settings or {}).get("edit") or {})
        lengths = config.length_settings(settings)  # 컷 길이·완성 영상 길이(틀린 값이면 SettingsError)
        kw: dict[str, Any] = {
            "max_cut_s": lengths.max_cut_s,
            "max_take_s": lengths.max_take_s,
            "transition_s": float(edit.get("transition_s", 0.75)),
            "day_transition_s": float(edit.get("day_transition_s", DAY_TRANSITION_S)),
            "scene_change_ratio": float(edit.get("scene_change_ratio", SCENE_CHANGE_RATIO)),
            "scene_change_pixel_diff": float(edit.get("scene_change_pixel_diff", SCENE_CHANGE_PIXEL_DIFF)),
            "tolerance_s": lengths.tolerance_s,
            "min_s": lengths.target_min_s,
            "max_s": lengths.target_max_s,
            "intro_s": intro_mod.card_duration(settings, "intro"),
            "outro_s": intro_mod.card_duration(settings, "outro"),
            "child_name": profile.child_name(settings),
            "pace_text_gap_s": float(edit.get("pace_text_gap_s", PACE_TEXT_GAP_S)),
            "pace_long_take_s": float(edit.get("pace_long_take_s", PACE_LONG_TAKE_S)),
            "pace_long_take_run": int(edit.get("pace_long_take_run", PACE_LONG_TAKE_RUN)),
        }
        if target_s is None and plan is not None and plan.get("target_s") is not None:
            target_s = float(plan["target_s"])
        kw["target_s"] = target_s
        must: dict[str, list[tuple[float, float]]] = {}
        for m in (plan or {}).get("must_include") or []:
            must.setdefault(str(m["clip"]), []).append((float(m["start"]), float(m["end"])))
        kw["must_include"] = must
        moments: dict[str, list[tuple[float, float, int, str]]] = {}
        for m in (plan or {}).get("must_moments") or []:
            moments.setdefault(str(m["clip"]), []).append(
                (float(m["start"]), float(m["end"]), int(m.get("priority") or 1), str(m.get("why") or "")))
        kw["must_moments"] = moments
        kw["intro_moment"] = intro_point(story)
        if scenes is not None:
            kw["windows"] = scene_windows(scenes)
        if sensitive:
            kw["exclude"] = {
                clip: [(float(s), float(e)) for s, e in (data.get("exclude") or [])] for clip, data in sensitive.items()
            }
        if manifest is not None:
            kw["clip_dates"] = {str(c["id"]): str(c["date"]) for c in manifest.get("clips", [])
                                if c.get("id") is not None and c.get("date")}
        if manifest is not None and scenes is not None:
            kw["day_min_dates"] = day_min_dates(manifest, kw["windows"], overrides.get("day_min_s", DAY_MIN_S))
        kw.update(overrides)
        return cls(**kw)


def intro_point(story: Mapping[str, Any] | None) -> tuple[str, float] | None:
    """story의 작가 인트로 장면 `intro_moment`(`{clip, t}`)를 `(clip, 원본 초)`로. 없거나 잘못된 꼴이면 None."""
    moment = (story or {}).get("intro_moment")
    if not isinstance(moment, Mapping) or moment.get("clip") is None or moment.get("t") is None:
        return None
    try:
        return str(moment["clip"]), float(moment["t"])
    except (TypeError, ValueError):
        return None


def scene_windows(scenes: Mapping[str, Any] | Sequence[Mapping[str, Any]]) -> dict[str, list[SceneWindow]]:
    """`scenes.json`(`{windows: [...]}` 또는 창 목록)을 clip별 창 목록으로."""
    rows = scenes.get("windows", []) if isinstance(scenes, Mapping) else scenes
    out: dict[str, list[SceneWindow]] = {}
    for w in rows:
        out.setdefault(str(w["clip"]), []).append(
            SceneWindow(
                start=float(w["start"]),
                end=float(w["end"]),
                child_main=bool(w.get("child_main", False)),
                adult_only=bool(w.get("adult_only", False)),
                highlight=float(w.get("highlight", 0) or 0),
            )
        )
    for ws in out.values():
        ws.sort(key=lambda w: w.start)
    return out


def day_min_dates(manifest: Mapping[str, Any], windows: Mapping[str, Sequence[SceneWindow]],
                  min_s: float = DAY_MIN_S, min_score: float = DAY_MIN_SCORE) -> set[str]:
    """점수 `min_score` 이상 소재가 `min_s` 이상 있는 촬영 날짜(`YYYY-MM-DD`)."""
    per_day: dict[str, float] = {}
    for clip in manifest.get("clips", []):
        total = sum(w.end - w.start for w in windows.get(clip["id"], []) if w.highlight >= min_score)
        per_day[clip["date"]] = per_day.get(clip["date"], 0.0) + total
    return {d for d, s in per_day.items() if s >= min_s - EPS}


# ---- 위반 ----
@dataclass
class Violation:
    code: str
    message: str
    segment: str | None = None
    fixable: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, "segment": self.segment, "fixable": self.fixable}


# ---- 순수 함수 ----
def _start_after(a: float, spans: Sequence[tuple[float, float]], pad: float) -> float:
    """`a`가 말 한가운데면 그 말이 끝난 틈으로 더 건너뛴 시작(말 끝 + `pad`, 다음 말이 가까우면 틈 가운데)."""
    sp = _speech_at(a, spans)
    if not sp:
        return a
    nxt = [s for s, _ in spans if s > sp[1] + EPS]
    end = sp[1] + pad
    if nxt:
        end = min(end, (sp[1] + nxt[0]) / 2)
    return max(a, end)


def _cut_points(spans: Sequence[tuple[float, float]], pad: float) -> list[float]:
    """나눌 끝으로 쓸 말 사이 틈: 말 끝 + `pad`(crossfade 동안 말이 흐려지지 않게. 다음 말 한가운데로 들어가면
    틈 가운데)."""
    return [e1 + pad if e1 + pad <= s2 + SPEECH_EDGE_S else (e1 + s2) / 2
            for (_, e1), (s2, _) in zip(spans, spans[1:])]


def split_take(src_in: float, src_out: float, speed: float = 1.0,
               max_take: float = config.MAX_TAKE_DEFAULT_S, *,
               skip: float = SPLIT_SKIP_S, spans: Sequence[tuple[float, float]] = (),
               min_len: float = 1.5, pad: float = 0.85) -> list[tuple[float, float]]:
    """출력 `max_take`초를 넘는 원본 구간을 거의 같은 길이 조각으로 나눈다. 원본 시각 `(in, out)` 목록.

    `max_take` 이하면 나누지 않는다. 나눈 자리에서는 원본 `skip`초를 건너뛴다(같은 장면이 crossfade 동안 겹쳐
    보이지 않게). 말소리 구간 `spans`가 있으면 조각 끝이 말 한가운데일 때 가까운 말 틈(±`SPLIT_SNAP_S`)으로 옮기고,
    뒤 조각 시작이 말 한가운데면 그 말이 끝난 틈까지 더 건너뛴다. 조각 출력 길이는 `min_len`~`max_take`.
    """
    if src_out <= src_in:
        return []
    if (src_out - src_in) / speed <= max_take + EPS:
        return [(_r(src_in), _r(src_out))]
    first = max(2, math.ceil((src_out - src_in) / speed / max_take - EPS))
    for use_spans in ((True, False) if spans else (False,)):
        for n in range(first, first + 20):
            parts = _try_split(src_in, src_out, speed, max_take, n, skip, spans if use_spans else (), min_len, pad)
            if parts:
                return parts
    return [(_r(src_in), _r(src_out))]


def _try_split(src_in: float, src_out: float, speed: float, max_take: float, n: int, skip: float,
               spans: Sequence[tuple[float, float]], min_len: float, pad: float) -> list[tuple[float, float]] | None:
    points = _cut_points(spans, pad) if spans else []
    parts: list[tuple[float, float]] = []
    a = _r(src_in)
    for k in range(n - 1):
        m = n - k
        p = (src_out - a - (m - 1) * skip) / m
        if p <= 0:
            return None
        b = a + p
        if spans and _speech_at(b, spans):
            near = [c for c in points if abs(c - b) <= SPLIT_SNAP_S
                    and min_len - EPS <= (c - a) / speed <= max_take + EPS]
            if near:
                b = min(near, key=lambda c: abs(c - b))
        b = _r(b)
        parts.append((a, b))
        a = _r(b + skip)
        if spans:
            a = _r(_start_after(a, spans, pad))
        if a >= src_out - EPS:
            return None
    parts.append((a, _r(src_out)))
    if all(min_len - EPS <= (y - x) / speed <= max_take + EPS for x, y in parts):
        return parts
    return None


def subtract_ranges(start: float, end: float, ranges: Iterable[Sequence[float]]) -> list[tuple[float, float]]:
    """[start, end]에서 `ranges`를 뺀 나머지 구간들."""
    pieces = [(start, end)]
    for s, e in sorted((float(a), float(b)) for a, b in ranges):
        nxt = []
        for a, b in pieces:
            if e <= a or s >= b:
                nxt.append((a, b))
                continue
            if s > a:
                nxt.append((a, s))
            if e < b:
                nxt.append((e, b))
        pieces = nxt
    return [(a, b) for a, b in pieces if b - a > EPS]


def _overlap(a0: float, a1: float, b0: float, b1: float) -> float:
    return max(0.0, min(a1, b1) - max(a0, b0))


def overlap_in(segments: Sequence[Segment | Mapping[str, Any]], i: int, default: float) -> float:
    """`segments[i]`가 앞 구간과 겹치는 길이: crossfade·slide로 들어오면 그 구간의 `transition_s`(없으면 `default`,
    설정 transition_s), 첫 구간·하드컷(cut)·none·fade_black은 0. 렌더·검수·음향이 같은 값을 쓴다."""
    if i <= 0:
        return 0.0
    seg = segments[i]
    kind = seg.get("transition_in", "crossfade") if isinstance(seg, Mapping) else seg.transition_in
    if kind not in OVERLAP_KINDS:
        return 0.0
    own = seg.get("transition_s") if isinstance(seg, Mapping) else seg.transition_s
    return float(default) if own is None else float(own)


def total_duration(edl: EDL, rules: Rules) -> float:
    """인트로·아웃트로 포함, 트랜지션 겹침을 뺀 전체 길이."""
    total = 0.0
    for i, seg in enumerate(edl.segments):
        total += seg.computed_out
        total -= overlap_in(edl.segments, i, rules.transition_s)
    if edl.intro:
        total += rules.intro_s
    if edl.outro:
        total += rules.outro_s
        if edl.segments:
            total -= rules.outro_xfade_s
    return _r(total)


def cuts(edl: EDL) -> list[list[Segment]]:
    """출력 컷(트랜지션 사이) 목록. `none`으로 이어진 구간들은 한 컷이다."""
    out: list[list[Segment]] = []
    for i, seg in enumerate(edl.segments):
        if i > 0 and seg.transition_in == "none" and out:
            out[-1].append(seg)
        else:
            out.append([seg])
    return out


def _clips(manifest: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    return {c["id"]: c for c in manifest.get("clips", [])}


def _order_key(clips: Mapping[str, Mapping[str, Any]]):
    index = {cid: i for i, cid in enumerate(clips)}

    def key(seg: Segment) -> tuple:
        clip = clips.get(seg.clip)
        when = str(clip.get("captured_at", "")) if clip else ""
        return (when, index.get(seg.clip, len(index)), seg.src_in)

    return key


def child_ratio(seg: Segment, rules: Rules) -> float | None:
    """구간 원본 범위 중 아이가 주인공인 창의 비율. 아이 창과 어른만 나오는 창만 센다: 풍경·공연처럼 둘 다
    아닌 창은 빼고 본다(예: 풍경 20초+아이 10초 구간에 D-Day가 빠지지 않게). 판정이 없으면 None."""
    covered = child = 0.0
    for w in rules.windows.get(seg.clip, []):
        ov = _overlap(seg.src_in, seg.src_out, w.start, w.end)
        if ov <= 0:
            continue
        if w.child_main and not w.adult_only:
            child += ov
            covered += ov
        elif w.adult_only:
            covered += ov
    return None if covered <= EPS else child / covered


def expected_dday(seg: Segment, clip: Mapping[str, Any] | None, rules: Rules) -> tuple[bool, int | None]:
    """(판정 가능 여부, 기대 D-Day). 판정 창이 없으면 (False, None)."""
    ratio = child_ratio(seg, rules)
    if ratio is None or clip is None:
        return False, None
    return True, (int(clip["d_plus"]) if ratio >= 0.5 else None)


def scene_score(seg: Segment, rules: Rules) -> int | None:
    """겹치는 창 하이라이트 점수의 겹침 가중 평균(반올림). 창이 없으면 None."""
    num = den = 0.0
    for w in rules.windows.get(seg.clip, []):
        ov = _overlap(seg.src_in, seg.src_out, w.start, w.end)
        num += ov * w.highlight
        den += ov
    return None if den <= EPS else int(round(num / den))


def _day_totals(edl: EDL, clips: Mapping[str, Mapping[str, Any]]) -> dict[str, float]:
    out: dict[str, float] = {}
    for seg in edl.segments:
        clip = clips.get(seg.clip)
        if clip is not None:
            out[clip["date"]] = out.get(clip["date"], 0.0) + seg.computed_out
    return out


# ---- 검증 ----
def validate(edl: EDL | Mapping[str, Any], manifest: Mapping[str, Any], rules: Rules) -> list[Violation]:
    """규칙 위반 목록. 비어 있으면 통과."""
    edl = as_edl(edl)
    clips = _clips(manifest)
    v: list[Violation] = []

    if not edl.segments:
        v.append(Violation("empty", "구간이 하나도 없습니다", fixable=False))

    for i, seg in enumerate(edl.segments):
        clip = clips.get(seg.clip)
        if clip is None:
            v.append(Violation("unknown_clip", f"manifest에 없는 clip {seg.clip}", seg.id))
            continue
        if seg.src_out <= seg.src_in + EPS:
            v.append(Violation("bad_range", f"src_out({seg.src_out}) ≤ src_in({seg.src_in})", seg.id))
            continue
        dur = float(clip.get("duration_s") or 0)
        if dur and seg.src_out > dur + 0.01:
            v.append(Violation("bad_range", f"src_out({seg.src_out})이 원본 길이({dur})를 넘습니다", seg.id))
        if abs(seg.out_duration - seg.computed_out) > 0.01:
            v.append(Violation("out_duration", f"out_duration {seg.out_duration} ≠ 계산값(배속·램프 반영) {seg.computed_out}", seg.id))
        need = rules.min_visible_need(edl.segments, i, bool(edl.outro))
        if seg.computed_out < need - EPS:
            v.append(Violation("too_short_segment", f"출력 {seg.computed_out}초 < 최소 {need:g}초(앞뒤 겹침 + 온전히 보이는 "
                                                    f"{rules.min_visible_s:g}초)", seg.id))
        for s, e in rules.exclude.get(seg.clip, []):
            if _overlap(seg.src_in, seg.src_out, s, e) > EPS:
                v.append(Violation("excluded", f"제외 구간 {s}~{e}초와 겹칩니다", seg.id))
                break
        known, want = expected_dday(seg, clip, rules)
        if known and want is None and seg.dday is not None:
            v.append(Violation("dday_adult", "어른 구간인데 D-Day가 있습니다(null이어야 함)", seg.id))
        elif known and want is not None and seg.dday is None:
            v.append(Violation("dday_missing", f"{rules.child_name or '아이'} 구간인데 D-Day가 없습니다(D+{want})", seg.id))
        elif seg.dday is not None and seg.dday != int(clip["d_plus"]):
            v.append(Violation("dday_wrong", f"D-Day {seg.dday} ≠ clip의 D+{clip['d_plus']}", seg.id))
        expected_tr = "fade_black" if i == 0 else None
        if expected_tr and seg.transition_in != expected_tr:
            v.append(Violation("transition", "첫 구간은 fade_black이어야 합니다", seg.id))
        elif i > 0 and seg.transition_in == "fade_black":
            v.append(Violation("transition", "fade_black은 첫 구간에만 씁니다", seg.id))
        elif i > 0 and seg.transition_in == "none" and not continuous(edl.segments[i - 1], seg):
            v.append(Violation("transition", "none은 같은 원본이 바로 이어질 때만 씁니다", seg.id))
        if i > 0 and seg.transition_in in (*OVERLAP_KINDS, "cut") and same_scene(edl.segments[i - 1], seg):
            gap = seg.src_in - edl.segments[i - 1].src_out
            v.append(Violation("same_scene", f"같은 장면이 겹쳐 보임: 앞 구간과 원본 간격 {gap:.3f}초 < {SPLIT_SKIP_S:g}초",
                               seg.id))

    for cut in cuts(edl):
        length = sum(s.computed_out for s in cut)
        if length > rules.max_take_s + EPS:
            v.append(Violation("cut_too_long", f"한 컷 {length:.3f}초 > {rules.max_take_s:g}초", cut[0].id))

    key = _order_key(clips)
    keys = [key(s) for s in edl.segments]
    for i in range(1, len(keys)):
        if keys[i] < keys[i - 1]:
            v.append(Violation("order", "촬영 시각 순서가 아닙니다", edl.segments[i].id))
            break

    totals = _day_totals(edl, clips)
    for day in sorted(rules.day_min_dates):
        have = totals.get(day, 0.0)
        if have < rules.day_min_s - EPS:
            v.append(Violation("day_min", f"{day}: {have:.1f}초 < 최소 {rules.day_min_s:.0f}초", fixable=False))

    total = total_duration(edl, rules)
    if abs(edl.total_s - total) > 0.01:
        v.append(Violation("total_s", f"total_s {edl.total_s} ≠ 계산값 {total}"))
    bounds = rules.accept_bounds()
    if bounds is not None:
        lo, hi = bounds
        if total > hi + EPS:
            v.append(Violation("too_long", f"전체 {total}초 > 허용 상한 {hi}초(목표 {rules.target_s}초)"))
        elif total < lo - EPS:
            v.append(Violation("too_short", f"전체 {total}초 < 허용 하한 {lo}초(목표 {rules.target_s}초)", fixable=False))
    return v


def continuous(prev: Segment, seg: Segment) -> bool:
    """같은 clip에서 원본이 끊기지 않게 이어지는가(앞 `src_out`과 뒤 `src_in` 차 `CONTINUOUS_S` 이하, 배속 무관).
    이렇게 이어지는 구간들이 연속 체인이고 `transition_in = none`으로 잇는다."""
    return prev.clip == seg.clip and abs(prev.src_out - seg.src_in) <= CONTINUOUS_S + EPS


def _contiguous(prev: Segment, seg: Segment) -> bool:
    """`continuous`이고 배속도 같은가(한 구간으로 합칠 수 있다)."""
    return continuous(prev, seg) and abs(prev.speed - seg.speed) < EPS


def _chain_link(prev: Segment, seg: Segment) -> bool:
    """배속이 다른 연속 체인 경계인가."""
    return continuous(prev, seg) and abs(prev.speed - seg.speed) > EPS


def _clear_ramps(seg: Segment) -> None:
    seg.ramp_in_s, seg.ramp_in_from, seg.ramp_out_s, seg.ramp_out_to = 0.0, None, 0.0, None


def _remap_overlays(old: Segment, seg: Segment) -> None:
    """램프가 바뀐 구간의 자막·말풍선·가림 시각을 같은 원본 시각으로 옮긴다."""
    if old.ramps() == seg.ramps():
        return
    for name in ("captions", "bubbles", "covers"):
        setattr(seg, name, [it.model_copy(update={"t": _r(max(0.0, seg.out_at(old.src_at(it.t))))})
                            for it in getattr(seg, name)])


def _ramp_link(prev: Segment, seg: Segment) -> bool:
    """`prev` → `seg` 경계에 램프를 넣는가: none으로 이어진 연속 체인 경계이고 배속이 다르며 빠른 쪽이
    `RAMP_MIN_SPEED` 이상."""
    return (seg.transition_in == "none" and _chain_link(prev, seg)
            and max(prev.speed, seg.speed) >= RAMP_MIN_SPEED - EPS)


def _fill_ramps(segments: Sequence[Segment]) -> None:
    """체인 경계마다 빠른 쪽 구간 안에 `RAMP_S`초 램프를 채운다(빠른 → 느린이면 빠른 구간 끝, 느린 → 빠른이면
    빠른 구간 처음). 원본이 양쪽 램프에 모자라면 램프 출력 길이를 같은 비율로 줄인다. 체인이 아닌 경계, 같은 배속
    경계, 2배 미만 경계의 램프는 지운다."""
    before = [seg.model_copy() for seg in segments]
    for seg in segments:
        _clear_ramps(seg)
    for prev, seg in zip(segments, segments[1:]):
        if not _ramp_link(prev, seg):
            continue
        if prev.speed > seg.speed:
            prev.ramp_out_s, prev.ramp_out_to = RAMP_S, seg.speed
        else:
            seg.ramp_in_s, seg.ramp_in_from = RAMP_S, prev.speed
    for seg in segments:
        if not (seg.ramp_in_s or seg.ramp_out_s):
            continue
        ri, _, ro, _ = seg.ramps()  # 원본이 모자라면 줄인 길이
        seg.ramp_in_s = math.floor(ri * 1000) / 1000 if seg.ramp_in_s else 0.0
        seg.ramp_out_s = math.floor(ro * 1000) / 1000 if seg.ramp_out_s else 0.0
        if seg.ramp_in_s <= 0:
            seg.ramp_in_s, seg.ramp_in_from = 0.0, None
        if seg.ramp_out_s <= 0:
            seg.ramp_out_s, seg.ramp_out_to = 0.0, None
    for old, seg in zip(before, segments):
        _remap_overlays(old, seg)
        seg.out_duration = seg.computed_out


def _ramp_count(segments: Sequence[Segment], i: int) -> int:
    """`segments[i]`의 램프 수: 체인 경계 중 이 구간이 빠른 쪽이고 배속이 `RAMP_MIN_SPEED` 이상인 곳."""
    seg = segments[i]
    if seg.speed < RAMP_MIN_SPEED - EPS:
        return 0
    n = 0
    for j in (i - 1, i + 1):
        if 0 <= j < len(segments):
            a, b = (segments[j], seg) if j < i else (seg, segments[j])
            if continuous(a, b) and seg.speed > segments[j].speed + EPS:
                n += 1
    return n


def same_scene(prev: Segment, seg: Segment, skip: float = SPLIT_SKIP_S) -> bool:
    """같은 clip이고 뒤 구간이 원본에서 앞 구간 끝 `skip`초 안(또는 겹쳐)에서 시작하는가(crossfade로 이으면 같은
    장면이 어긋나 겹쳐 보이고, 하드컷으로 이으면 화면이 살짝 튄다)."""
    return prev.clip == seg.clip and seg.src_in < prev.src_out + skip - EPS and seg.src_out > prev.src_in + EPS


# ---- 보정 ----
def sub_segment(seg: Segment, a: float, b: float, new_id: str | None = None) -> Segment:
    """원본 범위 [a, b]만 남긴 구간. 자막·말풍선·가림의 t를 새 구간 기준으로 옮기고 밖의 것은 버린다.
    시작(끝)이 바뀌면 그쪽 램프는 지운다(그 경계가 더는 체인 경계가 아니다. `fix`가 끝에서 다시 채운다)."""
    upd: dict[str, Any] = {"src_in": _r(a), "src_out": _r(b)}
    if abs(_r(a) - seg.src_in) > EPS:
        upd.update(ramp_in_s=0.0, ramp_in_from=None)
    if abs(_r(b) - seg.src_out) > EPS:
        upd.update(ramp_out_s=0.0, ramp_out_to=None)
    shell = seg.model_copy(update=upd)
    length = shell.computed_out

    def keep(items):
        out = []
        for it in items:
            t = shell.out_at(seg.src_at(it.t))
            if -EPS <= t < length - EPS:
                out.append(it.model_copy(update={"t": _r(max(0.0, t))}))
        return out

    new = seg.model_copy(deep=True, update={
        **upd,
        "id": new_id or seg.id,
        "captions": keep(seg.captions),
        "bubbles": keep(seg.bubbles),
        "covers": keep(seg.covers),
    })
    new.out_duration = new.computed_out
    return new


def _child_ids(base: str, n: int) -> list[str]:
    return [base] if n == 1 else [f"{base}-{k}" for k in range(1, n + 1)]


def _unique_ids(segments: list[Segment]) -> None:
    seen: set[str] = set()
    for seg in segments:
        base, k = seg.id, 1
        while seg.id in seen:
            k += 1
            seg.id = f"{base}~{k}"
        seen.add(seg.id)


def boundary_kind(prev: Segment, seg: Segment, rules: Rules | None) -> Literal["day", "place", "same"]:
    """두 구간 사이 경계: 날이 바뀜(`day`), 장소·화면이 바뀜(`place`, 디졸브), 같은 장소(`same`, 하드컷).

    날은 clip 촬영일(`Rules.clip_dates`), 모르면 D-Day로 가린다. 같은 clip이면 `same`(화면 변화와 상관없이 디졸브하지
    않는다). 장소는 `Rules.place_of`(없으면 `Segment.place`)이고 두 장소를 모두 알고 서로 다르면 `place`다. 그 밖(장소가
    같거나 어느 쪽이든 모름)에는 화면 변화율(`Rules.scene_change`)이 `scene_change_ratio` 이상이면 `place`, 작으면
    `same`이다. 잴 수 없으면 장소를 모를 때 `place`, 같을 때 `same`. `rules`가 없으면 늘
    `place`."""
    if rules is None:
        return "place"
    a, b = rules.clip_dates.get(prev.clip), rules.clip_dates.get(seg.clip)
    if (a and b and a != b) or (not (a and b) and prev.dday is not None and seg.dday is not None
                                and prev.dday != seg.dday):
        return "day"
    if prev.clip == seg.clip:
        return "same"
    place = rules.place_of or (lambda s: s.place)
    pa, pb = (place(prev) or "").strip(), (place(seg) or "").strip()
    if pa and pb and pa != pb:
        return "place"
    ratio = rules.scene_change(prev, seg) if rules.scene_change is not None else None
    if ratio is None:
        return "same" if pa and pa == pb else "place"
    return "place" if ratio >= rules.scene_change_ratio - EPS else "same"


def _normalize_transitions(segments: list[Segment], rules: Rules | None = None) -> None:
    """전환을 정한다: 첫 구간 fade_black, 같은 원본이 이어지는 체인은 none, 그 밖에는
    날이 바뀌면 `day_transition_s` slide, 장소 카드가 바뀌면 `transition_s` crossfade,
    같은 장소 안은 하드컷(cut).
    같은 clip을 하드컷으로 이으면 뒤 조각을 확대해(`punch_in`, 앞 조각이 확대였으면 원래 크기) 점프컷을 숨기고,
    none으로 이어진 체인 조각은 앞 조각의 확대를 이어받는다."""
    for i, seg in enumerate(segments):
        seg.transition_s = None
        if i == 0:
            seg.transition_in = "fade_black"
            seg.punch_in = False
            continue
        prev = segments[i - 1]
        if (seg.transition_in == "none" and continuous(prev, seg)) or _chain_link(prev, seg):
            seg.transition_in = "none"  # 같은 장면 안에서는 트랜지션 없이 속도만 바꾼다
            seg.punch_in = prev.punch_in
            continue
        kind = boundary_kind(prev, seg, rules)
        if kind == "same":
            seg.transition_in = "cut"
            seg.punch_in = prev.clip == seg.clip and not prev.punch_in
        elif kind == "day":
            seg.transition_in = "slide"  # 날이 바뀌면 오른쪽에서 왼쪽으로 슬라이드
            seg.punch_in = False
            if rules is not None and abs(rules.day_transition_s - rules.transition_s) > EPS:
                seg.transition_s = rules.day_transition_s
        else:
            seg.transition_in = "crossfade"
            seg.punch_in = False


def merge_segments(first: Segment, second: Segment) -> Segment:
    """같은 clip·배속의 이웃 두 구간을 한 구간으로. 뒤 구간의 자막·말풍선·가림 시각은 합친 구간 기준으로 옮기고
    (합친 구간 밖은 버림), 점수는 큰 쪽, id·전환·D-Day·장소는 앞 구간 것을 쓴다. 두 구간 사이 틈도 담는다."""
    end = max(first.src_out, second.src_out)
    tail = second if second.src_out >= first.src_out - EPS else first
    upd: dict[str, Any] = {"src_out": _r(end), "ramp_out_s": tail.ramp_out_s, "ramp_out_to": tail.ramp_out_to}
    shell = first.model_copy(update=upd)
    length = shell.computed_out

    def join(mine, theirs):
        kept = [it.model_copy(update={"t": _r(max(0.0, shell.out_at(first.src_at(it.t))))}) for it in mine]
        moved = []
        for it in theirs:
            t = shell.out_at(second.src_at(it.t))
            if t < length - EPS:
                moved.append(it.model_copy(update={"t": _r(max(0.0, t))}))
        return sorted(kept + moved, key=lambda it: it.t)

    scores = [s for s in (first.score, second.score) if s is not None]
    new = first.model_copy(deep=True, update={
        **upd,
        "score": max(scores) if scores else None,
        "captions": join(first.captions, second.captions),
        "bubbles": join(first.bubbles, second.bubbles),
        "covers": join(first.covers, second.covers),
    })
    new.out_duration = new.computed_out
    return new


def _joinable(prev: Segment, seg: Segment, rules: Rules) -> bool:
    if prev.clip != seg.clip or abs(prev.speed - seg.speed) > EPS:
        return False
    if not (seg.src_in <= prev.src_out + JOIN_GAP_S + EPS and seg.src_out > prev.src_in + EPS):
        return False
    a, b = prev.src_out, seg.src_in
    return not (b > a + EPS and any(_overlap(a, b, float(s), float(e)) > EPS for s, e in rules.exclude.get(seg.clip, [])))


def _join_takes(segments: list[Segment], rules: Rules) -> list[Segment]:
    """원본에서 바로 이어지는(`JOIN_GAP_S` 안) 같은 clip·배속의 이웃 구간을 한 구간으로 합친다(제외 구간을 건너면 합치지 않음)."""
    out: list[Segment] = []
    for seg in segments:
        if out and _joinable(out[-1], seg, rules):
            out[-1] = merge_segments(out[-1], seg)
        else:
            out.append(seg)
    return out


def _separate_same_scene(segments: list[Segment], rules: Rules,
                         drops: list[dict[str, Any]] | None = None) -> list[Segment]:
    """crossfade로 이을 같은 clip 이웃 구간이 원본에서 `SPLIT_SKIP_S` 안이면 뒤 구간 시작을 앞 구간 끝 + 2초로 민다
    (그 자리가 말 한가운데면 말이 끝난 틈까지). 너무 짧아지면 뺀다."""
    out: list[Segment] = []
    for seg in segments:
        prev = out[-1] if out else None
        if prev is None or continuous(prev, seg) or not same_scene(prev, seg):
            out.append(seg)
            continue
        a = _r(prev.src_out + SPLIT_SKIP_S)
        a = _r(_start_after(a, rules.speech.get(seg.clip, []), crossfade_pad(rules)))
        if seg.computed_out - seg.out_at(a) >= rules.min_segment_s - EPS:
            part = sub_segment(seg, a, seg.src_out)
            part.transition_in = "crossfade"
            out.append(part)
        else:
            _drop(drops, seg, DROP_SAME_SCENE)
    return out


def _fill_speed_gaps(segments: list[Segment], rules: Rules) -> list[Segment]:
    """촬영 순으로 놓인 같은 clip 이웃의 배속이 다르고 원본 틈이 `SPEED_FILL_GAP_S` 이하이거나 겹치면, 빠른 쪽 구간의
    경계를 옮겨 맞닿게 하고 뒤 구간을 none으로 잇는다(자막·말풍선·가림은 `sub_segment`로 같은 원본 시각에 둔다).
    틈이 제외 구간과 겹치거나, 한 구간이 다른 구간 안에 들어 있거나, 옮기면 빠른 쪽이 없어지면 그대로 둔다."""
    out: list[Segment] = []
    for seg in segments:
        prev = out[-1] if out else None
        if (prev is None or prev.clip != seg.clip or abs(prev.speed - seg.speed) <= EPS
                or seg.src_in - prev.src_out > SPEED_FILL_GAP_S + EPS
                or seg.src_in < prev.src_in + EPS or seg.src_out < prev.src_out + EPS):
            out.append(seg)
            continue
        a, b = sorted((prev.src_out, seg.src_in))
        if b > a + EPS and any(_overlap(a, b, float(s), float(e)) > EPS for s, e in rules.exclude.get(seg.clip, [])):
            out.append(seg)
            continue
        if prev.speed > seg.speed:
            out[-1] = sub_segment(prev, prev.src_in, seg.src_in) if abs(prev.src_out - seg.src_in) > EPS else prev
        elif abs(seg.src_in - prev.src_out) > EPS:
            seg = sub_segment(seg, prev.src_out, seg.src_out)
        seg.transition_in = "none"
        out.append(seg)
    return out


def _respeed(seg: Segment, speed: float) -> Segment:
    """배속을 바꾼 구간(램프는 지운다). 자막·말풍선·가림은 같은 원본 시각에 남는다."""
    upd: dict[str, Any] = {"speed": speed, "ramp_in_s": 0.0, "ramp_in_from": None, "ramp_out_s": 0.0,
                           "ramp_out_to": None}
    shell = seg.model_copy(update=upd)

    def move(items):
        return [it.model_copy(update={"t": _r(max(0.0, shell.out_at(seg.src_at(it.t))))}) for it in items]

    new = seg.model_copy(deep=True, update={**upd, "captions": move(seg.captions),
                                            "bubbles": move(seg.bubbles), "covers": move(seg.covers)})
    new.out_duration = new.computed_out
    return new


def _must_ranges(seg: Segment, rules: Rules) -> list[tuple[float, float]]:
    """구간과 겹치는 꼭 넣을 장면·반드시 넣을 순간의 범위(구간 안으로 자르고 겹치는 것끼리 이은 원본 초)."""
    ranges = list(rules.must_include.get(seg.clip, [])) + [(m[0], m[1]) for m in rules.must_moments.get(seg.clip, [])]
    out: list[list[float]] = []
    for a, b in sorted((_r(max(seg.src_in, float(a))), _r(min(seg.src_out, float(b)))) for a, b in ranges):
        if b - a <= EPS:
            continue
        if out and a <= out[-1][1] + EPS:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [(a, b) for a, b in out]


def _unspeed_musts(segments: list[Segment], rules: Rules) -> tuple[list[Segment], list[str]]:
    """`speed`가 1보다 큰 구간이 꼭 넣을 장면(`must_include`)이나 반드시 넣을 순간(`must_moments`)과 겹치면 겹친
    범위만 1배속 구간으로 떼어 낸다(웃음·행동·대화는 배속하면 소리와 움직임이 사라지고, 짧은 배속 구간은 뒤의
    보정에서 빠진다). 구간을 원본 시각으로 나눠 겹친 범위는 `speed` 1, 나머지는 원래 배속으로 두고 조각은
    `transition_in = none`으로 잇는다. 자막·말풍선·가림은 같은 원본 시각에 남는다. `(구간 목록, 배속을 푼 구간 id)`."""
    out: list[Segment] = []
    ids: list[str] = []
    for seg in segments:
        ranges = _must_ranges(seg, rules) if seg.speed > 1 + EPS else []
        if not ranges:
            out.append(seg)
            continue
        pieces: list[tuple[float, float, bool]] = []
        at = _r(seg.src_in)
        for a, b in ranges:
            if a - at > EPS:
                pieces.append((at, a, False))
            pieces.append((a, b, True))
            at = b
        if _r(seg.src_out) - at > EPS:
            pieces.append((at, _r(seg.src_out), False))
        ids.append(seg.id)
        for k, ((a, b, must), nid) in enumerate(zip(pieces, _child_ids(seg.id, len(pieces)))):
            part = sub_segment(seg, a, b, nid)
            if must:
                part = _respeed(part, 1.0)
            if k > 0:
                part.transition_in = "none"
            out.append(part)
    return out, ids


def _absorb(segments: list[Segment], i: int) -> None:
    """체인 안 `segments[i]`를 이웃(배속이 가장 가까운 쪽, 같으면 앞)의 배속으로 바꿔 그 이웃과 합친다."""
    seg = segments[i]
    near = [j for j in (i - 1, i + 1) if 0 <= j < len(segments)
            and continuous(*((segments[j], seg) if j < i else (seg, segments[j])))]
    j = min(near, key=lambda j: (abs(segments[j].speed - seg.speed), j > i))
    moved = _respeed(seg, segments[j].speed)
    if j < i:
        segments[j] = merge_segments(segments[j], moved)
    else:
        segments[j] = merge_segments(moved, segments[j])
    del segments[i]


def _in_chain(segments: Sequence[Segment], i: int) -> bool:
    return (i > 0 and _chain_link(segments[i - 1], segments[i])) or \
        (i + 1 < len(segments) and _chain_link(segments[i], segments[i + 1]))


def _absorb_short(segments: list[Segment], rules: Rules) -> list[Segment]:
    """체인 안 구간의 출력이 (램프 수 × `RAMP_S` + `min_visible_s`)보다 짧으면 빼지 않고 이웃의 배속으로 바꿔
    합친다(빼면 같은 장면 안에서 화면이 튄다)."""
    segs = list(segments)
    while True:
        for i, seg in enumerate(segs):
            if _in_chain(segs, i) and seg.computed_out < _ramp_count(segs, i) * RAMP_S + rules.min_visible_s - EPS:
                _absorb(segs, i)
                segs = _join_takes(segs, rules)  # 양쪽이 같은 배속이면 셋이 한 구간이 된다
                break
        else:
            return segs


def join_spans(spans: Iterable[Sequence[float]], join_gap: float = SPEECH_JOIN_GAP_S) -> list[tuple[float, float]]:
    """말소리 구간(시작, 끝)을 쉼이 `join_gap` 이하면 이어 붙인 말 구간(말하는 중에 자르지 않기)."""
    out: list[list[float]] = []
    for s, e in sorted((float(a), float(b)) for a, b in spans):
        if e <= s:
            continue
        if out and s - out[-1][1] <= join_gap + 1e-6:
            out[-1][1] = max(out[-1][1], e)
        else:
            out.append([s, e])
    return [(_r(s), _r(e)) for s, e in out]


def _speech_at(t: float, spans: Sequence[tuple[float, float]]) -> tuple[float, float] | None:
    """t가 말 한가운데면 그 말소리 구간."""
    for s, e in spans:
        if s + SPEECH_EDGE_S < t < e - SPEECH_EDGE_S:
            return s, e
    return None


def _free(clip: str, a: float, b: float, me: Segment, segments: Sequence[Segment], rules: Rules,
          before: float = 0.0, after: float = 0.0, ignore: Segment | None = None) -> bool:
    """[a, b]가 제외 구간과 겹치지 않고, 같은 clip의 다른 구간(`ignore` 제외)과 [a − before, b + after] 안에서
    겹치지 않는가."""
    if any(_overlap(a, b, float(s), float(e)) > EPS for s, e in rules.exclude.get(clip, [])):
        return False
    return not any(o is not me and o is not ignore and o.clip == clip
                   and _overlap(a - before, b + after, o.src_in, o.src_out) > EPS for o in segments)


def crossfade_pad(rules: Rules) -> float:
    """crossfade로 이어지는 경계의 말 구간 여유: 겹침(`transition_s`) 동안 말이 흐려지지 않게 0.1초를 더한다."""
    return rules.transition_s + 0.1


def _speech_into(a: float, spans: Sequence[tuple[float, float]], pad: float) -> tuple[float, float] | None:
    """구간이 `a`에서 시작할 때 여유 `pad` 안으로 들어오는 말(한가운데이거나 `a` 뒤 `pad` 안에서 시작)."""
    sp = _speech_at(a, spans)
    if sp or pad <= SPEECH_PAD_S + EPS:
        return sp
    for s, e in spans:
        if s < a + pad - EPS and e > a + SPEECH_EDGE_S and s - pad < a - EPS:
            return s, e
    return None


def _speech_out(b: float, spans: Sequence[tuple[float, float]], pad: float) -> tuple[float, float] | None:
    """구간이 `b`에서 끝날 때 여유 `pad` 안에 걸리는 말(한가운데이거나 `b` 앞 `pad` 안에서 끝남)."""
    sp = _speech_at(b, spans)
    if sp or pad <= SPEECH_PAD_S + EPS:
        return sp
    for s, e in reversed(spans):
        if e > b - pad + EPS and s < b - SPEECH_EDGE_S and e + pad > b + EPS:
            return s, e
    return None


def is_bad_second(p: Mapping[str, Any]) -> bool:
    """초 신호 한 줄이 화면 불량인가: 휙 돌림(`pan` > 0.6이면서 `motion` > 0.6), 흐림(`blur` > 0.6), 어두움
    (`brightness` < 0.08). 없는 값은 불량이 아닌 쪽으로 본다."""
    def val(key: str, default: float) -> float:
        try:
            return float(p.get(key, default))
        except (TypeError, ValueError):
            return default
    return ((val("pan", 0.0) > BAD_PAN and val("motion", 0.0) > BAD_MOTION) or val("blur", 0.0) > BAD_BLUR
            or val("brightness", 1.0) < BAD_DARK)


def _bad_seconds(rules: Rules, clip: str) -> set[int]:
    """clip의 화면 불량 초(초 k는 원본 [k, k+1)). 신호가 없으면 빈 집합."""
    out: set[int] = set()
    for p in rules.quality.get(clip) or []:
        try:
            k = int(math.floor(float(p["t"]) + EPS))
        except (KeyError, TypeError, ValueError):
            continue
        if is_bad_second(p):
            out.add(k)
    return out


def _edge_protected(clip: str, k: int, rules: Rules, texts: Sequence[tuple[float, float]] = ()) -> bool:
    """원본 [k, k+1)초에 말소리·반드시 넣을 순간·꼭 넣을 장면·화면 글(`texts`, 원본 시각 범위)이 걸리는가
    (이 초는 깎지 않는다)."""
    ranges = [*rules.speech.get(clip, []), *((a, b) for a, b, _, _ in rules.clip_moments(clip)),
              *rules.must_include.get(clip, []), *texts]
    return any(_overlap(k, k + 1, float(a), float(b)) > EPS for a, b in ranges)


def _trim_bad_edges(segments: list[Segment], rules: Rules, drops: list[dict[str, Any]] | None = None) -> None:
    """구간 처음·끝 `EDGE_TRIM_S`(3초) 안의 화면 불량 초(`is_bad_second`)를 가장자리부터 깎는다(컷 끝 다듬기).

    말소리·반드시 넣을 순간·꼭 넣을 장면, 그 구간 자막·말풍선이 떠 있는 초(`t` ~ `t + 표시 시간`. 깎으면 글이
    빠지거나 잘린다)에서 멈추고, 깎고 남는 출력이 최소 길이(`MIN_KEEP_S`와
    `min_segment_s` 중 큰 값)보다 짧아지면 깎지 않는다. 연속 체인(같은 원본이 이어지는 이웃) 쪽 끝은 깎지 않는다.
    배속 구간(이동 부분은 원래 화면이 흐른다)과 신호가 없는 clip은 그대로 둔다. 깎은 것은 `drops`에
    `kind: edge`로 남긴다."""
    original = list(segments)
    keep_min = max(MIN_KEEP_S, rules.min_segment_s)
    for i, seg in enumerate(original):
        bad = _bad_seconds(rules, seg.clip)
        if not bad or seg.speed > 1 + EPS:
            continue
        a0, b0 = seg.src_in, seg.src_out
        a, b = a0, b0
        texts = [(seg.src_at(it.t), seg.src_at(min(seg.computed_out, it.t + _show_s(it)))) for it in _texts(seg)]
        if not (i > 0 and continuous(original[i - 1], seg)):
            k = math.floor(a0 + EPS)
            while (k + 1 <= a0 + EDGE_TRIM_S + EPS and k + 1 < b0 - EPS and k in bad
                   and not _edge_protected(seg.clip, k, rules, texts)):
                a = float(k + 1)
                k += 1
        if not (i + 1 < len(original) and continuous(seg, original[i + 1])):
            k = math.ceil(b0 - EPS) - 1
            while (k >= b0 - EDGE_TRIM_S - EPS and k > a + EPS and k in bad
                   and not _edge_protected(seg.clip, k, rules, texts)):
                b = float(k)
                k -= 1
        if (a, b) == (a0, b0) or seg.out_at(b) - seg.out_at(a) < keep_min - EPS:
            continue
        for side, s, e in (("start", a0, a), ("end", b, b0)):
            if e > s + EPS and drops is not None:
                drops.append({"kind": "edge", "segment": seg.id, "clip": seg.clip, "side": side,
                              "src_in": _r(s), "src_out": _r(e), "reason": DROP_EDGE})
        segments[i] = sub_segment(seg, a, b)


def bad_middle_warnings(edl: EDL | Mapping[str, Any], rules: Rules, shown: int = 5) -> list[str]:
    """구간 한가운데(처음·끝에 닿지 않음)에 `BAD_MIDDLE_S`(1.5초)보다 길게 이어지는 화면 불량 요약 한 줄.
    배속 구간과 신호가 없는 clip은 보지 않는다. 없으면 빈 목록."""
    edl = as_edl(edl)
    found = []
    for seg in edl.segments:
        bad = _bad_seconds(rules, seg.clip)
        if not bad or seg.speed > 1 + EPS:
            continue
        ks = sorted(k for k in bad if _overlap(k, k + 1, seg.src_in, seg.src_out) > EPS)
        runs: list[list[int]] = []
        for k in ks:
            if runs and k == runs[-1][1] + 1:
                runs[-1][1] = k
            else:
                runs.append([k, k])
        for k0, k1 in runs:
            s, e = max(float(k0), seg.src_in), min(float(k1 + 1), seg.src_out)
            if e - s > BAD_MIDDLE_S + EPS and s > seg.src_in + EPS and e < seg.src_out - EPS:
                found.append(f"{seg.id}({seg.clip}) 원본 {_r(s):g}~{_r(e):g}초(구간 {_r(seg.out_at(s)):g}초부터)")
    if not found:
        return []
    more = f" 외 {len(found) - shown}곳" if len(found) > shown else ""
    return [f"구간 한가운데 화면 불량(휙 돌림·흐림·어두움) {len(found)}곳: " + "; ".join(found[:shown]) + more]


def _keep_speech(segments: list[Segment], clips: Mapping[str, Mapping[str, Any]], rules: Rules) -> None:
    """구간 시작·끝이 말 한가운데면 그 말을 다 담도록 늘린다(한쪽 최대 `SPEECH_EXTEND_S`).

    여유는 겹침 없이 잇는 경계와 첫·마지막 구간이 `SPEECH_PAD_S`(0.2초), 구간 사이 crossfade 경계가
    `crossfade_pad`(겹침 + 0.1초)다. crossfade 경계에서는 말이 경계 바로 뒤(앞)에서 시작(끝)해 겹침에 걸려도
    늘린다: 들어오는 구간은 첫 말소리 시작보다 여유만큼 앞에서, 나가는 구간은 마지막 말소리 끝보다 여유만큼
    뒤에서 끝난다. 원본 끝에서는 거기까지만, 늘리기 한도·제외 구간·다른 구간 때문에 못 늘리면 그대로 둔다.

    체인 경계(배속이 다른 같은 clip 구간과 맞닿음)에서는 경계를 배속 쪽으로 옮겨(배속 구간을 줄여) 말을 1배속에
    담는다. 배속 구간이 없어질 만큼이면 옮기지 않는다(짧아진 배속 구간은 `_absorb_short`가 합친다).
    """
    original = list(segments)
    xf_in = [i > 0 and not (seg.transition_in == "none" and continuous(original[i - 1], seg))
             for i, seg in enumerate(original)]
    xf_out = [xf_in[i + 1] if i + 1 < len(original) else False for i in range(len(original))]
    for i, seg in enumerate(original):
        spans = rules.speech.get(seg.clip)
        if not spans or seg.speed > 1 + EPS:
            continue
        dur = float((clips.get(seg.clip) or {}).get("duration_s") or 0) or float("inf")
        a, b = seg.src_in, seg.src_out
        prev = segments[i - 1] if i > 0 and _chain_link(segments[i - 1], seg) else None
        nxt = segments[i + 1] if i + 1 < len(segments) and _chain_link(seg, segments[i + 1]) else None
        pad = crossfade_pad(rules) if xf_in[i] else SPEECH_PAD_S
        sp = _speech_into(a, spans, pad)
        if sp and a - sp[0] <= SPEECH_EXTEND_S + EPS:
            na = max(0.0, sp[0] - pad)
            if prev is not None:
                if prev.src_in + EPS < na < a - EPS and _free(seg.clip, na, a, seg, segments, rules, ignore=prev):
                    a = _r(na)
                    segments[i - 1] = sub_segment(prev, prev.src_in, a)
            elif na < a - EPS and _free(seg.clip, na, a, seg, segments, rules, before=SPLIT_SKIP_S):
                a = _r(na)
        pad = crossfade_pad(rules) if xf_out[i] else SPEECH_PAD_S
        sp = _speech_out(b, spans, pad)
        if sp and sp[1] - b <= SPEECH_EXTEND_S + EPS:
            nb = min(dur, sp[1] + pad)
            if nxt is not None:
                if b + EPS < nb < nxt.src_out - EPS and _free(seg.clip, b, nb, seg, segments, rules, ignore=nxt):
                    b = _r(nb)
                    segments[i + 1] = sub_segment(nxt, b, nxt.src_out)
            elif nb > b + EPS and _free(seg.clip, b, nb, seg, segments, rules, after=SPLIT_SKIP_S):
                b = _r(nb)
        if (a, b) != (seg.src_in, seg.src_out):
            segments[i] = sub_segment(seg, a, b)


def _grow(seg: Segment, need: float, segments: Sequence[Segment], clips: Mapping[str, Mapping[str, Any]],
          rules: Rules) -> Segment | None:
    """출력이 `need`초가 되게 원본이 허락하는 만큼 늘린 구간(뒤 먼저, 모자라면 앞). 원본 끝·제외 구간·같은 clip
    다른 구간(원본 `SPLIT_SKIP_S` 간격)에 막혀 못 채우면 None."""
    short = (need - seg.computed_out) * seg.speed  # 늘린 원본은 상수 배속 부분에 더해진다(램프 출력 길이는 그대로)
    dur = float((clips.get(seg.clip) or {}).get("duration_s") or 0) or float("inf")
    hi, lo = dur, 0.0
    for s, e in rules.exclude.get(seg.clip, []):
        if float(s) >= seg.src_out - EPS:
            hi = min(hi, float(s))
        if float(e) <= seg.src_in + EPS:
            lo = max(lo, float(e))
    for o in segments:
        if o is seg or o.clip != seg.clip:
            continue
        if o.src_in >= seg.src_out - EPS:
            hi = min(hi, o.src_in - (0.0 if continuous(seg, o) else SPLIT_SKIP_S))
        elif o.src_out <= seg.src_in + EPS:
            lo = max(lo, o.src_out + (0.0 if continuous(o, seg) else SPLIT_SKIP_S))
    after = min(short, max(0.0, hi - seg.src_out))
    before = min(short - after, max(0.0, seg.src_in - lo))
    if short - after - before > EPS:
        return None
    return sub_segment(seg, _r(seg.src_in - before), _r(seg.src_out + after))


def _ensure_min_visible(segments: list[Segment], clips: Mapping[str, Mapping[str, Any]], rules: Rules,
                        outro: bool = True, drops: list[dict[str, Any]] | None = None) -> list[Segment]:
    """구간마다 앞뒤 겹침 + 온전히 보이는 `min_visible_s`초를 지킨다(`Rules.min_visible_need`). 모자란 배속 구간은
    빼고, 아니면 원본이 허락하는 만큼 늘리고(`_grow`) 안 되면 뺀다. 빼면 트랜지션이 바뀌므로 처음부터 다시 본다.
    연속 체인 안 구간(`continuous`로 이어진 배속이 다른 이웃이 있음)은 빼지 않고 이웃의 배속으로 바꿔 합친다
    (체인 가운데에 틈이 생기지 않게)."""
    segs = list(segments)
    while True:
        _normalize_transitions(segs, rules)
        for i, seg in enumerate(segs):
            need = rules.min_visible_need(segs, i, outro)
            if seg.computed_out >= need - EPS:
                continue
            if _in_chain(segs, i):
                _absorb(segs, i)
                segs = _join_takes(segs, rules)
                break
            grown = _grow(seg, need, segs, clips, rules) if seg.speed <= 1 + EPS else None
            if grown is None:
                _drop(drops, seg, DROP_MIN_VISIBLE)
                del segs[i]
                break
            segs[i] = grown
        else:
            return segs


def _split_segments(segments: list[Segment], rules: Rules) -> list[Segment]:
    """`max_take_s`를 넘는 구간만 나눈다(`split_take`: 말 틈에서 거의 같은 길이, 나눈 자리 원본 2초 건너뜀, crossfade)."""
    out: list[Segment] = []
    for seg in segments:
        if seg.computed_out <= rules.max_take_s + EPS:
            out.append(seg)
            continue
        parts = split_take(seg.src_in, seg.src_out, seg.speed, rules.max_take_s, spans=rules.speech.get(seg.clip, []),
                           min_len=rules.min_segment_s, pad=crossfade_pad(rules))
        for k, ((a, b), nid) in enumerate(zip(parts, _child_ids(seg.id, len(parts)))):
            part = sub_segment(seg, a, b, nid)
            if k > 0:
                part.transition_in = "crossfade"
            out.append(part)
    return out


def _split_chains(segments: list[Segment], rules: Rules) -> list[Segment]:
    """none으로 이어진 연속 체인 한 컷이 `max_take_s`를 넘으면 체인 안 가장 긴 1배속 구간을 `split_take`(말 틈, 원본
    2초 건너뛰기, crossfade)로 나눈다. 나눈 앞뒤 컷이 모두 상한 안이 되는 가장 적은 조각을 쓰고, 1배속 구간이
    없거나 그렇게 못 나누면 그대로 둔다(`validate`가 `cut_too_long`으로 보고한다)."""
    segs = list(segments)
    for _ in range(len(segs) + 10):
        _normalize_transitions(segs, rules)
        changed = False
        start = 0
        for cut in cuts(EDL(segments=segs)):
            idx = list(range(start, start + len(cut)))
            start += len(cut)
            if len(cut) < 2 or sum(s.computed_out for s in cut) <= rules.max_take_s + EPS:
                continue
            plain = [i for i in idx if segs[i].speed <= 1 + EPS]
            if not plain:
                continue
            i = max(plain, key=lambda k: segs[k].computed_out)
            parts = _chain_split_parts(segs, idx, i, rules)
            if parts is None:
                continue
            seg = segs[i]
            pieces = []
            for k, ((a, b), nid) in enumerate(zip(parts, _child_ids(seg.id, len(parts)))):
                part = sub_segment(seg, a, b, nid)
                if k > 0:
                    part.transition_in = "crossfade"
                pieces.append(part)
            segs[i:i + 1] = pieces
            changed = True
            break
        if not changed:
            return segs
    return segs


def _chain_split_parts(segs: Sequence[Segment], idx: Sequence[int], i: int,
                       rules: Rules) -> list[tuple[float, float]] | None:
    seg = segs[i]
    before = sum(segs[k].computed_out for k in idx if k < i)
    after = sum(segs[k].computed_out for k in idx if k > i)
    length = seg.computed_out
    for n in range(2, 40):
        lim = max(rules.min_segment_s, length / n + SPLIT_SKIP_S)
        parts = split_take(seg.src_in, seg.src_out, seg.speed, lim, spans=rules.speech.get(seg.clip, []),
                           min_len=rules.min_segment_s, pad=crossfade_pad(rules))
        if len(parts) < 2:
            continue
        outs = [seg.out_at(b) - seg.out_at(a) for a, b in parts]  # 1배속 구간이라 램프가 없다
        outs[0] += before
        outs[-1] += after
        if all(o <= rules.max_take_s + EPS for o in outs):
            return parts
        if lim <= rules.min_segment_s + EPS:
            break
    return None


def _cut_excluded(segments: list[Segment], rules: Rules, drops: list[dict[str, Any]] | None = None) -> list[Segment]:
    out: list[Segment] = []
    for seg in segments:
        ranges = rules.exclude.get(seg.clip, [])
        pieces = subtract_ranges(seg.src_in, seg.src_out, ranges) if ranges else [(seg.src_in, seg.src_out)]
        if pieces == [(seg.src_in, seg.src_out)]:
            out.append(seg)
            continue
        if not pieces:
            _drop(drops, seg, DROP_EXCLUDED)
        for k, ((a, b), nid) in enumerate(zip(pieces, _child_ids(seg.id, len(pieces)))):
            part = sub_segment(seg, a, b, nid)
            if k > 0:
                part.transition_in = "crossfade"
            out.append(part)
    return out


def _reduce_length(edl: EDL, clips: Mapping[str, Mapping[str, Any]], rules: Rules,
                   drops: list[dict[str, Any]] | None = None) -> None:
    """허용 상한(`Rules.length_bounds`)을 넘으면 점수 낮은 구간부터 뒤를 줄이거나 뺀다. 날마다 최소 1분은 지킨다.

    첫 구간과 마지막 구간(영상의 시작과 끝 장면), 꼭 넣을 장면(`rules.must_include`)과 반드시 넣을 순간
    (`rules.must_moments`)과 겹치는 구간은 줄이는 대상에서 뺀다. 줄이는 목표는 `target + tolerance/2`(허용 범위
    안쪽에 여유를 둔다. 최대를 넘지 않게). 그래도 최대(`max_s`)를 넘으면 반드시 넣을 순간 구간을 우선순위 낮은 것
    (행동 → 대화 → 웃음 → 친구와 어울림)부터 먼저 그 순간 범위만 남기도록 줄이고(`_trim_to_moments`), 그래도 넘으면 같은 순서로
    줄이거나 뺀다(꼭 넣을 장면과 겹치는 구간은 그대로).
    """
    bounds = rules.length_bounds()
    if bounds is None:
        return
    goal = rules.target_s + rules.tolerance_s / 2
    if rules.max_s is not None:
        goal = min(goal, rules.max_s)
    if total_duration(edl, rules) > bounds[1] + EPS:
        _shrink(edl, clips, rules, drops, goal, lambda s: not rules.is_must(s), _score_order)
    if rules.max_s is not None and total_duration(edl, rules) > rules.max_s + EPS:
        _trim_to_moments(edl, rules)
    if rules.max_s is not None and total_duration(edl, rules) > rules.max_s + EPS:
        _shrink(edl, clips, rules, drops, rules.max_s,
                lambda s: rules.moment_priority(s) > 0 and not rules.is_fixed_must(s),
                lambda e, i: (rules.moment_priority(e.segments[i]), *_score_order(e, i)))


def _trim_to_moments(edl: EDL, rules: Rules) -> None:
    """최대를 넘을 때 반드시 넣을 순간 구간(꼭 넣을 장면과 겹치지 않는 것)을 우선순위 낮은 것부터 그 순간 범위만
    남기도록 줄인다(통째로 빼기 전에). 첫·마지막 구간과 연속 체인 안 구간은 그대로 둔다."""
    last = len(edl.segments) - 1
    order = sorted(range(len(edl.segments)),
                   key=lambda i: (rules.moment_priority(edl.segments[i]), *_score_order(edl, i)))
    victims = [edl.segments[i] for i in order if 0 < i < last and rules.moment_priority(edl.segments[i]) > 0
               and not rules.is_fixed_must(edl.segments[i])]
    for seg in victims:
        if total_duration(edl, rules) <= rules.max_s + EPS:
            break
        idx = edl.segments.index(seg)
        if (idx > 0 and continuous(edl.segments[idx - 1], seg)) or (
                idx + 1 < len(edl.segments) and continuous(seg, edl.segments[idx + 1])):
            continue
        spans = [(a, b) for a, b, _, _ in rules.moment_ranges(seg)]
        start = max(seg.src_in, min(a for a, _ in spans))
        end = min(seg.src_out, max(b for _, b in spans))
        keep_min = _keep_min(edl, idx, rules) * seg.speed
        if end - start < keep_min:
            end = min(seg.src_out, start + keep_min)
            start = max(seg.src_in, end - keep_min)
        end = _text_safe_src_end(seg, start, end, _after_overlap(edl.segments, idx, rules, bool(edl.outro)))
        if start > seg.src_in + EPS or end < seg.src_out - EPS:
            edl.segments[idx] = sub_segment(seg, start, end)


def _text_safe_src_end(seg: Segment, start: float, end: float, after: float) -> float:
    """원본 [start, end]만 남길 때 그 안에서 시작하는 화면 글의 "다 보이는 끝 + 뒤 겹침"까지 끝을 늘린 원본 끝
    (구간 원래 끝까지)."""
    while True:
        need = end
        for it in _texts(seg):
            if start - EPS <= seg.src_at(it.t) < end - EPS:
                need = max(need, min(seg.src_out, seg.src_at(it.t + _show_s(it) + after)))
        if need <= end + EPS:
            return end
        end = _r(need)


def _keep_min(edl: EDL, i: int, rules: Rules) -> float:
    """길이를 줄일 때 구간에 남기는 최소 출력 길이. 앞뒤 겹침이 긴 구간(날이 바뀌는 경계)은 최소 보이는 길이도 지킨다
    (그보다 줄이면 `_ensure_min_visible`이 다시 늘려 전체 길이가 상한을 넘는다)."""
    return max(MIN_KEEP_S, rules.min_segment_s, rules.min_visible_need(edl.segments, i, bool(edl.outro)))


def _score_order(edl: EDL, i: int) -> tuple[Any, ...]:
    seg = edl.segments[i]
    return (seg.score if seg.score is not None else DEFAULT_SCORE, 0 if seg.speed > 1 + EPS else 1,
            -seg.computed_out, -i)


def _shrink(edl: EDL, clips: Mapping[str, Mapping[str, Any]], rules: Rules, drops: list[dict[str, Any]] | None,
            goal: float, allowed: Callable[[Segment], bool], sort_key: Callable[[EDL, int], Any]) -> None:
    """`allowed` 구간을 `sort_key` 순으로 줄이거나 빼서 전체 길이를 `goal`까지 낮춘다(첫·마지막 구간은 그대로)."""
    order = sorted(range(len(edl.segments)), key=lambda i: sort_key(edl, i))
    last = len(edl.segments) - 1
    victims = [edl.segments[i] for i in order if 0 < i < last and allowed(edl.segments[i])]
    for seg in victims:
        excess = total_duration(edl, rules) - goal
        if excess <= EPS:
            break
        if len(edl.segments) <= 1:
            break
        if seg not in edl.segments:
            continue
        idx = edl.segments.index(seg)
        # 연속 체인: 가운데에 틈을 만들지 않는다. 체인의 바깥 끝만 줄이고, 통째로는 체인 끝의 배속 구간만 뺀다
        linked_prev = idx > 0 and _chain_link(edl.segments[idx - 1], seg)
        linked_next = idx + 1 < len(edl.segments) and _chain_link(seg, edl.segments[idx + 1])
        if linked_prev and linked_next:
            continue
        side = "start" if linked_next else "end"
        removable = not (linked_prev or linked_next) or seg.speed > 1 + EPS
        clip = clips.get(seg.clip)
        day = clip["date"] if clip else None
        room = seg.computed_out
        if day in rules.day_min_dates:
            room = min(room, _day_totals(edl, clips).get(day, 0.0) - rules.day_min_s)
        if room <= EPS:
            continue
        keep_min = _keep_min(edl, idx, rules)
        after = _after_overlap(edl.segments, idx, rules, bool(edl.outro))
        if seg.computed_out - excess >= keep_min - EPS and excess <= room + EPS:
            keep = seg.computed_out - excess
            if side == "end":
                end = _speech_safe_end(seg, seg.src_at(keep), keep_min, rules)
                safe = _text_safe_keep(seg, seg.out_at(end), after, keep_min)  # 화면 글이 다 보이는 끝은 남긴다
                if safe >= seg.computed_out - EPS:
                    continue  # 글 때문에 이 구간은 줄일 수 없다: 다른 구간을 줄인다
                cut_out = seg.out_at(end)
                held = safe > cut_out + EPS
                edl.segments[idx] = sub_segment(seg, seg.src_in,
                                                end if abs(safe - cut_out) <= EPS else seg.src_at(safe))
                if held:
                    continue  # 덜 줄였으니 남은 만큼 다른 구간을 줄인다
            else:
                start = _speech_safe_start(seg, seg.src_at(seg.computed_out - keep), keep_min, rules)
                edl.segments[idx] = sub_segment(seg, start, seg.src_out)
            break
        if room >= seg.computed_out - EPS and removable:
            _drop(drops, seg, DROP_LENGTH)
            edl.segments.remove(seg)
            _normalize_transitions(edl.segments, rules)
        else:  # 날마다 최소 때문에(또는 체인 끝 1배속 구간이라) 일부만 줄일 수 있다
            cut = min(room, seg.computed_out - keep_min)
            if cut > EPS:
                spans = rules.speech.get(seg.clip, [])
                if side == "end":
                    end = seg.src_at(seg.computed_out - cut)
                    sp = _speech_at(end, spans)
                    if sp and sp[1] + SPEECH_PAD_S < seg.src_out:
                        end = sp[1] + SPEECH_PAD_S  # 날마다 최소 때문에 앞에서 끊을 수 없으면 그 말 끝까지 남긴다
                    safe = _text_safe_keep(seg, seg.out_at(end), after, keep_min)
                    if safe >= seg.computed_out - EPS:
                        continue
                    if abs(safe - seg.out_at(end)) > EPS:
                        end = seg.src_at(safe)
                    edl.segments[idx] = sub_segment(seg, seg.src_in, end)
                else:
                    start = seg.src_at(cut)
                    sp = _speech_at(start, spans)
                    if sp and sp[0] - SPEECH_PAD_S > seg.src_in:
                        start = sp[0] - SPEECH_PAD_S
                    edl.segments[idx] = sub_segment(seg, start, seg.src_out)


def _speech_safe_end(seg: Segment, end: float, keep_min: float, rules: Rules) -> float:
    """길이를 줄이는 끝이 말 한가운데면 그 말 앞(−0.2초)에서 끊는다(남는 길이가 `keep_min` 이상일 때)."""
    sp = _speech_at(end, rules.speech.get(seg.clip, []))
    if sp and seg.out_at(sp[0] - SPEECH_PAD_S) >= keep_min - EPS:
        return sp[0] - SPEECH_PAD_S
    return end


def _speech_safe_start(seg: Segment, start: float, keep_min: float, rules: Rules) -> float:
    """앞을 줄이는 시작이 말 한가운데면 그 말 뒤(+0.2초)에서 시작한다(남는 길이가 `keep_min` 이상일 때)."""
    sp = _speech_at(start, rules.speech.get(seg.clip, []))
    if sp and seg.computed_out - seg.out_at(sp[1] + SPEECH_PAD_S) >= keep_min - EPS:
        return sp[1] + SPEECH_PAD_S
    return start


# ---- 자막 유지 ----
def _show_s(item: Caption | Bubble) -> float:
    """화면 글 하나의 표시 시간: 자막은 `graphics.caption_duration`, 말풍선은 `BUBBLE_SHOW_S`."""
    if isinstance(item, Bubble):
        return BUBBLE_SHOW_S
    return graphics.caption_duration(item.text, item.kind, item.dur)


def _text_group(item: Caption | Bubble) -> str:
    """앞당길 때 서로 띄우는 같은 종류(자막 스타일별, 말풍선끼리)."""
    if isinstance(item, Bubble):
        return "bubble"
    return item.kind if item.kind in graphics.STYLE_NAMES else "point"


def _texts(seg: Segment) -> list[Caption | Bubble]:
    """구간 안(출력 길이 안)에서 시작하는 글 있는 자막·말풍선."""
    length = seg.computed_out
    return [it for it in (*seg.captions, *seg.bubbles) if it.text.strip() and it.t < length - EPS]


def _after_overlap(segments: Sequence[Segment], i: int, rules: Rules, outro: bool) -> float:
    """`segments[i]`의 뒤 겹침: 다음 구간의 `overlap_in`, 마지막 구간은 아웃트로 겹침(아웃트로가 없으면 0)."""
    if i + 1 < len(segments):
        return overlap_in(segments, i + 1, rules.transition_s)
    return rules.outro_xfade_s if outro else 0.0


def _text_need(seg: Segment, after: float) -> float:
    """구간 화면 글이 모두 다 보이고(`t + 표시 시간`) 뒤 겹침이 시작되는 데 필요한 출력 길이(글이 없으면 0)."""
    ends = [it.t + _show_s(it) for it in _texts(seg)]
    return _r(max(ends) + after) if ends else 0.0


def _text_safe_keep(seg: Segment, keep: float, after: float, keep_min: float) -> float:
    """구간 출력을 `keep`초로 줄일 때 화면 글을 지키는 출력 길이. `keep` 안에서 시작하는 글의 "다 보이는 끝 + 뒤
    겹침"이 `keep` 밖이면 그 끝까지 남기고(덜 줄임), 그 끝이 구간 끝 이상이면 걸린 글 앞에서 끊어 글과 함께 뒷부분을
    뺀다(`keep_min`보다 짧아지면 줄이지 않음 = 구간 출력 그대로)."""
    spans = [(it.t, it.t + _show_s(it) + after) for it in _texts(seg)]
    tail = max((e for t, e in spans if t < keep - EPS), default=0.0)
    if tail <= keep + EPS:
        return keep
    if tail < seg.computed_out - EPS:
        return _r(tail)
    cut = keep
    while True:
        crossing = [t for t, e in spans if t < cut - EPS and e > cut + EPS]
        if not crossing:
            return cut
        cut = min(crossing)
        if cut < keep_min - EPS:
            return seg.computed_out


def _extend_for_text(edl: EDL, i: int, need: float, clips: Mapping[str, Mapping[str, Any]],
                     rules: Rules) -> Segment | None:
    """화면 글이 다 보이게 구간 끝(`src_out`)을 `need`초 쪽으로 원본이 허락하는 만큼 늘린 구간(못 늘리면 None).

    원본 길이·제외 구간·같은 clip 다른 구간(원본 `SPLIT_SKIP_S` 간격)·연속 체인(none으로 이어진 다음 구간이 있으면
    늘리지 않음)·한 컷 상한(`max_take_s`)·전체 최대 길이(`max_s`)를 지킨다. 배속 구간은
    배속하지 않는 범위(꼭 넣을 장면·반드시 넣을 순간) 앞까지만 늘린다. 늘린 끝이 말 한가운데면 그 말 끝(+0.2초)까지
    더 늘리거나(한도 안일 때), 아니면 그 말 앞(−0.2초)에서 끊는다."""
    segs = edl.segments
    seg = segs[i]
    if i + 1 < len(segs) and continuous(seg, segs[i + 1]):
        return None
    k = i
    while k > 0 and segs[k].transition_in == "none":
        k -= 1
    limit = rules.max_take_s - sum(s.computed_out for s in segs[k:i + 1])
    if rules.max_s is not None:
        limit = min(limit, rules.max_s - total_duration(edl, rules))
    want = min(need - seg.computed_out, limit)
    if want <= EPS:
        return None
    hi = float((clips.get(seg.clip) or {}).get("duration_s") or 0) or float("inf")
    for s, e in rules.exclude.get(seg.clip, []):
        if float(e) > seg.src_out + EPS:
            hi = min(hi, max(seg.src_out, float(s)))
    if seg.speed > 1 + EPS:
        musts = [*rules.must_include.get(seg.clip, []), *((m[0], m[1]) for m in rules.must_moments.get(seg.clip, []))]
        for s, e in musts:
            if float(e) > seg.src_out + EPS:
                hi = min(hi, max(seg.src_out, float(s)))
    for o in segs:
        if o is seg or o.clip != seg.clip or o.src_out <= seg.src_out + EPS:
            continue
        hi = min(hi, seg.src_out if o.src_in < seg.src_out + EPS else o.src_in - SPLIT_SKIP_S)
    b = min(hi, seg.src_out + want * seg.speed)
    sp = _speech_at(b, rules.speech.get(seg.clip, [])) if seg.speed <= 1 + EPS else None
    if sp:
        longer = sp[1] + SPEECH_PAD_S
        if (longer <= hi + EPS and longer - b <= SPEECH_EXTEND_S + EPS
                and (longer - seg.src_out) / seg.speed <= limit + EPS):
            b = longer
        else:
            b = sp[0] - SPEECH_PAD_S
    if b <= seg.src_out + EPS:
        return None
    return sub_segment(seg, seg.src_in, _r(b))


def _move_texts_earlier(seg: Segment, after: float) -> tuple[int, list[str]]:
    """다 보이지 못하는 글을 `t = 출력 길이 − 뒤 겹침 − 표시 시간`으로 앞당긴다. 같은 종류 앞 글의 다 보이는 끝 +
    `graphics.CAPTION_GAP_S`, 0보다 앞서지 않게 그만큼만 앞당긴다. (앞당긴 수, 그래도 다 못 보이는 글) 목록."""
    length = seg.computed_out
    limit = length - after
    moved = 0
    short: list[str] = []
    for name in ("captions", "bubbles"):
        items = list(getattr(seg, name))
        prev_end: dict[str, float] = {}
        for k in sorted(range(len(items)), key=lambda k: items[k].t):
            it = items[k]
            if not it.text.strip() or it.t >= length - EPS:
                continue
            show, group = _show_s(it), _text_group(it)
            t = it.t
            if t + show > limit + EPS:
                floor = max(0.0, prev_end[group] + graphics.CAPTION_GAP_S) if group in prev_end else 0.0
                nt = _r(max(floor, limit - show))
                if nt < t - EPS:
                    t = nt
                    moved += 1
                    items[k] = it.model_copy(update={"t": t})
                if t + show > limit + EPS:
                    short.append(it.text)
            prev_end[group] = t + show
        setattr(seg, name, items)
    return moved, short


def _hold_screen_text(edl: EDL, clips: Mapping[str, Mapping[str, Any]], rules: Rules, extend: bool,
                      stats: dict[str, float]) -> list[str]:
    """자막·말풍선이 다 보일 때까지(`t + 표시 시간` + 뒤 겹침) 장면을 유지한다.

    모자라면 1) `extend`일 때 구간 끝을 원본이 허락하는 만큼 늘리고(`_extend_for_text`), 2) 그래도 모자란 글은
    앞당기고(`_move_texts_earlier`), 3) 그래도 다 못 보이면 `extend`가 아닐 때(fix의 끝) 경고 줄을 돌려준다.
    늘린 구간 수·늘린 출력 초·앞당긴 글 수는 `stats`에 더한다."""
    warns: list[str] = []
    outro = bool(edl.outro)
    for i in range(len(edl.segments)):
        seg = edl.segments[i]
        after = _after_overlap(edl.segments, i, rules, outro)
        need = _text_need(seg, after)
        if need <= seg.computed_out + EPS:
            continue
        if extend:
            grown = _extend_for_text(edl, i, need, clips, rules)
            if grown is not None:
                stats["extended"] += 1
                stats["added"] += grown.computed_out - seg.computed_out
                edl.segments[i] = seg = grown
        moved, short = _move_texts_earlier(seg, after)
        stats["moved"] += moved
        if not extend:
            warns += [f"자막이 다 보이기 전에 장면이 끝남: {seg.id} {text}" for text in short]
    return warns


def hold_summary(stats: Mapping[str, float]) -> list[str]:
    """자막 유지 요약 한 줄(늘리거나 앞당긴 것이 없으면 빈 목록)."""
    if not stats.get("extended") and not stats.get("moved"):
        return []
    return [f"자막 유지: 늘린 구간 {int(stats.get('extended', 0))}개(+{float(stats.get('added', 0.0)):.1f}초), "
            f"앞당긴 글 {int(stats.get('moved', 0))}개"]


def last_cut_warnings(edl: EDL | Mapping[str, Any]) -> list[str]:
    """마지막 구간 점수가 같은 clip에서 쓴 구간의 최고점보다 `LAST_CUT_DROP`(2)점 이상 낮으면 경고 한 줄.
    순서는 바꾸지 않는다(촬영 시각 순 유지). 점수를 모르면 따지지 않는다."""
    edl = as_edl(edl)
    if not edl.segments or edl.segments[-1].score is None:
        return []
    last = edl.segments[-1]
    same = [s for s in edl.segments if s.clip == last.clip and s.score is not None]
    best = max(same, key=lambda s: s.score)
    if best.score - last.score < LAST_CUT_DROP:
        return []
    return [f"마지막 컷 {last.id}({last.clip}) 점수 {last.score}가 같은 clip의 최고점 구간 {best.id}({best.score})보다 "
            f"{best.score - last.score}점 낮습니다(더 좋은 장면 뒤에 낮은 장면으로 끝남)"]


def _place_text(seg: Segment, rules: Rules) -> str:
    return (rules.place_of(seg) if rules.place_of is not None else seg.place) or ""


def pace_warnings(edl: EDL | Mapping[str, Any], rules: Rules, shown: int = 5) -> list[str]:
    """영상 리듬 경고(막지 않는다). 시각은 최종 영상 초(인트로 포함, 전환 겹침 반영)다.

    - 화면 글 공백: 본편에서 화면 글(대사·포인트 자막, 말풍선, 새로 뜬 장소 카드)이 `pace_text_gap_s`초보다 오래
      보이지 않는 곳. 글은 `t`부터 표시 시간(`_show_s`, 장소 카드는 포인트 자막 표시 시간)까지 보이고 구간 끝에서
      끊긴다. 장소 카드는 구간 내내 떠 있으므로 앞 구간과 글이 달라 새로 뜬 순간만 센다. 본편 처음·끝 쪽 공백도 센다.
    - 긴 1배속 컷 연속: 출력 `pace_long_take_s`초 이상인 1배속 구간이 `pace_long_take_run`개보다 많이 이어지는 곳.
    """
    edl = as_edl(edl)
    if not edl.segments:
        return []
    base = rules.intro_s if edl.intro else 0.0
    starts: list[float] = []
    t = base
    for i, seg in enumerate(edl.segments):
        t -= overlap_in(edl.segments, i, rules.transition_s)
        starts.append(t)
        t += seg.computed_out
    end_main = t
    shows: list[tuple[float, float]] = []
    prev_place = ""
    for seg, s0 in zip(edl.segments, starts):
        s1 = s0 + seg.computed_out
        for it in _texts(seg):
            shows.append((s0 + it.t, min(s1, s0 + it.t + _show_s(it))))
        place = _place_text(seg, rules)
        if place and place != prev_place:
            shows.append((s0, min(s1, s0 + graphics.caption_duration(place, "point", None))))
        prev_place = place
    shows.sort()
    gaps: list[tuple[float, float]] = []
    seen = base
    for a, b in shows:
        if a - seen > rules.pace_text_gap_s + EPS:
            gaps.append((seen, a))
        seen = max(seen, b)
    if end_main - seen > rules.pace_text_gap_s + EPS:
        gaps.append((seen, end_main))

    def ids(a: float, b: float) -> str:
        hit = [seg.id for seg, s0 in zip(edl.segments, starts) if s0 < b - EPS and s0 + seg.computed_out > a + EPS]
        return hit[0] if len(hit) == 1 else f"{hit[0]}~{hit[-1]}" if hit else "-"

    out = []
    if gaps:
        items = [f"{_r(a):.1f}~{_r(b):.1f}초({b - a:.1f}초, {ids(a, b)})" for a, b in gaps[:shown]]
        more = f" 외 {len(gaps) - shown}곳" if len(gaps) > shown else ""
        out.append(f"{PACE_WARNING}: 화면 글이 {rules.pace_text_gap_s:g}초 넘게 없는 곳 {len(gaps)}곳: "
                   + "; ".join(items) + more)
    runs: list[list[int]] = []
    cur: list[int] = []
    for i, seg in enumerate(edl.segments):
        if abs(seg.speed - 1.0) < EPS and not seg.has_ramp and seg.computed_out >= rules.pace_long_take_s - EPS:
            cur.append(i)
            continue
        if len(cur) > rules.pace_long_take_run:
            runs.append(cur)
        cur = []
    if len(cur) > rules.pace_long_take_run:
        runs.append(cur)
    if runs:
        items = []
        for r in runs[:shown]:
            a, b = starts[r[0]], starts[r[-1]] + edl.segments[r[-1]].computed_out
            items.append(f"{_r(a):.1f}~{_r(b):.1f}초 {len(r)}개({edl.segments[r[0]].id}~{edl.segments[r[-1]].id}, "
                         f"{b - a:.1f}초)")
        more = f" 외 {len(runs) - shown}곳" if len(runs) > shown else ""
        out.append(f"{PACE_WARNING}: {rules.pace_long_take_s:g}초 이상 1배속 구간이 {rules.pace_long_take_run}개 넘게 "
                   f"이어진 곳 {len(runs)}곳: " + "; ".join(items) + more)
    return out


def fix(edl: EDL | Mapping[str, Any], manifest: Mapping[str, Any], rules: Rules) -> EDL:
    """코드가 고칠 수 있는 위반을 고친 새 EDL.

    고치는 것: 원본 범위(없는 clip·뒤집힌 범위는 빼고 원본 길이로 자름), 제외 구간 잘라 내기, 촬영 순서,
    꼭 넣을 장면·반드시 넣을 순간과 겹친 배속 풀기(겹친 범위만 1배속 구간으로 떼고 `warnings`에 남김),
    D-Day(창 판정이 있으면 아이 주인공 비율 50% 기준, 값은 clip의 D+N), 점수 채우기,
    트랜지션(첫 구간 fade_black, none은 같은 원본이 이어질 때만, 배속이 다른 연속 체인 경계는 none), 붙은 구간
    합치기, 배속이 다른 같은 clip 이웃의 3초 이하 틈 메우기, 체인 안 짧은 배속 부분 합치기, 구간 끝 화면 불량
    깎기(`_trim_bad_edges`), 같은 장면 겹침(원본 2초 안) 떼기, `max_take_s` 넘는 컷 나누기(체인이면 가장 긴 1배속 구간), 최소 보이는 길이(모자라면 늘리거나 빼기,
    체인 안이면 이웃에 합치기), 자막·말풍선이 다 보이게 장면 유지(`_hold_screen_text`, 길이 맞추기 앞과 끝),
    길이 초과 줄이기(체인 가운데에 틈을 만들지 않고 화면 글 꼬리를 지킴),
    체인 경계 속도 램프 채우기(자막·말풍선·가림은 같은 원본 시각), out_duration·total_s 다시 계산, 마지막 컷 경고(`warnings`). 길이 부족과 날마다 최소 부족은 고칠 수 없어 `validate`가 보고한다.
    """
    edl = as_edl(edl)
    clips = _clips(manifest)

    drops: list[dict[str, Any]] = []
    overlays_in = _overlay_keys(edl.segments)
    segs: list[Segment] = []
    for seg in edl.segments:
        clip = clips.get(seg.clip)
        if clip is None:
            _drop(drops, seg, "manifest에 없는 clip")
            continue
        dur = float(clip.get("duration_s") or 0)
        if dur and seg.src_out > dur:
            seg.src_out = _r(dur)
        if seg.src_out <= seg.src_in + EPS:
            _drop(drops, seg, "원본 범위가 비었거나 뒤집힘")
            continue
        _fill_ramps([seg])  # 램프는 지우고 끝에서 체인 경계마다 다시 채운다(다시 고쳐도 같은 결과)
        seg.out_duration = seg.computed_out
        segs.append(seg)

    segs = _cut_excluded(segs, rules, drops)
    segs.sort(key=_order_key(clips))
    segs, unsped = _unspeed_musts(segs, rules)
    segs = _join_takes(segs, rules)
    segs = _absorb_short(_fill_speed_gaps(segs, rules), rules)

    checked: list[Segment] = []
    for i, seg in enumerate(segs):
        clip = clips[seg.clip]
        known, want = expected_dday(seg, clip, rules)
        if known:
            seg.dday = want
        elif seg.dday is not None:
            seg.dday = int(clip["d_plus"])
        if seg.score is None:
            seg.score = scene_score(seg, rules)
        if seg.computed_out >= rules.min_segment_s - EPS or _in_chain(segs, i):
            checked.append(seg)
        else:
            _drop(drops, seg, DROP_TOO_SHORT)
    segs = checked
    _trim_bad_edges(segs, rules, drops)  # 말 늘리기 앞: 말이 걸린 끝은 깎지 않고, 늘린 끝은 다시 깎지 않는다
    _keep_speech(segs, clips, rules)
    segs = _absorb_short(_join_takes(segs, rules), rules)
    _normalize_transitions(segs, rules)
    segs = _separate_same_scene(segs, rules, drops)
    _normalize_transitions(segs, rules)
    _fill_ramps(segs)  # 한 컷 길이를 램프 반영 값으로 따진다
    segs = _split_chains(_split_segments(segs, rules), rules)
    edl.segments = _ensure_min_visible(segs, clips, rules, bool(edl.outro), drops)
    _fill_ramps(edl.segments)
    # 길이 줄이기 전에 영상에 있던 순간. 자막 때문에 늘린 끝이 스친 순간은 세지 않게 늘리기 앞에서 본다
    had_moments = _moments_in(edl.segments, rules)
    hold = {"extended": 0, "added": 0.0, "moved": 0}
    _hold_screen_text(edl, clips, rules, True, hold)  # 길이 맞추기 앞: 자막이 다 보이게 늘리거나 앞당긴다
    for _ in range(LENGTH_PASSES):
        _reduce_length(edl, clips, rules, drops)
        # 줄이며 뺀 구간 때문에 바뀐 겹침. 여기서 늘어나 최대를 넘으면 다시 줄인다
        edl.segments = _ensure_min_visible(edl.segments, clips, rules, bool(edl.outro), drops)
        if rules.max_s is None or total_duration(edl, rules) <= rules.max_s + EPS:
            break
    _unique_ids(edl.segments)
    _normalize_transitions(edl.segments, rules)
    _fill_ramps(edl.segments)
    hold_warns = _hold_screen_text(edl, clips, rules, False, hold)  # 전환이 바뀌어 달라진 겹침(늘리기 없이)
    for seg in edl.segments:
        seg.out_duration = seg.computed_out
    edl.total_s = total_duration(edl, rules)
    drops += _lost_overlays(overlays_in, edl.segments, {d["segment"] for d in drops if d.get("kind") == "segment"})
    # 이미 고친 EDL을 다시 고치면 앞 기록을 이어 둔다. 순간 기록은 여전히 빠져 있는 것만 남긴다(다시 들어왔으면 지운다)
    lost = (((had_moments | _length_moments(edl.dropped)) - _moments_in(edl.segments, rules))
            & _moments_in(None, rules))
    edl.dropped = ([d for d in edl.dropped if d.get("kind") != "moment"] + drops
                   + [{"kind": "moment", "clip": c, "src_in": a, "src_out": b, "reason": DROP_MOMENT_LENGTH}
                      for c, a, b in sorted(lost)])
    # 다시 고치면 이미 1배속이라 새로 풀 것이 없다: 앞에서 남긴 줄을 이어 둔다(`dropped`와 같다)
    unspeed = ([f"{UNSPEED_WARNING}{len(unsped)}개: " + ", ".join(unsped)] if unsped
               else [w for w in edl.warnings if w.startswith(UNSPEED_WARNING)])
    edl.warnings = (last_cut_warnings(edl) + dropped_warnings(edl.dropped) + missing_moment_warnings(edl, rules)
                    + unspeed + bad_middle_warnings(edl, rules) + hold_summary(hold) + hold_warns
                    + pace_warnings(edl, rules))
    return edl


def missing_moment_warnings(edl: EDL | Mapping[str, Any], rules: Rules, shown: int = 5) -> list[str]:
    """어느 구간과도 겹치지 않는 반드시 넣을 순간(편집 필수 지침) 요약. 없으면 빈 목록.

    두 가지를 따로 낸다(각각 있을 때만 한 줄).
    - 길이 때문에 뺀 것이 아닌 빠진 순간: `편집 지침 순간 N곳이 영상에 없음: …`(검수 반려 사유).
    - 길이 줄이기 때문에 뺀 순간(`dropped`의 `kind: moment` 기록): `길이 상한 때문에 뺀 순간 N곳(반려 사유 아님): …`.
    """
    edl = as_edl(edl)
    by_length = _length_moments(edl.dropped)
    present = _moments_in(edl.segments, rules)
    missing: list[str] = []
    cut: list[str] = []
    for clip, items in sorted(rules.must_moments.items()):
        for a, b, _, why in items:
            key = (clip, _r(a), _r(b))
            if key not in present:
                (cut if key in by_length else missing).append(f"{clip} {_r(a)}~{_r(b)} {why}".rstrip())

    def line(head: str, rows: list[str]) -> str:
        more = f" 외 {len(rows) - shown}곳" if len(rows) > shown else ""
        return head + "; ".join(rows[:shown]) + more

    out = []
    if missing:
        out.append(line(f"{MISSING_MOMENT_WARNING} {len(missing)}곳이 영상에 없음: ", missing))
    if cut:
        out.append(line(f"{LENGTH_MOMENT_WARNING} {len(cut)}곳(반려 사유 아님): ", cut))
    return out


def _moments_in(segments: Sequence[Segment] | None, rules: Rules) -> set[tuple[str, float, float]]:
    """어느 구간과 겹치는(영상에 있는) 반드시 넣을 순간 `(clip, 시작, 끝)`. `segments`가 None이면 순간 전체."""
    return {(clip, _r(a), _r(b)) for clip, items in rules.must_moments.items() for a, b, _, _ in items
            if segments is None or any(s.clip == clip and _overlap(s.src_in, s.src_out, a, b) > EPS for s in segments)}


def _length_moments(dropped: Iterable[Any]) -> set[tuple[str, float, float]]:
    """`dropped`의 길이 때문에 뺀 순간 기록 `(clip, 시작, 끝)`. 읽지 못하는 항목은 넘긴다."""
    out: set[tuple[str, float, float]] = set()
    for d in dropped:
        if isinstance(d, Mapping) and d.get("kind") == "moment" and d.get("reason") == DROP_MOMENT_LENGTH:
            try:
                out.add((str(d["clip"]), _r(d["src_in"]), _r(d["src_out"])))
            except (KeyError, TypeError, ValueError):
                continue
    return out


def _overlay_keys(segments: Sequence[Segment]) -> list[tuple[str, str, str, str, float]]:
    """구간의 자막·말풍선을 `(종류, 구간, clip, 글, 원본 시각)`으로(잘리며 사라진 것을 찾으려고)."""
    out = []
    for seg in segments:
        for kind, items in (("caption", seg.captions), ("bubble", seg.bubbles)):
            out += [(kind, seg.id, seg.clip, it.text, _r(seg.src_at(it.t))) for it in items]
    return out


def _lost_overlays(before: Sequence[tuple[str, str, str, str, float]], segments: Sequence[Segment],
                   dropped_segments: set[str]) -> list[dict[str, Any]]:
    """보정 전에 있던 자막·말풍선 중 보정 뒤 어느 구간에도 없는 것(뺀 구간에 있던 것은 그 구간 기록으로 갈음)."""
    left: dict[tuple[str, str, str], int] = {}
    for seg in segments:
        for kind, items in (("caption", seg.captions), ("bubble", seg.bubbles)):
            for it in items:
                left[(kind, seg.clip, it.text)] = left.get((kind, seg.clip, it.text), 0) + 1
    out = []
    for kind, sid, clip, text, src_t in before:
        if left.get((kind, clip, text), 0) > 0:
            left[(kind, clip, text)] -= 1
        elif sid not in dropped_segments:
            out.append({"kind": kind, "segment": sid, "clip": clip, "text": text, "src_t": src_t,
                        "reason": DROP_OUTSIDE})
    return out


def dropped_warnings(drops: Sequence[Mapping[str, Any]]) -> list[str]:
    """`EDL.dropped` 요약 한 줄(사용자가 볼 것). 없으면 빈 목록. 길이 때문에 뺀 순간(`kind: moment`)은 세지 않는다
    (`missing_moment_warnings`가 따로 낸다)."""
    segs = [d for d in drops if d.get("kind") == "segment"]
    edges = [d for d in drops if d.get("kind") == "edge"]
    items = [d for d in drops if d.get("kind") not in ("segment", "moment", "edge")]
    if not segs and not edges and not items:
        return []
    parts = []
    if segs:
        parts.append(f"구간 {len(segs)}개(" + ", ".join(f"{d['segment']} {d['reason']}" for d in segs[:3])
                     + (" 외" if len(segs) > 3 else "") + ")")
    if edges:
        cut = sum(float(d.get("src_out", 0)) - float(d.get("src_in", 0)) for d in edges)
        parts.append(f"구간 끝 화면 불량 {len(edges)}곳(원본 {cut:.1f}초)")
    if items:
        parts.append(f"자막·말풍선 {len(items)}개(구간 밖)")
    return ["편집 규칙 보정으로 뺌: " + ", ".join(parts) + " — edl.json dropped"]


def fix_and_validate(edl: EDL | Mapping[str, Any], manifest: Mapping[str, Any], rules: Rules) -> tuple[EDL, list[Violation]]:
    """`fix` 뒤 `validate`. 남은 위반은 편집자에게 다시 보낼 목록이다."""
    fixed = fix(edl, manifest, rules)
    return fixed, validate(fixed, manifest, rules)


__all__ = [
    "Bubble", "Caption", "Cover", "EDL", "Rules", "SceneWindow", "Segment", "Violation",
    "as_edl", "bad_middle_warnings", "boundary_kind", "child_ratio", "continuous", "cuts", "day_min_dates", "dropped_warnings", "expected_dday", "fix", "fix_and_validate", "last_cut_warnings", "merge_segments", "missing_moment_warnings", "pace_warnings",
    "flatten_speed", "is_bad_second", "overlap_in", "same_scene", "scene_score", "scene_windows", "split_take", "sub_segment",
    "subtract_ranges", "total_duration", "transit_speed", "transit_speedup", "validate",
]
