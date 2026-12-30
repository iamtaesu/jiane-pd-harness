"""작가 단계: plan과 고른 장면·받아쓰기로 순서·자막·말풍선·장소 카드·설명·챕터를 정해 `story.json`을 쓴다.

코드가 계산해 작가에게 사실로 주는 것
- 자막 판정(`caption_mode`): 말소리 비율(`speech_align.speech_ratio`, 말소리 구간 `spans_for`가 범위를 덮는 비율)이
  설정 `[captions] dialogue_ratio`(0.3) 이상이고 발화가 2개 이상이면 `dialogue`(대사 자막 장면), 아니면 `point`
  (포인트 자막만). 발화가 2개 이상이고 비율이 기준 ± `AMBIGUOUS_BAND`(0.05) 안이면 구분이 어렵다고 보고 `both`.
  받아쓰기 발화 구간은 실제 말보다 길어 말소리 구간으로 잰다. 말소리 구간을
  못 구한 clip은 발화 구간으로 재고 `warnings`에 남긴다.

- 부모 확인(`item_parents`): 구간과 겹치는 창들의 `people`(얼굴 기준 사진으로 확인된 부모) 합집합. `people` 칸이 있는
  겹치는 창이 하나도 없으면 "모름". 후보마다 `부모 확인`으로 준다. 작가는 말풍선·포인트 자막에서 기준 사진이 있는
  부모의 호칭을 여기에 있을 때만 쓴다(대사 자막은 받아쓴 말 그대로라 예외). 사진이 없는 부모에게는 규칙이 없고,
  사진이 하나도 없으면 `부모 확인` 칸도 주지 않는다.
  어긴 자막(`parent_words.violations`)은 그 글만 한 번 다시 받고, 그래도 어기면 빼고 `warnings`에 남긴다(`settle_parents`).

작가 답 정리
- 순서: manifest에 없는 clip·뒤집힌 범위는 빼고 원본 길이로 자른 뒤 촬영 시각 순으로 놓는다.
  항목마다 코드 판정 `caption_mode`·`speech_ratio`·`utterances`를 더한다.
  항목의 시작·끝이 창의 빈 앞뒤(프리뷰어의 `dead_head_s`·`dead_tail_s`) 안이면 그만큼 잘라 내고 `align_notes`에
  적는다(`trim_dead`). 잘라 낼 부분이 말소리 구간과 겹치거나 작가가 적은 글 시각을 품으면 그 쪽은 그대로 둔다.
- 꼭 넣을 장면(plan의 `must_include`)과 편집 필수 지침의 반드시 넣을 순간(plan의 `must_moments`: 친구와 어울림·
  웃음·적극적 행동·대화의 핵심 순간): 그 범위와 겹치는 창은 점수가 낮아도 후보에 넣고 프롬프트에 목록을 준다.
  작가 순서에 그 범위와 겹치는 항목이 없으면 `warnings`에 남기고 그 범위를 촬영 순서 자리에 넣는다.
- 편집 요청(주차 폴더 `편집요청.txt`, `edit_requests`): `넣기`는 꼭 넣을 장면과 같은 길로 다룬다. `빼기`
  범위는 작가 후보와 (꼭 넣을 장면을 넣은 뒤의) 작가 순서에서 잘라 내고 `warnings`에 남긴다(빼기가 넣기보다
  우선). 요청 목록은 프롬프트에도 준다. 읽지 못한 줄은 `warnings`에 남긴다.
- 자막·말풍선: 순서 범위 밖의 것은 버린다. `point` 범위의 대사 자막은 `who`가 `child`가 아니면 버린다(어른의
  말은 대화 장면에만, 아이가 실제로 한 말은 어느 장면에서나 대사 자막으로 남긴다).
  대사 자막의 말한 사람 `who`(선택 칸 `child`·`adult`)는 작가가 적지 않았으면 그 시각 발화의 `speaker_guess`로
  채운다(`speech_align.fill_who`, 시각 맞춤 뒤 `align_story`에서 한 번 더). 둘 다 모르면 칸을 두지 않는다(어른 스타일).
- 자막 방식(설정 `[captions] mode`, `captions_mode`): `full`(기본)은 대화 장면의 대사 자막을 개수 제한 없이 둔다.
  `point`는 대사 자막을 모두 버리고 뺀 수를 `warnings`에 남긴다. 방식은 프롬프트 "자막 방식"으로도 준다.
- 의심 대사: 작가 입력의 받아쓰기 발화에 확신 `min_prob`(소수 둘째 자리)를, 기준
  `DOUBT_PROB`을 프롬프트 값으로 준다. 대사 자막과 맞춘 발화의 `min_prob`가 기준보다 낮으면 `doubtful`
  `[{clip, t, text, min_prob}]`과 `warnings`에 남긴다(시각 맞춤 뒤 다시 정한다). 완료 알림이 "확인할 대사"로 알린다.
- 말풍선은 속마음 전용이다. 말풍선 글이 같은 clip ±`ECHO_WINDOW_S`초 안 받아쓰기 발화와
  `COPY_MIN_MATCH` 이상 같으면(실제로 한 말을 옮김) `warnings`에 남긴다(빼지는 않는다).
- 말풍선 `anchor`는 말하는 사람 머리가 있는 9칸 위치다. 1~9 밖이면 5(가운데)로 둔다.
- 장소 카드: 순서 밖의 것은 버리고 촬영 순으로 놓는다. 장소나 때가 바뀌면 짧게 보이더라도 작가 카드를 그대로
  둔다(짧은 카드를 버리던 규칙은 뒤 장소에 앞 카드를 몇 분씩 남겼다).
- 짐작 경고: 포인트 자막+말풍선이 `GUESS_MIN_ITEMS`개 이상인데 `GUESS_ROUND_SHARE`를 넘게 시각이 정수·0.5초
  단위이거나, 말풍선이 `GUESS_MIN_BUBBLES`개 이상인데 `anchor`가 모두 같으면 `warnings`에 남긴다(작가가 시트를
  보지 않고 적은 것으로 보임).
- 글 검사(막지 않고 `warnings`에 남긴다): 대화 장면(`dialogue`·`both`)에 포인트 자막이 0개, 포인트 자막이
  ±1초 안 발화(아이로 추정된 발화 제외)와 0.8 이상 같음, 설명의 따옴표 인용이 자막·말풍선 글에 없음,
  포인트 자막·말풍선에서 같은 낱말이 한 주에 `[rules] repeat_word_max`번 넘게 나옴(`repeat_warnings`),
  `[edit] pace_text_gap_s`의 두 배보다 긴 순서 항목에서 화면 글이 그 초보다 오래 빔(`text_gap_warnings`),
  작가 순서의 날짜별 길이(원본 초 합)가 plan 배분 `per_day_s`와 `[edit] day_share_tolerance`보다 크게 다름
  (`day_share_warnings`).
  말풍선이 같은 clip ±2.5초 안 포인트 자막과 2글자 이상 낱말을 공유하면 그 말풍선을 뺀다.
- 화면 글 규칙(`rules.check_screen_text`): 포인트 자막·말풍선·장소 카드가 또래 호칭, 그 clip 받아쓰기에 없는
  친구 이름, 이름의 틀린 꼴, 받아쓰기·메모에 없는 음식 이름을 쓰면 그 글을 빼고(장소 카드는 앞 카드 유지)
  `warnings`에 남긴다. 대사 자막은 실제로 한 말이라 보지 않는다. 규칙 값은 프롬프트 "설명 규칙"으로도 준다.

작가가 그림을 보게 하기: 후보 창마다 접촉 시트 경로(`sheet`, 작업 폴더 기준)와 9칸의 원본 시각(`sheet_times`, 프롬프트에서는
한 줄 글)을 주고, 절대 경로를 만들 "시트 폴더: <절대 경로>" 줄은 프롬프트에 한 번만 둔다. 안 본 장면 비교는 절대 경로로 한다.
프리뷰어가 남긴 순간(`moments` `[{t, what}]`)과 창 앞뒤 쓸 것 없는 초(`dead_head_s`·`dead_tail_s`)도 후보에 준다
(이 칸이 없는 예전 scenes.json이면 빈 목록·0). 점수 7 이상인 창이 순서와 전혀 겹치지 않으면 `warnings`에 남긴다.
작가 호출은 `--tools Read`와 `--add-dir <작업 폴더>`로 부르므로 그 안의 `sheets/`를 Read로 열 수 있다.

작가 호출 나누기(설정 `[edit] writer_split`, 없으면 한 번에 부른다): 구성 호출(역할 `writer`)은 시트 없이 후보·
받아쓰기를 보고 순서·챕터·설명·대사 자막·`intro_moment`를 쓴다. 날짜별 화면 글 호출(하위 역할 `writer_screen`, 지시문
`agents/writer_screen.md`)은 구성 순서를 촬영 날짜로 나누어 그날 순서 항목과 겹친 후보(시트 포함)·받아쓰기·대사 자막만 받아
포인트 자막·말풍선·장소 카드를 쓰고, `agents.PARALLEL_CALLS`개까지 동시에 부른다. 두 호출은 역할 스키마에서 맡은 칸만
필수로 둔 부분 스키마(`compose_schema`·`screen_schema`)로 부른다. 안 본 장면 다시 부르기는 그날 화면 글 호출만 다시 한다
(`look_again`을 날짜마다). 두 답을 한 번에 부른 때와 같은 꼴의 작가 답으로 합친 뒤(`merge_split`) 부모 확인·답 정리·글
검사는 한 번에 부른 때와 같다. `sheet_check`는 날짜별 기록을 더한 것이다. 자막 방식이 `point`면 구성 호출에 대사 자막을
비우게 하고, 그래도 쓴 것은 화면 글 호출에 주지 않고 `finalize`가 뺀다. 부모 확인은 한 번에 부를 때처럼 기준 사진이 있는
부모가 있을 때만 두 호출에 싣는다.

후속 호출(안 본 장면 다시 쓰기·부모 호칭 다시 쓰기): 첫 호출과 같은 주변 사람 목록(`people_facts`)을 싣고(안 본 장면에는
장면마다 `caption_mode`도), 고칠 칸 포인트 자막·말풍선만 담은 부분 스키마(`followup_schema`)로 부른다.

`story.json` = `{order, captions, bubbles, description, chapters}`에 `warnings`(사용자가 볼 것)와
`align_notes`(자막 시각 맞춤 기록, 선택 칸)와 `doubtful`(의심 대사, 선택 칸)을 더한 것. 대사 자막에는 말한 길이 `dur`(선택 칸)이 붙을 수 있다.
챕터는 `{clip, t, title}`(원본 기준). 예전에 만든 `story.json`의 `{t_out, title}`도 퍼블리시가 읽는다.
"""

from __future__ import annotations

import copy
import difflib
import os
import re
from pathlib import Path
from typing import Any, Callable, Collection, Iterable, Mapping, Sequence

from .. import agents
from .. import caption_cmd
from .. import edit_requests
from .. import edl as edl_mod
from .. import faces
from .. import graphics
from .. import parent_words
from .. import profile
from .. import proxy
from .. import rules
from .. import speech_align
from .. import unseen
from ..config import length_settings, load_settings
from ..llm import AgentAuthError, AgentError
from ..workspace import Workspace
from .plan import (HIGHLIGHT_SCORE, USABLE_SCORE, StageError, bath_overlap, bath_windows, is_excluded, load_json_file,
                   read_json, scene_rows, write_json)
from .preview import PEOPLE_KEY as CONFIRMED_KEY  # 창의 `people`: 기준 사진으로 확인된 부모

