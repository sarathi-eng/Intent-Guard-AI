from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Node:
    id: str
    type: str
    label: str


@dataclass(frozen=True)
class Edge:
    from_id: str
    to_id: str
    type: str


class JsonGraph:
    def __init__(self, payload: dict[str, Any]):
        self.nodes: dict[str, Node] = {
            n["id"]: Node(id=n["id"], type=n["type"], label=n.get("label", n["id"]))
            for n in payload.get("nodes", [])
        }
        self.edges: list[Edge] = [
            Edge(from_id=e["from"], to_id=e["to"], type=e["type"]) for e in payload.get("edges", [])
        ]
        self.adj: dict[str, list[Edge]] = {}
        for edge in self.edges:
            self.adj.setdefault(edge.from_id, []).append(edge)
            # Treat graph as undirected for traversal convenience.
            self.adj.setdefault(edge.to_id, []).append(Edge(from_id=edge.to_id, to_id=edge.from_id, type=edge.type))

    def get_node(self, node_id: str) -> Node | None:
        return self.nodes.get(node_id)

    def shortest_path(self, start: str, goal: str) -> list[str]:
        if start == goal:
            return [start]
        if start not in self.nodes or goal not in self.nodes:
            return []

        queue: deque[str] = deque([start])
        parent: dict[str, str | None] = {start: None}

        while queue:
            cur = queue.popleft()
            for edge in self.adj.get(cur, []):
                nxt = edge.to_id
                if nxt in parent:
                    continue
                parent[nxt] = cur
                if nxt == goal:
                    queue.clear()
                    break
                queue.append(nxt)

        if goal not in parent:
            return []

        path: list[str] = []
        cur: str | None = goal
        while cur is not None:
            path.append(cur)
            cur = parent[cur]
        path.reverse()
        return path

    def neighbors(self, node_id: str) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for edge in self.adj.get(node_id, []):
            node = self.get_node(edge.to_id)
            if not node:
                continue
            out.append(
                {
                    "edge": {"type": edge.type, "from": edge.from_id, "to": edge.to_id},
                    "node": {"id": node.id, "type": node.type, "label": node.label},
                }
            )
        return out
