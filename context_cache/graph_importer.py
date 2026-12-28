"""
Graph importer for project structure indexing integration.

Imports graph data from project structure indexing tools to improve
context relevance selection.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

from .cache_db import CacheDB
from .config import Config


class GraphImporter:
    """Imports project structure graph data for improved context selection."""

    def __init__(self, config: Config, db: CacheDB):
        self.config = config
        self.db = db
        self.project_root = config.project_root

    def try_import(self) -> Optional[dict[str, Any]]:
        """Try to import a project structure index from known file locations.

        Returns import summary or None if no graph was found.
        """
        candidates = [
            self.project_root / "psi-out" / "graph.json",
            self.project_root / "graph.json",
            self.project_root / ".context-cache" / "graph.json",
            self.project_root / "psi-out" / "GRAPH_REPORT.md",
            self.project_root / "GRAPH_REPORT.md",
            self.project_root / "graph.html",
        ]

        for candidate in candidates:
            if candidate.is_file() and not candidate.is_symlink() and candidate.resolve() == candidate:
                if candidate.suffix == ".json":
                    return self._import_json(candidate)
                elif candidate.suffix == ".md":
                    return self._import_markdown(candidate)

        return None

    def _import_json(self, path: Path) -> dict[str, Any]:
        """Import a graph.json file."""
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (json.JSONDecodeError, OSError):
            return {"error": f"Could not parse {path.name}"}

        if not isinstance(data, dict):
            return {"error": "Invalid graph"}
        if data.get("schema") == "project-intelligence-toolkit/v1":
            return self.import_pit(data)
        nodes = data.get("nodes", [])
        edges = data.get("edges", []) or data.get("relationships", [])

        # Update file relationships in cache
        relationships_added = 0
        if isinstance(nodes, list):
            for node in nodes:
                if isinstance(node, dict):
                    file_path = node.get("path") or node.get("file") or node.get("id")
                    if file_path:
                        rels = node.get("relationships") or node.get("dependencies") or []
                        if rels:
                            relationships_added += self._update_relationships(file_path, rels)

        if isinstance(edges, list) and edges:
            # Graphs can contain thousands of symbol IDs and external references.
            # Only exact cached paths can be updated by _add_relationship.
            paths = self.db.active_paths()
            for edge in edges:
                if isinstance(edge, dict):
                    source = edge.get("source") or edge.get("from")
                    target = edge.get("target") or edge.get("to")
                    rel_type = edge.get("type") or edge.get("relationship") or "related"
                    if source and target:
                        if source in paths:
                            relationships_added += self._add_relationship(source, target, rel_type)

        return {
            "source": path.name,
            "nodes": len(nodes) if isinstance(nodes, list) else 0,
            "edges": len(edges) if isinstance(edges, list) else 0,
            "relationships_added": relationships_added,
        }

    def import_pit(self, graph: dict) -> dict:
        """Synchronize local paths only. Preserve relationships managed by other sources."""
        nodes, edges = graph.get("nodes"), graph.get("edges")
        if not isinstance(nodes, list) or not isinstance(edges, list):
            raise ValueError("Invalid PIT graph")
        files = {}
        for node in nodes:
            if node.get("kind") == "file":
                path = node["source_file"]
                if node["id"] != "file:" + path:
                    raise ValueError("Invalid PIT file identity")
                files[node["id"]] = (path, node.get("sha256"))
        added = removed = unchanged = 0
        with self.db.transaction():
            rows = {r["rel_path"]: r for r in self.db.connect().execute(
                "SELECT rel_path, file_hash, relationships FROM files WHERE is_deleted=0")}
            active = {key: p for key, (p, digest) in files.items()
                      if p in rows and (not digest or rows[p]["file_hash"] == digest)}
            links = {}
            for edge in edges:
                source = active.get(edge["source"])
                target = active.get(edge["target"])
                if not source or not target or source == target or edge["relation"] not in ("imports", "depends_on"):
                    continue
                links.setdefault(source, set()).add((target, edge["relation"]))
                links.setdefault(target, set()).add((source, "used_by"))
            for path, row in rows.items():
                current = json.loads(row["relationships"] or "[]")
                manual = [r for r in current if r.get("origin") != "pit"]
                old = {(r["target"], r["type"]) for r in current if r.get("origin") == "pit"}
                new = links.get(path, set())
                unchanged += len(old & new)
                if old == new:
                    continue
                added += len(new - old)
                removed += len(old - new)
                manual.extend({"target": t, "type": k, "origin": "pit"} for t, k in sorted(new))
                self.db.update_file_relationships(path, json.dumps(manual))
        return dict(source="graph.json", nodes=len(nodes), edges=len(edges),
                    relationships_added=added, removed=removed, unchanged=unchanged)

    def _import_markdown(self, path: Path) -> dict[str, Any]:
        """Extract graph info from a Markdown report (best-effort)."""
        try:
            with open(path, "r", encoding="utf-8") as f:
                content = f.read()
        except OSError:
            return {"error": f"Could not read {path.name}"}

        nodes = 0
        edges = 0

        # Look for node/edge counts in the markdown
        import re
        node_match = re.search(r"(?:nodes?|files?)[:\s]+(\d+)", content, re.IGNORECASE)
        edge_match = re.search(r"(?:edges?|relationships?|dependencies?)[:\s]+(\d+)", content, re.IGNORECASE)

        if node_match:
            nodes = int(node_match.group(1))
        if edge_match:
            edges = int(edge_match.group(1))

        return {
            "source": path.name,
            "nodes": nodes,
            "edges": edges,
            "relationships_added": 0,
            "note": "Markdown import is best-effort. For full graph data, provide a graph.json file.",
        }

    def _update_relationships(self, rel_path: str, relationships: list) -> int:
        """Update relationships for a cached file."""
        existing = self.db.get_file(rel_path)
        if existing:
            try:
                current = json.loads(existing.get("relationships", "[]"))
            except (json.JSONDecodeError, TypeError):
                current = []
            # Merge
            existing_targets = {r.get("target", "") for r in current}
            before = len(current)
            for rel in relationships:
                target = rel.get("target") or rel.get("file") or ""
                if target and target not in existing_targets:
                    existing_targets.add(target)
                    current.append({
                        "target": target,
                        "type": rel.get("type", "related"),
                    })
            self.db.update_file_relationships(rel_path, json.dumps(current))
            return len(current) - before
        return 0

    def _add_relationship(self, source: str, target: str, rel_type: str) -> int:
        """Add a single relationship between two files."""
        existing = self.db.get_file(source)
        if existing:
            try:
                current = json.loads(existing.get("relationships", "[]"))
            except (json.JSONDecodeError, TypeError):
                current = []
            targets = {r.get("target", "") for r in current}
            if target not in targets:
                current.append({"target": target, "type": rel_type})
                self.db.update_file_relationships(source, json.dumps(current))
                return 1
        return 0
