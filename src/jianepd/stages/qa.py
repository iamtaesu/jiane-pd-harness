"""검수 단계: 최종 렌더(`render/final.mp4`)를 코드로 자동 검사하고 검수자 에이전트에게 보여 `qa.json`을 쓴다.

한 회차(round)
0. 완성본(4K)을 한 번 읽어 가로 640px 검수용 사본(`qa/review.mp4`, 소리 복사)을 만든다. 검은 화면·정지·무음은
   사본을 ffmpeg로 한 번(`scan_review`), 한 색·흐림은 사본 본편을 초당 2장으로 한 번(`frame_stats`) 읽고, 접촉
   시트 프레임도 사본에서 뽑는다. 음량·피크(소리만), D-Day 글자, (필요할 때) 민감 재검출은 완성본에서 본다.
   검사별 걸린 초는 `qa.json`의 `timing`.
1. 자동 검사(`auto_checks`):
   - `length`: 최종 길이가 설정 최소(`edit.target_min_s`) 이상·최대(`edit.target_max_s`) 이하. 목표 ± 허용치
     (`edit.target_tolerance_s`)는 맞추려는 목표일 뿐이다. 최대는 프레임·AAC 올림
     `LENGTH_ROUNDING_S`까지 허용한다. 목표가 최소보다 작은 주는 최소 대신 목표 − 허용치를, plan이 "짧음"이면 하한을
     보지 않는다. 길이·컷 값은 `config.length_settings`로 읽는다.
   - `loudness`: `ebur128` 통합 음량이 `output.loudness_lufs` ± 1 LU. 최종 음량 맞춤 기록
     (`render/assembled.loudnorm.json`)이 이 완성본 것이면 `data.normalization`(linear|volume)을 함께 적는다.
   - `true_peak`: `ebur128` 실제 피크 ≤ `output.true_peak_db`(−1 dBTP).
   - `black`: `blackdetect`로 찾은 검은 화면 중 인트로 끝 0.3초(와 첫 컷 0.4초 페이드인) 밖에서 1초 넘게
     이어지는 것이 없어야 함.
   - `freeze`: `freezedetect`로 찾은 정지 화면 중 배속 구간·인트로·아웃트로 카드 밖에서 3초 넘는 것이 없어야 함.
   - `cuts`: EDL의 출력 컷(트랜지션 사이)이 모두 설정 `edit.max_take_s` 이하이고, crossfade·slide·하드컷으로 이은 같은 clip
     이웃 구간이 원본에서 2초 이상 떨어져 있음(가까우면 같은 장면이 겹쳐 보임). `max_cut_s`는 권장 길이라 보지 않는다.
   - `dday`: D-Day가 있는(아이) 구간마다 가운데 프레임의 우측 상단 D-Day 글자 자리를 원본 같은 시각 프레임과
     밝기 비교해 글자가 보이는지.
   - `sensitive`: 자동 가림은 없다. sensitive 단계의 원본 검출과 프리뷰 단계가 목욕·탈의
     창을 정중앙 재검출한 결과(`center_scan`)를 최종 시각으로 옮겨, 점수가 높은 의심 장면의 시각만 모은다.
     완성본 재검출(정중앙 부위 포함)은 그 구간에 가림이 있거나 저장된 `center_scan`이 없을 때만 한다
     (`qa.rescan_final = true`면 늘 한다). 늘 통과이고 목록은 `qa.json`의 `sensitive_review`로 가 사용자가 업로드 뒤 직접 확인한다.
   - `caption_sync`: 대사 자막이 말보다 0.4초 이상 먼저 뜨는지(edit 단계 `edl.json`의 `sync_notes`, 없으면
     `signals`에 적힌 말소리 구간으로 잰다). 경고라 늘 통과하고, 먼저 뜬 자막 목록은 검수자 프롬프트와
     `qa.json`의 `warnings`(완료 알림 경고)로 간다.
   - 경고(늘 통과, 있으면 `warnings`에 요약, `data.ranges`·`data.times`에 최종 시각): `flat`(본편에서 2초 넘게
     거의 한 색인 화면: 벽·바닥), `blur`(2초 넘게 흐림), `silence`(본편의 0.7초 넘는 무음 구간 수와 합),
     `loudness_jump`(이웃 구간의 음량 차가 8 LU를 넘는 곳: 구간마다 겹침을 뺀 안쪽의 momentary 음량을
     `scan_review`의 `ebur128`로 같이 읽어 통합 음량처럼 게이트해 잰다. 거의 무음인 구간은 빼고 본다),
     `last_face`(본편 마지막 구간 끝 2초에서 검수용 사본 4장을 뽑아, 렌더 말풍선과 같은 얼굴 검출
     (`sensitive.FACE_LABELS`, `render.HEAD_MIN_SCORE`)로 얼굴이 하나도 없으면 경고. 검출기가 없으면 보지 않는다).
     경고 검사는 검수자 반려 사유가 아니다(시트에서 실제로 어색할 때만 minor).
2. 최종 영상 접촉 시트(`qa/round_<n>/sheet_<k>.jpg`, 3×3, 칸 640px, 칸 왼쪽 아래에 최종 시각과 구간 id)와
   자동 검사 결과, EDL 요약을 검수자에게 보낸다(민감 구간 시트는 보내지 않는다). 시트 표본은 사건 기준(`event_times`: 자막·말풍선이
   뜬 뒤 0.5초, 구간 사이 겹침 가운데, 구간 시작 뒤·끝 앞 1초, 그 사이 10초 간격, 최대 45장)이다. EDL 요약의
   말풍선은 렌더의 말풍선 계획 파일로 실제로 얹힌 것만 넣고 빠진 것은 `dropped_bubbles`(글과 이유)로 따로 준다.
   구간마다 받아쓰기와 프리뷰어의 목욕·탈의 판정, 날마다 최소 길이의 코드 판정(`edl.validate`)도 함께 준다.
   대사 자막에는 말한 사람(`who`), 구간에는 겹치는 작가 순서 항목(`story.json` `order`)의 코드 자막 판정
   (`caption_mode`)을 싣는다(옛 story에 없으면 그 칸을 뺀다). 설정의 자막 방식(`[captions] mode`)도 함께 준다.
   검수자가 열지 않은 시트가 있으면(backend가 알 때만) 그 시트만 다시 보게 해 답을 합치고(`review_all`), 그래도 남으면 경고를 남긴다.
   코드 담당 자동 검사가 실패하면 결론이 이미 "코드 확인 필요"라 시트를 만들지 않고 검수자도 부르지 않는다
   (`agent_review.summary` = "코드 담당 자동 검사 실패로 검수자 생략", 설정 `qa.agent_on_code_fail = true`면 부른다).
3. 회차 통과 = 자동 검사 전부 통과 그리고 검수자 통과.

반려면 blocker(실패한 자동 검사 + 검수자의 blocker 지적)마다 담당(`fix_by`)을 정해 나눈다. 자동 검사의 담당은
`CHECK_FIX_BY` 표(`length`·`cuts`는 편집자, 음량·피크·검은 화면·정지·D-Day는 코드), 검수자 지적은 그 `fix_by`.
아래 순서로 하나를 고른다(`decide`).
- 같은 blocker가 두 회차 이어지면 멈춘다(`QAFailed`). 자동 검사는 이름, 검수자 지적은 자리(`t_out`이 든 구간의
  clip과 원본 시각, 5초 안은 같은 자리)와 종류(자막·장소 카드는 같은 "글")로 같은지 본다. 자리를 모르면 구간·종류·
  설명 앞부분으로 본다.
- 코드 담당이 하나라도 있으면 다시 만들지 않고 "코드 확인 필요: <코드 담당 사유> / (함께 고칠 것) <나머지>"로
  `QAFailed`(완성본은 남긴다). 편집 목록을 고쳐도 코드 문제는 그대로라서다.
- 말풍선 담당과 편집자 담당이 섞이면 말풍선 담당이 먼저다: 편집을 다시 하지 않고 말풍선만 다시 물어 render부터
  다시 만들고(아래 `rerender`), 편집자·글 담당은 다음 회차 검수에 미룬다(`history`의 `deferred`, 반복 판정에 넣지
  않는다). 편집부터 다시 하면 말풍선 담당 답이 그대로 남아 같은 지적으로 멈추기 때문이다.
- 편집자 담당이 하나라도 있으면 자동 검사 실패와 검수자 의견을 붙여 edit 단계부터 다시 만든다(edit → sound →
  구간 렌더 → 최종 렌더, `rebuild`). 검수자 지적마다 그 자리의 `clip`·`src_t`(원본 초)를 붙인다(`feedback`).
- 모두 글·말풍선 담당이고 지적마다 대상을 찾으면 편집을 다시 하지 않고 render부터 다시 만든다(`rerender`,
  편집자를 부르지 않는다). 글 담당은 구간·시각과 `fix_text`로 `edl.json`의 그 자막·말풍선 글만 바꾼다. 장소 카드
  (`kind: place`)는 그 구간부터 같은 카드가 이어지는 구간들의 `place`를 함께 바꾼다(시각은 보지 않는다). 바꾼
  기록은 `qa.json`의 `text_fixes`. 말풍선 담당(`speaker`: 말풍선이 말한 사람에게서 떨어짐)은 구간·시각으로 그
  말풍선을 찾아 말풍선 담당 캐시(`render/speakers.json`)의 그 답을 지우고, 검수 의견(설명·고칠 방법)을 말풍선
  담당 프롬프트에 실어 다시 묻는다. 기록은 `qa.json`의 `speaker_fixes`.
- 그 밖(고칠 정보가 없음)은 다시 만들지 않고 "코드 확인 필요: <사유>"로 `QAFailed`(완성본은 남긴다).
다시 만드는 동안에는 그 단계(sound·render)의 끝남 표시를 지워 둔다(`remaking`). 끊기면 다음 `start`가 그 단계부터 만든다.
다시 만들기는 최대 `qa.max_rounds`번(검수는 최대 `qa.max_rounds` + 1회차, 기본 3회차)이고, 그 뒤에도 실패면 `qa.json`에 `passed: false`를 남기고
`QAFailed`를 일으킨다(업로드하지 않는다). 편집자가 `edl.json`에 적은 `notes`는 다음 회차 검수 프롬프트와
`qa.json`의 `editor_notes`(실패 알림에 붙는다)로 간다.

`qa.json` = `{passed, checks, agent_review, round}`(마지막 회차)에 `max_rounds`, `short`, `history`
(회차별 요약과 반려 처리 `action`), 검수 모드 `mode`를 더한 것. 회차별 전체 결과는 `qa/round_<n>.json`.

검수 모드(`--qa`): `full`은 위 전체, `auto`는 1의 자동 검사만 하고 검수자를 부르거나 다시 만들지 않는다(`run_auto`),
`skip`은 이 단계를 부르지 않고 통과로 기록한다(`pipeline._qa`). 기본값은 `pipeline.resolve_qa_mode`가 정한다.
"""

from __future__ import annotations

import contextlib
import math
import os
import re
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, Mapping, Sequence

import cv2
import numpy as np

from .. import agents, audio_mix, fit, graphics, llm, profile, speech_align
from .. import edl as edl_mod
from .. import intro as intro_mod
from .. import proxy as proxy_mod
from .. import render as render_mod
from .. import sensitive as sensitive_mod
from ..config import length_range_text, length_settings, load_settings
from ..media import MediaError, hw_decode, probe, run_ffmpeg
from ..workspace import Workspace
from .plan import StageError, load_json_file, read_json, scene_rows, write_json
from .story import CAPTIONS_MODE_KEY, MEMO_KEY, captions_mode, read_memo

ROLE = "qa"
DEFAULT_MAX_ROUNDS = 2
LENGTH_ROUNDING_S = 0.1  # 완성본 길이 상한의 측정 오차(프레임 올림 + AAC 꼬리. 상한에 꽉 찬 편집이 0.04초 길게 나왔다)
LOUDNESS_TOLERANCE_LU = 1.0  # 통합 음량 허용 폭(±)
REVIEW_FACTS_KEY = "검수 기준 값"  # 프롬프트에서 설정의 길이·컷·음량 기준(`review_facts`)을 싣는 제목(지시문은 이름만 쓴다)
BLACK_MIN_S = 1.0  # 이보다 긴 검은 화면은 실패
BLACK_INTRO_ALLOW_S = 0.3  # 인트로 끝 이만큼은 검은 화면 허용
BLACK_PIX_TH = 0.10  # blackdetect 화소 밝기 기준
BLACK_PIC_TH = 0.98  # blackdetect 검은 화소 비율 기준
FREEZE_MIN_S = 3.0  # 이보다 긴 정지 화면은 실패
FREEZE_NOISE = 0.001  # freezedetect 잡음 허용(작을수록 엄격)
# D-Day 표시 판정(밝은 벽처럼 글자색과 비슷한 바탕에서 그려진 D-Day를 없다고 하지 않게): 원본 프레임에 D-Day
# 레이어를 합성한 "예상 화면"을 만들고, 완성본의 원본 대비 변화가 예상 변화를 얼마나 따라가는지(회귀 계수)로 본다.
# 실측: 그린 구간 1.00~1.13, 그리지 않은 어른 구간 0.01. 밝기 차이만 보던 예전 방식은 글자색과
# 비슷한 바탕에서 차이가 작아 기준을 넘지 못했다.
DDAY_LAYER_MIN_A = 0.02  # 레이어 알파(0~1, 불투명도 50% 적용 후)가 이 이상인 화소(글자와 그림자)를 본다
DDAY_MIN_MATCH = 0.5  # 완성본 변화가 예상 변화를 이 비율 이상 따라가면 보인다
DDAY_MIN_CONTRAST = 2.0  # 예상 변화(밝기 0~255, 평균 절댓값)가 이보다 작으면 바탕과 글자색이 같아 판정할 수 없다
DDAY_FADE_END_S = graphics.DDAY_FADE_START_S + graphics.DDAY_FADE_S  # 첫 구간 D-Day가 다 보이는 시각
SENSITIVE_FPS = sensitive_mod.RESCAN_FPS  # 민감 구간 재검출 간격(초당 장수)
SENSITIVE_PAD_S = sensitive_mod.HOLD_S  # 가림 트랙 앞뒤로 더 보는 시간
REVIEW_MIN_SCORE = 0.7  # 확인 목록에 올릴 검출 점수(설정 qa.review_min_score). 낮은 점수는 오검출이 많다
REVIEW_MERGE_S = 3.0  # 이만큼 가까운 의심 시각은 한 곳으로 묶는다
LAST_FRAME_MARGIN_S = 0.1  # 영상 끝에서 이만큼 앞까지만 프레임을 뽑는다
SHEET_STEP_S = 10.0  # 사건 사이를 메우는 표본 간격(EDL이 없으면 고른 간격, 영상이 짧으면 줄인다)
SHEET_CELLS = proxy_mod.GRID * proxy_mod.GRID
SHEET_CELL_W = 640  # 검수 시트 칸 폭(3×3 한 장 1920×1080). 320px에서는 대사 자막 글자가 읽히지 않았다
SHEET_LABEL_SIZE = 30
SHEET_OVERLAY_DELAY_S = 0.5  # 자막·말풍선이 뜬 뒤 이만큼 뒤 프레임(페이드인이 끝난 모습)
SHEET_EDGE_S = 1.0  # 구간 시작 뒤·끝 앞 표본 거리
SHEET_MERGE_S = 0.4  # 이보다 가까운 표본은 하나로 합친다
MAX_SHEETS = 45
MAX_SHEET_CELLS = MAX_SHEETS * SHEET_CELLS
REVIEW_W = 640  # 검수용 사본(`qa/review.mp4`) 가로 폭. 검은 화면·정지·한 색·흐림·무음과 시트 프레임은 이 사본에서 본다
FRAME_STATS_FPS = 2.0  # 한 색·흐림을 볼 표본(초당 장수)
FLAT_MIN_S = 2.0  # 이보다 길게 거의 한 색인 화면(벽·바닥)이면 경고
FLAT_TOL = 12  # 화면 밝기 중앙값에서 이만큼(0~255) 안의 화소를 "같은 색"으로 본다
FLAT_SHARE = 0.9  # 같은 색 화소가 이 비율 이상이면 거의 한 색(D-Day·자막이 얹혀도 잡히게 1이 아님)
FLAT_DARK = BLACK_PIX_TH * 255  # 이보다 어두운 한 색은 검은 화면 검사(`black`)가 맡는다
BLUR_MIN_S = 2.0  # 이보다 길게 흐린 화면이면 경고
BLUR_VAR = 20.0  # 640px 회색조 라플라시안 분산이 이 미만이면 흐림(선명한 장면은 수백)
SILENCE_MIN_S = 0.7  # 본편에서 이보다 긴 무음 구간을 센다
SILENCE_DB = -45  # silencedetect 무음 기준(dBFS)
LOUDNESS_JUMP_LU = 8.0  # 이웃 구간의 음량 차가 이보다 크면 경고
MOMENTARY_S = 0.4  # ebur128 momentary 창 길이(이 길이만큼 지난 시각부터 구간 안 소리만 담는다)
GATE_ABS_LUFS = -70.0  # 통합 음량 절대 게이트
GATE_REL_LU = 10.0  # 통합 음량 상대 게이트
LAST_FACE_S = 2.0  # 마지막 컷 얼굴 경고: 본편 마지막 구간 끝 이만큼을 본다
LAST_FACE_FRAMES = 4  # 그 안에서 고르게 뽑는 검수용 사본 프레임 수
TASK = (
    "완성된 주간 영상을 비공개 업로드 전에 검수해 줘. 아래 접촉 시트 이미지를 Read 도구로 보고, 자동 검사 결과는 "
    "코드가 잰 값이니 그대로 믿어. 자동 검사가 하나라도 실패하면 반려해. 민감 의심 장면은 반려 사유가 아니다"
    "(자동 가림 없음, 사용자가 업로드 뒤 직접 확인한다)."
)