ROLE = "writer"
DIALOGUE_RATIO = 0.3  # 대사 자막: 말소리 구간이 범위의 이만큼 이상(설정 `[captions] dialogue_ratio`가 우선)
DIALOGUE_UTTERANCES = 2  # 그리고 발화 2개 이상
AMBIGUOUS_BAND = 0.05  # 말소리 비율이 기준 ± 이만큼이면 구분이 어렵다(둘 다)
MIN_ORDER_S = 0.5  # 이보다 짧은 순서 항목은 버린다
MAX_TEXT_LEN = 80
GUESS_MIN_ITEMS = 10  # 포인트 자막+말풍선이 이만큼 이상일 때만 시각 짐작을 본다
GUESS_ROUND_SHARE = 0.8  # 이 비율을 넘게 정수·0.5초 단위이면 짐작으로 본다
GUESS_MIN_BUBBLES = 5  # 말풍선이 이만큼 이상인데 anchor가 모두 같으면 짐작으로 본다
GUESS_WARNING = "작가가 시각·자리를 짐작으로 적은 것으로 보임"
WRITER_CHECK_WARNING = "작가 글 검사"  # 글 검사 경고 머리말
SCREEN_CHECK_WARNING = "화면 글 규칙"  # 화면 글 검사(뺀 글) 경고 머리말
CUT_RULES_KEY = "컷 길이 규칙 값"  # 프롬프트에서 설정의 장면·컷 길이 값(`cut_rules`)을 싣는 제목(지시문은 이름만 쓴다)
RULES_KEY = "설명 규칙"  # 프롬프트에서 설정의 글 규칙 값(`rules.prompt_facts`)을 싣는 제목
# 프롬프트에서 프로필의 주변 사람 목록(`rules.people`, 범위마다 화면 글에 쓰는 꼴)을 싣는 제목
PEOPLE_KEY = "주변 사람(이름은 그 clip 받아쓰기에서 들릴 때만 화면 글에 쓰고, 쓸 때는 이 꼴 그대로 쓴다)"
PEOPLE_GROUP_LABELS = {"friends": "친구·주변 지인", "family": "가족", "others": "기타"}
COPY_WINDOW_S = 1.0  # 포인트 자막 시각 ± 이만큼 안의 발화와 견준다
COPY_MIN_MATCH = 0.8  # 이 이상 같으면 발화를 그대로 옮긴 것으로 본다
ECHO_WINDOW_S = 2.5  # 말풍선 시각 ± 이만큼 안의 포인트 자막과 견준다
WORD_SHARE_MIN_CHARS = 2  # 이 글자 수 이상 낱말을 공유하면 같은 말로 본다
DAY_SHARE_TOLERANCE = 0.25  # 작가 순서의 날짜별 길이가 PD 배분과 이 비율보다 크게 다르면 경고(설정 `[edit] day_share_tolerance`)
DAY_SHARE_WARNING = "날짜별 배분과 다름"  # 그 경고 머리말
REPEAT_WORD_MAX = 3  # 포인트 자막·말풍선에서 같은 낱말이 한 주에 이보다 많이 나오면 경고(설정 `[rules] repeat_word_max`)
WHO_GUESS_KEY = "_who_guess"  # 대사 자막 `who`를 받아쓰기 추정으로 채웠다는 표시(story.json에 쓰기 전에 지운다)
DOUBT_PROB = 0.4  # 받아쓰기 발화의 `min_prob`(단어 확률 최솟값)이 이보다 낮으면 확신이 낮은 발화
DOUBT_KEY = "받아쓰기 확신 기준(발화의 min_prob이 이 값보다 낮으면 확신이 낮다)"  # 프롬프트에서 DOUBT_PROB을 싣는 제목
DOUBT_WARNING = "받아쓰기 확신이 낮은 대사"  # 의심 대사 경고 머리말(story.json `doubtful`과 같은 내용)
TASK = (
    "plan과 고른 장면, 받아쓰기를 보고 이번 주 이야기의 순서·자막·말풍선·장소 카드·설명·챕터를 써 줘. "
    "자막 판정(caption_mode)은 코드가 잰 사실이다. 포인트 자막은 모든 장면에 1~3개(<child의> 행동·반응)를 쓴다. "
    "<대사 자막 규칙> 순서에 넣을 장면은 그 창의 접촉 시트(sheet)를 Read 도구로 열어 보고, "
    "포인트 자막·말풍선 시각은 행동이 보이는 칸의 시각(sheet_times)으로, 말풍선 anchor는 그 칸에서 말하는 사람 "
    "머리가 있는 9칸 위치로 적어. 순서 범위는 창을 통째로 쓰지 말고 moments 앞뒤로, 쓸 것이 없는 앞뒤"
    "(dead_head_s·dead_tail_s)를 빼고, 말 사이 틈에 맞춰 잡아. 포인트 자막의 시각은 moments의 t를 먼저 써."
)
PARENT_FIX_TASK = (
    "네가 쓴 말풍선·포인트 자막 가운데 아래 글이 부모 확인 규칙을 어겼다. 확인되지 않은 부모 말을 쓰지 않고 이 글만 다시 써 줘. "
    "captions·bubbles에는 아래 자막만 clip·t·kind(말풍선은 anchor)를 그대로 두고 text를 고쳐 적는다(코드는 고친 글만 쓴다)."
)
PARENT_FIX_KEY = "부모 확인 규칙을 어긴 자막(이 글만 다시 쓴다)"

UNSEEN_TASK = (
    "네가 쓴 포인트 자막·말풍선 가운데 아래 장면의 글은 접촉 시트를 열어 보지 않고 쓴 것이다. 아래 장면마다 시트(sheet)를 "
    "하나도 빠짐없이 Read 도구로 열어 보고, 그 장면의 포인트 자막과 말풍선을 화면에 맞게 다시 써 줘. 화면과 맞는 글은 그대로 다시 "
    "적고, 맞지 않으면 글·시각·anchor를 고치고, 화면에 없는 일을 적은 말풍선은 뺀다. 포인트 자막은 장면마다 1개 이상 남긴다"
    "(코드는 이 장면들의 포인트 자막과 말풍선만 쓴다)."
)
FOLLOWUP_FIELDS = ("captions", "bubbles")  # 후속 호출(안 본 장면·부모 호칭)이 고치는 칸(모두 필수, 자막은 포인트 자막만)
SHEET_DIR_LINE = "시트 폴더"  # 프롬프트에 한 번 두는 "시트 폴더: <절대 경로>" 줄의 머리(후보 `sheet`는 이 폴더 기준 경로)
UNSEEN_KEY = "시트를 열지 않고 글을 쓴 장면(모두 열어 보고 이 장면의 글만 다시 쓴다)"
UNSEEN_CALLS = 2  # 안 본 장면을 다시 쓰게 하는 최대 호출 수
COMPOSE_TASK = (
    "plan과 고른 장면, 받아쓰기를 보고 이번 주 이야기의 순서·대사 자막·설명·챕터·인트로 장면을 써 줘. 포인트 자막·말풍선·"
    "장소 카드는 이 호출에서 쓰지 않는다(그날 접촉 시트를 보는 날짜별 호출이 따로 쓴다). 자막 판정(caption_mode)은 코드가 잰 "
    "사실이다. <대사 자막 규칙> 시트 없이 요약·순간(moments)·받아쓰기로 정한다. 순서 범위는 창을 통째로 쓰지 "
    "말고 moments 앞뒤로, 쓸 것이 없는 앞뒤(dead_head_s·dead_tail_s)를 빼고, 말 사이 틈에 맞춰 잡아."
)
SCREEN_TASK = (
    "아래 날짜의 순서(구성 호출이 정함)에 들어간 장면의 포인트 자막·말풍선·장소 카드를 써 줘. 포인트 자막은 순서 항목마다 "
    "1~3개(<child의> 행동·반응)를 쓴다. 장면마다 접촉 시트(sheet)를 Read 도구로 열어 보고, 포인트 자막·말풍선 시각은 행동이 "
    "보이는 칸의 시각(sheet_times)으로, 말풍선 anchor는 그 칸에서 말하는 사람 머리가 있는 9칸 위치로 적어. 포인트 자막의 "
    "시각은 moments의 t를 먼저 써. <대사 자막 규칙>"
)
UNSEEN_SCREEN_TASK = UNSEEN_TASK  # 날짜별 화면 글 호출의 다시 부르기도 같은 할 일·같은 부분 스키마(`followup_schema`)
PARALLEL_CALLS = agents.PARALLEL_CALLS  # 날짜별 화면 글 호출을 동시에 부르는 수(날짜끼리 서로 보지 않는다)
SCREEN_ROLE = "writer_screen"  # 날짜별 화면 글 호출의 하위 역할(지시문 agents/writer_screen.md, 스키마는 writer 일부)
SCREEN_DAY_KEY = "이번 날짜"
SCREEN_ORDER_KEY = "순서(이 날짜, 구성 호출이 정함. 순서 항목마다 포인트 자막을 쓴다)"
SCREEN_CANDS_KEY = "이 날짜 장면(시트 포함)"
SCREEN_DIALOGUE_KEY = "이미 쓴 대사 자막(이 날짜. 다시 쓰지 않는다)"
COMPOSE_FIELDS = ("order", "captions", "description", "chapters", "intro_moment")  # 구성 호출이 쓰는 칸
COMPOSE_REQUIRED = ("order", "captions", "description", "chapters")
SCREEN_FIELDS = ("captions", "bubbles", "places")  # 날짜별 화면 글 호출이 쓰는 칸(모두 필수)
EDITED_KEY = "사용자가 직접 고친 자막(사실로 따른다. 그 장면을 순서에 넣으면 고친 글을 그대로 쓰고, 지운 글은 다시 쓰지 않는다)"

Caller = Callable[..., dict[str, Any]]


# 자막 방식(설정 `[captions] mode`): `full`은 대화 장면의 분명한 말을 개수 제한 없이 대사 자막으로 쓰고,
# `point`는 대사 자막을 쓰지 않는다(작가가 써도 코드가 뺀다). 포인트 자막은 두 방식 모두 쓴다.
CAPTIONS_FULL = "full"
CAPTIONS_POINT = "point"
CAPTIONS_MODES = (CAPTIONS_FULL, CAPTIONS_POINT)
CAPTIONS_MODE_KEY = "자막 방식"  # 프롬프트에서 자막 방식을 싣는 제목(첫 줄이 방식 이름)
CAPTIONS_MODE_FACTS = {
    CAPTIONS_FULL: "full\n대화 장면(caption_mode가 dialogue·both)에서 분명히 들린 말을 개수 제한 없이 대사 자막으로 쓰고, "
                   "아이가 실제로 한 말은 어느 장면에서나 대사 자막(who: child)으로 쓴다. 포인트 자막도 쓴다.",
    CAPTIONS_POINT: "point\n어느 장면에도 대사 자막을 쓰지 않는다. 포인트 자막만 쓴다.",
}
DIALOGUE_TASKS = {
    CAPTIONS_FULL: "dialogue·both 장면에는 거기에 대사 자막을 더한다(분명히 들린 말은 개수 제한 없이). "
                   "point 장면에는 어른의 대사 자막을 쓰지 않는다(아이가 실제로 한 말은 어느 장면이든 "
                   "대사 자막(who: child)으로 쓴다). 말풍선은 속마음만 쓴다.",
    CAPTIONS_POINT: "자막 방식이 point라 어느 장면에도 대사 자막을 쓰지 않는다(써도 코드가 뺀다). 말풍선은 속마음만 쓴다.",
}
# 호출을 나눌 때(`writer_split`) 구성 호출과 날짜별 화면 글 호출에 주는 자막 방식 설명과 할 일 글의 대사 자막 문장
COMPOSE_MODE_FACTS = {
    CAPTIONS_FULL: "full\n대화 장면(caption_mode가 dialogue·both)에서 분명히 들린 말을 개수 제한 없이 대사 자막으로 쓰고, "
                   "아이가 실제로 한 말은 어느 장면에서나 대사 자막(who: child)으로 쓴다.",
    CAPTIONS_POINT: "point\n어느 장면에도 대사 자막을 쓰지 않는다. captions는 빈 목록으로 둔다.",
}
COMPOSE_DIALOGUE_TASKS = {
    CAPTIONS_FULL: "대사 자막은 dialogue·both 장면에 쓴다(분명히 들린 말은 개수 제한 없이). point 장면에는 어른의 대사 자막을 "
                   "쓰지 않는다(아이가 실제로 한 말은 어느 장면이든 대사 자막(who: child)으로 쓴다).",
    CAPTIONS_POINT: "자막 방식이 point라 어느 장면에도 대사 자막을 쓰지 않는다. captions는 빈 목록으로 둔다(써도 코드가 뺀다).",
}
SCREEN_MODE_FACTS = {
    CAPTIONS_FULL: "full\n대사 자막은 구성 호출이 이미 썼다. 이 호출은 포인트 자막만 쓴다.",
    CAPTIONS_POINT: "point\n이 영상에는 대사 자막이 없다. 아이가 실제로 한 말처럼 꼭 남길 말은 분명히 들렸을 때 포인트 자막으로 "
                    "쓴다.",
}
SCREEN_DIALOGUE_TASKS = {
    CAPTIONS_FULL: "대사 자막은 이미 썼으니 쓰지 않고, 같은 말을 포인트 자막·말풍선으로 되풀이하지 않는다.",
    CAPTIONS_POINT: "자막 방식이 point라 대사 자막은 없다. 아이가 실제로 한 말은 확실할 때 포인트 자막으로 쓴다.",
}
MODE_DROP_WARNING = "자막 방식 point"  # 방식 때문에 뺀 대사 자막 수 기록의 앞말(story `warnings`, edl `caption_notes`)


def captions_mode(settings: Mapping[str, Any] | None) -> str:
    """자막 방식(설정 `[captions] mode`): `full`(기본) 또는 `point`. 다른 값이면 `StageError`."""
    mode = ((settings or {}).get("captions") or {}).get("mode", CAPTIONS_FULL)
    if mode not in CAPTIONS_MODES:
        raise StageError(f"설정 [captions] mode는 {' 또는 '.join(CAPTIONS_MODES)}여야 합니다: {mode!r}")
    return str(mode)


def mode_drop_note(count: int) -> str:
    return f"{MODE_DROP_WARNING}: 대사 자막 {count}개를 뺌"


def _fill_task(task: str, dialogue_tasks: Mapping[str, str], settings: Mapping[str, Any] | None) -> str:
    """할 일 글의 `<child의>`를 설정의 아이 이름으로 채우고(이름이 없으면 "아이"), 대사 자막 문장을 자막 방식에 맞춘다."""
    name = profile.child_name(settings) or agents.CHILD_FALLBACK
    return (task.replace("<child의>", profile.name_josa(name, "의"))
            .replace("<대사 자막 규칙>", dialogue_tasks[captions_mode(settings)]))


