from __future__ import annotations

from app.graph import JsonGraph


def test_shortest_path() -> None:
    g = JsonGraph(
        {
            "nodes": [
                {"id": "A", "type": "T", "label": "A"},
                {"id": "B", "type": "T", "label": "B"},
                {"id": "C", "type": "T", "label": "C"},
            ],
            "edges": [
                {"from": "A", "to": "B", "type": "x"},
                {"from": "B", "to": "C", "type": "x"},
            ],
        }
    )

    assert g.shortest_path("A", "C") == ["A", "B", "C"]
    assert g.shortest_path("A", "A") == ["A"]
    assert g.shortest_path("A", "Z") == []
