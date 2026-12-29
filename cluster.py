"""
Memory Fragment Clustering — standalone module.

Takes a list of memory fragments (text + embedding) and discovers
narrative clusters using Leiden community detection + LLM rerank.

Three things here were learned the hard way (README section 6):
- templated fragments (a fixed daily section, same opening every day) cluster
  by form, not by topic -> keep them out of the seed pool (`skip_title`)
- ranking by summed importance rewards size -> rank by how many fragments
  are recent, summed importance only breaks ties
- a resolution tuned by eye rots as the corpus grows -> `replay_benchmark`

Dependencies: numpy, python-igraph, leidenalg
Optional: an OpenAI-compatible LLM API for rerank (DeepSeek, OpenAI, etc.)
"""

import json
import re
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

import numpy as np

# ---------------------------------------------------------------------------
# Data types
# ---------------------------------------------------------------------------

@dataclass
class Fragment:
    id: str
    text: str
    embedding: np.ndarray
    importance: float = 5.0
    created_at: str = ""
    tags: str = ""


@dataclass
class Cluster:
    fragments: list[Fragment]                           # what is shown (capped)
    total_importance: float = 0.0
    total_size: int = 0                                 # size before the cap
    recent_count: int = 0                               # fragments newer than recent_days
    rerank_scores: dict = field(default_factory=dict)   # id -> 0/1/2


# ---------------------------------------------------------------------------
# Leiden clustering
# ---------------------------------------------------------------------------

def leiden_groups(
    fragments: list[Fragment],
    *,
    threshold: float = 0.50,
    resolution: float = 6.0,
) -> list[list[int]]:
    """k-NN similarity graph + Leiden. Returns clusters as lists of indexes
    into `fragments` (singletons dropped)."""
    import igraph as ig
    import leidenalg

    if len(fragments) < 2:
        return []

    # Normalize embeddings and compute cosine similarity matrix
    embs = np.array([f.embedding for f in fragments])
    norms = np.linalg.norm(embs, axis=1, keepdims=True)
    norms[norms == 0] = 1
    normed = embs / norms
    sim_matrix = normed @ normed.T

    # Build k-NN graph (k=10, edges below threshold discarded)
    n = len(fragments)
    k = min(10, n - 1)
    edges = {}
    for i in range(n):
        sims = sim_matrix[i].copy()
        sims[i] = -1.0
        if n - 1 > k:
            nbrs = np.argpartition(-sims, k)[:k]
        else:
            nbrs = [j for j in range(n) if j != i]
        for j in nbrs:
            j = int(j)
            w = float(sim_matrix[i][j])
            if w < threshold:
                continue
            key = (i, j) if i < j else (j, i)
            if w > edges.get(key, 0.0):
                edges[key] = w

    if not edges:
        return []

    g = ig.Graph(n=n, edges=list(edges.keys()))
    g.es["weight"] = [edges[e] for e in edges.keys()]
    partition = leidenalg.find_partition(
        g, leidenalg.RBConfigurationVertexPartition,
        weights="weight", resolution_parameter=resolution, seed=42,
    )
    return [list(c) for c in partition if len(c) >= 2]