def task_text(settings: Mapping[str, Any] | None = None) -> str:
    """작가를 한 번에 부를 때의 할 일 글(`TASK`)."""
    return _fill_task(TASK, DIALOGUE_TASKS, settings)


def compose_task_text(settings: Mapping[str, Any] | None = None) -> str:
    """구성 호출의 할 일 글(`COMPOSE_TASK`)."""
    return _fill_task(COMPOSE_TASK, COMPOSE_DIALOGUE_TASKS, settings)


def screen_task_text(settings: Mapping[str, Any] | None = None) -> str:
    """날짜별 화면 글 호출의 할 일 글(`SCREEN_TASK`)."""
    return _fill_task(SCREEN_TASK, SCREEN_DIALOGUE_TASKS, settings)


PLACE_MAX_CHARS = 14  # 좌측 상단 장소·상황 카드 글자 수
MEMO_NAME = "메모.txt"  # 주차 폴더의 사용자 메모(예: "아이가 먹는 노란 과일은 참외"). PD·작가·검수자·퍼블리셔가 사실로 따른다
REQUEST_NAME = edit_requests.REQUEST_FILE  # 주차 폴더의 편집 요청(빼기·넣기). 바뀌면 story부터 다시 만든다
MEMO_KEY = "사용자 메모(사실로 따른다. `편집 희망:`으로 시작하는 줄은 사실이 아니라 편집 주문)"  # 프롬프트에서 메모를 싣는 제목
MUST_KEY = "꼭 넣을 장면(PD가 정함, 순서에 반드시 넣는다)"  # 프롬프트에서 plan의 must_include를 싣는 제목
MOMENT_KEY = ("반드시 넣을 순간(편집 필수 지침: 친구와 어울림·웃음·적극적 행동·대화. 순서의 어느 항목이든 이 범위와 겹치게 "
              "반드시 넣는다. 장면 전체가 아니라 이 핵심 순간이 들어가면 된다)")  # plan의 must_moments
PARENTS_KEY = "부모 확인"  # 프롬프트에서 후보마다 얼굴로 확인된 부모를 싣는 칸(기준 사진이 있을 때만)
PARENTS_TARGET_KEY = "부모 확인 대상"  # 프롬프트에서 기준 사진이 있는 부모(규칙을 받는 부모)를 싣는 제목
PARENTS_UNKNOWN = "모름"  # `people` 칸이 있는 겹치는 창이 하나도 없음(빈 목록은 보았지만 확인된 부모가 없음)
REQUEST_KEY = "사용자 편집 요청(빼기 범위는 쓰지 말고, 넣기 범위는 순서에 반드시 넣는다)"


def read_memo(input_dir: str | os.PathLike[str]) -> str:
    """주차 폴더 `메모.txt` 내용(없으면 빈 값). 앞뒤 공백은 뺀다."""
    path = Path(input_dir) / MEMO_NAME
    return path.read_text(encoding="utf-8-sig").strip() if path.is_file() else ""


def _r(x: float) -> float:
    return round(float(x) + 0.0, 3)


# ---- 말소리 사실 ----
def utterances_in(utterances: Iterable[Mapping[str, Any]], start: float, end: float) -> list[Mapping[str, Any]]:
    return [u for u in utterances if float(u["end"]) > start and float(u["start"]) < end]


def dialogue_ratio(settings: Mapping[str, Any] | None) -> float:
    """대화 장면 기준 말소리 비율(설정 `[captions] dialogue_ratio`, 없으면 `DIALOGUE_RATIO`)."""
    return float(((settings or {}).get("captions") or {}).get("dialogue_ratio", DIALOGUE_RATIO))


def caption_mode(ratio: float, n_utterances: int, threshold: float = DIALOGUE_RATIO) -> str:
    """`dialogue` | `point` | `both`(구분이 어려움). 말소리 비율이 `threshold` 이상 + 발화 2개 이상이면 대사 자막."""
    if n_utterances < DIALOGUE_UTTERANCES:
        return "point"
    if abs(ratio - threshold) < AMBIGUOUS_BAND - 1e-9:
        return "both"
    return "dialogue" if ratio >= threshold else "point"


def speech_facts(utterances: Sequence[Mapping[str, Any]], spans: Sequence[Sequence[float]], start: float, end: float,
                 threshold: float = DIALOGUE_RATIO) -> dict[str, Any]:
    """범위의 말소리 비율(말소리 구간 `spans`), 발화 수(받아쓰기), 자막 판정."""
    ratio = speech_align.speech_ratio(spans, start, end)
    n = len(utterances_in(utterances, start, end))
    return {"speech_ratio": ratio, "utterances": n, "caption_mode": caption_mode(ratio, n, threshold)}


