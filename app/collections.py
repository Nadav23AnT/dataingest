"""Topic forest: roots are subject areas, and a branch splits into sub-topics only when it is big enough.

The taxonomy is saved between runs. Node ids never change meaning: a node can be renamed, moved
or merged, but a new run only adds. The source of a file is not part of the structure.
"""
import json
import re
from collections import Counter

from .i18n import t

GENERAL = {"id": "general", "parent_id": None, "name": "General", "description": "Documents whose topic was not placed in a specific branch."}
UNCLASSIFIED = {"id": "unclassified", "parent_id": None, "name": "Not classified", "description": "Documents uploaded without AI classification."}
FIXED = {GENERAL["id"], UNCLASSIFIED["id"]}
SLUG = re.compile(r"^[a-z][a-z0-9_]{1,40}$")
MAX_ROOTS_WITHOUT_AI = 12


def label(node) -> str:
    """The two built-in branches follow the interface language, the rest keep their own name."""
    return t(node["name"]) if node["id"] in FIXED else node["name"]


def about(node) -> str:
    text = node.get("description", "")
    return t(text) if node["id"] in FIXED else text


def norm(label) -> str:
    return " ".join((label or "").split()).strip(" .,-").casefold()


def pair_key(topic, subtopic) -> str:
    return f"{norm(topic)}|{norm(subtopic)}"


def empty() -> dict:
    return {"version": 0, "nodes": [dict(GENERAL), dict(UNCLASSIFIED)], "topics": {}, "subs": {}}