LEFT_TASK = (
    "이 영상의 검수에서 아래 시트는 아직 열어 보지 않았다. 아래 시트를 하나도 빠짐없이 Read 도구로 열어 보고, 거기서 보이는 "
    "문제를 같은 기준으로 적어 줘. 이미 지적한 문제는 다시 적지 않는다. passed는 아래 시트만 보고 정한다."
)
LEFT_CALLS = 2  # 안 본 시트를 다시 보게 하는 최대 호출 수
FOUND_KEY = "이미 지적한 문제(다시 적지 않는다)"
UNSEEN_LABEL = "검수자가 보지 않은 화면"  # 다시 불러도 남은 시트의 경고 머리말

FIX_BY = ("editor", "writer", "speaker", "code")
# 자동 검사의 고칠 담당. 편집 목록(EDL)에 고칠 칸이 있는 것만 편집자이고, 나머지는 코드를 봐야 한다.
CHECK_FIX_BY = {"length": "editor", "cuts": "editor",
                "loudness": "code", "true_peak": "code", "black": "code", "freeze": "code", "dday": "code"}
TEXT_MATCH_S = 3.0  # 글 고치기: 지적 시각에서 이만큼 안에 뜬 자막·말풍선만 그 대상으로 본다
REPEAT_NEAR_S = 5.0  # 반복 판정: 같은 clip·종류 묶음이고 원본 시각이 이만큼 안이면 같은 자리의 같은 문제
KIND_GROUPS = {"caption": "text", "place": "text"}  # 반복 판정에서 같은 문제로 보는 종류 묶음(장소 카드를 caption으로도 적었다)
DETAIL_KEY_CHARS = 30  # 위치를 모르는 지적은 설명 앞 이만큼을 열쇠에 넣는다
AGENT_SKIPPED_SUMMARY = "코드 담당 자동 검사 실패로 검수자 생략"
EDITOR_NOTES_KEY = "편집자 메모(지난 반려 의견을 반영한 내용, 편집자가 적음)"
# 빠진 순간 두 항목(`edl.missing_moment_warnings`의 두 줄을 따로 싣는다). 첫째만 반려 사유다(지시문 `agents/qa.md`)
MISSING_MOMENTS_KEY = "편집 필수 지침(친구와 어울림·웃음·적극적 행동·대화) 중 영상에 없는 순간(코드 판정)"
LENGTH_MOMENTS_KEY = "길이 상한 때문에 코드가 뺀 순간(반려 사유 아님)"
# 편집 단계의 영상 리듬 경고(`edl.pace_warnings`): 검수자가 그 시각의 시트를 보고 늘어지면 minor로 적는다
PACE_KEY = "영상 리듬 경고(코드 판정, 시각은 최종 영상 초. 반려 사유가 아니다)"

Caller = Callable[..., dict[str, Any]]
Rebuilder = Callable[..., Any]


class QAFailed(StageError):
    """검수가 최대 회차까지 통과하지 못했다(업로드하지 않는다). `result`에 `qa.json` 내용이 있다."""

    def __init__(self, message: str, result: Mapping[str, Any]):
        super().__init__(message)
        self.result = dict(result)


def _r(x: float) -> float:
    return round(float(x) + 0.0, 3)


def check(name: str, passed: bool, detail: str, **data: Any) -> dict[str, Any]:
    out: dict[str, Any] = {"name": name, "passed": bool(passed), "detail": detail}
    if data:
        out["data"] = data
    return out


# ---- 시간표 ----
@dataclass
class Timeline:
    """최종 영상 시간표: 인트로 끝, 구간마다 (시작, 끝), 아웃트로 시작, 전체 길이(계획값)."""

    intro_end: float
    segments: list[tuple[float, float]]
    outro_start: float | None
    total: float


def timeline(edl: edl_mod.EDL, settings: Mapping[str, Any] | None = None) -> Timeline:
    """`render.render_final`과 같은 규칙으로 최종 영상 안 구간 시각을 계산한다.

    인트로·아웃트로 길이는 설정 `style`이 정한 카드 길이(파일 경로면 그 파일 길이, `generated`면 만든 카드 길이, `intro.card_duration`).
    아웃트로는 편집할 때 적은 길이를 따른다(`intro.settings_for_edl`).
    """
    settings = intro_mod.settings_for_edl(settings, edl)
    xfade = float(((settings or {}).get("edit") or {}).get("transition_s", 0.75))
    pieces: list[render_mod.Piece] = []
    intro_s = 0.0
    if edl.intro:
        intro_s = intro_mod.card_duration(settings, "intro")
        pieces.append(render_mod.Piece(video=Path("intro"), duration_s=intro_s, name="intro"))
    for i, seg in enumerate(edl.segments):
        overlap = edl_mod.overlap_in(edl.segments, i, xfade)
        pieces.append(render_mod.Piece(video=Path(seg.id), duration_s=seg.computed_out, overlap_s=overlap, name=seg.id))
    if edl.outro:
        outro_s = intro_mod.card_duration(settings, "outro")
        pieces.append(render_mod.Piece(video=Path("outro"), duration_s=outro_s, overlap_s=edl_mod.OUTRO_XFADE_S, name="outro"))
    starts, total = render_mod.timeline(pieces)
    head = 1 if edl.intro else 0
    segs = [(starts[head + i], starts[head + i] + s.computed_out) for i, s in enumerate(edl.segments)]
    return Timeline(intro_end=intro_s, segments=segs, outro_start=starts[-1] if edl.outro else None, total=total)


# ---- 구간 계산 ----
def _subtract(start: float, end: float, allowed: Sequence[Sequence[float]]) -> float:
    """[start, end) 중 allowed 구간들 밖의 길이."""
    keep = [(start, end)]
    for a, b in sorted((float(a), float(b)) for a, b in allowed):
        nxt = []
        for s, e in keep:
            if b <= s or a >= e:
                nxt.append((s, e))
                continue
            if a > s:
                nxt.append((s, a))
            if b < e:
                nxt.append((b, e))
        keep = nxt
    return sum(e - s for s, e in keep)


_BLACK = re.compile(r"black_start:\s*([\d.]+)\s+black_end:\s*([\d.]+)")
_FREEZE_START = re.compile(r"freeze_start:\s*([\d.]+)")
_FREEZE_END = re.compile(r"freeze_end:\s*([\d.]+)")


def parse_blackdetect(stderr: str) -> list[tuple[float, float]]:
    return [(float(a), float(b)) for a, b in _BLACK.findall(stderr or "")]


def parse_freezedetect(stderr: str, duration: float) -> list[tuple[float, float]]:
    """`freezedetect` 로그의 정지 구간. 끝이 없는(영상 끝까지 멈춘) 구간은 `duration`에서 끝난다."""
    out: list[tuple[float, float]] = []
    start: float | None = None
    for line in (stderr or "").splitlines():
        m = _FREEZE_START.search(line)
        if m:
            start = float(m.group(1))
            continue
        m = _FREEZE_END.search(line)
        if m and start is not None:
            out.append((start, float(m.group(1))))
            start = None
    if start is not None:
        out.append((start, float(duration)))
    return out


_SILENCE_START = re.compile(r"silence_start:\s*(-?[\d.]+)")
_SILENCE_END = re.compile(r"silence_end:\s*(-?[\d.]+)")


def parse_silencedetect(stderr: str, duration: float) -> list[tuple[float, float]]:
    """`silencedetect` 로그의 무음 구간. 끝이 없는(영상 끝까지 무음) 구간은 `duration`에서 끝난다."""
    out: list[tuple[float, float]] = []
    start: float | None = None
    for line in (stderr or "").splitlines():
        m = _SILENCE_START.search(line)
        if m:
            start = max(0.0, float(m.group(1)))
            continue
        m = _SILENCE_END.search(line)
        if m and start is not None:
            out.append((start, float(m.group(1))))
            start = None
    if start is not None:
        out.append((start, float(duration)))
    return out


# ---- 검수용 사본 ----
def make_review_copy(final: Path, out: Path) -> Path:
    """완성본을 한 번 읽어 가로 `REVIEW_W`px 검수용 사본을 만든다(소리는 그대로 복사)."""
    out.parent.mkdir(parents=True, exist_ok=True)
    run_ffmpeg(hw_decode(["-i", str(final), "-map", "0:v:0", "-map", "0:a:0?", "-vf", f"scale={REVIEW_W}:-2",
                          "-c:v", "libx264", "-preset", "ultrafast", "-crf", "23", "-pix_fmt", "yuv420p",
                          "-c:a", "copy", str(out)]), timeout=3600)
    return out


@dataclass
class ReviewScan:
    """검수용 사본을 ffmpeg로 한 번 읽어 얻은 검은 화면·정지·무음 구간(최종 영상 초)."""

    black: list[tuple[float, float]]
    freeze: list[tuple[float, float]]
    silence: list[tuple[float, float]]
    momentary: list[tuple[float, float]] = field(default_factory=list)  # (t, M LUFS): ebur128 0.1초마다


def scan_review(path: Path, duration: float, *, has_audio: bool = True) -> ReviewScan:
    """`blackdetect`·`freezedetect`(영상)과 `silencedetect`·`ebur128`(소리)을 한 번의 ffmpeg 실행으로 돌린다."""
    vf = (f"blackdetect=d=0.5:pix_th={BLACK_PIX_TH}:pic_th={BLACK_PIC_TH},"
          f"freezedetect=n={FREEZE_NOISE}:d=1.0")
    args = ["-i", str(path), "-map", "0:v:0", "-vf", vf]
    args += (["-map", "0:a:0", "-af", f"silencedetect=n={SILENCE_DB}dB:d={SILENCE_MIN_S},ebur128"]
             if has_audio else ["-an"])
    r = run_ffmpeg([*args, "-f", "null", "-"], timeout=3600)
    return ReviewScan(black=parse_blackdetect(r.stderr), freeze=parse_freezedetect(r.stderr, duration),
                      silence=parse_silencedetect(r.stderr, duration) if has_audio else [],
                      momentary=parse_ebur128_momentary(r.stderr) if has_audio else [])


_EBUR_FRAME = re.compile(r"\bt:\s*(-?[\d.]+)\s.*?\bM:\s*(-?[\d.]+|-inf|nan)")


def parse_ebur128_momentary(stderr: str) -> list[tuple[float, float]]:
    """`ebur128` 로그의 프레임 줄(`t: … M: …`)에서 (시각, momentary 음량) 목록."""
    out = []
    for line in (stderr or "").splitlines():
        m = _EBUR_FRAME.search(line)
        if not m:
            continue
        try:
            v = float(m.group(2))
        except ValueError:
            v = -math.inf
        out.append((float(m.group(1)), v if math.isfinite(v) else -math.inf))
    return out


def frame_stats(path: Path, times: Sequence[float]) -> list[dict[str, Any]]:
    """시각마다 `{t, flat, dark, sharp}`: 거의 한 색인지(밝기 중앙값 ±`FLAT_TOL` 화소 비율 ≥ `FLAT_SHARE`),
    어두운지, 라플라시안 분산(선명도). 프레임은 가로 `REVIEW_W`로 맞춰 본다."""
    out = []
    for t, frame in sensitive_mod.read_frames(path, times):
        gray = frame if frame.ndim == 2 else cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        h, w = gray.shape[:2]
        if w != REVIEW_W:
            gray = cv2.resize(gray, (REVIEW_W, max(1, round(h * REVIEW_W / max(1, w)))), interpolation=cv2.INTER_AREA)
        g = gray.astype(np.float64)
        med = float(np.median(g))
        share = float((np.abs(g - med) <= FLAT_TOL).mean())
        out.append({"t": _r(t), "flat": share >= FLAT_SHARE, "dark": med < FLAT_DARK,
                    "sharp": round(float(cv2.Laplacian(g, cv2.CV_64F).var()), 2)})
    return out


def body_range(tl: Timeline, duration: float) -> tuple[float, float]:
    """본편(첫 구간 시작 ~ 아웃트로 시작, 없으면 영상 끝) 최종 시각."""
    start = tl.segments[0][0] if tl.segments else 0.0
    end = tl.outro_start if tl.outro_start is not None else (tl.segments[-1][1] if tl.segments else duration)
    return start, min(end, duration) if duration > 0 else end


def _runs(samples: Sequence[Mapping[str, Any]], hit: Callable[[Mapping[str, Any]], bool], step: float
          ) -> list[tuple[float, float]]:
    """연속으로 `hit`인 표본을 `[처음, 마지막 + step)` 구간으로 묶는다."""
    out: list[tuple[float, float]] = []
    prev: float | None = None
    for s in samples:
        t = float(s["t"])
        if not hit(s):
            prev = None
            continue
        if out and prev is not None and t - prev <= step * 1.5 + 1e-6:
            out[-1] = (out[-1][0], t + step)
        else:
            out.append((t, t + step))
        prev = t
    return out


def _clip_ranges(ranges: Sequence[tuple[float, float]], lo: float, hi: float, min_s: float
                 ) -> list[tuple[float, float]]:
    out = []
    for s, e in ranges:
        s, e = max(s, lo), min(e, hi)
        if e - s > min_s + 1e-6:
            out.append((s, e))
    return out


def _warning_check(name: str, ranges: Sequence[tuple[float, float]], what: str, min_s: float) -> dict[str, Any]:
    total = sum(e - s for s, e in ranges)
    rr = [[_r(s), _r(e)] for s, e in ranges]
    if not ranges:
        return check(name, True, f"{min_s:g}초 넘는 {what} 없음", ranges=[], times=[], count=0, total_s=0.0)
    return check(name, True, f"{min_s:g}초 넘는 {what} {len(ranges)}곳, 합 {total:.1f}초", ranges=rr,
                 times=[_r(s) for s, _e in ranges], count=len(ranges), total_s=_r(total))


def check_flat(samples: Sequence[Mapping[str, Any]], body: tuple[float, float],
               step: float = 1.0 / FRAME_STATS_FPS) -> dict[str, Any]:
    """`FLAT_MIN_S`초 넘게 거의 한 색인 화면(경고, 늘 통과). 어두운 한 색은 `black`이 맡아 빼고 본다."""
    ranges = _clip_ranges(_runs(samples, lambda s: s["flat"] and not s["dark"], step), *body, FLAT_MIN_S)
    return _warning_check("flat", ranges, "거의 한 색인 화면(벽·바닥)", FLAT_MIN_S)


