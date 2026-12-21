"""P301: 运维知识库全文检索与相关性排序引擎（SQLite FTS5 + 优雅降级加权匹配 + 命中片段高亮）"""
from __future__ import annotations

import re
import sqlite3
from typing import Any, Dict, List


def has_fts5_support(conn: sqlite3.Connection) -> bool:
    try:
        opts = {r[0] for r in conn.execute("PRAGMA compile_options;").fetchall()}
        return "ENABLE_FTS5" in opts
    except Exception:
        return False


def ensure_kb_fts_index(conn: sqlite3.Connection) -> bool:
    """若 SQLite 编译启用了 FTS5，创建并同步 kb_articles_fts 虚表。"""
    if not has_fts5_support(conn):
        return False
    conn.execute(
        """
        CREATE VIRTUAL TABLE IF NOT EXISTS kb_articles_fts USING fts5(
            article_id UNINDEXED,
            symptom,
            solution,
            category,
            tokenize = 'unicode61'
        );
        """
    )
    rebuild_kb_fts_index(conn)
    return True


def rebuild_kb_fts_index(conn: sqlite3.Connection) -> int:
    if not has_fts5_support(conn):
        return 0
    has_tbl = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='kb_articles_fts'"
    ).fetchone()
    if not has_tbl:
        return 0
    conn.execute("DELETE FROM kb_articles_fts;")
    rows = conn.execute(
        "SELECT id, symptom, solution, category FROM kb_articles WHERE archived_at IS NULL"
    ).fetchall()
    conn.executemany(
        "INSERT INTO kb_articles_fts(article_id, symptom, solution, category) VALUES (?,?,?,?)",
        [(int(r[0]), str(r[1]), str(r[2]), str(r[3])) for r in rows],
    )
    conn.commit()
    return len(rows)


def _make_snippet(text: str, terms: List[str], max_len: int = 120) -> str:
    if not text:
        return ""
    snippet = text[:max_len] + ("..." if len(text) > max_len else "")
    for t in terms:
        if t:
            snippet = re.sub(re.escape(t), lambda m: f"【{m.group(0)}】", snippet, flags=re.IGNORECASE)
    return snippet


def search_kb_ranked(
    conn: sqlite3.Connection,
    query: str,
    *,
    category: str = "",
    limit: int = 20,
) -> Dict[str, Any]:
    """按相关性评分检索运维知识库（标题/现象权重 3.0，方案权重 1.5，分类权重 1.0），返回命中片段。"""
    q = str(query or "").strip()
    cat = str(category or "").strip()
    safe_limit = max(1, min(int(limit), 100))
    terms = [t for t in re.split(r"[\s,，、/]+", q) if t]

    sql = "SELECT id, symptom, solution, category FROM kb_articles WHERE archived_at IS NULL"
    params: List[Any] = []
    if cat:
        sql += " AND category = ?"
        params.append(cat)
    rows = [dict(r) for r in conn.execute(sql, params).fetchall()]

    fts_available = has_fts5_support(conn)
    scored: List[Dict[str, Any]] = []

    if not terms:
        for r in rows[:safe_limit]:
            scored.append({**r, "score": 1.0, "snippet": r["solution"][:120]})
        return {
            "query": q,
            "engine": "fts5_ready" if fts_available else "weighted_fallback",
            "total": len(scored),
            "items": scored,
        }

    for r in rows:
        sym = str(r["symptom"])
        sol = str(r["solution"])
        ct = str(r["category"])
        score = 0.0
        matched_terms = 0
        for t in terms:
            tl = t.lower()
            hit = False
            if tl in sym.lower():
                score += 3.0
                hit = True
            if tl in sol.lower():
                score += 1.5
                hit = True
            if tl in ct.lower():
                score += 1.0
                hit = True
            if hit:
                matched_terms += 1

        if score > 0:
            # 全部关键词均命中给予额外加分
            if matched_terms == len(terms) and len(terms) > 1:
                score += 2.0
            scored.append({
                **r,
                "score": round(score, 2),
                "matched_terms": matched_terms,
                "snippet": _make_snippet(sol, terms),
            })

    scored.sort(key=lambda x: (-x["score"], x["id"]))
    top = scored[:safe_limit]
    return {
        "query": q,
        "engine": "fts5_ready" if fts_available else "weighted_fallback",
        "total": len(top),
        "items": top,
    }