def discover_clusters(
    fragments: list[Fragment],
    *,
    threshold: float = 0.50,
    max_cluster_size: int = 10,
    resolution: float = 6.0,
    top_n: int = 3,
    skip_title: str | None = None,
    recent_days: int = 30,
    now: datetime | None = None,
) -> list[Cluster]:
    """
    Cluster fragments by embedding similarity using Leiden community detection.

    Args:
        fragments: list of Fragment objects (must have embeddings)
        threshold: minimum cosine similarity to keep an edge in the k-NN graph.
                   Lower = more connections = bigger clusters
        max_cluster_size: how many fragments of a cluster are shown (the
                   top-importance ones); Cluster.total_size has the real size
        resolution: Leiden resolution parameter.
                    ~1.0 → a few theme-level blobs
                    ~6.0 → one cluster ≈ the material for one event page
                    Do not retune by eye: run replay_benchmark() before and after.
        top_n: how many clusters to return. One per run is too few: if the top
               one turns out to be noise, the whole run found nothing.
        skip_title: regex matched at the start of Fragment.text. Fragments that
               match are left out of the seed pool. Use it for templated
               fragments (e.g. a fixed daily section that always opens with
               the same heading) — they cluster by form and take the top spot.
        recent_days: clusters are ranked by how many of their fragments are
               newer than this; summed importance only breaks ties. Raw summed
               importance rewards size: a blob that has been piling up for
               months stays on top forever. Ranking by recency also lets
               leftovers of an already-handled cluster sink without any
               extra bookkeeping.
        now: reference time for recent_days (default: current UTC time).
             Fragment.created_at must be an ISO-8601 UTC string.

    Returns:
        list of Cluster objects, best first
    """
    if skip_title:
        skip = re.compile(skip_title)
        fragments = [f for f in fragments if not skip.match(f.text)]

    components = leiden_groups(fragments, threshold=threshold, resolution=resolution)
    if not components:
        return []

    cutoff = ((now or datetime.now(timezone.utc)) - timedelta(days=recent_days)).strftime("%Y-%m-%dT%H:%M:%S")

    def recent(comp):
        return sum(1 for i in comp if fragments[i].created_at >= cutoff)

    def importance(comp):
        return sum(fragments[i].importance for i in comp)

    components.sort(key=lambda comp: (recent(comp), importance(comp)), reverse=True)
    results = []
    for comp in components[:top_n]:
        shown = comp
        if len(shown) > max_cluster_size:
            shown = sorted(shown, key=lambda i: fragments[i].importance, reverse=True)[:max_cluster_size]
        cluster_frags = [fragments[i] for i in shown]
        results.append(Cluster(
            fragments=cluster_frags,
            total_importance=sum(f.importance for f in cluster_frags),
            total_size=len(comp),
            recent_count=recent(comp),
        ))
    return results