def check_blur(samples: Sequence[Mapping[str, Any]], body: tuple[float, float],
               step: float = 1.0 / FRAME_STATS_FPS) -> dict[str, Any]:
    """`BLUR_MIN_S`초 넘게 흐린 화면(경고, 늘 통과). 한 색 화면은 `flat`이 맡아 빼고 본다."""
    ranges = _clip_ranges(_runs(samples, lambda s: s["sharp"] < BLUR_VAR and not s["flat"], step), *body,
                          BLUR_MIN_S)
    return _warning_check("blur", ranges, "흐린 화면", BLUR_MIN_S)


def check_silence(silences: Sequence[tuple[float, float]], body: tuple[float, float]) -> dict[str, Any]:
    """본편에서 `SILENCE_MIN_S`초 넘는 무음 구간의 수와 합(경고, 늘 통과)."""
    return _warning_check("silence", _clip_ranges(silences, *body, SILENCE_MIN_S), "본편 무음", SILENCE_MIN_S)


def gated_loudness(values: Sequence[float]) -> float | None:
    """momentary 음량들을 통합 음량처럼 게이트(절대 −70 LUFS, 상대 −10 LU)해 에너지 평균. 남는 값이 없으면 None."""
    def mean(vs: Sequence[float]) -> float:
        return 10 * math.log10(sum(10 ** (v / 10) for v in vs) / len(vs))

    kept = [v for v in values if math.isfinite(v) and v > GATE_ABS_LUFS]
    if not kept:
        return None
    rel = mean(kept) - GATE_REL_LU
    kept = [v for v in kept if v > rel]
    return mean(kept) if kept else None


def segment_loudness(momentary: Sequence[tuple[float, float]], start: float, end: float,
                     edge_s: float = 0.0) -> float | None:
    """[start, end) 구간의 음량(LUFS). 앞뒤 `edge_s`(구간 사이 겹침)를 빼고, 구간이 짧아 남는 게 없으면 통째로."""
    a, b = start + edge_s, end - edge_s
    if b - a < MOMENTARY_S + 0.2:
        a, b = start, end
    vals = [v for t, v in momentary if a + MOMENTARY_S - 1e-6 <= t <= b + 1e-6]
    if not vals:  # 구간이 창보다 짧다
        vals = [v for t, v in momentary if a - 1e-6 <= t <= b + MOMENTARY_S + 1e-6]
    return gated_loudness(vals)


def check_loudness_jump(momentary: Sequence[tuple[float, float]], tl: Timeline, ids: Sequence[str],
                        edge_s: float = 0.0) -> dict[str, Any]:
    """이웃 구간의 음량 차가 `LOUDNESS_JUMP_LU`를 넘는 곳(경고, 늘 통과). 음량을 못 잰(거의 무음) 구간과는 비교하지 않는다.

    `data.jumps`: `{t(뒤 구간 시작 최종 시각), from, to, from_lufs, to_lufs, diff_lu}`, `data.segments`: 구간별 음량.
    """
    levels = [segment_loudness(momentary, s, e, edge_s) for s, e in tl.segments]
    segs = [{"segment": sid, "lufs": None if v is None else round(v, 1)} for sid, v in zip(ids, levels)]
    jumps = []
    for i in range(1, min(len(levels), len(ids))):
        a, b = levels[i - 1], levels[i]
        if a is None or b is None or abs(b - a) <= LOUDNESS_JUMP_LU + 1e-6:
            continue
        jumps.append({"t": _r(tl.segments[i][0]), "from": ids[i - 1], "to": ids[i], "from_lufs": round(a, 1),
                      "to_lufs": round(b, 1), "diff_lu": round(b - a, 1)})
    times = [j["t"] for j in jumps]
    if not jumps:
        return check("loudness_jump", True, f"이웃 구간 음량 차 {LOUDNESS_JUMP_LU:g} LU 넘는 곳 없음",
                     jumps=[], times=[], count=0, segments=segs)
    worst = max(abs(j["diff_lu"]) for j in jumps)
    return check("loudness_jump", True, f"이웃 구간 음량 차 {LOUDNESS_JUMP_LU:g} LU 넘는 곳 {len(jumps)}곳(최대 {worst:.1f} LU)",
                 jumps=jumps, times=times, count=len(jumps), segments=segs)


def last_face_times(body: tuple[float, float], duration: float) -> list[float]:
    """본편 마지막 구간 끝 `LAST_FACE_S`초 안에서 고르게 `LAST_FACE_FRAMES`개 시각(최종 영상 초)."""
    end = min(body[1], duration - LAST_FRAME_MARGIN_S) if duration > 0 else body[1]
    start = max(body[0], end - LAST_FACE_S)
    if end <= start:
        return []
    step = (end - start) / LAST_FACE_FRAMES
    return [_r(start + (k + 0.5) * step) for k in range(LAST_FACE_FRAMES)]


def check_last_face(frames: Iterable[tuple[float, np.ndarray]], detector: sensitive_mod.Detector | None,
                    segment: str | None = None) -> dict[str, Any]:
    """마지막 컷 얼굴(경고, 늘 통과): 본편 마지막 구간 끝 프레임들(`last_face_times`)에 얼굴이 하나도 없으면 경고.

    얼굴은 렌더 말풍선과 같은 검출(`sensitive.FACE_LABELS`, 점수 `render.HEAD_MIN_SCORE` 이상)로 본다. 누구인지
    가리지 않고 "얼굴이 있음"만 잰다. 검출기가 없으면 보지 않는다. `data.times`는 얼굴이 없을 때만 본 시각."""
    where = f"본편 마지막 구간({segment})" if segment else "본편 마지막 구간"
    if detector is None:
        return check("last_face", True, f"{where} 얼굴: 검출기 없음(보지 않음)", times=[], frames=0, with_face=0)
    seen: list[float] = []
    with_face = 0
    for t, frame in frames:
        h, w = frame.shape[:2]
        faces = sensitive_mod.filter_detections(detector.detect(frame), w, h, labels=sensitive_mod.FACE_LABELS,
                                                min_score=render_mod.HEAD_MIN_SCORE)
        seen.append(_r(t))
        with_face += bool(faces)
    if not seen:
        return check("last_face", True, f"{where} 끝 프레임을 읽지 못함(보지 않음)", times=[], frames=0, with_face=0)
    if with_face:
        return check("last_face", True, f"{where} 끝 {LAST_FACE_S:g}초 {len(seen)}장 중 {with_face}장에 얼굴",
                     times=[], frames=len(seen), with_face=with_face)
    return check("last_face", True, f"{where} 끝 {LAST_FACE_S:g}초 {len(seen)}장에 얼굴이 하나도 없음",
                 times=seen[:1], frames=len(seen), with_face=0, sampled=seen)


WARNING_LABELS = {"flat": "한 색 화면", "blur": "흐린 화면", "silence": "무음", "loudness_jump": "구간 음량 차",
                  "last_face": "마지막 컷 얼굴"}


def screen_sound_warnings(checks: Sequence[Mapping[str, Any]]) -> list[str]:
    """한 색·흐림·무음·구간 음량 차·마지막 컷 얼굴 경고가 있으면 완료 알림 경고 줄들."""
    out = []
    for c in checks:
        label = WARNING_LABELS.get(str(c.get("name")))
        times = ((c.get("data") or {}).get("times") or []) if label else []
        if times:
            out.append(f"{label}: {c['detail']} (" + ", ".join(mmss(t) for t in times[:10]) + ")")
    return out


# ---- 자동 검사 하나씩 ----
def check_length(duration: float, plan: Mapping[str, Any], settings: Mapping[str, Any]) -> dict[str, Any]:
    lengths = length_settings(settings)
    tol = lengths.tolerance_s
    target = plan.get("target_s")
    short = bool(plan.get("short"))
    if target is None:
        return check("length", True, f"목표 길이 없음, 최종 {duration:.1f}초", duration_s=_r(duration))
    target = float(target)
    lo_s, hi_s = lengths.target_min_s, lengths.target_max_s
    # 통과 기준은 설정 최소(target_min_s) 이상·최대(target_max_s) 이하. 목표 ±허용치는 맞추려는 목표일 뿐이다.
    # 짧음 주(목표가 최소보다 작음)는 하한을 보지 않는다.
    low, high = (lo_s if target >= lo_s - 1e-6 else target - tol), hi_s
    # 상한은 편집 목록(`total_s`)에서 지킨다. 완성본은 프레임·AAC 단위로 올림돼 그보다 조금 길다(`LENGTH_ROUNDING_S`)
    ok = duration <= high + LENGTH_ROUNDING_S + 1e-6 and (short or duration >= low - 1e-6)
    note = " (짧음: 목표보다 짧아도 허용)" if short else ""
    return check("length", ok,
                 f"최종 {duration:.1f}초, 허용 {low:.0f}~{high:.0f}초({length_range_text(settings)}, "
                 f"목표 {target:.1f}초){note}",
                 duration_s=_r(duration), target_s=_r(target), tolerance_s=tol, short=short,
                 target_min_s=lo_s, target_max_s=hi_s)


def review_facts(settings: Mapping[str, Any]) -> dict[str, Any]:
    """검수자에게 주는 기준 값(지시문은 이름으로만 부른다): 완성 영상 길이의 최소·최대와 허용치, 권장 장면 길이와
    한 컷 상한, 목표 음량과 허용 폭, 실제 피크 상한."""
    lengths = length_settings(settings)
    out_cfg = settings.get("output") or {}
    return {**lengths.facts(), "max_cut_s": lengths.max_cut_s, "max_take_s": lengths.max_take_s,
            "loudness_lufs": float(out_cfg.get("loudness_lufs", audio_mix.TARGET_LUFS)),
            "loudness_tolerance_lu": LOUDNESS_TOLERANCE_LU,
            "true_peak_db": float(out_cfg.get("true_peak_db", audio_mix.TRUE_PEAK_DB))}


NORMALIZATION_NOTES = {"volume": " · loudnorm이 linear로 돌지 않아 고정 이득(volume)으로 맞춤"}