# ---- 입력 ----
def load_utterances(ws: Workspace, manifest: Mapping[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """clip별 받아쓰기 발화. signals 파일이 없으면 오류."""
    out = {}
    for c in manifest.get("clips", []):
        sig = load_json_file(ws.signals(c["id"]), f"signals/{c['id']}.json", "signals")
        out[c["id"]] = [dict(u) for u in sig.get("utterances", [])]
    return out


def _overlaps(a0: float, a1: float, b0: float, b1: float) -> bool:
    return min(a1, b1) - max(a0, b0) > 1e-6


def must_ranges(plan: Mapping[str, Any], moments: bool = True) -> list[dict[str, Any]]:
    """plan의 꼭 넣을 장면 `{clip, start, end, why}`(+ `moments`면 반드시 넣을 순간 `must_moments`). 없으면 빈 목록."""
    out = []
    items = list(plan.get("must_include") or []) + (list(plan.get("must_moments") or []) if moments else [])
    for m in items:
        try:
            out.append({"clip": str(m["clip"]), "start": _r(m["start"]), "end": _r(m["end"]),
                        "why": str(m.get("why", ""))})
        except (KeyError, TypeError, ValueError):
            continue
    return out


def _must_why(must: Sequence[Mapping[str, Any]], clip: str, s: float, e: float) -> str | None:
    """(clip, s~e)와 겹치는 꼭 넣을 장면의 까닭(여럿이면 이어 붙임). 없으면 None."""
    whys = [str(m.get("why") or "꼭 넣을 장면") for m in must
            if m["clip"] == clip and _overlaps(s, e, float(m["start"]), float(m["end"]))]
    return " / ".join(whys) if whys else None


def candidates(scenes: Any, utterances: Mapping[str, Sequence[Mapping[str, Any]]],
               spans: Mapping[str, Sequence[Sequence[float]]], threshold: float = DIALOGUE_RATIO,
               ws: Workspace | None = None, must: Sequence[Mapping[str, Any]] = ()) -> list[dict[str, Any]]:
    """작가에게 줄 장면 후보: 점수 4 이상이거나 이동 창(연결용). 제외 판정 창은 뺀다.

    `ws`를 주면 창마다 접촉 시트 경로 `sheet`(작업 폴더 기준)와 9칸의 원본 시각 `sheet_times`를 더한다.
    꼭 넣을 장면(`must`)과 겹치는 창은 점수가 낮아도 넣고 `must_include`(까닭)를 붙인다. 어느 창과도 겹치지
    않는 꼭 넣을 장면은 그 범위를 후보로 더한다(시트 없음).
    """
    out = []
    for w in scene_rows(scenes):
        if is_excluded(w):
            continue
        hl = int(w.get("highlight", 0) or 0)
        s, e = float(w["start"]), float(w["end"])
        why = _must_why(must, w["clip"], s, e)
        if hl < USABLE_SCORE and not w.get("transit") and why is None:
            continue
        out.append({
            "clip": w["clip"], "start": _r(s), "end": _r(e), "highlight": hl,
            "summary": w.get("summary", ""),
            **{k: bool(w.get(k)) for k in ("child_main", "adult_only", "transit", "bath_or_undressed", "scenery", "action",
                                           "laughter", "dialogue")},
            **moment_facts(w),
            **({CONFIRMED_KEY: list(w[CONFIRMED_KEY] or [])} if CONFIRMED_KEY in w else {}),
            **speech_facts(utterances.get(w["clip"], []), spans.get(w["clip"], []), s, e, threshold),
            **(sheet_facts(ws, w["clip"], s, e) if ws is not None else {}),
            **({"must_include": why} if why is not None else {}),
        })
    windows = scene_rows(scenes)
    for m in must:
        s, e = float(m["start"]), float(m["end"])
        if any(w["clip"] == m["clip"] and _overlaps(s, e, float(w["start"]), float(w["end"])) for w in windows):
            continue
        out.append({
            "clip": m["clip"], "start": _r(s), "end": _r(e), "highlight": 0, "summary": str(m.get("why", "")),
            **speech_facts(utterances.get(m["clip"], []), spans.get(m["clip"], []), s, e, threshold),
            "must_include": str(m.get("why") or "꼭 넣을 장면"),
        })
    return out


def item_parents(windows: Any, clip: str, start: float, end: float) -> list[str] | str:
    """구간의 부모 확인: 겹치는 창들(`scenes.json` 또는 후보)의 `people` 합집합. `people` 칸이 있는 겹치는 창이
    하나도 없으면 `PARENTS_UNKNOWN`."""
    seen = [w[CONFIRMED_KEY] or [] for w in scene_rows(windows)
            if CONFIRMED_KEY in w and w["clip"] == clip and _overlaps(start, end, float(w["start"]), float(w["end"]))]
    if not seen:
        return PARENTS_UNKNOWN
    return [who for who in faces.PARENTS if any(who in people for people in seen)]


def moment_facts(w: Mapping[str, Any]) -> dict[str, Any]:
    """프리뷰어가 남긴 순간(`moments`)과 창 앞뒤 쓸 것 없는 초. 이 칸이 없는 예전 scenes.json이면 빈 값."""
    moments = [{"t": _r(m["t"]), "what": str(m.get("what", ""))}
               for m in (w.get("moments") or []) if isinstance(m, Mapping) and m.get("t") is not None]
    return {"moments": moments, "dead_head_s": _r(w.get("dead_head_s") or 0.0),
            "dead_tail_s": _r(w.get("dead_tail_s") or 0.0)}


def missed_high_warnings(scenes: Any, order: Sequence[Mapping[str, Any]]) -> list[str]:
    """점수 `HIGHLIGHT_SCORE`(7) 이상인 창이 순서의 어느 항목과도 겹치지 않으면 경고. 제외 창은 보지 않는다."""
    out = []
    for w in scene_rows(scenes):
        if is_excluded(w) or int(w.get("highlight", 0) or 0) < HIGHLIGHT_SCORE:
            continue
        s, e = float(w["start"]), float(w["end"])
        if any(o["clip"] == w["clip"] and _overlaps(s, e, float(o["start"]), float(o["end"])) for o in order):
            continue
        out.append(f"점수 {int(w['highlight'])} 창이 순서에 없음: {w['clip']} {_r(s)}~{_r(e)} {w.get('summary', '')}".rstrip())
    return out


def day_share_warnings(order: Sequence[Mapping[str, Any]], manifest: Mapping[str, Any],
                       per_day: Mapping[str, Any] | None, tolerance: float = DAY_SHARE_TOLERANCE) -> list[str]:
    """작가 순서의 날짜별 길이(원본 초 합)가 PD 배분(`plan.per_day_s`)과 `tolerance` 비율보다 크게 다르면 경고
    (막지 않는다). 배분이 0이거나 없는 날·배분이 없는 옛 `plan.json`은 보지 않는다."""
    if not per_day:
        return []
    clip_date = {c["id"]: c["date"] for c in manifest.get("clips", [])}
    have: dict[str, float] = {}
    for o in order:
        day = clip_date.get(o.get("clip"))
        if day is not None:
            have[day] = have.get(day, 0.0) + max(0.0, float(o["end"]) - float(o["start"]))
    out = []
    for day, want in sorted(per_day.items()):
        want = float(want or 0)
        if want <= 0:
            continue
        got = have.get(day, 0.0)
        if abs(got - want) > want * tolerance + 1e-6:
            out.append(f"{DAY_SHARE_WARNING}: {day} 작가 순서 {got:.0f}초 / 배분 {want:.0f}초"
                       f"({(got - want) / want:+.0%}, 허용 ±{tolerance:.0%})")
    return out


def insert_must(order: list[dict[str, Any]], must: Sequence[Mapping[str, Any]], clips: Mapping[str, Mapping[str, Any]],
                utterances: Mapping[str, Sequence[Mapping[str, Any]]], spans: Mapping[str, Sequence[Sequence[float]]],
                threshold: float, key: Any, warnings: list[str]) -> None:
    """작가 순서에 꼭 넣을 장면과 겹치는 항목이 없으면 `warnings`에 남기고 그 범위를 촬영 순서 자리에 넣는다."""
    added = False
    for m in must:
        clip = clips.get(m["clip"])
        if clip is None:
            continue
        s, e = float(m["start"]), float(m["end"])
        dur = float(clip.get("duration_s") or 0)
        if dur:
            e = min(e, dur)
        if e - s < MIN_ORDER_S:
            continue
        if any(o["clip"] == m["clip"] and _overlaps(s, e, float(o["start"]), float(o["end"])) for o in order):
            continue
        warnings.append(f"꼭 넣을 장면이 순서에 없어 넣음: {m['clip']} {_r(s)}~{_r(e)} ({m.get('why', '')})")
        order.append({"clip": m["clip"], "start": _r(s), "end": _r(e), "role": "highlight",
                      **speech_facts(utterances.get(m["clip"], []), spans.get(m["clip"], []), s, e, threshold)})
        added = True
    if added:
        order.sort(key=key)


def dead_ends(scenes: Any) -> dict[str, list[tuple[float, float, float, float]]]:
    """clip별 빈 앞뒤가 있는 창 `(start, end, dead_head_s, dead_tail_s)`. 칸이 없는 예전 scenes.json이면 빈 값."""
    out: dict[str, list[tuple[float, float, float, float]]] = {}
    for w in scene_rows(scenes) if scenes is not None else []:
        head, tail = float(w.get("dead_head_s") or 0.0), float(w.get("dead_tail_s") or 0.0)
        if head > 0 or tail > 0:
            out.setdefault(w["clip"], []).append((float(w["start"]), float(w["end"]), head, tail))
    return out


def writer_points(output: Mapping[str, Any]) -> dict[str, list[float]]:
    """작가가 적은 화면 글·챕터·인트로 장면의 clip별 원본 시각(빈 앞뒤를 자를 때 이 시각은 남긴다)."""
    out: dict[str, list[float]] = {}
    items = [*(output.get(k) or [] for k in ("captions", "bubbles", "places", "chapters"))]
    moment = output.get("intro_moment")
    for x in [x for group in items for x in group] + ([moment] if isinstance(moment, Mapping) else []):
        try:
            out.setdefault(str(x["clip"]), []).append(float(x["t"]))
        except (KeyError, TypeError, ValueError):
            continue
    return out


def trim_dead(clip: str, start: float, end: float, dead: Mapping[str, Sequence[tuple[float, float, float, float]]],
              spans: Sequence[Sequence[float]], texts: Mapping[str, Sequence[float]], notes: list[str]
              ) -> tuple[float, float]:
    """작가 순서 항목의 시작이 창의 빈 앞부분(`[창 시작, 창 시작 + dead_head_s)`)에 있으면 시작을 빈 앞부분 뒤로,
    끝이 빈 뒷부분에 있으면 끝을 빈 뒷부분 앞으로 옮긴다. 잘라 낼 부분이 말소리 구간(`spans`)과 겹치거나
    작가가 적은 글 시각(`texts`)을 품으면 그 쪽은 그대로 두고, 남는 길이가 `MIN_ORDER_S`보다 짧아지면 둘 다 그대로
    둔다. 바꾼 내용은 `notes`에 적는다."""
    s, e = start, end
    for w0, w1, head, tail in dead.get(clip, []):
        if head > 0 and w0 - 1e-6 <= start < w0 + head - 1e-6:
            s = max(s, w0 + head)
        if tail > 0 and w1 - tail + 1e-6 < end <= w1 + 1e-6:
            e = min(e, w1 - tail)

    def busy(a: float, b: float) -> bool:
        return (any(_overlaps(a, b, float(sp[0]), float(sp[1])) for sp in spans)
                or any(a - 1e-6 <= t < b - 1e-6 for t in texts.get(clip, [])))

    if s > start and busy(start, s):
        s = start
    if e < end and busy(e, end + 1e-6):
        e = end
    if (s, e) == (start, end) or e - s < MIN_ORDER_S:
        return start, end
    notes.append(f"빈 앞뒤를 잘라 냄: {clip} {_r(start)}~{_r(end)} → {_r(s)}~{_r(e)}")
    return s, e


def sheet_facts(ws: Workspace, clip: str, start: float, end: float) -> dict[str, Any]:
    """창의 접촉 시트 경로(작업 폴더 기준, 예: `sheets/c002_15.jpg`)와 9칸 시각(왼쪽 위부터 행 순서, 원본 초).
    Read로 열 절대 경로는 프롬프트의 "시트 폴더" 줄(`sheet_dir_line`)과 이어 붙인 것이다."""
    return {"sheet": proxy.sheet_path(ws, clip, start).relative_to(ws.root).as_posix(),
            "sheet_times": proxy.sheet_times(start, end)}


def sheet_dir_line(sheet_dir: str | os.PathLike[str] | None, rows: Iterable[Mapping[str, Any]]) -> str:
    """프롬프트에 한 번 두는 "시트 폴더: <절대 경로>" 줄(시트가 든 줄이 없거나 폴더를 모르면 빈 값)."""
    if not sheet_dir or not any(r.get("sheet") for r in rows):
        return ""
    return (f"{SHEET_DIR_LINE}: {Path(sheet_dir).resolve()}\n(sheet는 이 폴더 기준 경로다. Read로 열 때는 이 폴더 경로 뒤에 "
            "sheet를 이어 붙인 절대 경로를 준다)")


def with_sheet_dir(task: str, sheet_dir: str | os.PathLike[str] | None, rows: Iterable[Mapping[str, Any]]) -> str:
    line = sheet_dir_line(sheet_dir, rows)
    return f"{task}\n\n{line}" if line else task


def prompt_row(c: Mapping[str, Any]) -> dict[str, Any]:
    """프롬프트에 싣는 후보 한 줄: 계산으로 낼 수 있거나 기본값인 칸을 줄인다. 9칸 시각은 한 줄 글로(JSON 목록은
    숫자마다 한 줄이라 길다), 빈 앞뒤 초가 0이면 뺀다. 확인된 부모(`people`)는 부르는 쪽이 `부모 확인`으로 싣는다."""
    out = {k: v for k, v in c.items() if k != CONFIRMED_KEY and not (k in ("dead_head_s", "dead_tail_s") and not v)}
    if isinstance(out.get("sheet_times"), list):
        out["sheet_times"] = " ".join(f"{float(t):.3f}".rstrip("0").rstrip(".") for t in out["sheet_times"])
    return out


def _on_half_grid(t: float) -> bool:
    return abs(t * 2 - round(t * 2)) < 1e-3


def guess_warnings(captions: Sequence[Mapping[str, Any]], bubbles: Sequence[Mapping[str, Any]]) -> list[str]:
    """작가가 시트를 보지 않고 시각·자리를 짐작한 흔적(시각 대부분 0.5초 단위, anchor 모두 5)."""
    out = []
    times = [float(c["t"]) for c in captions if c.get("kind", "point") == "point"] + [float(b["t"]) for b in bubbles]
    if len(times) >= GUESS_MIN_ITEMS:
        share = sum(_on_half_grid(t) for t in times) / len(times)
        if share > GUESS_ROUND_SHARE:
            out.append(f"{GUESS_WARNING}: 포인트 자막·말풍선 {len(times)}개 중 {share:.0%}의 시각이 정수·0.5초 단위")
    anchors = {int(b["anchor"]) for b in bubbles}
    if len(bubbles) >= GUESS_MIN_BUBBLES and len(anchors) == 1:
        out.append(f"{GUESS_WARNING}: 말풍선 {len(bubbles)}개의 anchor가 모두 {anchors.pop()}")
    return out


# ---- 글 검사: 막지 않고 warnings에 남긴다. 말풍선 되풀이만 뺀다 ----
def _norm(text: Any) -> str:
    return re.sub(r"[^0-9A-Za-z가-힣]", "", str(text))


def _similarity(target: str, text: str) -> float:
    """정리한 글 `target`이 `text` 전체 또는 `text` 안의 같은 길이 구절과 같은 정도(0~1)."""
    if not target or not text:
        return 0.0
    best = difflib.SequenceMatcher(None, target, text).ratio()
    n = len(target)
    for i in range(0, max(len(text) - n, 0) + 1):
        if best >= 1.0:
            break
        best = max(best, difflib.SequenceMatcher(None, target, text[i:i + n]).ratio())
    return best


def _words(text: Any) -> set[str]:
    return {w for w in (_norm(x) for x in str(text).split()) if len(w) >= WORD_SHARE_MIN_CHARS}


def _share_word(a: Any, b: Any) -> str | None:
    """두 글이 함께 가진 2글자 이상 낱말(조사가 붙은 꼴도 같은 낱말로 본다: "참외"·"참외가"). 없으면 None."""
    for x in _words(a):
        for y in _words(b):
            if x == y or x.startswith(y) or y.startswith(x):
                return min(x, y, key=len)
    return None


def repeat_warnings(captions: Sequence[Mapping[str, Any]], bubbles: Sequence[Mapping[str, Any]],
                    limit: int = REPEAT_WORD_MAX, skip: Iterable[str] = ()) -> list[str]:
    """포인트 자막·말풍선에서 2글자 이상 같은 낱말(조사가 붙은 꼴도 같은 낱말: "오물오물"·"오물오물하며")이 한 주에
    `limit`번 넘게 나오면 경고 한 줄(막지 않는다). 글 하나에서는 한 번만 센다. `skip`(아이·사람 이름)으로
    시작하는 낱말은 세지 않는다."""
    names = [n for n in (_norm(x) for x in skip) if n]
    texts = [_words(c.get("text", "")) for c in captions if c.get("kind", "point") == "point"]
    texts += [_words(b.get("text", "")) for b in bubbles]
    bases = sorted({w for ws in texts for w in ws if not any(w.startswith(n) for n in names)})
    counts = {w: sum(any(x == w or x.startswith(w) for x in ws) for ws in texts) for w in bases}
    over = [w for w in bases if counts[w] > limit]
    over = [w for w in over if not any(v != w and w.startswith(v) for v in over)]  # 더 짧은 같은 낱말로 갈음
    if not over:
        return []
    over.sort(key=lambda w: (-counts[w], w))
    return [f"{WRITER_CHECK_WARNING}: 포인트 자막·말풍선에서 같은 낱말이 {limit}번 넘게 나옴: "
            + ", ".join(f"\"{w}\" {counts[w]}번" for w in over)]


def _text_show_s(item: Mapping[str, Any], kind: str) -> float:
    if kind == "bubble":
        return edl_mod.BUBBLE_SHOW_S
    if kind == "place":
        return graphics.caption_duration(str(item.get("text", "")), "point")
    return graphics.caption_duration(str(item.get("text", "")), str(item.get("kind", "point")), item.get("dur"))


def text_gap_warnings(order: Sequence[Mapping[str, Any]], captions: Sequence[Mapping[str, Any]],
                      bubbles: Sequence[Mapping[str, Any]], places: Sequence[Mapping[str, Any]] = (),
                      gap: float = edl_mod.PACE_TEXT_GAP_S) -> list[str]:
    """`gap`의 두 배보다 긴 순서 항목에서 화면 글(자막·말풍선·장소 카드)이 원본 `gap`초보다 오래 비는 곳(막지
    않는다). 글은 `t`부터 표시 시간까지 보인다고 보고, 항목 처음·끝 쪽 공백도 센다."""
    items = [(it, "caption") for it in captions] + [(it, "bubble") for it in bubbles] + [(it, "place") for it in places]
    out = []
    for o in order:
        s, e = float(o["start"]), float(o["end"])
        if e - s <= 2 * gap + 1e-6:
            continue
        shows = sorted((float(it["t"]), float(it["t"]) + _text_show_s(it, kind)) for it, kind in items
                       if it.get("clip") == o["clip"] and s <= float(it["t"]) < e and str(it.get("text", "")).strip())
        seen, worst = s, (0.0, s)
        for a, b in [*shows, (e, e)]:
            if a - seen > worst[0]:
                worst = (a - seen, seen)
            seen = max(seen, b)
        if worst[0] > gap + 1e-6:
            out.append(f"{WRITER_CHECK_WARNING}: 긴 장면에서 화면 글이 {gap:g}초 넘게 없음: {o['clip']} {o['start']}~"
                       f"{o['end']}의 {_r(worst[1])}초부터 {worst[0]:.1f}초 동안")
    return out


def point_missing_warnings(order: Sequence[Mapping[str, Any]], captions: Sequence[Mapping[str, Any]]) -> list[str]:
    """대화 장면(`dialogue`·`both`)인데 포인트 자막이 하나도 없는 순서 항목."""
    out = []
    for item in order:
        if item.get("caption_mode") not in ("dialogue", "both"):
            continue
        if not any(c.get("kind", "point") == "point" and _find([item], c["clip"], float(c["t"])) for c in captions):
            out.append(f"{WRITER_CHECK_WARNING}: 대화 장면에 포인트 자막이 없음: "
                       f"{item['clip']} {item['start']}~{item['end']}")
    return out


def copied_speech_warnings(captions: Sequence[Mapping[str, Any]],
                           utterances: Mapping[str, Sequence[Mapping[str, Any]]]) -> list[str]:
    """포인트 자막의 글이 ±`COPY_WINDOW_S`초 안 발화와 `COPY_MIN_MATCH` 이상 같음(어른 말을 그대로 옮김).
    아이의 발화로 추정된 것(`speaker_guess` child)은 아이가 한 말을 남긴 것이라 보지 않는다."""
    out = []
    for c in captions:
        if c.get("kind", "point") != "point":
            continue
        target, t = _norm(c["text"]), float(c["t"])
        if len(target) < WORD_SHARE_MIN_CHARS:
            continue
        for u in utterances.get(c["clip"], []):
            if str(u.get("speaker_guess", "")) == "child":
                continue
            if float(u["end"]) < t - COPY_WINDOW_S or float(u["start"]) > t + COPY_WINDOW_S:
                continue
            if _similarity(target, _norm(u.get("text", ""))) >= COPY_MIN_MATCH:
                out.append(f"{WRITER_CHECK_WARNING}: 포인트 자막이 발화를 그대로 옮김: {c['clip']} {c['t']} "
                           f"\"{c['text']}\" ← \"{u.get('text', '')}\"")
                break
    return out


def drop_echo_bubbles(bubbles: Sequence[Mapping[str, Any]], captions: Sequence[Mapping[str, Any]],
                      warnings: list[str]) -> list[dict[str, Any]]:
    """같은 clip ±`ECHO_WINDOW_S`초 안 포인트 자막과 2글자 이상 낱말을 공유하는 말풍선을 뺀다."""
    kept = []
    for b in bubbles:
        echo = None
        for c in captions:
            if c.get("kind", "point") != "point" or c["clip"] != b["clip"]:
                continue
            if abs(float(c["t"]) - float(b["t"])) > ECHO_WINDOW_S + 1e-9:
                continue
            word = _share_word(b["text"], c["text"])
            if word:
                echo = (c, word)
                break
        if echo:
            warnings.append(f"{WRITER_CHECK_WARNING}: 말풍선이 같은 순간 포인트 자막과 같은 말(\"{echo[1]}\")이라 뺌: "
                            f"{b['clip']} {b['t']} \"{b['text']}\" / \"{echo[0]['text']}\"")
            continue
        kept.append(dict(b))
    return kept


def bubble_speech_warnings(bubbles: Sequence[Mapping[str, Any]],
                           utterances: Mapping[str, Sequence[Mapping[str, Any]]]) -> list[str]:
    """말풍선은 속마음 전용: 말풍선 글이 같은 clip ±`ECHO_WINDOW_S`초 안 받아쓰기 발화와
    `COPY_MIN_MATCH` 이상 같으면(실제로 한 말을 말풍선으로 옮김) 경고한다. 말한 사람은 가리지 않는다."""
    out = []
    for b in bubbles:
        target, t = _norm(b["text"]), float(b["t"])
        if len(target) < WORD_SHARE_MIN_CHARS:
            continue
        for u in utterances.get(b["clip"], []):
            if float(u["end"]) < t - ECHO_WINDOW_S or float(u["start"]) > t + ECHO_WINDOW_S:
                continue
            if _similarity(target, _norm(u.get("text", ""))) >= COPY_MIN_MATCH:
                out.append(f"{WRITER_CHECK_WARNING}: 말풍선이 실제로 한 말을 옮김(속마음으로 바꾸거나 자막으로 쓸 것): "
                           f"{b['clip']} {b['t']} \"{b['text']}\" ← \"{u.get('text', '')}\"")
                break
    return out


QUOTE_RE = re.compile(r"[\"“”]([^\"“”]+)[\"“”]|[‘’']([^‘’']+)[‘’']")


def quote_warnings(description: str, captions: Sequence[Mapping[str, Any]],
                   bubbles: Sequence[Mapping[str, Any]]) -> list[str]:
    """설명에 따옴표로 인용한 말이 자막·말풍선 글에 없음."""
    texts = [_norm(x["text"]) for x in list(captions) + list(bubbles)]
    out = []
    for m in QUOTE_RE.finditer(description or ""):
        quote = (m.group(1) or m.group(2) or "").strip()
        q = _norm(quote)
        if not q:
            continue
        if any(q in t or _similarity(q, t) >= COPY_MIN_MATCH for t in texts):
            continue
        out.append(f"{WRITER_CHECK_WARNING}: 설명의 인용 \"{quote}\"가 자막·말풍선에 없음")
    return out


def drop_screen_violations(captions: Sequence[Mapping[str, Any]], bubbles: Sequence[Mapping[str, Any]],
                           places: Sequence[Mapping[str, Any]], utterances: Mapping[str, Sequence[Mapping[str, Any]]],
                           memo: str, settings: Mapping[str, Any] | None,
                           warnings: list[str]) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """화면 글 규칙(`rules.check_screen_text`)을 어긴 포인트 자막·말풍선·장소 카드를 빼고 `warnings`에 남긴다.
    장소 카드를 빼면 앞 카드가 그대로 보인다. 대사 자막은 실제로 한 말이라 보지 않는다."""
    found = rules.check_screen_text(captions, bubbles, places, utterances, memo, settings)
    drop = {(v["kind"], v["index"]) for v in found}
    names = {"caption": "포인트 자막", "bubble": "말풍선", "place": "장소 카드"}
    for v in found:
        tail = "(앞 카드 유지)" if v["kind"] == "place" else ""
        warnings.append(f"{SCREEN_CHECK_WARNING}: {names[v['kind']]}을 뺌{tail}({', '.join(v['problems'])}): "
                        f"{v['clip']} {v['t']} \"{v['text']}\"")

    def keep(kind: str, items: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
        return [dict(x) for i, x in enumerate(items) if (kind, i) not in drop]

    return keep("caption", captions), keep("bubble", bubbles), keep("place", places)


def transcript(cands: Sequence[Mapping[str, Any]], utterances: Mapping[str, Sequence[Mapping[str, Any]]]) -> list[dict[str, Any]]:
    """후보 장면에 걸치는 발화(중복 없이, clip·시작 순)."""
    seen, out = set(), []
    for c in cands:
        for u in utterances_in(utterances.get(c["clip"], []), c["start"], c["end"]):
            key = (c["clip"], float(u["start"]))
            if key in seen:
                continue
            seen.add(key)
            row = {"clip": c["clip"], "start": _r(u["start"]), "end": _r(u["end"]),
                   "text": str(u.get("text", ""))[:MAX_TEXT_LEN], "speaker_guess": u.get("speaker_guess", "")}
            prob = _min_prob(u)
            if prob is not None:  # 받아쓰기 확신(단어 확률 최솟값). 없는 예전 signals면 칸을 두지 않는다
                row["min_prob"] = round(prob, 2)
            out.append(row)
    return out


def _min_prob(u: Mapping[str, Any] | None) -> float | None:
    try:
        v = (u or {}).get("min_prob")
        return None if v is None else float(v)
    except (TypeError, ValueError):
        return None


def doubtful_dialogue(captions: Sequence[Mapping[str, Any]],
                      utterances: Mapping[str, Sequence[Mapping[str, Any]]],
                      threshold: float = DOUBT_PROB) -> list[dict[str, Any]]:
    """대사 자막과 맞춘 발화(`speech_align.matched_utterance`)의 `min_prob`가 `threshold`보다 낮은 것
    `[{clip, t, text, min_prob}]`. `min_prob`가 없는 발화(예전 signals)는 보지 않는다."""
    out = []
    for c in captions:
        if c.get("kind") != "dialogue":
            continue
        prob = _min_prob(speech_align.matched_utterance(c, utterances.get(str(c.get("clip")), [])))
        if prob is not None and prob < threshold - 1e-9:
            out.append({"clip": c["clip"], "t": _r(c["t"]), "text": str(c["text"]), "min_prob": round(prob, 2)})
    return out


def doubtful_warnings(doubtful: Sequence[Mapping[str, Any]]) -> list[str]:
    return [f"{DOUBT_WARNING}(확신 {d['min_prob']:.2f}): {d['clip']} {d['t']} \"{d['text']}\"" for d in doubtful]


def mark_doubtful(story: dict[str, Any], utterances: Mapping[str, Sequence[Mapping[str, Any]]]) -> None:
    """`story`의 `doubtful` 목록과 그 경고를 지금 대사 자막 시각으로 (다시) 정한다."""
    story["doubtful"] = doubtful_dialogue(story.get("captions") or [], utterances)
    kept = [w for w in story.get("warnings") or [] if not str(w).startswith(DOUBT_WARNING)]
    story["warnings"] = kept + doubtful_warnings(story["doubtful"])


def cut_rules(settings: Mapping[str, Any]) -> dict[str, Any]:
    """작가에게 주는 장면·컷 길이 값(설정 `[edit]`, `config.length_settings`가 검증한 값): 권장 장면 길이, 한 컷 상한,
    이동 배속(배속 구간 길이 제한은 없다), 완성 영상 길이의 최소·최대(`target_min_s`·`target_max_s`).
    이동 배속을 껐으면(`[edit] transit_speedup = false`) `transit_speed`는 1."""
    lengths = length_settings(settings)
    return {"max_cut_s": lengths.max_cut_s, "max_take_s": lengths.max_take_s,
            "transit_speed": edl_mod.transit_speed(settings),
            "target_min_s": lengths.target_min_s, "target_max_s": lengths.target_max_s}


def build_prompt(plan: Mapping[str, Any], cands: Sequence[Mapping[str, Any]], words: Sequence[Mapping[str, Any]],
                 manifest: Mapping[str, Any], memo: str = "",
                 threshold: float = DIALOGUE_RATIO, settings: Mapping[str, Any] | None = None,
                 requests: Sequence[Mapping[str, Any]] = (), parents: Sequence[str] = (),
                 edited: Sequence[Mapping[str, Any]] = (), compose: bool = False,
                 sheet_dir: str | os.PathLike[str] | None = None) -> str:
    """작가 프롬프트. `parents`(기준 사진이 있는 부모)가 있을 때만 장면마다 `부모 확인`을 싣는다. `compose`면 호출을 나눌
    때의 구성 호출 프롬프트다(할 일 글과 자막 방식 설명이 다르다. 후보는 시트를 뺀 것을 준다). `sheet_dir`(작업 폴더)를 주면 후보에
    시트가 있을 때 "시트 폴더" 줄을 한 번 둔다."""
    clips = [{"clip": c["id"], "date": c["date"], "captured_at": c.get("captured_at"), "duration_s": c.get("duration_s")}
             for c in manifest.get("clips", [])]
    must = must_ranges(plan, moments=False)
    moments = [{k: m.get(k) for k in ("clip", "start", "end", "kinds", "why")} for m in plan.get("must_moments") or []]
    facts = {
        "plan": {k: plan.get(k) for k in ("target_s", "per_day_s", "video_kind", "title", "notes", "short")},
        **({MUST_KEY: must} if must else {}),
        **({MOMENT_KEY: moments} if moments else {}),
        **({REQUEST_KEY: edit_requests.prompt_facts(requests)} if requests else {}),
        **({EDITED_KEY: list(edited)} if edited else {}),
        "clip 목록(촬영 순)": clips,
        **({PARENTS_TARGET_KEY: list(parents)} if parents else {}),
        "고른 장면(자막 판정 포함)": [
            {**prompt_row(c),
             **({PARENTS_KEY: item_parents(cands, c["clip"], float(c["start"]), float(c["end"]))} if parents else {})}
            for c in cands],
        "자막 판정 기준": f"말소리 비율 {threshold:.0%} 이상 + 발화 {DIALOGUE_UTTERANCES}개 이상이면 dialogue, "
                     f"비율이 기준 ±{AMBIGUOUS_BAND:.0%}p 안이면 both, 아니면 point",
        CAPTIONS_MODE_KEY: (COMPOSE_MODE_FACTS if compose else CAPTIONS_MODE_FACTS)[captions_mode(settings)],
        "받아쓰기": list(words),
        DOUBT_KEY: DOUBT_PROB,
        PEOPLE_KEY: people_facts(settings),
    }
    if settings is not None:
        facts[CUT_RULES_KEY] = cut_rules(settings)
        facts[RULES_KEY] = rules.prompt_facts(settings)
    if memo.strip():
        facts[MEMO_KEY] = memo.strip()
    task = compose_task_text(settings) if compose else task_text(settings)
    return agents.compose_prompt(with_sheet_dir(task, sheet_dir, cands), facts)


def people_facts(settings: Mapping[str, Any] | None) -> dict[str, list[str]]:
    """프롬프트의 주변 사람 목록(범위 이름 → 화면 글에 쓰는 꼴). 첫 호출과 후속 호출이 함께 쓴다."""
    return {PEOPLE_GROUP_LABELS[group]: labels for group, labels in rules.people(settings).items()}


def build_parent_fix_prompt(found: Sequence[Mapping[str, Any]], cands: Sequence[Mapping[str, Any]],
                            parents: Sequence[str], memo: str = "", settings: Mapping[str, Any] | None = None,
                            sheet_dir: str | os.PathLike[str] | None = None) -> str:
    """부모 호칭 규칙을 어긴 자막(`parent_words.violations`)만 알려 주고 그 글을 다시 받는 프롬프트. `parents`는 기준
    사진이 있는(규칙을 받는) 부모. 첫 호출과 같은 주변 사람 목록을 싣는다."""
    rows = []
    for v in found:
        scene = next((c for c in cands if c["clip"] == v["clip"] and float(c["start"]) <= v["t"] < float(c["end"])), {})
        keep = {"kind": "point"} if v["kind"] == "captions" else {"anchor": v["anchor"]}
        rows.append({"칸": v["kind"], "clip": v["clip"], "t": v["t"], "text": v["text"], **keep,
                     "쓸 수 없는 부모 말": v["parents"], "구간": {"start": v["start"], "end": v["end"]},
                     PARENTS_KEY: v["confirmed"],
                     **{k: x for k, x in prompt_row(scene).items() if k in ("summary", "sheet", "sheet_times")}})
    facts: dict[str, Any] = {PARENTS_TARGET_KEY: list(parents), PARENT_FIX_KEY: rows, PEOPLE_KEY: people_facts(settings)}
    if settings is not None:
        facts[RULES_KEY] = rules.prompt_facts(settings)
    if memo.strip():
        facts[MEMO_KEY] = memo.strip()
    return agents.compose_prompt(with_sheet_dir(PARENT_FIX_TASK, sheet_dir, rows), facts)


def build_unseen_prompt(rows: Sequence[Mapping[str, Any]], cands: Sequence[Mapping[str, Any]],
                        words: Sequence[Mapping[str, Any]], memo: str = "", settings: Mapping[str, Any] | None = None,
                        edited: Sequence[Mapping[str, Any]] = (), parents: Sequence[str] = (),
                        task: str = UNSEEN_TASK, sheet_dir: str | os.PathLike[str] | None = None) -> str:
    """시트를 열지 않고 글을 쓴 장면(`unseen.scenes`)만 다시 보고 쓰게 하는 프롬프트(날짜별 화면 글 호출의 다시 부르기는
    `UNSEEN_SCREEN_TASK`). 장면마다 코드 자막 판정 `caption_mode`를, 첫 호출과 같은 주변 사람 목록을 싣는다.
    `parents`(기준 사진이 있는 부모)가 있을 때만 장면마다 `부모 확인`을 싣는다."""
    scenes = []
    for row in rows:
        for c in row["scenes"]:
            s, e = float(c["start"]), float(c["end"])
            inside = lambda x: x["clip"] == c["clip"] and s - 1e-6 <= float(x["t"]) < e  # noqa: E731
            scenes.append({
                **{k: x for k, x in prompt_row(c).items()
                   if k in ("clip", "start", "end", "caption_mode", "sheet", "sheet_times", "summary", "moments")},
                **({PARENTS_KEY: item_parents(cands, c["clip"], s, e)} if parents else {}),
                "받아쓰기": [w["text"] for w in words
                         if w["clip"] == c["clip"] and _overlaps(s, e, float(w["start"]), float(w["end"]))],
                "지금 포인트 자막": [{"t": x["t"], "text": x["text"]} for x in row["captions"] if inside(x)],
                "지금 말풍선": [{k: x[k] for k in ("t", "text", "anchor", "sfx", "who") if k in x}
                           for x in row["bubbles"] if inside(x)],
            })
    facts: dict[str, Any] = {**({PARENTS_TARGET_KEY: list(parents)} if parents else {}), UNSEEN_KEY: scenes,
                             PEOPLE_KEY: people_facts(settings)}
    if edited:
        facts[EDITED_KEY] = list(edited)
    if settings is not None:
        facts[RULES_KEY] = rules.prompt_facts(settings)
    if memo.strip():
        facts[MEMO_KEY] = memo.strip()
    return agents.compose_prompt(with_sheet_dir(task, sheet_dir, scenes), facts)


# ---- 답 정리 ----
def _order_key(clips: Mapping[str, Mapping[str, Any]]):
    index = {cid: i for i, cid in enumerate(clips)}

    def key(item: Mapping[str, Any]) -> tuple:
        clip = clips.get(item["clip"], {})
        return (str(clip.get("captured_at", "")), index.get(item["clip"], len(index)), float(item["start"]))

    return key


def _find(order: Sequence[Mapping[str, Any]], clip: str, t: float) -> Mapping[str, Any] | None:
    for item in order:
        if item["clip"] == clip and item["start"] - 1e-6 <= t < item["end"] - 1e-6:
            return item
    return None


def finalize_chapters(chapters: Iterable[Mapping[str, Any]], order: Sequence[Mapping[str, Any]], key: Any,
                      warnings: list[str]) -> list[dict[str, Any]]:
    """챕터 `{clip, t, title}`(원본 기준, 장소 카드와 같은 꼴). 순서 밖의 것은 버리고 촬영 순으로 놓는다.
    완성본 시각은 퍼블리시가 그 지점이 든 구간의 시작으로 정한다. 예전 꼴 `{t_out, title}`은 그대로 둔다."""
    new, old = [], []
    for ch in chapters:
        title = str(ch.get("title", "")).strip()
        if "clip" not in ch:
            old.append({"t_out": _r(ch.get("t_out", 0)), "title": title})
            continue
        if _find(order, ch.get("clip"), float(ch["t"])) is None:
            warnings.append(f"순서 밖 챕터를 뺌: {ch.get('clip')} {ch['t']} {title}")
            continue
        new.append({"clip": ch["clip"], "t": _r(ch["t"]), "title": title})
    new.sort(key=lambda c: key({"clip": c["clip"], "start": c["t"]}))
    old.sort(key=lambda c: c["t_out"])
    return new + old


def finalize(output: Mapping[str, Any], manifest: Mapping[str, Any],
             utterances: Mapping[str, Sequence[Mapping[str, Any]]],
             spans: Mapping[str, Sequence[Sequence[float]]], threshold: float = DIALOGUE_RATIO,
             memo: str = "", settings: Mapping[str, Any] | None = None,
             must: Sequence[Mapping[str, Any]] = (),
             exclude: Mapping[str, Sequence[tuple[float, float]]] | None = None,
             bath: Mapping[str, Sequence[tuple[float, float]]] | None = None,
             scenes: Any = None) -> dict[str, Any]:
    """작가 답을 정리한 `story.json` 내용. `settings`의 글 규칙(`rules.check_screen_text`)을 어긴 화면 글은 뺀다.
    꼭 넣을 장면(`must`)이 순서에 없으면 넣는다(`insert_must`). 편집 요청의 빼기 범위(`exclude`)는
    그 뒤 순서에서 잘라 낸다(그 안의 자막·말풍선·장소 카드·챕터는 순서 밖이 되어 빠진다).
    챕터 시작·장소 카드·인트로 장면이 목욕·탈의 판정 창(`bath`) 안이면 경고만 남긴다(빼지 않는다, `bath_warnings`).
    자막 방식(`captions_mode`)이 `point`면 대사 자막을 모두 빼고 뺀 수를 `warnings`에 남긴다.
    `scenes`를 주면 작가 순서의 시작·끝이 창의 빈 앞뒤(`dead_head_s`·`dead_tail_s`)에 있을 때 그만큼 잘라 내고
    `align_notes`에 적는다(`trim_dead`)."""
    clips = {c["id"]: c for c in manifest.get("clips", [])}
    warnings: list[str] = []
    mode = captions_mode(settings)
    mode_dropped = 0
    trim_notes: list[str] = []
    dead = dead_ends(scenes)
    texts = writer_points(output)

    order = []
    for item in output.get("order", []):
        clip = clips.get(item.get("clip"))
        if clip is None:
            warnings.append(f"manifest에 없는 clip {item.get('clip')}을 순서에서 뺌")
            continue
        s, e = float(item["start"]), float(item["end"])
        dur = float(clip.get("duration_s") or 0)
        if dur:
            e = min(e, dur)
        if e - s < MIN_ORDER_S:
            warnings.append(f"{item['clip']} {s}~{e}: 범위가 너무 짧거나 뒤집혀 뺌")
            continue
        s, e = trim_dead(item["clip"], s, e, dead, spans.get(item["clip"], []), texts, trim_notes)
        order.append({"clip": item["clip"], "start": _r(s), "end": _r(e), "role": item.get("role", "highlight"),
                      **speech_facts(utterances.get(item["clip"], []), spans.get(item["clip"], []), s, e, threshold)})
    key = _order_key(clips)
    if [key(o) for o in order] != sorted(key(o) for o in order):
        warnings.append("순서를 촬영 시각 순으로 맞춤")
        order.sort(key=key)
    insert_must(order, must, clips, utterances, spans, threshold, key, warnings)
    if exclude:
        order = [{**o, **speech_facts(utterances.get(o["clip"], []), spans.get(o["clip"], []),
                                      float(o["start"]), float(o["end"]), threshold)}
                 for o in edit_requests.cut_ranges(order, exclude, MIN_ORDER_S, "순서", warnings)]

    captions = []
    for c in output.get("captions", []):
        item = _find(order, c.get("clip"), float(c["t"]))
        if item is None:
            warnings.append(f"순서 밖 자막을 뺌: {c.get('clip')} {c['t']} {c.get('text')}")
            continue
        kind = c.get("kind", "point")
        if kind == "dialogue" and mode == CAPTIONS_POINT:  # 아이 대사도 뺀다
            mode_dropped += 1
            continue
        cap = {"clip": c["clip"], "t": _r(c["t"]), "text": str(c["text"]), "kind": kind}
        if kind == "dialogue":
            who = c.get("who") if c.get("who") in ("child", "adult") else None
            if who:
                cap["who"] = who
            elif speech_align.fill_who([cap], utterances):
                cap[WHO_GUESS_KEY] = True  # 받아쓰기 추정: 시각을 맞춘 뒤(`align_story`) 맞춘 발화로 다시 채운다
            # 대화 장면이 아닌 곳의 대사 자막은 어른 말만 뺀다(아이가 한 말은 남긴다)
            if item["caption_mode"] == "point" and cap.get("who") != "child":
                warnings.append(f"대화 장면이 아닌 곳의 대사 자막을 뺌: {c['clip']} {c['t']} {c.get('text')}")
                continue
        captions.append(cap)
    if mode_dropped:
        warnings.append(mode_drop_note(mode_dropped))

    bubbles = []
    for b in output.get("bubbles", []):
        if _find(order, b.get("clip"), float(b["t"])) is None:
            warnings.append(f"순서 밖 말풍선을 뺌: {b.get('clip')} {b['t']} {b.get('text')}")
            continue
        anchor = int(b.get("anchor", 1))
        if not 1 <= anchor <= 9:
            warnings.append(f"말풍선 위치 {anchor} → 5(1~9 밖)")
            anchor = 5
        bubble = {"clip": b["clip"], "t": _r(b["t"]), "text": str(b["text"]), "anchor": anchor,
                  "sfx": str(b.get("sfx", ""))}
        if b.get("who") in ("child", "adult"):  # 말하는 사람(선택 칸): edit가 EDL 말풍선으로 옮긴다
            bubble["who"] = b["who"]
        bubbles.append(bubble)

    places = []
    for pl in output.get("places", []):
        if _find(order, pl.get("clip"), float(pl["t"])) is None:
            warnings.append(f"순서 밖 장소 카드를 뺌: {pl.get('clip')} {pl['t']} {pl.get('text')}")
            continue
        text = str(pl.get("text", "")).strip()[:PLACE_MAX_CHARS]
        if text:
            places.append({"clip": pl["clip"], "t": _r(pl["t"]), "text": text})
    places.sort(key=lambda p_: key({"clip": p_["clip"], "start": p_["t"]}))
    captions, bubbles, places = drop_screen_violations(captions, bubbles, places, utterances, memo, settings, warnings)

    captions.sort(key=lambda c: (key({"clip": c["clip"], "start": c["t"]})))
    bubbles.sort(key=lambda b: (key({"clip": b["clip"], "start": b["t"]})))
    description = str(output.get("description", ""))
    warnings += point_missing_warnings(order, captions)
    warnings += copied_speech_warnings(captions, utterances)
    bubbles = drop_echo_bubbles(bubbles, captions, warnings)
    warnings += bubble_speech_warnings(bubbles, utterances)
    warnings += quote_warnings(description, captions, bubbles)
    warnings += guess_warnings(captions, bubbles)
    rule_values = (settings or {}).get("rules") or {}
    warnings += repeat_warnings(captions, bubbles, int(rule_values.get("repeat_word_max", REPEAT_WORD_MAX)),
                                skip=[profile.child_name(settings), *profile.nicknames(settings),
                                      *rules.known_names(settings)])
    gap = float(((settings or {}).get("edit") or {}).get("pace_text_gap_s", edl_mod.PACE_TEXT_GAP_S))
    warnings += text_gap_warnings(order, captions, bubbles, places, gap)
    chapters = finalize_chapters(output.get("chapters", []), order, key, warnings)
    result = {
        "order": order,
        "captions": captions,
        "bubbles": bubbles,
        "places": places,
        "description": description,
        "chapters": chapters,
        "warnings": warnings,
    }
    mark_doubtful(result, utterances)  # 받아쓰기 확신이 낮은 대사(시각 맞춤 뒤 run이 다시 정한다)
    moment = output.get("intro_moment")
    if isinstance(moment, Mapping):  # 인트로 액자 장면(선택 칸): 순서 안의 원본 지점만 남긴다
        if _find(order, moment.get("clip"), float(moment.get("t", -1))) is None:
            result["warnings"].append(f"순서 밖 인트로 장면을 뺌: {moment.get('clip')} {moment.get('t')}(렌더가 대신 고른다)")
        else:
            result["intro_moment"] = {"clip": moment["clip"], "t": _r(moment["t"])}
    result["warnings"] += bath_warnings(result, bath or {})  # mark_doubtful이 목록을 바꾸므로 result에 더한다
    if trim_notes:
        result["align_notes"] = trim_notes
    return result


def bath_warnings(story: Mapping[str, Any], bath: Mapping[str, Sequence[tuple[float, float]]]) -> list[str]:
    """챕터 시작·장소 카드·인트로 장면이 목욕·탈의 판정 창 안이면 경고(그 장면을 따로 짚지 않는다.
    장면·글은 그대로 두고 사용자가 본다)."""
    if not bath:
        return []
    out = []
    for kind, items in (("챕터", story.get("chapters") or []), ("장소 카드", story.get("places") or [])):
        for it in items:
            if "clip" in it and bath_overlap(bath, it["clip"], float(it["t"]), float(it["t"])):
                label = it.get("title", it.get("text", ""))
                out.append(f"목욕·탈의 판정 장면을 {kind}로 짚음: {it['clip']} {it['t']} {label}")
    moment = story.get("intro_moment")
    if isinstance(moment, Mapping) and bath_overlap(bath, moment["clip"], float(moment["t"]), float(moment["t"])):
        out.append(f"목욕·탈의 판정 장면을 인트로 장면으로 고름: {moment['clip']} {moment['t']}")
    return out


def settle_parents(output: Mapping[str, Any], finish: Callable[[Mapping[str, Any]], dict[str, Any]],
                   parents_of: parent_words.ParentsOf,
                   ask: Callable[[Sequence[Mapping[str, Any]]], Mapping[str, Any]],
                   parents: Sequence[str], by_hand: Collection[tuple[str, str]] = ()) -> dict[str, Any]:
    """작가 답을 `finish`(`finalize`)로 정리하고 기준 사진이 있는 부모(`parents`)의 호칭 규칙을 지키게 한다.

    어긴 자막이 있으면 `ask`로 그 글만 한 번 다시 받고, 그래도 어기면 그 자막을 빼고 `warnings`에 남긴다. 고친 답은
    처음부터 다시 정리해 다른 글 규칙과 경고도 고친 글로 정한다. `by_hand`는 사용자가 직접 고친 글 `(clip, 글)`이라 보지
    않는다."""
    def broken(story: Mapping[str, Any]) -> list[dict[str, Any]]:
        return [v for v in parent_words.violations(story, parents_of, parents)
                if (v["clip"], v["text"].strip()) not in by_hand]

    story = finish(output)
    found = broken(story)
    if not found:
        return story
    output = parent_words.rewrite(output, found, ask(found))
    story = finish(output)
    dropped: list[str] = []
    # 자막을 빼면 그 자막과 같은 말이라 빠졌던 말풍선이 돌아올 수 있어, 어긴 것이 없을 때까지 본다(돌 때마다 줄어든다)
    while found := broken(story):
        dropped += parent_words.drop_warnings(found)
        output = parent_words.drop(output, found)
        story = finish(output)
    story["warnings"] += dropped
    return story


def look_again(output: Mapping[str, Any], cands: Sequence[Mapping[str, Any]], seen: set[str] | None,
               ask: Callable[[Sequence[Mapping[str, Any]]], tuple[Mapping[str, Any], set[str] | None]],
               root: str | os.PathLike[str] | None = None,
               ) -> tuple[Mapping[str, Any], dict[str, Any] | None, list[str]]:
    """작가가 시트를 열지 않고 쓴 포인트 자막·말풍선을, 그 장면만 다시 보게 해(`ask`, 최대 `UNSEEN_CALLS`번) 바꾼다.

    `seen`은 작가가 연 파일(`llm.path_key`)이고, 모르면(None) 아무것도 하지 않는다. `root`는 후보 `sheet`의 기준
    폴더(작업 폴더, `unseen.sheet_key`). 돌려주는 값은 (고친 답, 기록 `{scenes, texts, calls, left}` 또는 None, 경고).
    다시 부르기가 실패하면 원래 글을 두고 경고를 남긴다."""
    rows = unseen.scenes(output, cands, seen, root) if seen is not None else []
    if not rows:
        return output, None, []
    seen = set(seen or ())
    info = {"scenes": len(rows), "texts": unseen.count(rows), "calls": 0}
    why = ""
    while rows and info["calls"] < UNSEEN_CALLS:
        info["calls"] += 1
        try:
            again, opened = ask(rows)
        except AgentAuthError:  # 구독이 아닌 인증: 원래 글로 넘어가지 않고 멈춘다
            raise
        except AgentError as e:
            why = f"(다시 묻기 실패: {str(e)[:100]})"
            break
        seen |= {r["key"] for r in rows} if opened is None else opened  # 모르면(Codex) 보라고 한 것은 본 것으로 친다
        output = unseen.merge(output, cands, rows, again, seen, root)
        rows = unseen.scenes(output, cands, seen, root)
    info["left"] = unseen.count(rows)
    left = [str(x["text"]) for r in rows for kind in unseen.KINDS for x in r[kind]]
    shown = ", ".join(left[:3]) + (" 등" if len(left) > 3 else "")
    return output, info, [f"{unseen.WARNING} {len(left)}개{why}: {shown}"] if left else []


WORDS_SUFFIX = ".words.json"


def word_source(ws: Workspace, paths: Mapping[str, str], settings: Mapping[str, Any],
                transcribe_missing: bool = False) -> Callable[[str], list]:
    """clip → 받아쓰기 단어 시각 목록([시작, 끝, 단어]).

    signals의 발화에 `words`가 있으면 그것을 쓴다. 단어 시각이 없던 때 만든 signals는 `transcribe_missing`일
    때만(`realign`) 그 clip을 Whisper로 다시 받아써 `signals/<clip>.words.json`에 남긴다. 아니면 빈 목록(VAD만).
    """
    state: dict[str, Any] = {}

    def words_of(clip: str) -> list:
        sig = ws.signals(clip)
        if sig.is_file():
            words = [w for u in (read_json(sig).get("utterances") or []) for w in (u.get("words") or [])]
            if words:
                return words
        cache = ws.signals_dir / f"{clip}{WORDS_SUFFIX}"
        if cache.is_file():
            return read_json(cache)
        if not transcribe_missing:
            return []
        import tempfile

        from ..audio_signals import SAMPLE_RATE, load_audio, whisper_from_settings

        with tempfile.TemporaryDirectory() as d:
            audio = load_audio(paths[clip], Path(d) / "a.wav")
        if "tr" not in state:
            state["tr"] = whisper_from_settings(settings)
        words = [w for u in state["tr"].transcribe(audio, SAMPLE_RATE) for w in (u.get("words") or [])]
        write_json(cache, words)
        return words

    return words_of


def align_story(ws: Workspace, manifest: Mapping[str, Any], story: dict[str, Any], settings: Mapping[str, Any],
                spans_of: Any = None, words_of: Any = None, transcribe_missing: bool = False) -> list[str]:
    """대사 자막을 그 구절이 들리는 시각에 맞춘다(`speech_align`). 자막이 놓인 장면(`order` 항목) 안에서만
    옮긴다. 그 뒤 작가가 `who`를 적지 않은 대사 자막에 맞춘 발화의 `speaker_guess`를 채운다(`fill_who`).
    바꾼 내용을 돌려준다."""
    clips = {c["id"]: c for c in manifest.get("clips", []) if c.get("path") and c.get("has_audio", True)}
    paths = {cid: c["path"] for cid, c in clips.items()}
    if spans_of is None:  # 말소리 구간의 단일 출처: signals의 speech_spans(없으면 계산해 적어 둔다)
        by_path = {c["path"]: c for c in clips.values()}
        spans_of = lambda p: speech_align.spans_for(ws, by_path[p])  # noqa: E731
    if words_of is None:
        words_of = word_source(ws, paths, settings, transcribe_missing)
    notes = speech_align.align_captions(story["captions"], paths, spans_of, words_of, scenes=story.get("order"))
    fill_story_who(ws, story)
    return notes


def fill_story_who(ws: Workspace, story: Mapping[str, Any]) -> None:
    """대사 자막의 `who`를 (시각을 맞춘 뒤) 맞춘 발화의 `speaker_guess`로 채운다. 작가가 적은 값은 두고,
    finalize가 추정으로 채운 값(`WHO_GUESS_KEY`)은 지금 시각으로 다시 추정한다. 표시는 지운다."""
    caps = story.get("captions") or []
    utterances: dict[str, list[dict[str, Any]]] = {}
    for c in caps:
        if c.pop(WHO_GUESS_KEY, False):
            c.pop("who", None)
        clip = str(c.get("clip"))
        if c.get("kind") == "dialogue" and "who" not in c and clip not in utterances:
            sig = ws.signals(clip)
            utterances[clip] = list(read_json(sig).get("utterances") or []) if sig.is_file() else []
    speech_align.fill_who(caps, utterances)


def drop_who_marks(story: Mapping[str, Any]) -> None:
    for c in story.get("captions") or []:
        c.pop(WHO_GUESS_KEY, None)


def realign(input_dir: str | os.PathLike[str], *, settings: dict[str, Any] | None = None) -> list[str]:
    """이미 쓴 `story.json`의 대사 자막 시각만 다시 맞춘다(작가를 다시 부르지 않는다). 바꾼 내용을 돌려준다."""
    ws = Workspace(input_dir)
    manifest = load_json_file(ws.manifest, "manifest.json", "ingest")
    story = load_json_file(ws.story, "story.json", "story")
    notes = align_story(ws, manifest, story, settings if settings is not None else load_settings(),
                        transcribe_missing=True)
    story["align_notes"] = list(story.get("align_notes") or []) + notes
    if "doubtful" in story:  # 예전 story.json(칸 없음)은 그대로 둔다
        mark_doubtful(story, load_utterances(ws, manifest))
    write_json(ws.story, story)
    return notes


# ---- 작가 호출 나누기: 구성 호출 + 날짜별 화면 글 호출 ----
def writer_split(settings: Mapping[str, Any] | None) -> bool:
    """설정 `[edit] writer_split`(없으면 false = 한 번에 부른다. 기본 설정 파일은 true)."""
    return bool(((settings or {}).get("edit") or {}).get("writer_split", False))


def _part_schema(fields: Sequence[str], required: Sequence[str], caption_kind: str) -> dict[str, Any]:
    full = agents.load_schema(ROLE)
    out = {k: copy.deepcopy(full[k]) for k in ("$schema", "title", "type", "additionalProperties", "$defs") if k in full}
    props = {k: copy.deepcopy(full["properties"][k]) for k in fields}
    item = props["captions"]["items"]
    item["properties"]["kind"]["enum"] = [caption_kind]
    if caption_kind == "point":  # 말한 사람(`who`)은 대사 자막 칸이다
        item["properties"].pop("who", None)
    out["description"] = f"{full.get('description', '')} 이 호출이 맡은 칸만: {', '.join(fields)}."
    out["properties"] = props
    out["required"] = list(required)
    return out


def compose_schema() -> dict[str, Any]:
    """구성 호출의 부분 스키마: 순서·대사 자막·설명·챕터(필수)와 인트로 장면(선택). 자막은 대사 자막만."""
    return _part_schema(COMPOSE_FIELDS, COMPOSE_REQUIRED, "dialogue")


def screen_schema() -> dict[str, Any]:
    """날짜별 화면 글 호출의 부분 스키마: 포인트 자막·말풍선·장소 카드(모두 필수). 자막은 포인트 자막만."""
    return _part_schema(SCREEN_FIELDS, SCREEN_FIELDS, "point")


def followup_schema() -> dict[str, Any]:
    """후속 호출(안 본 장면 다시 쓰기·부모 호칭 다시 쓰기)의 부분 스키마: 고칠 칸 포인트 자막·말풍선만(모두 필수).
    코드는 이 두 칸만 쓰므로 순서·설명·챕터·장소 카드를 채우게 하지 않는다."""
    return _part_schema(FOLLOWUP_FIELDS, FOLLOWUP_FIELDS, "point")


def without_sheets(cands: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """구성 호출에 줄 후보(시트 경로·칸 시각을 뺀 것)."""
    return [{k: v for k, v in c.items() if k not in ("sheet", "sheet_times")} for c in cands]


def split_days(order: Sequence[Mapping[str, Any]], manifest: Mapping[str, Any]) -> list[tuple[str, list[dict[str, Any]]]]:
    """구성 순서를 촬영 날짜로 나눈 `[(날짜, 순서 항목)]`(날짜 순). manifest에 없는 clip은 뺀다(정리에서 어차피 빠진다)."""
    clip_date = {c["id"]: str(c.get("date", "")) for c in manifest.get("clips", [])}
    days: dict[str, list[dict[str, Any]]] = {}
    for o in order:
        day = clip_date.get(o.get("clip"))
        if day is not None:
            days.setdefault(day, []).append(dict(o))
    return sorted(days.items())


def day_candidates(cands: Sequence[Mapping[str, Any]], items: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """그날 순서 항목과 겹치는 후보."""
    return [c for c in cands if any(o["clip"] == c["clip"] and _overlaps(float(o["start"]), float(o["end"]),
                                                                          float(c["start"]), float(c["end"]))
                                    for o in items)]


def build_screen_prompt(day: str, items: Sequence[Mapping[str, Any]], cands: Sequence[Mapping[str, Any]],
                        words: Sequence[Mapping[str, Any]], dialogue: Sequence[Mapping[str, Any]],
                        utterances: Mapping[str, Sequence[Mapping[str, Any]]],
                        spans: Mapping[str, Sequence[Sequence[float]]], memo: str = "",
                        threshold: float = DIALOGUE_RATIO, settings: Mapping[str, Any] | None = None,
                        parents: Sequence[str] = (), edited: Sequence[Mapping[str, Any]] = (),
                        sheet_dir: str | os.PathLike[str] | None = None) -> str:
    """날짜 하나의 화면 글 프롬프트: 그날 순서 항목(자막 판정), 그 항목과 겹친 후보(시트), 받아쓰기, 대사 자막(자막 방식
    `full`일 때). `parents`(기준 사진이 있는 부모)가 있을 때만 순서 항목과 후보마다 `부모 확인`을 싣는다."""
    def confirmed(clip: str, s: float, e: float) -> dict[str, Any]:
        return {PARENTS_KEY: item_parents(cands, clip, s, e)} if parents else {}

    rows = []
    for o in items:
        s, e = float(o["start"]), float(o["end"])
        rows.append({"clip": o["clip"], "start": _r(s), "end": _r(e), "role": o.get("role", "highlight"),
                     **speech_facts(utterances.get(o["clip"], []), spans.get(o["clip"], []), s, e, threshold),
                     **confirmed(o["clip"], s, e)})
    mode = captions_mode(settings)
    facts: dict[str, Any] = {
        SCREEN_DAY_KEY: day,
        SCREEN_ORDER_KEY: rows,
        **({PARENTS_TARGET_KEY: list(parents)} if parents else {}),
        SCREEN_CANDS_KEY: [{**prompt_row(c), **confirmed(c["clip"], float(c["start"]), float(c["end"]))} for c in cands],
        CAPTIONS_MODE_KEY: SCREEN_MODE_FACTS[mode],
        "받아쓰기": list(words),
        DOUBT_KEY: DOUBT_PROB,
        **({SCREEN_DIALOGUE_KEY: [{k: c[k] for k in ("clip", "t", "text", "who") if k in c} for c in dialogue]}
           if mode != CAPTIONS_POINT else {}),
        PEOPLE_KEY: people_facts(settings),
    }
    if edited:
        facts[EDITED_KEY] = list(edited)
    if settings is not None:
        facts[RULES_KEY] = rules.prompt_facts(settings)
    if memo.strip():
        facts[MEMO_KEY] = memo.strip()
    return agents.compose_prompt(with_sheet_dir(screen_task_text(settings), sheet_dir, cands), facts)


def screen_day(items: Sequence[Mapping[str, Any]], cands: Sequence[Mapping[str, Any]],
               ask: Callable[[], tuple[Mapping[str, Any], set[str] | None]],
               again: Callable[[Sequence[Mapping[str, Any]]], tuple[Mapping[str, Any], set[str] | None]],
               root: str | os.PathLike[str] | None = None,
               ) -> tuple[dict[str, Any], dict[str, Any] | None, list[str]]:
    """날짜 하나의 화면 글을 받는다(`ask`). 그날 시트를 열지 않고 쓴 글이 있으면 그날 화면 글 호출만 다시 한다
    (`again`, `look_again`). 그날 순서에 없는 clip의 글은 쓰지 않는다(다른 날의 글은 그날 호출이 쓴다). 돌려주는 값은
    (`{captions, bubbles, places}`, 안 본 장면 기록 또는 None, 경고)."""
    clips = {o["clip"] for o in items}
    answer, seen = ask()

    def mine(rows: Any) -> list[dict[str, Any]]:
        return [dict(x) for x in rows or [] if x.get("clip") in clips]

    out: Mapping[str, Any] = {"order": [dict(o) for o in items], "bubbles": mine(answer.get("bubbles")),
                              "captions": [c for c in mine(answer.get("captions")) if c.get("kind", "point") == "point"]}
    out, info, notes = look_again(out, cands, seen, again, root)
    return ({"captions": mine(out["captions"]), "bubbles": mine(out["bubbles"]),
             "places": mine(answer.get("places"))}, info, notes)


def merge_split(composed: Mapping[str, Any], screens: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """구성 답과 날짜별 화면 글 답을 한 번에 부른 작가 답과 같은 꼴로 합친다. 구성 답에서는 대사 자막만, 화면 글
    답에서는 포인트 자막만 쓴다."""
    out = {k: composed[k] for k in ("order", "description", "chapters", "intro_moment") if k in composed}
    out["captions"] = [dict(c) for c in composed.get("captions") or [] if c.get("kind") == "dialogue"]
    out["bubbles"], out["places"] = [], []
    for sc in screens:
        out["captions"] += [dict(c) for c in sc.get("captions") or [] if c.get("kind", "point") == "point"]
        out["bubbles"] += [dict(b) for b in sc.get("bubbles") or []]
        out["places"] += [dict(x) for x in sc.get("places") or []]
    return out


def sum_sheet_checks(infos: Iterable[Mapping[str, Any] | None]) -> dict[str, Any] | None:
    """날짜별 안 본 장면 기록 `{scenes, texts, calls, left}`의 합(하나도 없으면 None)."""
    got = [i for i in infos if i]
    if not got:
        return None
    return {k: sum(int(i.get(k, 0)) for i in got) for k in ("scenes", "texts", "calls", "left")}


def write_split(ask: Callable[..., tuple[Mapping[str, Any], set[str] | None]], plan: Mapping[str, Any],
                cands: Sequence[Mapping[str, Any]], words: Sequence[Mapping[str, Any]], manifest: Mapping[str, Any],
                utterances: Mapping[str, Sequence[Mapping[str, Any]]], spans: Mapping[str, Sequence[Sequence[float]]],
                memo: str, threshold: float, settings: Mapping[str, Any], requests: Sequence[Mapping[str, Any]],
                parents: Sequence[str], edited: Sequence[Mapping[str, Any]],
                root: str | os.PathLike[str] | None = None,
                ) -> tuple[dict[str, Any], dict[str, Any] | None, list[str]]:
    """구성 호출 한 번과 날짜별 화면 글 호출(`PARALLEL_CALLS`개까지 동시에)을 부르고 (합친 작가 답, 안 본 장면 기록(날짜별
    합), 경고(날짜 순))를 돌려준다. `ask(prompt, role=…, parallel=…, **호출 인자)`는 `run`의 호출 함수. `root`는
    작업 폴더(시트 폴더 줄과 안 본 장면 비교). 안 본 장면 다시 부르기는 `followup_schema`로 부른다."""
    composed, _ = ask(build_prompt(plan, without_sheets(cands), words, manifest, memo, threshold, settings, requests,
                                   parents, edited, compose=True), schema=compose_schema())
    dialogue = [c for c in composed.get("captions") or [] if c.get("kind") == "dialogue"]
    part, fix = screen_schema(), followup_schema()

    def one(day_items: tuple[str, list[dict[str, Any]]]) -> tuple[dict[str, Any], dict[str, Any] | None, list[str]]:
        day, items = day_items
        clips = {o["clip"] for o in items}
        dcands = day_candidates(cands, items)
        dwords = transcript(dcands, utterances)
        dedited = [x for x in edited if x.get("clip") in clips]
        prompt = build_screen_prompt(day, items, dcands, dwords, [c for c in dialogue if c.get("clip") in clips],
                                     utterances, spans, memo, threshold, settings, parents, dedited,
                                     sheet_dir=root)
        return screen_day(
            items, dcands, lambda: ask(prompt, role=SCREEN_ROLE, parallel=True, schema=part),
            lambda rows: ask(build_unseen_prompt(rows, dcands, dwords, memo, settings, dedited, parents,
                                                 task=UNSEEN_SCREEN_TASK, sheet_dir=root),
                             role=SCREEN_ROLE, parallel=True, schema=fix), root)

    days = split_days(composed.get("order") or [], manifest)
    done = {day: res for (day, _), res in agents.run_parallel(one, days, PARALLEL_CALLS)}
    results = [done[day] for day, _ in days]
    output = merge_split(composed, [r[0] for r in results])
    return output, sum_sheet_checks(r[1] for r in results), [n for r in results for n in r[2]]


def run(
    input_dir: str | os.PathLike[str],
    *,
    settings: dict[str, Any] | None = None,
    call: Caller | None = None,
    align: Any = None,
    **call_kwargs: Any,
) -> dict[str, Any]:
    """story 단계를 실행하고 `story.json` 내용을 돌려준다.

    대사 자막은 원본 말소리 시작에 맞춘다(`speech_align`). `align=False`면 하지 않고, 함수를 주면 그 함수로
    clip 경로 → 말소리 구간을 구한다(테스트용).
    """
    ws = Workspace(input_dir)
    manifest = load_json_file(ws.manifest, "manifest.json", "ingest")
    scenes = load_json_file(ws.scenes, "scenes.json", "preview")
    plan = load_json_file(ws.plan, "plan.json", "plan")
    if settings is None:
        settings = load_settings()
    captions_mode(settings)  # 틀린 값이면 작가를 부르기 전에 멈춘다
    call = call or agents.run

    utterances = load_utterances(ws, manifest)
    span_notes: list[str] = []
    spans = speech_align.spans_by_clip(ws, utterances, span_notes)  # 말소리 구간(자막 판정의 단일 출처)
    threshold = dialogue_ratio(settings)
    requests, bad = edit_requests.read_requests(input_dir, manifest)
    must = must_ranges(plan) + edit_requests.must_items(requests)
    exclude = edit_requests.exclude_ranges(requests)
    cands = candidates(scenes, utterances, spans, threshold, ws, must)
    if exclude:
        cands = edit_requests.cut_ranges(cands, exclude, MIN_ORDER_S, "작가 후보")
    memo = read_memo(input_dir)
    parents = faces.parents_with_photos()  # 부모 호칭 규칙을 받는 부모(기준 사진이 없으면 규칙도 없다)
    words = transcript(cands, utterances)
    dialogue = captions_mode(settings) != CAPTIONS_POINT  # 자막 방식 point면 고친 대사 자막도 잇지 않는다
    edited = caption_cmd.writer_facts(ws, dialogue=dialogue)
    parallel_kwargs = agents.wait_once(call_kwargs)  # 동시 호출은 한도 기다림 알림을 하나씩만 낸다

    def ask(text: str, role: str = ROLE, parallel: bool = False,
            **extra: Any) -> tuple[Mapping[str, Any], set[str] | None]:
        """작가를 부르고 (답, 연 파일)을 돌려준다. 연 파일을 모르거나 알려 주지 않는 호출 함수면 None."""
        opened: list[set[str] | None] = []
        kwargs = parallel_kwargs if parallel else call_kwargs
        answer = call(role, text, add_dirs=[ws.root], settings=settings, on_reads=opened.append, **extra, **kwargs)
        return answer, opened[-1] if opened else None

    root = str(ws.root.resolve())  # 시트 폴더(후보 `sheet`의 기준)
    fix = followup_schema()  # 후속 호출은 고칠 칸만 받는다
    if writer_split(settings):
        output, sheet_check, unseen_notes = write_split(ask, plan, cands, words, manifest, utterances, spans, memo,
                                                        threshold, settings, requests, parents, edited, root)
    else:
        output, seen = ask(build_prompt(plan, cands, words, manifest, memo, threshold, settings, requests, parents,
                                        edited, sheet_dir=root))
        output, sheet_check, unseen_notes = look_again(
            output, cands, seen,
            lambda rows: ask(build_unseen_prompt(rows, cands, words, memo, settings, edited, parents, sheet_dir=root),
                             schema=fix), root)
    story = settle_parents(
        output,
        lambda out: finalize(out, manifest, utterances, spans, threshold, memo, settings, must, exclude,
                             bath_windows(scenes), scenes),
        lambda clip, start, end: item_parents(scenes, clip, start, end),
        lambda found: call(ROLE, build_parent_fix_prompt(found, cands, parents, memo, settings, root),
                           add_dirs=[ws.root], settings=settings, schema=fix, **call_kwargs),
        parents, {(e["clip"], e["고친 글"]) for e in edited if "고친 글" in e})
    if sheet_check:
        story["sheet_check"] = sheet_check
    share_tol = float((settings.get("edit") or {}).get("day_share_tolerance", DAY_SHARE_TOLERANCE))
    story["warnings"] = (span_notes + unseen_notes + edit_requests.bad_warnings(bad) + story["warnings"]
                         + missed_high_warnings(scenes, story["order"])
                         + day_share_warnings(story["order"], manifest, plan.get("per_day_s"), share_tol))
    if align is not False:  # 빈 앞뒤 자르기 기록(finalize) 뒤에 자막 시각 맞춤 기록을 잇는다
        story["align_notes"] = list(story.get("align_notes") or []) + align_story(ws, manifest, story, settings,
                                                                                   align or None)
    caption_cmd.carry(ws, story, dialogue=dialogue)  # 사용자가 직접 고친 자막은 작가가 다시 써도 이어진다
    if align is not False:
        mark_doubtful(story, utterances)  # 옮긴 시각으로 맞춘 발화를 다시 본다
    drop_who_marks(story)
    if not story["order"]:
        raise StageError("작가 답에 쓸 수 있는 순서 항목이 없습니다")
    write_json(ws.story, story)
    return story
