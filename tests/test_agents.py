"""역할별 답 스키마가 올바르고 예시 답이 통과한다."""

from __future__ import annotations

import json
from pathlib import Path

import jsonschema

from jianepd import agents, claude

FIXTURES = Path(__file__).resolve().parent / "fixtures"
SAMPLES = FIXTURES / "agent_samples"


def sample(role: str) -> dict:
    return json.loads((SAMPLES / f"{role}.json").read_text(encoding="utf-8"))


def errors(role: str, data) -> list[str]:
    return claude.schema_errors(data, agents.load_schema(role))


def test_schema_valid_and_sample_passes():
    for role in agents.ROLES:
        schema = agents.load_schema(role)
        jsonschema.validators.validator_for(schema).check_schema(schema)
        assert schema["type"] == "object"
        assert errors(role, sample(role)) == []