def check_loudness(loud: audio_mix.Loudness, settings: Mapping[str, Any],
                   normalize_record: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
    """음량·실제 피크 검사. `normalize_record`(`audio_mix.read_normalize_record`)가 있으면 최종 음량 맞춤을
    어느 방식(`normalization`: linear|volume)으로 했는지 음량 칸에 옮긴다."""
    out_cfg = settings.get("output") or {}
    target = float(out_cfg.get("loudness_lufs", audio_mix.TARGET_LUFS))
    peak_max = float(out_cfg.get("true_peak_db", audio_mix.TRUE_PEAK_DB))
    i, tp = loud.integrated_lufs, loud.true_peak_db
    ok_i = math.isfinite(i) and abs(i - target) <= LOUDNESS_TOLERANCE_LU + 1e-6
    ok_tp = tp <= peak_max + 1e-6
    extra: dict[str, Any] = {}
    note = ""
    mode = (normalize_record or {}).get("normalization")
    if mode:
        extra["normalization"] = mode
        note = NORMALIZATION_NOTES.get(str(mode), "")
        if (normalize_record or {}).get("volume_db") is not None:
            extra["volume_db"] = normalize_record["volume_db"]  # type: ignore[index]
    return [
        check("loudness", ok_i, f"통합 음량 {i:.1f} LUFS (목표 {target:.0f}±{LOUDNESS_TOLERANCE_LU:.0f}){note}",
              integrated_lufs=round(i, 2) if math.isfinite(i) else None, lra_lu=round(loud.lra_lu, 2), **extra),
        check("true_peak", ok_tp, f"실제 피크 {tp:.2f} dBTP (기준 ≤ {peak_max:.0f})",
              true_peak_db=round(tp, 2) if math.isfinite(tp) else None),
    ]


def check_black(blacks: Sequence[tuple[float, float]], tl: Timeline) -> dict[str, Any]:
    allowed = [(tl.intro_end - BLACK_INTRO_ALLOW_S, tl.intro_end + edl_mod.FIRST_FADE_S)] if tl.intro_end > 0 else []
    bad = [(s, e) for s, e in blacks if _subtract(s, e, allowed) > BLACK_MIN_S + 1e-6]
    if bad:
        txt = ", ".join(f"{s:.1f}~{e:.1f}초" for s, e in bad)
        return check("black", False, f"{BLACK_MIN_S:.0f}초 넘는 검은 화면: {txt}", ranges=[[_r(s), _r(e)] for s, e in bad])
    return check("black", True, f"인트로 끝 밖에 {BLACK_MIN_S:.0f}초 넘는 검은 화면 없음",
                 ranges=[[_r(s), _r(e)] for s, e in blacks])


def check_freeze(freezes: Sequence[tuple[float, float]], tl: Timeline, edl: edl_mod.EDL) -> dict[str, Any]:
    allowed = [(s, e) for seg, (s, e) in zip(edl.segments, tl.segments) if seg.speed > 1 + 1e-9]
    if tl.intro_end > 0:
        allowed.append((0.0, tl.intro_end))
    if tl.outro_start is not None:
        allowed.append((tl.outro_start, max(tl.total, tl.outro_start) + 1.0))
    bad = [(s, e) for s, e in freezes if _subtract(s, e, allowed) > FREEZE_MIN_S + 1e-6]
    if bad:
        txt = ", ".join(f"{s:.1f}~{e:.1f}초" for s, e in bad)
        return check("freeze", False, f"배속 아닌 곳에 {FREEZE_MIN_S:.0f}초 넘는 정지 화면: {txt}",
                     ranges=[[_r(s), _r(e)] for s, e in bad])
    return check("freeze", True, f"배속 아닌 곳에 {FREEZE_MIN_S:.0f}초 넘는 정지 화면 없음")


def check_cuts(edl: edl_mod.EDL, settings: Mapping[str, Any]) -> dict[str, Any]:
    """EDL의 출력 컷이 모두 설정 `edit.max_take_s` 이하이고, crossfade·slide·하드컷으로 이은 같은 clip 이웃 구간이
    원본에서 2초 이상 떨어져 있는지(가까우면 같은 장면이 겹쳐 보인다). `max_cut_s`는 권장 길이라 보지 않는다."""
    max_take = length_settings(settings).max_take_s
    bad = []
    for cut in edl_mod.cuts(edl):
        length = sum(s.computed_out for s in cut)
        if length > max_take + 1e-6:
            bad.append({"segment": cut[0].id, "length_s": _r(length)})
    overlap = [{"segment": seg.id, "prev": prev.id, "gap_s": _r(seg.src_in - prev.src_out)}
               for prev, seg in zip(edl.segments, edl.segments[1:])
               if seg.transition_in in (*edl_mod.OVERLAP_KINDS, "cut") and edl_mod.same_scene(prev, seg)]
    if bad or overlap:
        parts = []
        if bad:
            parts.append(f"{max_take:g}초 넘는 컷 {len(bad)}개: "
                         + ", ".join(f"{b['segment']} {b['length_s']}초" for b in bad))
        if overlap:
            parts.append(f"같은 장면이 겹쳐 보임 {len(overlap)}곳: "
                         + ", ".join(f"{o['prev']}→{o['segment']} 원본 간격 {o['gap_s']}초" for o in overlap))
        return check("cuts", False, "; ".join(parts), cuts=bad, same_scene=overlap)
    return check("cuts", True, f"모든 컷 {max_take:g}초 이하, 같은 장면 겹침 없음({len(edl_mod.cuts(edl))}컷)")


# ---- D-Day ----
def grab_frame(path: str | os.PathLike[str], t: float, width: int, height: int,
               src_size: Sequence[int] | None = None, punch_in: bool = False) -> np.ndarray:
    """영상의 t초 프레임을 `width×height`로 맞춰 회색조 배열로 읽는다. 맞춤은 구간 렌더와 같다(`fit.fit_filter`:
    `src_size`(원본 표시 크기)의 화면 비율이 출력과 다르면 흐린 배경, 같거나 모르면 비율 유지와 검은 여백).
    `punch_in`이면 확대한 구간(`Segment.punch_in`)과 견주게 가운데를 같은 배율로 키운다."""
    zoom = f"{render_mod.punch_in_filter(width, height)}," if punch_in else ""
    vf = f"{fit.fit_filter(width, height, src_size)},{zoom}format=gray"
    r = _run_raw(["-v", "error", "-ss", f"{max(0.0, t):.3f}", "-i", str(path), "-frames:v", "1",
                  "-vf", vf, "-f", "rawvideo", "-pix_fmt", "gray", "-"])
    need = width * height
    if len(r) < need:
        raise MediaError(f"프레임을 읽지 못함: {path} @ {t:.3f}초")
    return np.frombuffer(r[:need], dtype=np.uint8).reshape(height, width).astype(np.float64)


def _run_raw(args: Sequence[str]) -> bytes:
    """ffmpeg 표준 출력(바이너리)을 돌려준다."""
    import subprocess

    from ..media import tool_path

    cmd = [tool_path("ffmpeg"), "-hide_banner", "-nostdin", *[str(a) for a in args]]
    r = subprocess.run(cmd, capture_output=True, timeout=600, stdin=subprocess.DEVNULL)
    if r.returncode != 0:
        raise MediaError(f"ffmpeg 종료 코드 {r.returncode}", cmd=cmd, returncode=r.returncode,
                         stderr_tail=r.stderr.decode("utf-8", "replace")[-2000:])
    return r.stdout


@dataclass(frozen=True)
class DDayLayer:
    """화면에 얹히는 D-Day 레이어(숫자 부분)의 화면 안 영역 `box = (x0, y0, x1, y1)`과 그 영역의 알파(0~1, 불투명도
    적용 후)·색 밝기(0~255, 회색조 프레임과 같은 눈금)."""
    box: tuple[int, int, int, int]
    alpha: np.ndarray
    luma: np.ndarray


def dday_layer(n: int, width: int, height: int) -> DDayLayer:
    """D+`n` 레이어(`graphics.dday_image`, 렌더와 같은 그림). 숫자 부분만 본다. 아래의 개월·일 줄은 넣지 않아
    그 줄 때문에 판정이 달라지지 않는다."""
    img, (x, y) = graphics.dday_image(n, width, height)
    alpha = np.asarray(img.getchannel("A"), dtype=np.float64) / 255.0
    rgb = np.asarray(img.convert("RGB"), dtype=np.float64)
    luma = 0.2126 * rgb[..., 0] + 0.7152 * rgb[..., 1] + 0.0722 * rgb[..., 2]
    h, w = alpha.shape
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = max(x0, min(width, x + w)), max(y0, min(height, y + h))
    sl = (slice(y0 - y, y1 - y), slice(x0 - x, x1 - x))
    return DDayLayer((x0, y0, x1, y1), alpha[sl], luma[sl])


def dday_visibility(final_frame: np.ndarray, source_frame: np.ndarray, layer: DDayLayer) -> tuple[float, float]:
    """`(따라감, 예상 변화)`. 예상 변화 p = 알파 × (레이어 밝기 − 원본)이고, 따라감은 완성본 변화 d(화면 전체 차이의
    중앙값 = 압축·시각 오차를 뺀 값)를 p에 맞춘 회귀 계수 Σdp / Σp²다. D-Day가 그려져 있으면 1 가까이, 없으면 0
    가까이 나온다. 예상 변화는 레이어 화소의 |p| 평균이다(작으면 바탕과 글자색이 같아 판정할 수 없다)."""
    x0, y0, x1, y1 = layer.box
    region = layer.alpha >= DDAY_LAYER_MIN_A
    if x1 <= x0 or y1 <= y0 or not region.any():
        return 0.0, 0.0
    offset = float(np.median(final_frame - source_frame))
    src = source_frame[y0:y1, x0:x1][region]
    d = final_frame[y0:y1, x0:x1][region] - src - offset
    p = layer.alpha[region] * (layer.luma[region] - src)
    energy = float((p * p).sum())
    contrast = float(np.abs(p).mean())
    if energy <= 0:
        return 0.0, contrast
    return float((d * p).sum() / energy), contrast


def _sample_time(seg: edl_mod.Segment, first: bool, overlap: float, frac: float = 0.5) -> float:
    """구간 안에서 D-Day를 볼 시각(구간 기준). 트랜지션과 첫 구간 페이드인을 피한 `frac` 지점(기본 가운데)."""
    dur = seg.computed_out
    t = dur * frac
    low = max(overlap, DDAY_FADE_END_S + 0.1 if first else 0.0)
    if t < low:
        t = min(low, max(0.0, dur - 0.1))
    return t


# D-Day는 구간 내내 같은 자리에 있으므로 세 곳을 보고 가장 잘 따라가는 값을 쓴다. 한 곳만 보면 흰 벽처럼 글자색과
# 비슷한 배경이나 움직임 때문에 그려진 D-Day를 없다고 판정할 수 있다.
DDAY_SAMPLE_FRACS = (0.5, 0.25, 0.75)


def check_dday(final: Path, edl: edl_mod.EDL, tl: Timeline, manifest: Mapping[str, Any],
               settings: Mapping[str, Any]) -> dict[str, Any]:
    width, height = graphics.output_size(settings)
    xfade = float((settings.get("edit") or {}).get("transition_s", 0.75))
    clips = {c["id"]: c for c in manifest.get("clips", [])}
    child = profile.child_name(settings) or agents.CHILD_FALLBACK
    rows, bad = [], []
    for i, (seg, (start, _end)) in enumerate(zip(edl.segments, tl.segments)):
        if seg.dday is None:
            continue
        overlap = edl_mod.overlap_in(edl.segments, i, xfade)
        t_local = _sample_time(seg, i == 0, overlap)
        t_out = start + t_local
        clip = clips.get(seg.clip)
        if clip is None or not Path(str(clip.get("path", ""))).is_file():
            row = {"segment": seg.id, "t_out": _r(t_out), "visible": False, "score": None, "detail": "원본 없음"}
        else:
            layer = dday_layer(seg.dday, width, height)
            best: tuple[float, float, float] | None = None  # (따라감, 예상 변화, 완성본 시각): 판정할 수 있는 것 중 최고
            flat: tuple[float, float, float] | None = None  # 판정할 수 없는(바탕과 글자색이 같은) 첫 지점
            for frac in DDAY_SAMPLE_FRACS:
                t_local = _sample_time(seg, i == 0, overlap, frac)
                match, contrast = dday_visibility(grab_frame(final, start + t_local, width, height),
                                                  grab_frame(clip["path"], seg.src_at(t_local), width, height,
                                                             fit.clip_display_size(clip), seg.punch_in),
                                                  layer)
                if contrast < DDAY_MIN_CONTRAST:
                    flat = flat or (match, contrast, start + t_local)
                    continue
                if best is None or match > best[0]:
                    best = (match, contrast, start + t_local)
                if match >= DDAY_MIN_MATCH:
                    break
            if best is not None:  # 판정할 수 있는 지점이 하나라도 있으면 그 지점들로 정한다
                match, contrast, t_out = best
                row = {"segment": seg.id, "t_out": _r(t_out), "visible": match >= DDAY_MIN_MATCH,
                       "score": round(match, 2), "contrast": round(contrast, 2)}
            else:  # 세 지점 모두 바탕과 글자색이 같으면(보는 사람에게도 안 보인다) 코드 문제로 보지 않는다
                match, contrast, t_out = flat
                row = {"segment": seg.id, "t_out": _r(t_out), "visible": True, "score": round(match, 2),
                       "contrast": round(contrast, 2), "detail": "바탕과 글자색이 비슷해 판정할 수 없음"}
        rows.append(row)
        if not row["visible"]:
            bad.append(row)
    if not rows:
        return check("dday", True, "D-Day가 있는 구간 없음(어른 영상)", segments=[])
    if bad:
        return check("dday", False, f"D-Day가 안 보이는 {child} 구간: " + ", ".join(
            f"{b['segment']}({b['t_out']}초)" for b in bad), segments=rows)
    return check("dday", True, f"{child} 구간 {len(rows)}개 모두 D-Day 보임", segments=rows)


# ---- 민감 구간 ----
def sensitive_ranges(edl: edl_mod.EDL, tl: Timeline, scenes: Any) -> list[dict[str, Any]]:
    """최종 영상에서 다시 볼 민감 구간 `[{segment, start, end}]`(최종 시각).

    가림(covers)이 있는 구간은 가림 시각 앞뒤 `SENSITIVE_PAD_S`초, 프리뷰어가 목욕·탈의라고 한 창과 겹치는
    구간은 겹친 부분 전체.
    """
    flagged: dict[str, list[tuple[float, float]]] = {}
    for w in scene_rows(scenes or {}):
        if w.get("bath_or_undressed"):
            flagged.setdefault(str(w.get("clip")), []).append((float(w["start"]), float(w["end"])))
    out = []
    for seg, (start, end) in zip(edl.segments, tl.segments):
        spans: list[tuple[float, float]] = []
        if seg.covers:
            ts = [float(c.t) for c in seg.covers]
            spans.append((min(ts) - SENSITIVE_PAD_S, max(ts) + SENSITIVE_PAD_S))
        for a, b in flagged.get(seg.clip, []):
            lo, hi = max(a, seg.src_in), min(b, seg.src_out)
            if hi > lo:
                spans.append((seg.out_at(lo), seg.out_at(hi)))
        for a, b in sensitive_mod.merge_ranges(spans):
            s, e = max(start, start + a), min(end, start + b)
            if e > s:
                out.append({"segment": seg.id, "start": _r(s), "end": _r(e)})
    return out


def sample_times(ranges: Sequence[Mapping[str, Any]], fps: float = SENSITIVE_FPS,
                 duration: float | None = None) -> list[float]:
    """구간들을 초당 `fps`장으로 훑을 시각. `duration`을 주면 마지막 프레임 앞까지만."""
    times: set[float] = set()
    for r in ranges:
        s, e = float(r["start"]), float(r["end"])
        if duration is not None:
            e = min(e, max(0.0, duration - LAST_FRAME_MARGIN_S))
            if e < s:
                continue
        n = max(1, int(math.floor((e - s) * fps)) + 1)
        times.update(_r(min(e, s + k / fps)) for k in range(n))
    return sorted(times)


def review_min_score(settings: Mapping[str, Any] | None) -> float:
    return float(((settings or {}).get("qa") or {}).get("review_min_score", REVIEW_MIN_SCORE))


def mmss(t: float) -> str:
    t = max(0, int(round(float(t))))
    return f"{t // 60}:{t % 60:02d}"


def _sensitive_data(ws: Workspace, clip: str, cache: dict[str, Any]) -> Mapping[str, Any]:
    if clip not in cache:
        p = ws.sensitive(clip)
        cache[clip] = read_json(p) if Path(p).is_file() else {}
    return cache[clip]


def _saved_detections(data: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """sensitive 파일의 원본 검출과 프리뷰 단계 정중앙 재검출(`center_scan.detections`)."""
    rows = list(data.get("detections") or [])
    scan = data.get("center_scan")
    if isinstance(scan, Mapping):
        rows += list(scan.get("detections") or [])
    return rows


def source_review_points(ws: Workspace, edl: edl_mod.EDL, tl: Timeline, min_score: float) -> list[dict[str, Any]]:
    """sensitive 단계 검출과 프리뷰 단계 정중앙 재검출(원본 시각 기준) 중 점수 `min_score` 이상을 최종 영상
    시각으로 옮긴다. 두 검출 모두 화면 맞춤(`fit.fit_filter`)을 거친 분석용 사본에서 했으므로 세로·HDR 원본도 완성본과
    같은 화면을 본 결과다. 목록에는 상자 좌표를 싣지 않는다."""
    out = []
    cache: dict[str, Any] = {}
    for seg, (start, end) in zip(edl.segments, tl.segments):
        for d in _saved_detections(_sensitive_data(ws, seg.clip, cache)):
            t = float(d.get("t", -1))
            if not (seg.src_in <= t < seg.src_out):
                continue
            boxes = [b for b in d.get("boxes", []) if float(b.get("score", 0)) >= min_score]
            if boxes:
                best = max(boxes, key=lambda b: float(b.get("score", 0)))
                out.append({"t_out": _r(start + seg.out_at(t)), "segment": seg.id, "clip": seg.clip,
                            "src_t": _r(t), "label": best.get("label"), "score": round(float(best["score"]), 2)})
    return out


def final_rescan_ranges(ws: Workspace, edl: edl_mod.EDL, ranges: Sequence[Mapping[str, Any]],
                        settings: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """민감 구간 중 완성본에서 다시 검출할 것. `[qa] rescan_final = true`면 전부.

    아니면 구간에 가림(covers)이 있거나(완성본 화면이 원본과 다르다) clip의 sensitive 파일에 프리뷰 단계
    정중앙 재검출(`center_scan`)이 없을 때(옛 작업 폴더)만. 나머지는 `source_review_points`가 저장값을 옮긴다.
    """
    if bool(((settings or {}).get("qa") or {}).get("rescan_final", False)):
        return [dict(r) for r in ranges]
    segs = {s.id: s for s in edl.segments}
    cache: dict[str, Any] = {}
    out = []
    for r in ranges:
        seg = segs.get(str(r.get("segment")))
        if seg is None or seg.covers or not isinstance(_sensitive_data(ws, seg.clip, cache).get("center_scan"), Mapping):
            out.append(dict(r))
    return out


def merge_points(points: Sequence[Mapping[str, Any]], gap: float = REVIEW_MERGE_S) -> list[dict[str, Any]]:
    """가까운(`gap`초 안) 의심 시각을 하나로 묶는다(가장 높은 점수를 남김)."""
    out: list[dict[str, Any]] = []
    for p in sorted(points, key=lambda p: float(p["t_out"])):
        if out and float(p["t_out"]) - float(out[-1]["t_end"]) <= gap:
            out[-1]["t_end"] = p["t_out"]
            if float(p.get("score", 0)) > float(out[-1].get("score", 0)):
                out[-1].update({k: p[k] for k in ("label", "score", "clip", "src_t") if k in p})
        else:
            out.append({**p, "t_end": p["t_out"]})
    return out


def check_sensitive(final: Path, ranges: Sequence[Mapping[str, Any]], detector: sensitive_mod.Detector | None,
                    duration: float | None = None, *, min_score: float = REVIEW_MIN_SCORE,
                    extra: Sequence[Mapping[str, Any]] = (),
                    rescan: Sequence[Mapping[str, Any]] | None = None) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """민감 의심 장면을 확인용으로 모은다(업로드를 막지 않고 시각만 알린다).

    목욕·탈의 구간 중 `rescan`(주지 않으면 `ranges` 전부)만 최종 영상에서 다시 검출하고, `extra`(원본·프리뷰
    검출을 옮긴 점)와 합쳐 점수 `min_score` 이상만 남긴다. 결과는 늘 통과이고 `review`에
    `[{t_out, t_end, label, score, ...}]`. 검출기는 다시 검출할 구간이 있을 때만 쓴다.
    """
    points = [dict(p) for p in extra]
    frames = 0
    again = list(ranges if rescan is None else rescan)
    if again:
        detector = detector or sensitive_mod.NudeNetDetector()
        times = sample_times(again, duration=duration)
        samples = sensitive_mod.scan_video(final, detector, times, center=True)
        frames = len(samples)
        for s in samples:
            boxes = [b for b in s["boxes"] if float(b.get("score", 0)) >= min_score]
            if boxes:
                best = max(boxes, key=lambda b: float(b.get("score", 0)))
                points.append({"t_out": _r(s["t"]), "label": best.get("label"), "score": round(float(best["score"]), 2)})
    review = merge_points(points)
    rr = [dict(r) for r in ranges]
    data = {"ranges": rr, "rescanned": [dict(r) for r in again], "frames": frames}
    if review:
        txt = ", ".join(f"{mmss(p['t_out'])}({p['score']})" for p in review[:10])
        return check("sensitive", True, f"확인해 볼 민감 의심 장면 {len(review)}곳(점수 {min_score} 이상, 가림 없음): {txt}",
                     **data, review=review), review
    return check("sensitive", True, f"점수 {min_score} 이상 민감 의심 장면 없음", **data, review=[]), []

# ---- 자막 싱크 ----
def stored_spans(ws: Workspace, clip: str) -> list[tuple[float, float]] | None:
    """`signals/<clip>.json`에 적힌 말소리 구간만 읽는다(qa에서는 원본 소리를 다시 재지 않는다). 없으면 None."""
    p = ws.signals(clip)
    data = read_json(p) if Path(p).is_file() else {}
    if not isinstance(data.get("speech_spans"), list):
        return None
    return [(float(s), float(e)) for s, e in data["speech_spans"]]


def check_caption_sync(report: Mapping[str, Any] | None, edl: edl_mod.EDL, tl: Timeline) -> dict[str, Any]:
    """대사 자막이 말보다 먼저 뜨는지(edit 단계 `sync_notes`, 경고라 늘 통과). `data.early`에 먼저 뜬 자막의
    `{segment, t_out(완성본 초), text, silent_lead_s(원본 초)}`."""
    report = report or {}
    starts = {s.id: a for s, (a, _b) in zip(edl.segments, tl.segments)}
    rows = [r for r in report.get("captions") or [] if r.get("early")]
    early = [{"segment": r.get("segment"), "t_out": _r(starts.get(r.get("segment"), 0.0) + float(r.get("t", 0.0))),
              "text": r.get("text"), "silent_lead_s": r.get("silent_lead_s")} for r in rows]
    n = int(report.get("dialogue", 0) or 0)
    limit = float(report.get("early_s", speech_align.SYNC_EARLY_S))
    return check("caption_sync", True, f"대사 자막 {n}개 중 {len(early)}개가 말보다 {limit:g}초 이상 먼저 뜸",
                 dialogue=n, early=early)


def caption_sync_warning(checks: Sequence[Mapping[str, Any]]) -> str | None:
    """먼저 뜬 대사 자막이 있으면 완료 알림 경고 한 줄."""
    c = next((c for c in checks if c.get("name") == "caption_sync"), None)
    early = ((c or {}).get("data") or {}).get("early") or []
    if not early:
        return None
    return "자막 싱크: " + c["detail"] + " (" + ", ".join(f"{mmss(e['t_out'])}" for e in early[:10]) + ")"


# ---- 접촉 시트 ----
def sheet_step(duration: float) -> float:
    return max(0.5, min(SHEET_STEP_S, duration / SHEET_CELLS)) if duration > 0 else SHEET_STEP_S


# 표본 종류(줄일 때 뒤에서부터: 메움 → 구간 시작·끝 → 겹침 → 자막·말풍선)
EV_OVERLAY, EV_OVERLAP, EV_EDGE, EV_FILL = "overlay", "overlap", "edge", "fill"
_REDUCE_ORDER = (EV_FILL, EV_EDGE, EV_OVERLAP, EV_OVERLAY)


def _seg_label(t: float, edl: edl_mod.EDL, tl: Timeline) -> str:
    """최종 시각 t에 화면에 있는 구간 id(겹침이면 `s1→s2`, 구간 밖이면 인트로·아웃트로)."""
    ids = [s.id for s, (a, b) in zip(edl.segments, tl.segments) if a - 1e-6 <= t < b - 1e-6]
    if ids:
        return "→".join(ids[-2:])
    if tl.segments and t < tl.segments[0][0]:
        return "인트로"
    return "아웃트로" if tl.outro_start is not None else ""


def _thin(items: list[Any], keep: int) -> list[Any]:
    """`items`에서 고르게 `keep`개만 남긴다."""
    if keep <= 0:
        return []
    if keep >= len(items):
        return list(items)
    step = len(items) / keep
    return [items[int(k * step)] for k in range(keep)]


def event_times(edl: edl_mod.EDL, tl: Timeline, duration: float,
                rendered: Mapping[str, set[int]] | None = None, *, max_cells: int = MAX_SHEET_CELLS
                ) -> list[dict[str, Any]]:
    """검수 시트 표본 시각 `[{t, kind, label}]`(최종 영상 초, 오름차순).

    (가) 자막·말풍선이 뜬 뒤 `SHEET_OVERLAY_DELAY_S`초, (나) 구간 사이 겹침의 가운데, (다) 구간 시작
    `SHEET_EDGE_S`초 뒤와 끝 `SHEET_EDGE_S`초 앞, (라) 그 사이를 `SHEET_STEP_S`초 간격으로 메움.
    `SHEET_MERGE_S`초 안에 붙은 시각은 하나로 합친다(앞 종류가 남는다). `max_cells`를 넘으면 (라)부터 고르게 줄인다.
    `rendered`(구간 id → 렌더된 말풍선 순서)를 주면 렌더된 말풍선만 본다.
    """
    end_t = max(0.0, duration - LAST_FRAME_MARGIN_S)
    raw: list[tuple[float, str]] = []
    for i, (seg, (a, b)) in enumerate(zip(edl.segments, tl.segments)):
        shown = [float(c.t) for c in seg.captions]
        keep = None if rendered is None else rendered.get(seg.id, set())
        shown += [float(bb.t) for k, bb in enumerate(seg.bubbles) if keep is None or k in keep]
        for t in shown:
            at = a + t + SHEET_OVERLAY_DELAY_S
            raw.append((at if at < b else a + t, EV_OVERLAY))
        if i > 0 and a < tl.segments[i - 1][1] - 1e-6:
            raw.append(((a + tl.segments[i - 1][1]) / 2, EV_OVERLAP))
        if b - a > 2 * SHEET_EDGE_S:
            raw += [(a + SHEET_EDGE_S, EV_EDGE), (b - SHEET_EDGE_S, EV_EDGE)]
        else:
            raw.append(((a + b) / 2, EV_EDGE))
    rank = {k: n for n, k in enumerate(reversed(_REDUCE_ORDER))}
    kept: list[tuple[float, str]] = []
    for t, kind in sorted(((min(max(0.0, t), end_t), k) for t, k in raw), key=lambda x: (rank[x[1]], x[0])):
        if all(abs(t - u) >= SHEET_MERGE_S for u, _ in kept):
            kept.append((t, kind))
    # (라) 사건 사이(영상 처음·끝 포함)가 SHEET_STEP_S보다 벌어지면 그 간격으로 메운다
    marks = sorted({0.0, end_t, *(t for t, _ in kept)})
    for lo, hi in zip(marks, marks[1:]):
        n = int((hi - lo) // SHEET_STEP_S)
        for k in range(1, n + 1):
            t = lo + (hi - lo) * k / (n + 1)
            if all(abs(t - u) >= SHEET_MERGE_S for u, _ in kept):
                kept.append((t, EV_FILL))
    if not kept:
        kept = [(0.0, EV_FILL)]
    over = len(kept) - max_cells
    for kind in _REDUCE_ORDER:
        if over <= 0:
            break
        group = sorted(x for x in kept if x[1] == kind)
        if not group:
            continue
        stay = _thin(group, max(0, len(group) - over))
        over -= len(group) - len(stay)
        kept = [x for x in kept if x[1] != kind] + stay
    return [{"t": _r(t), "kind": kind, "label": f"{mmss_tenth(t)} {_seg_label(t, edl, tl)}".strip()}
            for t, kind in sorted(kept)]


def mmss_tenth(t: float) -> str:
    """`m:ss.s` 표기(검수 시트 라벨: 자막이 뜬 순간을 0.1초까지)."""
    t = max(0.0, round(float(t), 1))
    m, s = divmod(t, 60)
    return f"{int(m)}:{s:04.1f}"


def extract_frames(final: Path, times: Sequence[float], out_dir: Path, prefix: str) -> list[tuple[float, Path | None]]:
    """시각마다 프레임 JPG(가로 `SHEET_CELL_W`)를 뽑는다. 영상 하나를 한 번만 읽는다."""
    out_dir.mkdir(parents=True, exist_ok=True)
    width = SHEET_CELL_W
    out: list[tuple[float, Path | None]] = []
    for k, (t, frame) in enumerate(sensitive_mod.read_frames(final, times)):
        h, w = frame.shape[:2]
        small = cv2.resize(frame, (width, max(1, round(h * width / max(1, w)))), interpolation=cv2.INTER_AREA)
        p = out_dir / f"{prefix}_{k:04d}.jpg"
        sensitive_mod.write_image(p, small)
        out.append((t, p))
    return out


def make_sheets(frames: Sequence[tuple[float, Path | None]], out_dir: Path, prefix: str,
                labels: Sequence[str] | None = None) -> list[dict[str, Any]]:
    """프레임 9장씩 3×3 시트(칸 폭 `SHEET_CELL_W`, 라벨은 칸 왼쪽 아래). `[{path, times, labels}]`.

    라벨을 왼쪽 아래에 두는 것은 왼쪽 위 장소 카드와 오른쪽 위 D-Day를 가리지 않기 위해서다."""
    labels = list(labels) if labels is not None else [mmss_tenth(t) for t, _ in frames]
    sheets = []
    for k in range(0, len(frames), SHEET_CELLS):
        chunk = list(frames[k:k + SHEET_CELLS])
        names = labels[k:k + SHEET_CELLS]
        path = proxy_mod.render_sheet(chunk, out_dir / f"{prefix}_{k // SHEET_CELLS + 1}.jpg", cell_w=SHEET_CELL_W,
                                      labels=names, label_at="bottom", label_size=SHEET_LABEL_SIZE)
        sheets.append({"path": str(path), "times": [_r(t) for t, _ in chunk], "labels": names})
    return sheets


def final_sheets(final: Path, duration: float, out_dir: Path, edl: edl_mod.EDL | None = None,
                 tl: Timeline | None = None, rendered: Mapping[str, set[int]] | None = None) -> list[dict[str, Any]]:
    """최종 영상 검수 시트. `edl`·`tl`이 있으면 사건 기준 표본(`event_times`), 없으면 고른 간격."""
    if edl is not None and tl is not None:
        events = event_times(edl, tl, duration, rendered)
        times, labels = [e["t"] for e in events], [e["label"] for e in events]
    else:
        step = sheet_step(duration)
        times = [_r(step / 2 + k * step) for k in range(max(1, int(duration // step)))]
        times = [t for t in times if t < duration - LAST_FRAME_MARGIN_S] or [0.0]
        labels = None
    frames = extract_frames(final, times, out_dir / "frames", "f")
    if labels is not None:  # 읽은 시각에 맞춰 라벨을 고른다(영상 끝을 못 읽으면 프레임이 모자랄 수 있다)
        by_t = {_r(t): name for t, name in zip(times, labels)}
        labels = [by_t.get(_r(t), mmss_tenth(t)) for t, _ in frames]
    return make_sheets(frames, out_dir, "sheet", labels)


# ---- 한 회차 ----
def auto_checks(ws: Workspace, *, settings: Mapping[str, Any], detector: sensitive_mod.Detector | None = None,
                ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """자동 검사 목록과 검수자에게 줄 재료(시간표, 민감 구간, 길이)."""
    final = ws.final_video
    if not final.is_file():
        raise StageError(f"최종 영상이 없습니다(render 먼저): {final}")
    manifest = load_json_file(ws.manifest, "manifest.json", "ingest")
    plan = load_json_file(ws.plan, "plan.json", "plan")
    edl_raw = load_json_file(ws.edl, "edl.json", "edit")
    edl = edl_mod.as_edl({k: v for k, v in edl_raw.items() if k in edl_mod.EDL.model_fields})
    scenes = read_json(ws.scenes) if ws.scenes.is_file() else {}
    info = probe(final)
    tl = timeline(edl, settings)
    timing: dict[str, float] = {}
    clock = _Clock(timing)

    with clock("review_copy"):
        review = make_review_copy(final, review_copy_path(ws))
    checks = [check_length(info.duration_s, plan, settings)]
    with clock("loudness"):  # 음량·실제 피크는 완성본 소리 그대로 잰다(소리만 읽는다)
        try:
            # 최종 렌더의 음량 맞춤 방식(render/assembled.mov → 완성본 normalize 기록, 다른 판이면 없음)
            norm = audio_mix.read_normalize_record(ws.render_dir / "assembled.mov", final)
            checks += check_loudness(audio_mix.measure_ebur128(final), settings, norm)
        except (MediaError, audio_mix.AudioMixError) as e:
            checks += [check("loudness", False, f"음량 측정 실패: {str(e).splitlines()[0]}"),
                       check("true_peak", False, "음량 측정 실패")]
    with clock("scan"):  # 검은 화면·정지·무음: 사본을 한 번 읽는다
        scan = scan_review(review, info.duration_s, has_audio=info.has_audio)
    checks.append(check_black(scan.black, tl))
    checks.append(check_freeze(scan.freeze, tl, edl))
    checks.append(check_cuts(edl, settings))
    with clock("dday"):  # D-Day 글자는 완성본 원래 크기에서 본다
        checks.append(check_dday(final, edl, tl, manifest, settings))
    ranges = sensitive_ranges(edl, tl, scenes)
    ms = review_min_score(settings)
    with clock("sensitive"):  # 저장된 프리뷰 검출을 옮기고, 가림이 있거나 저장값이 없는 구간만 완성본에서 다시 본다
        sens, _ = check_sensitive(final, ranges, detector, info.duration_s, min_score=ms,
                                  extra=source_review_points(ws, edl, tl, ms),
                                  rescan=final_rescan_ranges(ws, edl, ranges, settings))
    checks.append(sens)
    sync = edl_raw.get("sync_notes")
    if not isinstance(sync, Mapping):  # 이전에 만든 edl.json: 적어 둔 말소리 구간이 있는 clip만 잰다
        spans = {s.clip: stored_spans(ws, s.clip) for s in edl.segments}
        sync = speech_align.caption_sync_report([s for s in edl.segments if spans[s.clip] is not None],
                                                lambda cid: spans[cid] or [])
    checks.append(check_caption_sync(sync, edl, tl))
    body = body_range(tl, info.duration_s)
    with clock("frames"):  # 한 색·흐림: 사본 본편을 FRAME_STATS_FPS로 한 번 훑는다
        step = 1.0 / FRAME_STATS_FPS
        end = min(body[1], info.duration_s - LAST_FRAME_MARGIN_S)
        times = [_r(body[0] + k * step) for k in range(max(0, int(math.floor((end - body[0]) / step)) + 1))]
        samples = frame_stats(review, times)
    checks.append(check_flat(samples, body, step))
    checks.append(check_blur(samples, body, step))
    checks.append(check_silence(scan.silence, body))
    xfade = float((settings.get("edit") or {}).get("transition_s", 0.75))
    checks.append(check_loudness_jump(scan.momentary, tl, [s.id for s in edl.segments], xfade))
    with clock("last_face"):  # 마지막 컷 얼굴: 사본에서 본편 마지막 구간 끝 프레임 몇 장만 본다
        face_times = last_face_times(body, info.duration_s) if detector is not None else []
        checks.append(check_last_face(sensitive_mod.read_frames(review, face_times) if face_times else [], detector,
                                      edl.segments[-1].id if edl.segments else None))
    rendered, dropped = rendered_bubbles(ws.render_dir, edl, tl)
    try:  # 작가 순서의 자막 판정(`caption_mode`)을 EDL 요약에 싣는다. 없거나 깨졌으면 그 칸을 뺀다
        story = read_json(ws.story) if ws.story.is_file() else {}
    except (OSError, ValueError):
        story = {}
    return checks, {"edl": edl, "timeline": tl, "duration_s": info.duration_s, "plan": plan, "story": story,
                    "scenes": scenes, "rendered": rendered, "dropped_bubbles": dropped, "review": review,
                    "timing": timing, "utterances": load_utterances(ws, [s.clip for s in edl.segments]),
                    "day_min": day_min_facts(edl, manifest, scenes, plan, settings)}


def review_copy_path(ws: Workspace) -> Path:
    """검수용 사본 `_jianepd/qa/review.mp4`."""
    return ws.root / "qa" / "review.mp4"


class _Clock:
    """`with clock("이름"):` 블록이 걸린 초를 `timing[이름]`에 더한다."""

    def __init__(self, timing: dict[str, float]):
        self.timing = timing

    @contextlib.contextmanager
    def __call__(self, name: str) -> Iterator[None]:
        t0 = time.perf_counter()
        try:
            yield
        finally:
            self.timing[name] = round(self.timing.get(name, 0.0) + time.perf_counter() - t0, 2)


# ---- 렌더된 말풍선 ----
BUBBLE_MIN_SHOWN_S = 0.3  # `render.final_bubbles`가 이보다 짧게 보이는 말풍선은 얹지 않는다
_BUBBLE_PNG = re.compile(r"_bubble_(\d+)\.png$")


def _plan_rows(path: Path) -> tuple[list[dict[str, Any]], dict[int, str]] | None:
    """말풍선 계획 파일의 `(렌더 행들, 렌더가 적은 빠진 이유 {순서: 이유})`. 파일이 없거나 깨졌으면 None.

    지금 형식은 행 목록이고, `{bubbles, dropped}` 형식이면 렌더가 적은 이유를 쓴다."""
    if not path.is_file():
        return None
    try:
        data = read_json(path)
    except (OSError, ValueError):
        return None
    reasons: dict[int, str] = {}
    if isinstance(data, Mapping):
        for d in data.get("dropped") or []:
            if isinstance(d, Mapping) and d.get("index") is not None:
                reasons[int(d["index"])] = str(d.get("reason") or "렌더에서 빠짐")
        data = data.get("bubbles") or []
    rows = [dict(r) for r in data if isinstance(r, Mapping)] if isinstance(data, list) else []
    return rows, reasons


def _row_index(row: Mapping[str, Any]) -> int | None:
    if row.get("index") is not None:
        return int(row["index"])
    m = _BUBBLE_PNG.search(str(row.get("png", "")))  # index가 없는 예전 계획 파일: PNG 이름의 순서
    return int(m.group(1)) if m else None


def rendered_bubbles(render_dir: Path, edl: edl_mod.EDL, tl: Timeline
                     ) -> tuple[dict[str, set[int]], list[dict[str, Any]]]:
    """구간마다 실제로 완성본에 얹힌 말풍선 순서와, 빠진 말풍선 `[{segment, t_out, text, reason}]`.

    렌더의 말풍선 계획 파일(`render/seg_<n>.bubbles.json`)을 읽고, 최종 합치기(`render.final_bubbles`)처럼
    다음 장면이 시작하면 내리는 규칙을 적용한다. 이유: 렌더 기록 없음, 구간 길이 밖, 얼굴 없음, 구간 끝.
    """
    rendered: dict[str, set[int]] = {}
    dropped: list[dict[str, Any]] = []
    later = [a for a, _b in tl.segments[1:]] + [tl.outro_start if tl.outro_start is not None else tl.total]
    for i, (seg, (a, b)) in enumerate(zip(edl.segments, tl.segments)):
        if not seg.bubbles:
            continue
        cut = min(b, later[i])
        plan = _plan_rows(render_mod.bubble_plan_path(Path(render_dir) / f"seg_{i + 1}.mp4"))
        rows, reasons = plan if plan is not None else ([], {})
        by_index = {k: r for r in rows if (k := _row_index(r)) is not None}
        keep: set[int] = set()
        for k, bb in enumerate(seg.bubbles):
            row = by_index.get(k)
            if plan is None:
                reason = "렌더 기록 없음"
            elif row is not None:
                shown = min(a + float(row.get("end", bb.t)), cut) - (a + float(row.get("t", bb.t)))
                if shown >= BUBBLE_MIN_SHOWN_S:
                    keep.add(k)
                    continue
                reason = "구간 끝(다음 장면이 시작돼 내려감)"
            elif k in reasons:
                reason = reasons[k]
            elif float(bb.t) >= seg.computed_out:
                reason = "구간 길이 밖"
            else:
                reason = "얼굴 없음"
            dropped.append({"segment": seg.id, "t_out": _r(a + bb.t), "text": bb.text, "reason": reason})
        rendered[seg.id] = keep
    return rendered, dropped


def bubble_summary(edl: edl_mod.EDL, dropped: Sequence[Any]) -> str:
    """`qa.json`의 `bubbles`: "말풍선 N개 중 M개 빠짐"(N은 EDL의 말풍선 수, M은 `rendered_bubbles`가 센 빠진 수)."""
    return render_mod.bubble_note(sum(len(seg.bubbles) for seg in edl.segments), len(dropped))


# ---- 검수자에게 줄 요약 ----
def _flagged_windows(scenes: Any) -> dict[str, list[tuple[float, float]]]:
    out: dict[str, list[tuple[float, float]]] = {}
    for w in scene_rows(scenes or {}):
        if w.get("bath_or_undressed"):
            out.setdefault(str(w.get("clip")), []).append((float(w["start"]), float(w["end"])))
    return out


def load_utterances(ws: Workspace, clips: Sequence[str]) -> dict[str, list[dict[str, Any]]]:
    """clip별 받아쓰기 발화(`signals/<clip>.json`). 파일이 없으면 빈 목록."""
    out: dict[str, list[dict[str, Any]]] = {}
    for cid in dict.fromkeys(clips):
        p = ws.signals(cid)
        try:
            data = read_json(p) if Path(p).is_file() else {}
        except (OSError, ValueError):
            data = {}
        out[cid] = [dict(u) for u in data.get("utterances") or [] if isinstance(u, Mapping)]
    return out


def segment_caption_mode(seg: edl_mod.Segment, order: Sequence[Any]) -> str | None:
    """구간과 원본 범위가 가장 많이 겹치는 작가 순서 항목(같은 clip)의 코드 자막 판정(`caption_mode`).
    겹치는 항목이 없거나 그 항목에 판정이 없으면(옛 story) None."""
    best, best_mode = 0.0, None
    for item in order:
        if not isinstance(item, Mapping) or item.get("clip") != seg.clip:
            continue
        try:
            lap = min(float(item["end"]), seg.src_out) - max(float(item["start"]), seg.src_in)
        except (KeyError, TypeError, ValueError):
            continue
        if lap > best + 1e-9:
            best, best_mode = lap, item.get("caption_mode")
    return str(best_mode) if best_mode else None


def _caption_row(c: edl_mod.Caption, a: float) -> dict[str, Any]:
    row: dict[str, Any] = {"t_out": _r(a + c.t), "text": c.text, "kind": c.kind}
    if c.kind == "dialogue":  # 말한 사람: child면 레몬색 띠, adult·null이면 흰 글자로 렌더된다
        row["who"] = c.who
    return row


def edl_summary(edl: edl_mod.EDL, tl: Timeline, *, rendered: Mapping[str, set[int]] | None = None,
                utterances: Mapping[str, Sequence[Mapping[str, Any]]] | None = None,
                scenes: Any = None, story: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
    """구간마다 출력 시각·자막(대사 자막은 말한 사람 `who`)·말풍선(`rendered`를 주면 실제로 렌더된 것만)·받아쓰기
    (그 원본 범위의 발화, t_out은 최종 영상 초)·프리뷰어 목욕·탈의 판정. `story`를 주면 구간과 겹치는 작가 순서
    항목의 코드 자막 판정(`caption_mode`)을 싣는다(판정이 없는 옛 story면 그 칸을 뺀다)."""
    flagged = _flagged_windows(scenes)
    order = list((story or {}).get("order") or [])
    out = []
    for s, (a, b) in zip(edl.segments, tl.segments):
        keep = None if rendered is None else rendered.get(s.id, set())
        row: dict[str, Any] = {
            "segment": s.id, "t_out": [_r(a), _r(b)], "clip": s.clip, "speed": s.speed, "dday": s.dday,
            "transition_in": s.transition_in, "place": s.place,
            "captions": [_caption_row(c, a) for c in s.captions],
            "bubbles": [{"t_out": _r(a + b_.t), "text": b_.text, "anchor": b_.anchor}
                        for k, b_ in enumerate(s.bubbles) if keep is None or k in keep],
            "covers": len(s.covers),
        }
        mode = segment_caption_mode(s, order)
        if mode is not None:
            row["caption_mode"] = mode
        if utterances is not None:
            row["transcript"] = [
                {"t_out": _r(a + s.out_at(max(s.src_in, float(u["start"])))), "text": str(u.get("text", "")).strip()}
                for u in utterances.get(s.clip, [])
                if float(u["end"]) > s.src_in and float(u["start"]) < s.src_out and str(u.get("text", "")).strip()]
        if scenes is not None:
            row["bath_or_undressed"] = any(min(e, s.src_out) > max(st, s.src_in) for st, e in flagged.get(s.clip, []))
        out.append(row)
    return out


def day_min_facts(edl: edl_mod.EDL, manifest: Mapping[str, Any], scenes: Any, plan: Mapping[str, Any],
                  settings: Mapping[str, Any]) -> dict[str, Any]:
    """날마다 최소 길이 규칙의 코드 판정(`edl.validate`의 `day_min`). 검수자는 이 판정을 따른다."""
    clips = {c["id"]: c for c in manifest.get("clips", []) if "id" in c}
    totals: dict[str, float] = {}
    for seg in edl.segments:
        day = (clips.get(seg.clip) or {}).get("date")
        if day:
            totals[str(day)] = totals.get(str(day), 0.0) + seg.computed_out
    try:
        rules = edl_mod.Rules.from_settings(settings, plan=plan, scenes=scenes or {}, manifest=manifest)
        bad = [v.message for v in edl_mod.validate(edl, manifest, rules) if v.code == "day_min"]
    except (KeyError, TypeError, ValueError, AttributeError) as e:  # manifest·scenes가 모자라면 판정하지 않는다
        return {"판정": f"판정 못 함: {e}"}
    return {"최소 길이(초)": rules.day_min_s, "대상 날짜(소재가 충분한 날)": sorted(rules.day_min_dates),
            "날마다 길이(초)": {d: _r(t) for d, t in sorted(totals.items())},
            "위반": bad or "없음"}


def build_prompt(checks: Sequence[Mapping[str, Any]], sheets: Sequence[Mapping[str, Any]],
                 edl: edl_mod.EDL, tl: Timeline, plan: Mapping[str, Any], duration: float, round_no: int, memo: str = "", *,
                 rendered: Mapping[str, set[int]] | None = None,
                 dropped: Sequence[Mapping[str, Any]] | None = None,
                 utterances: Mapping[str, Sequence[Mapping[str, Any]]] | None = None, scenes: Any = None,
                 day_min: Mapping[str, Any] | None = None, editor_notes: str = "",
                 settings: Mapping[str, Any] | None = None,
                 found: Sequence[Mapping[str, Any]] | None = None, story: Mapping[str, Any] | None = None) -> str:
    """검수자에게 줄 프롬프트. `settings`를 주면 검수 기준 값(`REVIEW_FACTS_KEY`: 길이·컷·음량 기준, `review_facts`)과
    자막 방식을 싣는다. `story`는 구간의 자막 판정을 읽을 작가 결과(`edl_summary`). `found`(지금까지의 지적)를 주면 `sheets`만 더 보게 하는 요청이 된다.

    민감 구간 시트는 보내지 않는다(민감 장면은 코드가 확인 목록을 만들고, 그 구간 프레임은 일반 시트에도 있다)."""
    facts: dict[str, Any] = {
        "영상": {"title": plan.get("title"), "duration_s": _r(duration), "target_s": plan.get("target_s"),
                 "short": bool(plan.get("short")), "round": round_no},
        **({REVIEW_FACTS_KEY: review_facts(settings), CAPTIONS_MODE_KEY: captions_mode(settings)}
           if settings is not None else {}),
        "자동 검사 결과": [{k: c[k] for k in ("name", "passed", "detail")} for c in checks],
        "최종 영상 접촉 시트(Read로 보기, times는 칸 순서대로 최종 영상 초, labels는 칸 왼쪽 아래 라벨: 시각과 구간)":
            list(sheets) or "없음",
        ("EDL 요약(t_out은 최종 영상 초, bubbles는 실제로 렌더된 말풍선만, transcript는 그 구간 원본의 받아쓰기, "
         "대사 자막의 who는 말한 사람(child=아이·레몬색 띠, adult·null=어른·흰 글자), caption_mode는 코드 자막 판정"
         "(dialogue·both=대화 장면, point=포인트 자막 장면))"):
            edl_summary(edl, tl, rendered=rendered, utterances=utterances, scenes=scenes, story=story),
    }
    # 빠진 순간 경고 두 가지(`edl.missing_moment_warnings`): 첫째만 반려 사유다
    moment_notes = [w for w in edl.warnings if w.startswith(edl_mod.MISSING_MOMENT_WARNING)]
    facts[MISSING_MOMENTS_KEY] = moment_notes or "없음"
    length_notes = [w for w in edl.warnings if w.startswith(edl_mod.LENGTH_MOMENT_WARNING)]
    facts[LENGTH_MOMENTS_KEY] = length_notes or "없음"
    facts[PACE_KEY] = [w for w in edl.warnings if w.startswith(edl_mod.PACE_WARNING)] or "없음"
    if dropped is not None:
        facts["dropped_bubbles(렌더에서 빠져 화면에 없는 말풍선: 글과 이유)"] = list(dropped) or "없음"
    if day_min is not None:
        facts["날마다 최소 길이(코드 판정, 이 판정을 따른다)"] = dict(day_min)
    sync = next((c for c in checks if c["name"] == "caption_sync"), None)
    if sync is not None:
        facts["말보다 먼저 뜬 대사 자막(경고, t_out은 최종 영상 초, silent_lead_s는 말 시작까지 무음 초)"] = (
            (sync.get("data") or {}).get("early") or "없음")
    if memo.strip():
        facts[MEMO_KEY] = memo.strip()
    if editor_notes.strip():
        facts[EDITOR_NOTES_KEY] = editor_notes.strip()
    if found is not None:
        facts[FOUND_KEY] = list(found) or "없음"
    return agents.compose_prompt(TASK if found is None else LEFT_TASK, facts)


def merge_reviews(first: Mapping[str, Any], more: Mapping[str, Any]) -> dict[str, Any]:
    """검수 답 둘을 합친다: 둘 다 통과여야 통과, 지적은 겹치지 않게 잇고 요약은 이어 붙인다."""
    issues = list(first.get("issues") or [])
    issues += [i for i in more.get("issues") or [] if i not in issues]
    return {**first, "passed": bool(first.get("passed")) and bool(more.get("passed")), "issues": issues,
            "summary": " / ".join(str(r["summary"]) for r in (first, more) if r.get("summary"))}


def review_all(ask: Callable[[Sequence[Mapping[str, Any]], Any], tuple[Mapping[str, Any], set[str] | None]],
               sheets: Sequence[Mapping[str, Any]]) -> tuple[Mapping[str, Any], dict[str, Any] | None]:
    """검수자를 부르고, 열어 보지 않은 시트가 있으면 그 시트만 다시 보게 한다(최대 `LEFT_CALLS`번).

    `ask(시트, 지금까지의 지적)`은 (답, 연 파일)을 돌려준다. 결과는 (합친 답, 기록 `{sheets, first, calls,
    left}`). 연 파일을 모르면(None) 기록도 None이다. 다시 부르기가 실패하면 처음 답을 쓰고 남은 시트를 기록한다."""
    review, seen = ask(sheets, None)
    if seen is None:
        return review, None
    seen = set(seen)

    def left(rows: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
        return [s for s in rows if llm.path_key(s["path"]) not in seen]

    info = {"sheets": len(sheets), "calls": 0}
    info["first"] = info["sheets"] - len(left(sheets))
    while left(sheets) and info["calls"] < LEFT_CALLS:
        info["calls"] += 1
        try:
            asked = left(sheets)
            more, opened = ask(asked, review.get("issues") or [])
        except llm.AgentAuthError:  # 구독이 아닌 인증: 처음 답으로 넘어가지 않고 멈춘다
            raise
        except llm.AgentError:
            break
        # 모르면(Codex) 보라고 한 시트는 본 것으로 친다
        seen |= {llm.path_key(s["path"]) for s in asked} if opened is None else opened
        review = merge_reviews(review, more)
    info["left"] = len(left(sheets))
    return review, info


def unseen_warning(info: Mapping[str, Any] | None) -> list[str]:
    if not info or not info.get("left"):
        return []
    return [f"{UNSEEN_LABEL}: 확인할 화면 모음 {info['sheets']}장 중 {info['left']}장을 보지 않고 판정했습니다"]


def review_round(ws: Workspace, round_no: int, *, settings: Mapping[str, Any], call: Caller,
                 detector: sensitive_mod.Detector | None = None, **call_kwargs: Any) -> dict[str, Any]:
    """자동 검사 → 접촉 시트 → 검수자. 회차 결과 `{round, passed, checks, agent_review, sheets}`."""
    checks, ctx = auto_checks(ws, settings=settings, detector=detector)
    timing = ctx["timing"]
    clock = _Clock(timing)
    out_dir = ws.root / "qa" / f"round_{round_no}"
    if out_dir.exists():
        shutil.rmtree(out_dir)
    auto_ok = all(c["passed"] for c in checks)
    if code_check_failed(checks) and not bool((settings.get("qa") or {}).get("agent_on_code_fail", False)):
        # 결론이 이미 "코드 확인 필요"라 검수자 답은 쓰이지 않는다(사람이 코드를 고친 뒤 처음부터 다시 검수한다)
        review = {"passed": False, "summary": AGENT_SKIPPED_SUMMARY, "issues": []}
        result = {"round": round_no, "passed": False, "auto_passed": auto_ok, "agent_passed": False,
                  "agent_skipped": True, "checks": checks, "agent_review": review,
                  "dropped_bubbles": ctx.get("dropped_bubbles") or [],
                  "bubbles": bubble_summary(ctx["edl"], ctx.get("dropped_bubbles") or []),
                  "sheets": [], "timing": timing}
        write_json(ws.root / "qa" / f"round_{round_no}.json", result)
        return result
    with clock("sheets"):  # 시트 칸은 640px라 검수용 사본에서 뽑는다
        sheets = final_sheets(ctx["review"], ctx["duration_s"], out_dir, ctx["edl"], ctx["timeline"], ctx["rendered"])
    memo, notes = read_memo(ws.input_dir), editor_notes(ws) if round_no > 1 else ""

    def ask(some: Sequence[Mapping[str, Any]], found: Any) -> tuple[Mapping[str, Any], set[str] | None]:
        prompt = build_prompt(checks, some, ctx["edl"], ctx["timeline"], ctx["plan"], ctx["duration_s"],
                              round_no, memo, rendered=ctx["rendered"], dropped=ctx["dropped_bubbles"],
                              utterances=ctx["utterances"], scenes=ctx["scenes"], day_min=ctx["day_min"],
                              editor_notes=notes, settings=settings, found=found, story=ctx.get("story"))
        opened: list[set[str] | None] = []
        answer = call(ROLE, prompt, add_dirs=[ws.root], settings=settings, on_reads=opened.append, **call_kwargs)
        return answer, opened[-1] if opened else None

    with clock("agent"):
        review, sheet_check = review_all(ask, sheets)
    blockers = [i for i in review.get("issues", []) if i.get("severity") == "blocker"]
    agent_ok = bool(review.get("passed")) and not blockers
    result = {"round": round_no, "passed": auto_ok and agent_ok, "auto_passed": auto_ok, "agent_passed": agent_ok,
              "checks": checks, "agent_review": review, "dropped_bubbles": ctx["dropped_bubbles"],
              "bubbles": bubble_summary(ctx["edl"], ctx["dropped_bubbles"]),
              "sheets": [s["path"] for s in sheets],
              "timing": timing, **({"sheet_check": sheet_check} if sheet_check else {})}
    write_json(ws.root / "qa" / f"round_{round_no}.json", result)
    return result


def code_check_failed(checks: Sequence[Mapping[str, Any]]) -> bool:
    """코드 담당(`CHECK_FIX_BY`가 code이거나 표에 없음) 자동 검사가 하나라도 실패했는지."""
    return any(not c.get("passed") and CHECK_FIX_BY.get(str(c.get("name")), "code") == "code" for c in checks)


Locator = Callable[[Mapping[str, Any]], tuple[str, float] | None]


def locator(edl_raw: Mapping[str, Any] | None, tl: Timeline | None) -> Locator:
    """지적 `{segment, t_out}` → 그 자리 `(clip, src_t)`(원본 초). `t_out`이 든 구간(겹침이면 적힌 구간을 먼저)을
    찾고, 없으면 적힌 구간에 시각을 맞춰 넣는다. `t_out`이 없거나 편집 목록을 못 읽으면 None."""
    segs: list[edl_mod.Segment] = []
    if edl_raw is not None and tl is not None:
        try:
            segs = edl_mod.as_edl({k: v for k, v in edl_raw.items() if k in edl_mod.EDL.model_fields}).segments
        except Exception:  # noqa: BLE001 - 위치는 덧붙이는 정보라 못 구하면 없이 간다
            segs = []
    spans = list(zip(segs, tl.segments)) if tl is not None else []

    def find(item: Mapping[str, Any]) -> tuple[str, float] | None:
        t = item.get("t_out")
        if not spans or not isinstance(t, (int, float)) or isinstance(t, bool):
            return None
        t = float(t)
        named = str(item.get("segment"))
        inside = [(s, a, b) for s, (a, b) in spans if a <= t <= b]
        hit = next((x for x in inside if x[0].id == named), inside[0] if inside else None)
        if hit is None:
            hit = next(((s, a, b) for s, (a, b) in spans if s.id == named), None)
        if hit is None:
            return None
        seg, a, b = hit
        local = min(max(t - a, 0.0), b - a)
        return seg.clip, _r(seg.src_at(local))

    return find


def feedback(result: Mapping[str, Any], edl_raw: Mapping[str, Any] | None = None,
             tl: Timeline | None = None) -> dict[str, Any]:
    """편집자에게 붙일 검수 의견(edit 단계의 `review`). 편집 목록과 시간표를 주면 검수자 지적마다 그 자리의
    `clip`·`src_t`(원본 초)를 붙인다(검수자가 적는 구간 id·완성본 시각만으로는 원본 어디인지 모른다)."""
    review = result.get("agent_review") or {}
    find = locator(edl_raw, tl)
    issues: list[Any] = []
    for i in review.get("issues", []) or []:
        loc = find(i) if isinstance(i, Mapping) else None
        issues.append({**i, "clip": loc[0], "src_t": loc[1]} if loc else i)
    return {
        "round": result.get("round"),
        "자동 검사 실패": [{"name": c["name"], "detail": c["detail"]} for c in result.get("checks", []) if not c["passed"]],
        "검수자 요약": review.get("summary"),
        "검수자 지적": issues,
    }


# ---- 반려 나누기 ----
def editor_notes(ws: Workspace) -> str:
    """편집자가 `edl.json`에 적은 `notes`(없거나 읽을 수 없으면 빈 글)."""
    try:
        data = read_json(ws.edl) if ws.edl.is_file() else {}
    except (OSError, ValueError):
        return ""
    notes = data.get("notes") if isinstance(data, Mapping) else None
    return notes.strip() if isinstance(notes, str) else ""


def issue_key(item: Mapping[str, Any], loc: tuple[str, float] | None) -> str:
    """검수자 지적의 반복 판정 열쇠. 자리를 알면 `issue:<clip>:<원본 초>:<종류 묶음>`(편집자가 구간을 다시 나눠
    id가 바뀌어도 같은 자리), 모르면 `issue:<구간>:<종류 묶음>:<설명 앞 30자>`."""
    kind = str(item.get("kind"))
    group = KIND_GROUPS.get(kind, kind)
    if loc is not None:
        return f"issue:{loc[0]}:{loc[1]:.1f}:{group}"
    detail = str(item.get("detail") or "")[:DETAIL_KEY_CHARS]
    return f"issue:{item.get('segment')}:{group}:{detail}"


_POS_KEY = re.compile(r"^issue:(?P<clip>[^:]*):(?P<t>-?\d+(?:\.\d+)?):(?P<group>[^:]*)$")


def same_problem(key: str, previous: set[str]) -> bool:
    """`key`가 지난 회차 열쇠 중 하나와 같은 문제인지. 자리 열쇠는 clip·종류 묶음이 같고 원본 시각 차가
    `REPEAT_NEAR_S` 안이면 같다고 본다. 그 밖은 열쇠가 똑같아야 한다."""
    if key in previous:
        return True
    m = _POS_KEY.match(key)
    if m is None:
        return False
    for old in previous:
        o = _POS_KEY.match(old)
        if (o is not None and o["clip"] == m["clip"] and o["group"] == m["group"]
                and abs(float(o["t"]) - float(m["t"])) <= REPEAT_NEAR_S):
            return True
    return False


def blockers(result: Mapping[str, Any], edl_raw: Mapping[str, Any] | None = None,
             tl: Timeline | None = None) -> list[dict[str, Any]]:
    """회차의 blocker: 실패한 자동 검사(담당은 `CHECK_FIX_BY`, 표에 없으면 코드)와 검수자의 blocker 지적
    (담당은 `fix_by`, 없으면 편집자). 같은 문제를 알아보는 `key`(검사 이름, 또는 `issue_key`)를 붙인다.
    편집 목록과 시간표를 주면 지적에 그 자리 `clip`·`src_t`도 붙인다."""
    out: list[dict[str, Any]] = []
    for c in result.get("checks", []):
        if not c.get("passed"):
            name = str(c.get("name"))
            out.append({"key": f"check:{name}", "source": "check", "name": name, "detail": c.get("detail", ""),
                        "fix_by": CHECK_FIX_BY.get(name, "code")})
    find = locator(edl_raw, tl)
    for i in (result.get("agent_review") or {}).get("issues", []) or []:
        if not isinstance(i, Mapping) or i.get("severity") != "blocker":
            continue
        fix_by = i.get("fix_by") if i.get("fix_by") in FIX_BY else "editor"
        loc = find(i)
        out.append({"key": issue_key(i, loc), "source": "agent", "segment": i.get("segment"),
                    "kind": i.get("kind"), "t_out": i.get("t_out"), "detail": i.get("detail", ""),
                    "fix_by": fix_by, "fix": i.get("fix"), "fix_text": i.get("fix_text"),
                    "clip": loc[0] if loc else None, "src_t": loc[1] if loc else None})
    return out


def _blocker_line(b: Mapping[str, Any]) -> str:
    who = b["name"] if b["source"] == "check" else f"{b.get('segment') or '구간 모름'} {b.get('kind')}"
    return f"{who}: {b.get('detail') or ''}".strip()


def _text_target(seg: Mapping[str, Any], seg_start: float, b: Mapping[str, Any]) -> tuple[str, int] | None:
    """글 담당 지적이 가리키는 자막·말풍선 `(목록 이름, 순서)`. 종류가 caption·bubble이면 그 목록만 본다.
    후보가 하나면 그것, 아니면 지적 시각 직전(+0.5초)에 뜬 것 중 가장 늦은 것, 없으면 `TEXT_MATCH_S` 안의 가장 가까운 것."""
    lists = {"caption": ("captions",), "bubble": ("bubbles",)}.get(str(b.get("kind")), ("captions", "bubbles"))
    cands = [(name, k, float(item.get("t", 0.0))) for name in lists
             for k, item in enumerate(seg.get(name) or []) if isinstance(item, Mapping)]
    if len(cands) == 1:
        return cands[0][:2]
    if not cands or b.get("t_out") is None:
        return None
    local = float(b["t_out"]) - seg_start
    before = [c for c in cands if c[2] <= local + SHEET_OVERLAY_DELAY_S]
    if before:
        name, k, _t = max(before, key=lambda c: c[2])
        return name, k
    name, k, t = min(cands, key=lambda c: abs(c[2] - local))
    return (name, k) if abs(t - local) <= TEXT_MATCH_S else None


def plan_text_fixes(edl_raw: Mapping[str, Any], tl: Timeline, items: Sequence[Mapping[str, Any]]
                    ) -> list[dict[str, Any]] | None:
    """글 담당 blocker마다 바꿀 자리 `{segment, list, index, new}`. 하나라도 구간·`fix_text`·대상이 없으면 None."""
    segs = [s for s in edl_raw.get("segments") or [] if isinstance(s, Mapping)]
    by_id = {str(s.get("id")): (s, tl.segments[i][0] if i < len(tl.segments) else 0.0) for i, s in enumerate(segs)}
    fixes: list[dict[str, Any]] = []
    for b in items:
        text = str(b.get("fix_text") or "").strip()
        hit = by_id.get(str(b.get("segment")))
        if not text or hit is None:
            return None
        if b.get("kind") == "place":  # 장소 카드: 그 구간부터 같은 카드가 이어지는 구간까지
            first = next(i for i, s in enumerate(segs) if s is hit[0])
            old = hit[0].get("place") or ""
            run = []
            for s in segs[first:]:
                if (s.get("place") or "") != old:
                    break
                run.append(str(s.get("id")))
            fixes.append({"segment": str(b["segment"]), "list": "place", "segments": run, "new": text})
            continue
        target = _text_target(hit[0], hit[1], b)
        if target is None:
            return None
        fixes.append({"segment": str(b["segment"]), "list": target[0], "index": target[1], "new": text})
    return fixes


def plan_speaker_fixes(edl_raw: Mapping[str, Any], tl: Timeline, items: Sequence[Mapping[str, Any]]
                       ) -> list[dict[str, Any]] | None:
    """말풍선 담당 blocker마다 다시 물을 말풍선 `{segment, index, hint}`(`hint`는 검수자의 설명과 고칠 방법).
    하나라도 구간이나 그 말풍선을 못 찾으면 None."""
    segs = [s for s in edl_raw.get("segments") or [] if isinstance(s, Mapping)]
    by_id = {str(s.get("id")): (s, tl.segments[i][0] if i < len(tl.segments) else 0.0) for i, s in enumerate(segs)}
    fixes: list[dict[str, Any]] = []
    for b in items:
        hit = by_id.get(str(b.get("segment")))
        target = _text_target(hit[0], hit[1], {**b, "kind": "bubble"}) if hit is not None else None
        if target is None:
            return None
        hint = " / ".join(x for x in (str(b.get("detail") or "").strip(), str(b.get("fix") or "").strip()) if x)
        fixes.append({"segment": str(b["segment"]), "index": target[1], "hint": hint or "말한 사람에게서 떨어짐"})
    return fixes


def apply_speaker_fixes(ws: Workspace, fixes: Sequence[Mapping[str, Any]]) -> dict[str, str]:
    """그 말풍선들의 말풍선 담당 캐시 답(`render/speakers.json`)을 지우고, 다시 물을 때 실을 검수 의견
    `{bubble_ref: 의견}`을 돌려준다."""
    from .. import bubble_speakers

    hints = {bubble_speakers.bubble_ref(f["segment"], f["index"]): str(f["hint"]) for f in fixes}
    bubble_speakers.forget(ws.render_dir, list(hints))
    return hints


def apply_text_fixes(ws: Workspace, fixes: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """`edl.json`의 그 자막·말풍선 글(장소 카드면 이어지는 구간들의 `place`)만 바꿔 쓴다.
    바꾼 기록 `[{segment, list, index | segments, old, new}]`."""
    data = load_json_file(ws.edl, "edl.json", "edit")
    segs = {str(s.get("id")): s for s in data.get("segments") or [] if isinstance(s, dict)}
    done: list[dict[str, Any]] = []
    for f in fixes:
        if f["list"] == "place":
            done.append({"segment": f["segment"], "list": "place", "segments": list(f["segments"]),
                         "old": segs[f["segment"]].get("place", ""), "new": f["new"]})
            for sid in f["segments"]:
                segs[sid]["place"] = f["new"]
            continue
        item = segs[f["segment"]][f["list"]][f["index"]]
        done.append({"segment": f["segment"], "list": f["list"], "index": f["index"],
                     "old": item.get("text", ""), "new": f["new"]})
        item["text"] = f["new"]
    write_json(ws.edl, data)
    return done


def decide(result: Mapping[str, Any], previous_keys: set[str], edl_raw: Mapping[str, Any], tl: Timeline
           ) -> tuple[str, dict[str, Any]]:
    """반려 처리 하나를 고른다. 순서: `repeat`(같은 blocker가 두 회차) → `code`(코드 담당이 하나라도 있으면,
    편집자·글 담당이 섞여도 다시 만들지 않는다) → 말풍선 담당(`speaker`, 편집자 담당이 섞여도 편집을 다시 하지 않고
    `rerender`로 말풍선만 다시 묻는다. 편집자·글 담당은 `deferred`로 다음 회차에 미룬다) → `rebuild`(편집자) →
    `rerender`(글 담당만) → `code`(그 밖). 편집자 담당이 섞인 채 편집부터 다시 하면 말풍선 담당 답이 그대로 남아
    다음 회차에 같은 지적으로 멈추기 때문이다.
    두 번째 값은 `{blockers, reason}`과, `rerender`면 `fixes`(글 고치기)와 `speaker_fixes`(다시 물을 말풍선),
    미룬 지적이 있으면 `deferred`(그 열쇠 목록, 이번 회차에 손대지 않았으니 반복 판정에 넣지 않는다)."""
    items = blockers(result, edl_raw, tl)
    info: dict[str, Any] = {"blockers": [{k: v for k, v in b.items() if v is not None} for b in items]}
    repeated = [b for b in items if same_problem(b["key"], previous_keys)]
    if repeated:
        info["reason"] = "; ".join(_blocker_line(b) for b in repeated)
        return "repeat", info
    code = [b for b in items if b["fix_by"] == "code"]
    if code:  # 편집 목록을 고쳐도 코드 문제는 그대로라 다음 회차에 같은 열쇠로 멈춘다: 사람이 코드를 고친 뒤 한 번에
        others = [b for b in items if b["fix_by"] != "code"]
        info["reason"] = "; ".join(_blocker_line(b) for b in code) + (
            " / (함께 고칠 것) " + "; ".join(_blocker_line(b) for b in others) if others else "")
        return "code", info
    editor = [b for b in items if b["fix_by"] == "editor"]
    speak = [b for b in items if b["fix_by"] == "speaker"]
    if speak and editor:  # 말풍선 담당 먼저: 말풍선만 다시 묻고 편집자·글 담당은 다음 회차에
        speaker_fixes = plan_speaker_fixes(edl_raw, tl, speak)
        if speaker_fixes is not None:
            info["fixes"] = []
            info["speaker_fixes"] = speaker_fixes
            info["deferred"] = [b["key"] for b in items if b["fix_by"] != "speaker"]
            return "rerender", info
        # 말풍선을 못 찾으면 편집부터 다시(말풍선 지적도 편집자 의견에 실린다)
    if editor:
        return "rebuild", info
    if not items:  # 검수자가 blocker 없이 반려: 고칠 정보가 없다
        info["reason"] = (result.get("agent_review") or {}).get("summary") or "반려 사유 없음"
        return "code", info
    if all(b["fix_by"] in ("writer", "speaker") for b in items):
        text = [b for b in items if b["fix_by"] == "writer"]
        speak = [b for b in items if b["fix_by"] == "speaker"]
        fixes = plan_text_fixes(edl_raw, tl, text) if text else []
        if fixes is None:
            info["reason"] = "글 고칠 정보(구간·시각·fix_text) 없음: " + "; ".join(_blocker_line(b) for b in text)
            return "code", info
        speaker_fixes = plan_speaker_fixes(edl_raw, tl, speak) if speak else []
        if speaker_fixes is None:
            info["reason"] = "다시 물을 말풍선(구간·시각)을 못 찾음: " + "; ".join(_blocker_line(b) for b in speak)
            return "code", info
        info["fixes"] = fixes
        if speaker_fixes:
            info["speaker_fixes"] = speaker_fixes
        return "rerender", info
    info["reason"] = "; ".join(_blocker_line(b) for b in items)  # 남는 경우 없음(담당은 FIX_BY 안), 안전하게 멈춘다
    return "code", info


# ---- 다시 만들기 ----
@contextlib.contextmanager
def remaking(ws: Workspace, *stages: str) -> Iterator[None]:
    """검수가 편집 목록을 고치고 다시 만드는 동안 `stages`의 끝남 표시를 지워 둔다. 끝까지 만들면 지운 기록을 그대로
    되돌리고(입력 해시 사슬이 이어진다), 오류·중지·재부팅으로 끊기면 지워진 채라 다음 `start`가 그 단계부터 다시
    만든다(옛 영상을 새 편집 목록으로 검수하거나 올리지 않게)."""
    state = ws.load_state()
    saved = {s: state["stages"].pop(s) for s in stages if s in state["stages"]}
    if saved:
        ws.save_state(state)
    yield
    if saved:
        state = ws.load_state()
        state["stages"].update(saved)
        ws.save_state(state)


def rebuild(input_dir: str | os.PathLike[str], *, review: Any, settings: dict[str, Any],
            call: Caller | None = None, detector: Any = None, **call_kwargs: Any) -> Path:
    """검수 의견을 붙여 edit 단계부터 다시: edit → sound → 구간 렌더 → 최종 렌더. 최종 영상 경로를 돌려준다."""
    from . import edit, sound

    ws = Workspace(input_dir)
    kw = dict(call_kwargs)
    if call is not None:
        kw["call"] = call
    edl = edit.run(input_dir, settings=settings, review=review, **kw)
    audio_plan = sound.run(input_dir, settings=settings, **kw)
    manifest = load_json_file(ws.manifest, "manifest.json", "ingest")
    model = edl_mod.as_edl({k: v for k, v in edl.items() if k in edl_mod.EDL.model_fields})
    segs = render_mod.render_segments(ws.render_dir, model, manifest, settings=settings, detector=detector,
                                      heads=_speaker_heads(ws, model, manifest, detector, settings, **kw))
    final = render_mod.render_final(ws.render_dir, model, segs, audio_plan=audio_plan, settings=settings,
                                    final_path=ws.final_video)
    return final.path


def rerender(input_dir: str | os.PathLike[str], *, settings: dict[str, Any], detector: Any = None,
             speaker_hints: Mapping[str, str] | None = None, **_kw: Any) -> Path:
    """글만 바꾼 `edl.json`으로 render부터 다시: 구간 렌더 → 최종 렌더(편집자·음향감독을 부르지 않고 지금
    `audio_plan.json`을 쓴다). `speaker_hints`(`bubble_ref` → 검수 의견)의 말풍선은 말풍선 담당에게 의견과 함께
    다시 묻는다. 최종 영상 경로를 돌려준다."""
    ws = Workspace(input_dir)
    manifest = load_json_file(ws.manifest, "manifest.json", "ingest")
    edl = load_json_file(ws.edl, "edl.json", "edit")
    audio_plan = load_json_file(ws.audio_plan, "audio_plan.json", "sound")
    model = edl_mod.as_edl({k: v for k, v in edl.items() if k in edl_mod.EDL.model_fields})
    segs = render_mod.render_segments(ws.render_dir, model, manifest, settings=settings, detector=detector,
                                      heads=_speaker_heads(ws, model, manifest, detector, settings,
                                                           hints=speaker_hints, **_kw))
    final = render_mod.render_final(ws.render_dir, model, segs, audio_plan=audio_plan, settings=settings,
                                    week=manifest.get("week") or {}, final_path=ws.final_video)
    return final.path


def _speaker_heads(ws: Workspace, model: Any, manifest: Mapping[str, Any], detector: Any,
                   settings: Mapping[str, Any], *, hints: Mapping[str, str] | None = None,
                   **call_kwargs: Any) -> dict[int, list] | None:
    """말풍선 말한 사람(`bubble_speakers.resolve`). 검출기가 없으면(테스트) None: 렌더가 얼굴 규칙으로 고른다.
    렌더 단계에서 물은 답(`render/speakers.json`)이 남아 있어 글만 고친 다시 렌더는 다시 묻지 않는다.
    `hints`(검수가 위치를 반려한 말풍선 → 의견)가 있으면 그 말풍선만 의견과 함께 다시 묻는다."""
    from .. import bubble_speakers

    if detector is None:
        return None
    return bubble_speakers.resolve(ws.render_dir, model, {c["id"]: c for c in manifest.get("clips", [])}, detector,
                                   settings=settings, hints=hints, **call_kwargs)


# ---- 단계 ----
def _summary(result: Mapping[str, Any]) -> dict[str, Any]:
    review = result.get("agent_review") or {}
    return {"round": result["round"], "passed": result["passed"],
            "failed_checks": [c["name"] for c in result["checks"] if not c["passed"]],
            "agent_passed": result.get("agent_passed"), "agent_summary": review.get("summary")}


def sensitive_review_list(checks: Sequence[Mapping[str, Any]]) -> list[Any]:
    """`sensitive` 검사의 확인 목록(`check`가 `data.review`에 담는다)."""
    c = next((c for c in checks if c.get("name") == "sensitive"), None) or {}
    return list((c.get("data") or {}).get("review") or c.get("review") or [])


QA_MODES = ("full", "auto", "skip")  # 검수 모드(`--qa`). skip은 pipeline이 qa.run을 부르지 않고 기록만 한다


def run_auto(ws: Workspace, *, settings: Mapping[str, Any], detector: sensitive_mod.Detector | None = None,
             ) -> dict[str, Any]:
    """검수 모드 `auto`: 코드 검사만 하고 검수자 호출·다시 만들기는 하지 않는다.
    결과를 `qa.json`(`mode: "auto"`)에 쓰고, 코드 검사가 실패하면 `QAFailed`(업로드 금지)."""
    plan = load_json_file(ws.plan, "plan.json", "plan")
    checks, ctx = auto_checks(ws, settings=settings, detector=detector)
    passed = all(c["passed"] for c in checks)
    review_list = sensitive_review_list(checks)
    qa = {"mode": "auto", "passed": passed, "auto_passed": passed, "checks": checks, "agent_review": None,
          "sensitive_review": review_list,
          "warnings": [w for w in (caption_sync_warning(checks),) if w] + screen_sound_warnings(checks),
          "timing": ctx.get("timing", {}), "short": bool(plan.get("short")), "final": str(ws.final_video),
          "history": [], "dropped_bubbles": ctx.get("dropped_bubbles") or [],
          "bubbles": bubble_summary(ctx["edl"], ctx.get("dropped_bubbles") or [])}
    if not passed:
        failed = ", ".join(c["name"] for c in checks if not c["passed"])
        qa["error"] = f"자동 검사 실패로 업로드하지 않습니다(검수 모드 auto, 실패: {failed})"
        write_json(ws.qa, qa)
        raise QAFailed(qa["error"], qa)
    write_json(ws.qa, qa)
    return qa


def run(
    input_dir: str | os.PathLike[str],
    *,
    settings: dict[str, Any] | None = None,
    call: Caller | None = None,
    detector: sensitive_mod.Detector | None = None,
    rebuilder: Rebuilder | None = None,
    rerenderer: Rebuilder | None = None,
    mode: str = "full",
    **call_kwargs: Any,
) -> dict[str, Any]:
    """qa 단계를 실행하고 `qa.json` 내용을 돌려준다. 통과하지 못하면 `QAFailed`(업로드 금지, 완성본은 남김).

    `mode`가 `auto`면 코드 검사만 한다(`run_auto`). `full`(기본)은 검수자까지 부르고 반려되면 다시 만든다.
    `rebuilder(input_dir, review=..., settings=..., call=..., **call_kwargs)`는 편집자 담당 반려 때 edit부터
    다시 만드는 함수(기본 `rebuild`), `rerenderer(input_dir, settings=..., detector=...)`는 글만 바꿨을 때
    render부터 다시 만드는 함수(기본 `rerender`, 말풍선을 다시 물을 때는 `speaker_hints`와 `call`·`call_kwargs`도 받는다). 다시 만들기는 합쳐 최대 `qa.max_rounds`번이다.
    """
    ws = Workspace(input_dir)
    if settings is None:
        settings = load_settings()
    if mode not in ("full", "auto"):
        raise StageError(f"qa.run이 받을 수 없는 검수 모드: {mode} (full·auto, skip은 pipeline이 처리)")
    if mode == "auto":
        return run_auto(ws, settings=settings, detector=detector)
    call_fn = call or agents.run
    rebuilder = rebuilder or rebuild
    rerenderer = rerenderer or rerender
    max_rounds = int((settings.get("qa") or {}).get("max_rounds", DEFAULT_MAX_ROUNDS))
    plan = load_json_file(ws.plan, "plan.json", "plan")

    history: list[dict[str, Any]] = []
    text_fixes: list[dict[str, Any]] = []
    speaker_fixes: list[dict[str, Any]] = []
    previous_keys: set[str] = set()
    round_no = 0
    while True:
        round_no += 1
        result = review_round(ws, round_no, settings=settings, call=call_fn, detector=detector, **call_kwargs)
        history.append(_summary(result))
        notes = editor_notes(ws)
        review_list = sensitive_review_list(result["checks"])
        qa = {"mode": "full", "passed": result["passed"], "checks": result["checks"],
              "agent_review": result["agent_review"],
              "sensitive_review": review_list,
              "warnings": [w for w in (caption_sync_warning(result["checks"]),) if w]
              + unseen_warning(result.get("sheet_check")) + screen_sound_warnings(result["checks"]),
              "timing": result.get("timing", {}), "round": round_no, "max_rounds": max_rounds, "short": bool(plan.get("short")),
              "final": str(ws.final_video), "history": history,
              "dropped_bubbles": result.get("dropped_bubbles") or [], "bubbles": result.get("bubbles", "")}
        if result.get("sheet_check"):
            qa["sheet_check"] = result["sheet_check"]
        if notes:
            qa["editor_notes"] = notes
        if text_fixes:
            qa["text_fixes"] = text_fixes
        if speaker_fixes:
            qa["speaker_fixes"] = speaker_fixes
        if result["passed"]:
            write_json(ws.qa, qa)
            return qa

        edl_raw = load_json_file(ws.edl, "edl.json", "edit")
        tl = timeline(edl_mod.as_edl({k: v for k, v in edl_raw.items() if k in edl_mod.EDL.model_fields}), settings)
        action, info = decide(result, previous_keys, edl_raw, tl)
        deferred = set(info.get("deferred") or ())  # 이번 회차에 손대지 않은 지적은 반복으로 보지 않는다
        previous_keys = {b["key"] for b in info["blockers"] if b["key"] not in deferred}
        history[-1]["action"] = action
        history[-1]["blockers"] = [{k: b[k] for k in ("key", "fix_by", "detail") if k in b} for b in info["blockers"]]
        if deferred:
            history[-1]["deferred"] = sorted(deferred)
        message = None
        if action == "repeat":
            message = f"같은 문제가 두 회차 이어져 다시 만들기를 멈추고 업로드하지 않습니다: {info['reason']}"
        elif action == "code":
            message = f"코드 확인 필요: {info['reason']} (다시 만들지 않고 업로드하지 않습니다, 완성본은 남김)"
        elif round_no > max_rounds:
            failed = ", ".join(history[-1]["failed_checks"]) or "검수자 반려"
            message = f"검수 {round_no}회 모두 실패해 업로드하지 않습니다(마지막: {failed})"
        if message is not None:
            qa["error"] = message
            write_json(ws.qa, qa)
            raise QAFailed(message, qa)  # 편집자 메모는 qa["editor_notes"]로 실패 알림에 붙는다(pipeline)

        qa["status"] = "rebuilding" if action == "rebuild" else "rerendering"
        write_json(ws.qa, qa)
        if action == "rebuild":
            with remaking(ws, "sound", "render"):
                rebuilder(input_dir, review=feedback(result, edl_raw, tl), settings=settings, call=call,
                          detector=detector, **call_kwargs)
        else:  # rerender: 글만 바꾸고(말풍선 위치는 그 답을 지우고 다시 물어) render부터
            with remaking(ws, "render"):
                if info["fixes"]:
                    text_fixes += [{**f, "round": round_no} for f in apply_text_fixes(ws, info["fixes"])]
                extra: dict[str, Any] = {}
                if info.get("speaker_fixes"):
                    extra = {"speaker_hints": apply_speaker_fixes(ws, info["speaker_fixes"]), "call": call, **call_kwargs}
                    speaker_fixes += [{**f, "round": round_no} for f in info["speaker_fixes"]]
                rerenderer(input_dir, settings=settings, detector=detector, **extra)
