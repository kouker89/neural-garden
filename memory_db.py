"""MemoryDB — unified database layer for AI Office 3.0 memory system.

Usage:
    from memory_db import MemoryDB
    db = MemoryDB("path/to/office.db")
    mem = db.create("test", "A test memory", "experience", "body text")
    db.link("test", "other-memory", "related")
    graph = db.graph()
"""

import sqlite3
import math
import hashlib
import re
import time as _time
from datetime import datetime
from collections import Counter


def _now():
    return datetime.now().isoformat()


# Brain region mapping
BRAIN_MAP = {
    "decision": ("prefrontal", "前额叶", "#60a5fa"),
    "troubleshooting": ("hippocampus", "海马体", "#f59e0b"),
    "reference": ("temporal", "颞叶", "#34d399"),
    "experience": ("cerebellum", "小脑", "#a78bfa"),
}
AMYGDALA_KW = ["老板", "扣分", "critical", "严重", "禁止", "必须", "核心", "框架", "根因", "init", "启动", "安全"]


class MemoryDB:
    def __init__(self, db_path):
        self.db_path = db_path

    def _connect(self):
        db = sqlite3.connect(self.db_path)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA journal_mode=WAL")
        return db

    # ── Helpers ──

    def _classify_region(self, mem_type):
        return BRAIN_MAP.get(mem_type, ("temporal", "颞叶", "#34d399"))

    def _amygdala_score(self, text):
        return sum(1 for kw in AMYGDALA_KW if kw.lower() in text.lower())

    def _tokenize(self, text):
        tokens = []
        clean = re.sub(r'[a-zA-Z0-9]+', ' ', text)
        for i in range(len(clean) - 1):
            bigram = clean[i:i+2].strip()
            if re.search(r'[一-鿿]{2}', bigram):
                tokens.append(bigram)
        for w in re.findall(r'[a-zA-Z]{3,}', text.lower()):
            tokens.append(w)
        return tokens

    # ── CRUD ──

    def create(self, name, description="", mem_type="experience", body="", auto_link=True):
        """Create a new memory. Returns (ok, memory_dict_or_error)."""
        name = name.strip()
        if not name:
            return False, "name required"
        region, rlabel, rcolor = self._classify_region(mem_type)
        amy = self._amygdala_score(f"{name} {description} {body}")
        now = _now()
        db = self._connect()
        try:
            db.execute(
                "INSERT INTO memories (id,name,description,type,region,region_label,region_color,body,amygdala,links_count,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,0,?,?)",
                (name, name, description, mem_type, region, rlabel, rcolor, body, amy, now, now))
            db.commit()
            memory = dict(db.execute("SELECT * FROM memories WHERE id=?", (name,)).fetchone())
            linked = 0
            if auto_link:
                linked = self._auto_link_one(name, db)
                db.commit()
            return True, {"memory": memory, "auto_linked": linked}
        except sqlite3.IntegrityError:
            return False, f"Memory '{name}' already exists"
        finally:
            db.close()

    def get(self, mid):
        """Get a memory by id."""
        db = self._connect()
        try:
            r = db.execute("SELECT * FROM memories WHERE id=?", (mid,)).fetchone()
            if not r:
                return None
            m = dict(r)
            m["links"] = [dict(l) for l in db.execute(
                "SELECT * FROM memory_links WHERE source_id=? OR target_id=?", (mid, mid)).fetchall()]
            return m
        finally:
            db.close()

    def update(self, mid, fields):
        """Update memory fields. Returns (ok, updated_memory_or_error)."""
        db = self._connect()
        try:
            mem = db.execute("SELECT * FROM memories WHERE id=?", (mid,)).fetchone()
            if not mem:
                return False, "not found"
            for f in ("description", "type", "body"):
                if f in fields:
                    db.execute(f"UPDATE memories SET {f}=?, updated_at=? WHERE id=?", (fields[f], _now(), mid))
            if "type" in fields:
                region, rlabel, rcolor = self._classify_region(fields["type"])
                db.execute("UPDATE memories SET region=?, region_label=?, region_color=? WHERE id=?", (region, rlabel, rcolor, mid))
            if "body" in fields:
                amy = self._amygdala_score(fields["body"])
                db.execute("UPDATE memories SET amygdala=? WHERE id=?", (amy, mid))
            db.commit()
            return True, dict(db.execute("SELECT * FROM memories WHERE id=?", (mid,)).fetchone())
        finally:
            db.close()

    def delete(self, mid):
        """Delete a memory and its links."""
        db = self._connect()
        try:
            db.execute("DELETE FROM memory_links WHERE source_id=? OR target_id=?", (mid, mid))
            db.execute("DELETE FROM memories WHERE id=?", (mid,))
            db.execute("UPDATE memories SET links_count=(SELECT COUNT(*) FROM memory_links WHERE source_id=memories.id)")
            db.commit()
            return True
        finally:
            db.close()

    def list_all(self):
        """List all memories."""
        db = self._connect()
        try:
            return [dict(r) for r in db.execute("SELECT * FROM memories ORDER BY created_at").fetchall()]
        finally:
            db.close()

    def search(self, query):
        """Search memories by keyword."""
        tokens = query.lower().split()
        db = self._connect()
        try:
            results = []
            for r in db.execute("SELECT * FROM memories").fetchall():
                m = dict(r)
                score = 0
                txt = (m["name"] + " " + m["description"] + " " + m["body"]).lower()
                for t in tokens:
                    if t in m["name"].lower(): score += 3
                    elif t in m["description"].lower(): score += 2
                    elif t in txt: score += 1
                if score > 0:
                    results.append((score, m))
            results.sort(key=lambda x: -x[0])
            return [{"name": r[1]["name"], "description": r[1]["description"], "type": r[1]["type"], "score": r[0]} for r in results]
        finally:
            db.close()

    def match_task(self, text, limit=5):
        """Match task text against memories. Returns top-N scored results.
        Reuses the same keyword-scoring logic as search(), limited to top N.
        """
        tokens = text.lower().split()
        if not tokens:
            return []
        db = self._connect()
        try:
            results = []
            for r in db.execute("SELECT * FROM memories").fetchall():
                m = dict(r)
                score = 0
                txt = (m["name"] + " " + m["description"] + " " + m["body"]).lower()
                for t in tokens:
                    if t in m["name"].lower():
                        score += 3
                    elif t in m["description"].lower():
                        score += 2
                    elif t in txt:
                        score += 1
                if score > 0:
                    results.append((score, m))
            results.sort(key=lambda x: -x[0])
            return [{"name": r[1]["name"], "description": r[1]["description"],
                     "type": r[1]["type"], "score": r[0]}
                    for r in results[:limit]]
        finally:
            db.close()

    def count(self):
        """Return total memory count."""
        db = self._connect()
        try:
            return db.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
        finally:
            db.close()

    # ── Links ──

    def link(self, source_id, target_id, relation_type="related", weight=1.0):
        """Create a link between two memories."""
        db = self._connect()
        try:
            if not db.execute("SELECT id FROM memories WHERE id=?", (source_id,)).fetchone():
                return False, f"source '{source_id}' not found"
            if not db.execute("SELECT id FROM memories WHERE id=?", (target_id,)).fetchone():
                return False, f"target '{target_id}' not found"
            lid = f"link-{source_id}-{target_id}"
            db.execute(
                "INSERT INTO memory_links (id,source_id,target_id,relation_type,weight,created_at) VALUES (?,?,?,?,?,?)",
                (lid, source_id, target_id, relation_type, weight, _now()))
            db.execute("UPDATE memories SET links_count=(SELECT COUNT(*) FROM memory_links WHERE source_id=?) WHERE id=?", (source_id, source_id))
            db.commit()
            return True, {"link_id": lid}
        except sqlite3.IntegrityError:
            return False, "link already exists"
        finally:
            db.close()

    def unlink(self, lid):
        """Remove a link."""
        db = self._connect()
        try:
            link = db.execute("SELECT * FROM memory_links WHERE id=?", (lid,)).fetchone()
            if not link:
                return False, "not found"
            src = link["source_id"]
            db.execute("DELETE FROM memory_links WHERE id=?", (lid,))
            db.execute("UPDATE memories SET links_count=(SELECT COUNT(*) FROM memory_links WHERE source_id=?) WHERE id=?", (src, src))
            db.commit()
            return True, None
        finally:
            db.close()

    def get_links(self, mid):
        """Get all links for a memory."""
        db = self._connect()
        try:
            return [dict(r) for r in db.execute(
                "SELECT * FROM memory_links WHERE source_id=? OR target_id=?", (mid, mid)).fetchall()]
        finally:
            db.close()

    # ── Graph / Stats ──

    def graph(self):
        """Return full graph data (nodes + edges)."""
        db = self._connect()
        try:
            nodes = []
            for r in db.execute("SELECT * FROM memories").fetchall():
                m = dict(r)
                nodes.append({
                    "id": m["id"], "label": m["description"] or m["name"],
                    "type": m["type"], "group": {"cerebellum": 1, "temporal": 2, "prefrontal": 3, "hippocampus": 4}.get(m["region"], 1),
                    "region": m["region"], "region_label": m["region_label"],
                    "region_color": m["region_color"], "amygdala": m["amygdala"],
                    "links_count": m["links_count"],
                })
            region_map = {n["id"]: n["region"] for n in nodes}
            edges = []
            for r in db.execute("SELECT * FROM memory_links").fetchall():
                l = dict(r)
                cross = region_map.get(l["source_id"]) != region_map.get(l["target_id"])
                edges.append({"source": l["source_id"], "target": l["target_id"], "cross": cross,
                              "type": l["relation_type"], "weight": l.get("weight", 0.5)})
            return {"ok": True, "nodes": nodes, "edges": edges}
        finally:
            db.close()

    def regions(self):
        """Brain region distribution."""
        db = self._connect()
        try:
            regions = {}
            for r in db.execute(
                "SELECT region, region_label, region_color, COUNT(*) as cnt, SUM(amygdala) as amy FROM memories GROUP BY region"
            ).fetchall():
                d = dict(r)
                mems = [dict(m) for m in db.execute(
                    "SELECT id, name, description, amygdala FROM memories WHERE region=?", (d["region"],)).fetchall()]
                regions[d["region"]] = {"id": d["region"], "label": d["region_label"],
                                        "color": d["region_color"], "count": d["cnt"],
                                        "amygdala_total": d["amy"], "memories": mems}
            cross = []
            for l in db.execute(
                "SELECT ml.source_id, ml.target_id, m1.region as sr, m2.region as tr FROM memory_links ml JOIN memories m1 ON ml.source_id=m1.id JOIN memories m2 ON ml.target_id=m2.id WHERE m1.region!=m2.region"
            ).fetchall():
                cross.append({"source": l["source_id"], "target": l["target_id"],
                              "from_region": l["sr"], "to_region": l["tr"]})
            return {"ok": True, "regions": list(regions.values()), "cross_region_edges": cross, "cross_count": len(cross)}
        finally:
            db.close()

    def stats(self):
        """Graph statistics."""
        db = self._connect()
        try:
            n = db.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
            e = db.execute("SELECT COUNT(*) FROM memory_links").fetchone()[0]
            if n == 0:
                return {"ok": False, "msg": "no memories"}
            max_e = n * (n - 1)
            density = round(e / max_e, 4) if max_e > 0 else 0
            deg = {}
            for r in db.execute("SELECT source_id, COUNT(*) as c FROM memory_links GROUP BY source_id").fetchall():
                deg[r["source_id"]] = r["c"]
            for r in db.execute("SELECT target_id, COUNT(*) as c FROM memory_links GROUP BY target_id").fetchall():
                deg[r["target_id"]] = deg.get(r["target_id"], 0) + r["c"]
            for r in db.execute("SELECT id FROM memories").fetchall():
                if r["id"] not in deg: deg[r["id"]] = 0
            top5 = sorted(deg.items(), key=lambda x: -x[1])[:5]
            avg_deg = round(e / n, 2) if n > 0 else 0
            rstats = {}
            for r in db.execute("SELECT region, region_label, COUNT(*) as nodes FROM memories GROUP BY region").fetchall():
                d = dict(r)
                ie = db.execute(
                    "SELECT COUNT(*) FROM memory_links ml JOIN memories m1 ON ml.source_id=m1.id JOIN memories m2 ON ml.target_id=m2.id WHERE m1.region=? AND m2.region=?",
                    (d["region"], d["region"])).fetchone()[0]
                xe = d["nodes"] * (n - d["nodes"]) if n > 0 else 0
                rstats[d["region"]] = {"label": d["region_label"], "nodes": d["nodes"], "internal_edges": ie}
            return {"ok": True, "nodes": n, "edges": e, "density": density, "avg_degree": avg_deg,
                    "region_stats": rstats, "top_central": [{"name": name, "degree": dg} for name, dg in top5]}
        finally:
            db.close()

    # ── Auto-link ──

    def _auto_link_one(self, mid, db):
        """Auto-link a single memory. Returns number of links created."""
        mem = db.execute("SELECT * FROM memories WHERE id=?", (mid,)).fetchone()
        if not mem:
            return 0
        src = dict(mem)
        all_mems = [dict(r) for r in db.execute("SELECT * FROM memories WHERE id!=?", (mid,)).fetchall()]
        if not all_mems:
            return 0
        all_docs = [self._tokenize(m["body"] + " " + m["description"]) for m in [src] + all_mems]
        idf = self._compute_idf(all_docs)
        src_vec = self._tfidf_vector(all_docs[0], idf)
        existing = set(r["target_id"] for r in db.execute("SELECT target_id FROM memory_links WHERE source_id=?", (mid,)).fetchall())
        candidates = []
        for i, tgt in enumerate(all_mems):
            if tgt["id"] in existing: continue
            sim = self._cosine(src_vec, self._tfidf_vector(all_docs[i + 1], idf))
            if sim >= 0.15:
                candidates.append((sim, tgt["id"]))
        candidates.sort(key=lambda x: -x[0])
        created = 0
        for sim, tid in candidates[:5]:
            lid = f"link-{mid}-{tid}"
            try:
                db.execute(
                    "INSERT OR IGNORE INTO memory_links (id,source_id,target_id,relation_type,weight,created_at) VALUES (?,?,?,?,?,?)",
                    (lid, mid, tid, "similar" if sim > 0.3 else "auto", round(sim, 3), _now()))
                created += 1
            except Exception:
                pass
        if created:
            db.execute("UPDATE memories SET links_count=(SELECT COUNT(*) FROM memory_links WHERE source_id=?) WHERE id=?", (mid, mid))
        return created

    def _compute_idf(self, docs):
        df = {}
        for doc in docs:
            for t in set(doc):
                df[t] = df.get(t, 0) + 1
        n = len(docs)
        return {t: math.log((n + 1) / (f + 1)) + 1 for t, f in df.items()}

    def _tfidf_vector(self, tokens, idf):
        tf = {}
        for t in tokens: tf[t] = tf.get(t, 0) + 1
        max_tf = max(tf.values()) if tf else 1
        return {t: (c / max_tf) * idf.get(t, 1.0) for t, c in tf.items()}

    def _cosine(self, v1, v2):
        all_keys = set(v1.keys()) | set(v2.keys())
        dot = sum(v1.get(k, 0) * v2.get(k, 0) for k in all_keys)
        mag1 = math.sqrt(sum(v * v for v in v1.values()))
        mag2 = math.sqrt(sum(v * v for v in v2.values()))
        if mag1 == 0 or mag2 == 0:
            return 0.0
        return dot / (mag1 * mag2)

    def auto_link_all(self, threshold=0.15):
        """Run auto-link on all memories."""
        db = self._connect()
        try:
            memories = [dict(r) for r in db.execute("SELECT * FROM memories").fetchall()]
            all_docs = [self._tokenize(m["body"] + " " + m["description"]) for m in memories]
            idf = self._compute_idf(all_docs)
            vectors = {memories[i]["id"]: self._tfidf_vector(all_docs[i], idf) for i in range(len(memories))}
            new_links = 0
            for src in memories:
                existing = set(r[0] for r in db.execute("SELECT target_id FROM memory_links WHERE source_id=?", (src["id"],)).fetchall())
                for tgt in memories:
                    if tgt["id"] == src["id"] or tgt["id"] in existing: continue
                    sim = self._cosine(vectors[src["id"]], vectors[tgt["id"]])
                    if sim >= threshold:
                        lid = f"link-{src['id']}-{tgt['id']}"
                        try:
                            db.execute("INSERT OR IGNORE INTO memory_links (id,source_id,target_id,relation_type,weight,created_at) VALUES (?,?,?,?,?,?)",
                                       (lid, src["id"], tgt["id"], "auto", round(sim, 3), _now()))
                            new_links += 1
                        except Exception: pass
            db.execute("UPDATE memories SET links_count=(SELECT COUNT(*) FROM memory_links WHERE source_id=memories.id)")
            db.commit()
            return new_links
        finally:
            db.close()

    def maintain(self):
        """Periodic maintenance: remove orphans, rebuild links."""
        db = self._connect()
        try:
            all_ids = {r[0] for r in db.execute("SELECT id FROM memories").fetchall()}
            linked = set()
            for r in db.execute("SELECT source_id, target_id FROM memory_links").fetchall():
                linked.add(r[0]); linked.add(r[1])
            orphans = all_ids - linked
            for oid in orphans:
                db.execute("DELETE FROM memory_links WHERE source_id=? OR target_id=?", (oid, oid))
                db.execute("DELETE FROM memories WHERE id=?", (oid,))
            orphan_count = len(orphans)
            db.commit()
            new_links = self.auto_link_all()
            return {"orphans_removed": orphan_count, "new_links": new_links}
        finally:
            db.close()

    # ── Import ──

    def import_from_db(self, db_path, min_length=10, limit=100, room_id="", bot_id=""):
        """Import chat messages from another SQLite office.db."""
        if not os.path.exists(db_path):
            return []
        import os
        chat_db = sqlite3.connect(db_path)
        chat_db.row_factory = sqlite3.Row
        query = "SELECT * FROM chat WHERE type='chat' AND text IS NOT NULL AND LENGTH(text)>=?"
        params = [min_length]
        if room_id: query += " AND room_id=?"; params.append(room_id)
        if bot_id: query += " AND bot_id!=?"; params.append(bot_id)
        query += " ORDER BY time DESC LIMIT ?"; params.append(limit)
        rows = chat_db.execute(query, params).fetchall()
        messages = [dict(r) for r in rows]
        chat_db.close()
        return messages

    def import_from_json(self, path):
        """Import messages from a JSON file (QQ Bridge format)."""
        import json, os
        if not os.path.exists(path):
            return []
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
        items = raw if isinstance(raw, list) else raw.get("messages", raw.get("chat", raw.get("data", [])))
        for item in items:
            if "content" in item and "text" not in item:
                item["text"] = item["content"]
            if "result" in item and "bot_id" in item:
                item["text"] = item.get("text", "") + "\n" + item["result"]
            if "bot_id" not in item:
                item["bot_id"] = "user"
            if "time" not in item:
                item["time"] = item.get("sent_time", _now())
            item["_source"] = path
        return items

    def export_backup(self, path=None):
        """Export all memories + links as JSON backup."""
        import json, os
        db = self._connect()
        try:
            data = {
                "memories": [dict(r) for r in db.execute("SELECT * FROM memories").fetchall()],
                "links": [dict(r) for r in db.execute("SELECT * FROM memory_links").fetchall()],
                "exported_at": _now(),
            }
            if path:
                os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
                with open(path, "w", encoding="utf-8") as f:
                    json.dump(data, f, ensure_ascii=False, indent=2)
            return data
        finally:
            db.close()

    def import_backup(self, data):
        """Import from a backup dict (must have 'memories' and 'links' keys)."""
        db = self._connect()
        try:
            count = 0
            for m in data.get("memories", []):
                try:
                    db.execute(
                        "INSERT OR IGNORE INTO memories (id,name,description,type,region,region_label,region_color,body,amygdala,links_count,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                        (m["id"], m["name"], m.get("description", ""), m.get("type", "experience"),
                         m.get("region", "temporal"), m.get("region_label", ""), m.get("region_color", ""),
                         m.get("body", ""), m.get("amygdala", 0), m.get("links_count", 0),
                         m.get("created_at", _now()), m.get("updated_at", _now())))
                    count += 1
                except Exception: pass
            for l in data.get("links", []):
                try:
                    db.execute(
                        "INSERT OR IGNORE INTO memory_links (id,source_id,target_id,relation_type,weight,created_at) VALUES (?,?,?,?,?,?)",
                        (l["id"], l["source_id"], l["target_id"], l.get("relation_type", "related"), l.get("weight", 1.0), l.get("created_at", _now())))
                except Exception: pass
            db.commit()
            return count
        finally:
            db.close()

    def filter_by_region(self, region_id):
        """Get memories filtered by brain region."""
        db = self._connect()
        try:
            return [dict(r) for r in db.execute("SELECT * FROM memories WHERE region=? ORDER BY created_at", (region_id,)).fetchall()]
        finally:
            db.close()