def load(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            tax = json.load(f)
    except (OSError, ValueError):
        return empty()
    if isinstance(tax.get("collections"), list):          # older flat format
        tax = {"version": tax.get("version", 0), "topics": tax.get("topics", {}), "subs": {},
               "nodes": [{**c, "parent_id": None} for c in tax["collections"]]}
    if not isinstance(tax.get("nodes"), list) or not isinstance(tax.get("topics"), dict):
        return empty()
    tax.setdefault("subs", {})
    return tax


def save(path: str, tax: dict):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(tax, f, ensure_ascii=False, indent=2)


def by_id(tax) -> dict:
    return {n["id"]: n for n in tax["nodes"]}


def children(tax) -> dict:
    out = {}
    for n in tax["nodes"]:
        out.setdefault(n["parent_id"], []).append(n)
    return out


def path_ids(tax, nid) -> list:
    nodes, out = by_id(tax), []
    while nid in nodes and nid not in out:
        out.append(nid)
        nid = nodes[nid]["parent_id"]
    return out[::-1]


def node_of(tax, topic, subtopic=None) -> str:
    if not norm(topic):
        return UNCLASSIFIED["id"]
    return tax["subs"].get(pair_key(topic, subtopic)) or tax["topics"].get(norm(topic)) or GENERAL["id"]


def counts(tax, pair_counts: dict):
    """(documents directly on each node, documents on the node and everything below it)"""
    direct = Counter()
    for (topic, sub), n in pair_counts.items():
        direct[node_of(tax, topic, sub)] += n
    total = Counter()
    for nid, n in direct.items():
        for anc in path_ids(tax, nid):
            total[anc] += n
    return direct, total


def _add(tax, nid, parent_id, name, description) -> bool:
    if not SLUG.match(nid) or nid in by_id(tax) or not str(name).strip():
        return False
    tax["nodes"].append({"id": nid, "parent_id": parent_id, "name": str(name).strip(),
                         "description": str(description or "").strip()})
    return True


def assign_roots(tax, topic_counts: dict, propose=None) -> None:
    """Map every unseen topic to a node. The AI may reuse any existing node or open a new root."""
    unseen = {t: n for t, n in topic_counts.items() if norm(t) and norm(t) not in tax["topics"]}
    if not unseen:
        return
    wanted = {norm(t) for t in unseen}
    if propose:
        items = sorted(unseen.items(), key=lambda x: -x[1])
        for i in range(0, len(items), 300):
            try:
                answer = propose(tax["nodes"], items[i:i + 300])
            except Exception:
                break
            for c in answer.get("collections", []):
                if isinstance(c, dict):
                    _add(tax, str(c.get("id", "")), None, c.get("name", ""), c.get("description", ""))
            ids = by_id(tax)
            for m in answer.get("mapping", []):
                if isinstance(m, dict) and m.get("collection_id") in ids and norm(m.get("topic")) in wanted:
                    tax["topics"][norm(m["topic"])] = m["collection_id"]
    left = sorted(((t, n) for t, n in unseen.items() if norm(t) not in tax["topics"]), key=lambda x: -x[1])
    n = sum(1 for c in tax["nodes"] if re.match(r"^c\d+$", c["id"]))
    for i, (topic, _) in enumerate(left):
        if i < MAX_ROOTS_WITHOUT_AI:
            n += 1
            _add(tax, f"c{n:02d}", None, topic, "")
            tax["topics"][norm(topic)] = f"c{n:02d}"
        else:
            tax["topics"][norm(topic)] = GENERAL["id"]


MAX_LABELS = 1500       # the long tail of rare labels stays on the branch itself


def split_pass(tax, pair_counts: dict, propose_split, ratio=0.02, min_docs=200, max_depth=4) -> None:
    """Split leaves that hold more than max(min_docs, ratio of the run), when their sub-topic labels form clear groups."""
    if not propose_split:
        return
    while True:
        direct, _ = counts(tax, pair_counts)
        threshold = max(min_docs, ratio * sum(direct.values()))
        kids, nodes = children(tax), by_id(tax)
        todo = [n for n in tax["nodes"] if n["id"] not in FIXED and not kids.get(n["id"])
                and direct[n["id"]] > threshold and len(path_ids(tax, n["id"])) < max_depth
                and direct[n["id"]] >= 2 * n.get("asked_at", 0)]
        if not todo:
            return
        progressed = False
        for node in todo:
            node["asked_at"] = direct[node["id"]]       # do not ask again until the branch doubles
            labels, shown, here = Counter(), {}, []
            for (topic, sub), n in pair_counts.items():
                if norm(sub) and node_of(tax, topic, sub) == node["id"]:
                    labels[norm(sub)] += n
                    shown.setdefault(norm(sub), sub.strip())
                    here.append((topic, sub))
            if len(labels) < 2:
                continue
            made, mapping = {}, {}
            items = [(shown[k], n) for k, n in labels.most_common(MAX_LABELS)]
            for i in range(0, len(items), 300):
                try:
                    answer = propose_split(node, list(made.values()), items[i:i + 300])
                except Exception:
                    break
                for c in answer.get("children", []):
                    if isinstance(c, dict) and SLUG.match(str(c.get("id", ""))) and c["id"] not in made and c.get("name"):
                        made[c["id"]] = {"id": c["id"], "name": c["name"], "description": c.get("description", "")}
                for m in answer.get("mapping", []):
                    if isinstance(m, dict) and m.get("child_id") in made and norm(m.get("label")) in labels:
                        mapping[norm(m["label"])] = m["child_id"]
            used = {cid for cid in mapping.values()}
            if len(used) < 2:
                continue                                   # no clear split: the branch stays whole
            for cid in used:
                full = f"{node['id']}_{cid}"[:40]
                if _add(tax, full, node["id"], made[cid]["name"], made[cid]["description"]):
                    for topic, sub in here:
                        if mapping.get(norm(sub)) == cid:
                            tax["subs"][pair_key(topic, sub)] = full
                    progressed = True
        if not progressed:
            return


# ---- edits the user makes when approving the structure ----
def rename(tax, nid, name, description=None):
    node = by_id(tax).get(nid)
    if not node or not str(name).strip():
        raise ValueError(t("The branch does not exist, or the name is empty."))
    node["name"] = str(name).strip()
    if description is not None:
        node["description"] = str(description).strip()


def move(tax, nid, parent_id):
    nodes = by_id(tax)
    if nid not in nodes or nid in FIXED or (parent_id is not None and parent_id not in nodes) or parent_id in FIXED:
        raise ValueError(t("A branch cannot be moved there."))
    if parent_id is not None and nid in path_ids(tax, parent_id):
        raise ValueError(t("A branch cannot be moved into itself."))
    nodes[nid]["parent_id"] = parent_id


def merge(tax, nid, into):
    nodes = by_id(tax)
    if nid not in nodes or into not in nodes or nid == into or nid in FIXED:
        raise ValueError(t("These branches cannot be merged."))
    if nid in path_ids(tax, into):
        raise ValueError(t("A branch cannot be merged into one below it."))
    for n in tax["nodes"]:
        if n["parent_id"] == nid:
            n["parent_id"] = into
    for table in (tax["topics"], tax["subs"]):
        for k, v in table.items():
            if v == nid:
                table[k] = into
    tax["nodes"] = [n for n in tax["nodes"] if n["id"] != nid]
