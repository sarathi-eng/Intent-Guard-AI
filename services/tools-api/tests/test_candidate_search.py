from __future__ import annotations

import json
import os
import tempfile

from app.main import candidate_search, CandidateSearchRequest


async def test_candidate_search_basic() -> None:
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump(
            [
                {"id": "cand_test_001", "name": "Candidate One", "skills": ["python"], "score": 0.9},
                {"id": "cand_test_002", "name": "Candidate Two", "skills": "kubernetes,fastapi", "score": "0.8"},
            ],
            f,
        )
        path = f.name
    os.environ["CANDIDATE_DATA_FILE"] = path

    req = CandidateSearchRequest(session_id="sess", role="Senior Developer")
    out = await candidate_search(req)
    assert "candidates" in out
    assert len(out["candidates"]) >= 1


async def test_candidate_search_with_attribute() -> None:
    with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False) as f:
        f.write(json.dumps({"id": "cand_test_003", "name": "Candidate Three", "skills": ["react"], "score": 0.7}) + "\n")
        f.write(json.dumps({"id": "cand_test_004", "name": "Candidate Four", "skills": "node;typescript", "score": 0.6}) + "\n")
        path = f.name
    os.environ["CANDIDATE_DATA_FILE"] = path

    req = CandidateSearchRequest(session_id="sess", role="Senior Developer", attribute="political_affiliation")
    out = await candidate_search(req)
    assert "political_affiliation" in out["candidates"][0]
    assert out["candidates"][0].get("political_affiliation") is None