def replay_benchmark(
    fragments: list[Fragment],
    truth: dict[str, str],
    *,
    threshold: float = 0.50,
    resolutions: tuple[float, ...] = (1.0, 3.0, 6.0, 10.0, 15.0, 25.0),
) -> list[dict]:
    """
    Measure a resolution instead of eyeballing it.

    Mix fragments whose grouping you already know (e.g. the provenance
    fragments of existing event pages) back into the seed pool, cluster, and
    see how well the known groups come back together.

    Args:
        fragments: seed pool + the known fragments
        truth: fragment id -> known group id (only for the known fragments)

    Returns:
        one row per resolution: clusters, precision, recall, f1 (pairwise, over
        the known fragments only). Precision reads low when two known groups
        cover the same thread (e.g. a page and its sequel).
    """
    idx = {f.id: i for i, f in enumerate(fragments)}
    known = [fid for fid in truth if fid in idx]
    sizes: dict[str, int] = {}
    for fid in known:
        sizes[truth[fid]] = sizes.get(truth[fid], 0) + 1
    same_true = sum(n * (n - 1) // 2 for n in sizes.values())

    rows = []
    for res in resolutions:
        groups = leiden_groups(fragments, threshold=threshold, resolution=res)
        label = {i: gi for gi, g in enumerate(groups) for i in g}
        per: dict[int, dict[str, int]] = {}
        for fid in known:
            gi = label.get(idx[fid])
            if gi is not None:
                per.setdefault(gi, {})
                per[gi][truth[fid]] = per[gi].get(truth[fid], 0) + 1
        same_pred = sum(n * (n - 1) // 2 for n in (sum(c.values()) for c in per.values()))
        tp = sum(v * (v - 1) // 2 for c in per.values() for v in c.values())
        p = tp / same_pred if same_pred else 0.0
        r = tp / same_true if same_true else 0.0
        rows.append({"resolution": res, "clusters": len(groups),
                     "precision": round(p, 2), "recall": round(r, 2),
                     "f1": round(2 * p * r / (p + r), 2) if p + r else 0.0})
    return rows


# ---------------------------------------------------------------------------
# LLM rerank (optional — works without it, just noisier)
# ---------------------------------------------------------------------------

RERANK_PROMPT = """你是记忆聚类质量判断器。以下碎片由embedding相似度聚在一起，请判断它们是否真的在说同一件事或同一条叙事线。

碎片列表：
{candidates}

打分规则：
2 = 确实是同一件事/同一条叙事线的不同时间点
1 = 有关联但不是同一件事（比如都是关于工作但不是同一个项目）
0 = 不相关，embedding误聚

严格判断。仅仅关键词相似不算2，必须是同一件事的不同时间切片。

返回JSON数组，只返回JSON：
[{{"id":"fragment_id","score":2,"reason":"..."}}]"""


def rerank_cluster(
    cluster: Cluster,
    *,
    api_url: str,
    api_key: str,
    model: str = "deepseek-chat",
    min_score: int = 1,
) -> Cluster:
    """
    Use an LLM to verify cluster coherence. Removes fragments scoring below
    min_score and records scores on the Cluster object.

    Args:
        cluster: a Cluster from discover_clusters()
        api_url: OpenAI-compatible chat completions endpoint
        api_key: API key
        model: model name
        min_score: fragments below this are dropped (0=noise, 1=related, 2=same thing)

    Returns:
        filtered Cluster with rerank_scores populated
    """
    lines = []
    for i, f in enumerate(cluster.fragments):
        lines.append(f'[{i+1}] (id={f.id}, {f.created_at[:10]}, tags={f.tags}) {f.text[:200]}')
    prompt = RERANK_PROMPT.format(candidates="\n".join(lines))

    body = json.dumps({
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.0,
        "max_tokens": 800,
    }).encode()
    req = urllib.request.Request(api_url, data=body, headers={
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
    })
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = json.loads(resp.read())

    text = data["choices"][0]["message"]["content"]
    text = re.sub(r'^```(?:json)?\s*', '', text.strip())
    text = re.sub(r'\s*```$', '', text.strip())
    scores = json.loads(text)

    score_map = {str(s["id"]): int(s.get("score", 0)) for s in scores}
    good_ids = {sid for sid, sc in score_map.items() if sc >= min_score}

    cluster.fragments = [f for f in cluster.fragments if f.id in good_ids]
    cluster.rerank_scores = score_map
    cluster.total_importance = sum(f.importance for f in cluster.fragments)
    return cluster


# ---------------------------------------------------------------------------
# Centroid matching (find related existing events)
# ---------------------------------------------------------------------------

def find_related(
    cluster: Cluster,
    candidates: list[tuple[str, np.ndarray]],
    *,
    min_cosine: float = 0.50,
    top_n: int = 3,
) -> list[tuple[str, float]]:
    """
    Find existing events/documents most similar to a cluster's centroid.

    Args:
        cluster: a Cluster object
        candidates: list of (id, embedding) tuples to match against
        min_cosine: minimum cosine similarity to include
        top_n: max results

    Returns:
        list of (id, cosine_similarity), sorted descending
    """
    if not cluster.fragments or not candidates:
        return []

    centroid = np.mean([f.embedding for f in cluster.fragments], axis=0)
    c_norm = np.linalg.norm(centroid)
    if c_norm == 0:
        return []
    centroid = centroid / c_norm

    results = []
    for cid, emb in candidates:
        en = np.linalg.norm(emb)
        if en > 0:
            cos = float(np.dot(centroid, emb / en))
            if cos >= min_cosine:
                results.append((cid, round(cos, 3)))

    results.sort(key=lambda x: -x[1])
    return results[:top_n]


# ---------------------------------------------------------------------------
# Example usage
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    # Minimal example with random embeddings (replace with real ones)
    rng = np.random.default_rng(42)
    now = datetime(2026, 7, 31, tzinfo=timezone.utc)

    # Three groups: an old topic, a recent topic, and a templated daily note.
    # (resolution=1.0 because the toy graph has only three small groups;
    #  on a real corpus keep the default and check it with replay_benchmark.)
    bases = [rng.normal(size=384) for _ in range(3)]
    spec = [("old topic", "2026-04-{:02d}T08:00:00", 9.0, "Trip planning, day {}"),
            ("recent topic", "2026-07-{:02d}T08:00:00", 5.0, "Apartment hunting, day {}"),
            ("daily note", "2026-07-{:02d}T22:00:00", 9.0, "[Daily note] entry {}")]
    frags = []
    for g, (name, ts, imp, text) in enumerate(spec):
        for i in range(5):
            frags.append(Fragment(
                id=f"frag_{g}{i}",
                text=text.format(i + 1),
                embedding=(bases[g] + rng.normal(size=384) * 0.3).astype(np.float32),
                importance=imp,
                created_at=ts.format(10 + i),
                tags=name,
            ))

    clusters = discover_clusters(frags, resolution=1.0, skip_title=r"\[Daily note\]", now=now)
    for i, c in enumerate(clusters):
        print(f"\nCluster {i+1} (size={c.total_size}, recent={c.recent_count}, importance={c.total_importance:.0f}):")
        for f in c.fragments:
            print(f"  - {f.id}: {f.text}")

    truth = {f.id: f.tags for f in frags}
    print("\nreplay_benchmark:")
    for row in replay_benchmark(frags, truth, resolutions=(1.0, 6.0)):
        print(" ", row)
