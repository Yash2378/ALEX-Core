"""Deterministic recount of the Blind Peer Matrix dataset for the cards on the Multivac page.

Reads data/peer_matrix/EVAL-*/results.json from a local copy of the public repository
https://github.com/themultivac/multivac-evaluation and writes one JSON file. The page
(src/components/BpmCards.astro) renders every number from that file and types none by hand.

Usage:
    python3 -I scripts/make_bpm_cards_data.py <dataset root> <output json>
    python3 -I scripts/make_bpm_cards_data.py /path/to/multivac-evaluation src/data/bpm-cards.json

Python 3.9, standard library only. Same input, same bytes out.
"""
import sys, json, os, re, glob, collections, statistics, subprocess

if len(sys.argv) != 3 or not os.path.isdir(os.path.join(sys.argv[1], "data", "peer_matrix")):
    sys.stderr.write("usage: python3 -I scripts/make_bpm_cards_data.py <dataset root> <output json>\n")
    sys.exit(2)
root, out_path = sys.argv[1], sys.argv[2]
EXCERPT_LINES = 4  # lines of the cut off code answer shown on the CODE card
HIGH_SCORE = 9.0  # scores at or above this are called out on the AUDIT card
FENCE = re.compile(r"^[ \t]*(`{3,}|~{3,})[ \t]*([^\n`]*)$")


def first_unclosed_fence(text):
    """Same matching as recount_bpm.py. Returns (line_index, info_string) of the first fence
    that never closes, else None."""
    lines = text.split("\n")
    i, n = 0, len(lines)
    while i < n:
        m = FENCE.match(lines[i])
        if not m:
            i += 1
            continue
        ch, ln = m.group(1)[0], len(m.group(1))
        j, closed = i + 1, False
        while j < n:
            m2 = FENCE.match(lines[j])
            if m2 and m2.group(1)[0] == ch and len(m2.group(1)) >= ln and m2.group(2).strip() == "":
                closed = True
                break
            j += 1
        if not closed:
            return (i, m.group(2).strip())
        i = j + 1
    return None


def is_empty(r):
    x = r.get("response")
    return x is None or (isinstance(x, str) and x.strip() == "")


def kind_of(j):
    err = j.get("error")
    if err == "self_judgment_excluded":
        return "self"
    if err is not None:
        return "failed"
    sc = j.get("weighted_score")
    return "score" if (sc is not None and sc > 0) else "zero"


def r3(x):
    return round(x, 3)


evals = []
for d in sorted(glob.glob(os.path.join(root, "data", "peer_matrix", "EVAL-*"))):
    p = os.path.join(d, "results.json")
    if os.path.exists(p):
        evals.append(json.load(open(p, encoding="utf-8")))

names_by_key = collections.defaultdict(collections.Counter)
for e in evals:
    for r in e.get("responses", []):
        if r.get("model_name"):
            names_by_key[r["model_key"]][r["model_name"]] += 1
    for j in e.get("judgments", []):
        if j.get("judge_name"):
            names_by_key[j["judge_key"]][j["judge_name"]] += 1
        if j.get("respondent_name"):
            names_by_key[j["respondent_key"]][j["respondent_name"]] += 1


def disp(key):
    c = names_by_key.get(key)
    if not c:
        return key
    return sorted(c.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]


def eval_name(e, key):
    for r in e.get("responses", []):
        if r["model_key"] == key and r.get("model_name"):
            return r["model_name"]
    return disp(key)


tot = collections.Counter()
pool = collections.Counter()
no_judg = 0
empty_answers = 0
empty_with_slot = 0
empty_with_usable = 0
stored = 0
pos_empty = []
zeros_on_empty = 0
usable_all = []  # every usable score in the dataset, used to check the 0-10 scale
code_evals = code_answers = code_empty = code_unclosed = 0
unclosed_means, other_means = [], []
per_model = collections.defaultdict(lambda: [0, 0])  # with text, unclosed
empty_candidates = []

for e in evals:
    tot["evaluations"] += 1
    pool[len(e.get("models_used") or [])] += 1
    resp = {r["model_key"]: r for r in e.get("responses", [])}
    js = e.get("judgments", [])
    if not js:
        no_judg += 1
    is_code = e.get("category") == "code"
    code_evals += is_code
    scores = collections.defaultdict(list)
    nonself_slots = collections.Counter()
    for j in js:
        k = kind_of(j)
        tot["slots"] += 1
        tot[{"self": "self", "failed": "failed", "zero": "zero", "score": "usable"}[k]] += 1
        rk = j.get("respondent_key")
        emp = rk in resp and is_empty(resp[rk])
        if k != "self":
            nonself_slots[rk] += 1
        if k == "score":
            usable_all.append(j["weighted_score"])
            scores[rk].append((j["judge_key"], j["weighted_score"]))
            if emp:
                pos_empty.append(j["weighted_score"])
        if k == "zero" and emp:
            zeros_on_empty += 1
    for key, r in resp.items():
        stored += 1
        emp = is_empty(r)
        empty_answers += emp
        if emp:
            if nonself_slots.get(key, 0) > 0:
                empty_with_slot += 1
            if scores.get(key):
                empty_with_usable += 1
                sc = [s for _, s in scores[key]]
                empty_candidates.append((len(sc), statistics.mean(sc), e["timestamp"], e["evaluation_id"], key, e))
        if is_code:
            code_answers += 1
            code_empty += emp
            if not emp:
                un = first_unclosed_fence(r["response"]) is not None
                per_model[key][0] += 1
                per_model[key][1] += un
                code_unclosed += un
                if scores.get(key):
                    m = statistics.mean(s for _, s in scores[key])
                    (unclosed_means if un else other_means).append(m)

totals = {
    "evaluations": tot["evaluations"],
    "judgment_slots": tot["slots"],
    "self_excluded": tot["self"],
    "failed": tot["failed"],
    "zeros": tot["zero"],
    "usable": tot["usable"],
    "slots_check_sum": tot["self"] + tot["failed"] + tot["zero"] + tot["usable"],
    "stored_answers": stored,
    "empty_answers": empty_answers,
    "empty_answers_with_any_non_self_judgment_slot": empty_with_slot,
    "empty_answers_with_at_least_one_usable_score": empty_with_usable,
    "evaluations_with_no_judgments": no_judg,
    "pool_size_counts": {str(k): v for k, v in sorted(pool.items())},
}

# ---- matrix example
cands = []
for e in evals:
    if e.get("category") == "code" and len(e.get("models_used") or []) == 10:
        resp = {r["model_key"]: r for r in e.get("responses", [])}
        n = sum(1 for r in resp.values() if not is_empty(r) and first_unclosed_fence(r["response"]) is not None)
        cands.append((-n, e["timestamp"], e["evaluation_id"], e))
cands.sort(key=lambda t: (t[0], t[1], t[2]))
nu, mex = -cands[0][0], cands[0][3]
keys = mex["models_used"]
resp = {r["model_key"]: r for r in mex["responses"]}
grid = [[None] * 10 for _ in range(10)]
for j in mex["judgments"]:
    a, b = keys.index(j["judge_key"]), keys.index(j["respondent_key"])
    k = kind_of(j)
    grid[a][b] = {"kind": k, "score": (r3(j["weighted_score"]) if k == "score" else None)}
missing = 0
for a in range(10):
    for b in range(10):
        if grid[a][b] is None:
            grid[a][b] = {"kind": "missing", "score": None}
            missing += 1
answers = []
for k in keys:
    r = resp.get(k)
    t = (r or {}).get("response") or ""
    emp = True if r is None else is_empty(r)
    answers.append({"model_key": k, "empty": emp,
                    "unclosed": (not emp) and first_unclosed_fence(t) is not None,
                    "chars": len(t)})
kc = collections.Counter(c["kind"] for row in grid for c in row)
title = " ".join(mex["question_text"].split())
if len(title) > 60:
    title = title[:60].rsplit(" ", 1)[0]
unc = sorted(((a["chars"], i) for i, a in enumerate(answers) if a["unclosed"]), key=lambda t: (-t[0], t[1]))
ci = unc[0][1]
ck = keys[ci]
ctext = resp[ck]["response"]
fi, lang = first_unclosed_fence(ctext)
all_lines = ctext.split("\n")
last = all_lines[-12:]
capped = [len(x) > 90 for x in last]
# the short excerpt the page shows: the last EXCERPT_LINES stored lines, with their common
# leading spaces removed. The page states both facts (how many lines, how much indent).
shown = [x[:90] for x in last[-EXCERPT_LINES:]]
lead = [len(x) - len(x.lstrip(" ")) for x in shown if x.strip()]
trim = min(lead) if lead else 0
cut_example = {
    "evaluation_id": mex["evaluation_id"],
    "model_key": ck,
    "model_display_name": eval_name(mex, ck),
    "chars": len(ctext),
    "total_lines": len(all_lines),
    "last_open_fence_language": lang if lang else None,
    "last_open_fence_line_number": fi + 1,
    "last_12_lines": [x[:90] for x in last],
    "excerpt": {
        "line_count": len(shown),
        "indent_trimmed": trim,
        "lines": [x[trim:] if x.strip() else "" for x in shown],
        "rule": "last_12_lines[-line_count:], then indent_trimmed leading spaces removed from each line (blank lines emptied)",
    },
    "line_was_capped": capped,
    "any_line_capped": any(capped),
    "note": "lines are text.split('\\n')[-12:] as stored; last line may be empty if text ends with newline; each line cut to 90 chars",
}
matrix_example = {
    "evaluation_id": mex["evaluation_id"],
    "date": mex["timestamp"][:10],
    "timestamp": mex["timestamp"],
    "question_id": mex["question_id"],
    "title": title,
    "models": [{"key": k, "name": eval_name(mex, k)} for k in keys],
    "grid": grid,
    "answers": answers,
    "kind_counts": {k: kc.get(k, 0) for k in ("self", "failed", "zero", "score", "missing")},
    "unclosed_answers": nu,
    "candidates_with_10_models_in_code": len(cands),
}

# ---- matrix summary: derived values that FIG. 1 on the Multivac page states (indices into
# matrix_example.models; grid[judge][respondent])
SCALE_MIN, SCALE_MAX = 0, 10
assert min(usable_all) > SCALE_MIN and max(usable_all) <= SCALE_MAX, "dataset scores leave the 0-10 scale"
score_cells = [(a, b, grid[a][b]["score"]) for a in range(10) for b in range(10) if grid[a][b]["kind"] == "score"]
lo = min(s for _, _, s in score_cells)
hi = max(s for _, _, s in score_cells)
matrix_summary = {
    "scale": {"min": SCALE_MIN, "max": SCALE_MAX,
              "dataset_lowest_usable_score": min(usable_all), "dataset_highest_usable_score": max(usable_all)},
    "size": len(keys),
    "score_cells": len(score_cells),
    "lowest_score": {"score": lo, "cells": [{"judge": a, "respondent": b} for a, b, s in score_cells if s == lo]},
    "highest_score": {"score": hi, "cells": [{"judge": a, "respondent": b} for a, b, s in score_cells if s == hi]},
    "failed_cells": [{"judge": a, "respondent": b} for a in range(10) for b in range(10) if grid[a][b]["kind"] == "failed"],
    "zero_cells": [{"judge": a, "respondent": b} for a in range(10) for b in range(10) if grid[a][b]["kind"] == "zero"],
    "most_score_decimals": max(len(repr(s).split(".")[1]) if "." in repr(s) else 0 for _, _, s in score_cells),
}

# ---- empty scored
empty_candidates.sort(key=lambda t: (-t[0], -t[1], t[2], t[3]))
n_u, mean_u, ts, eid, ekey, ee = empty_candidates[0]
rows = []
for j in ee["judgments"]:
    if j.get("respondent_key") == ekey and kind_of(j) == "score":
        rows.append({"judge_key": j["judge_key"], "judge": j.get("judge_name") or disp(j["judge_key"]),
                     "score": r3(j["weighted_score"])})
empty_scored = {
    "usable_scores_on_empty_answers": len(pos_empty),
    "high_score_threshold": HIGH_SCORE,
    "of_which_at_or_above_threshold": sum(1 for s in pos_empty if s >= HIGH_SCORE),
    "of_which_exactly_10": sum(1 for s in pos_empty if s == 10),
    "zeros_on_empty_answers": zeros_on_empty,
    "all_zeros": tot["zero"],
    "example": {
        "evaluation_id": eid,
        "date": ts[:10],
        "timestamp": ts,
        "category": ee["category"],
        "question_id": ee["question_id"],
        "model_key": ekey,
        "model_display_name": eval_name(ee, ekey),
        "usable_scores_received": n_u,
        "mean_score": r3(mean_u),
        "scores": rows,
        "scores_order": "judgments[] order of that evaluation",
        "response_field_was": repr(next(r for r in ee["responses"] if r["model_key"] == ekey).get("response")),
        "response_chars": len(next(r for r in ee["responses"] if r["model_key"] == ekey).get("response") or ""),
    },
}

# ---- cut off code
models = []
for k, (n_text, n_un) in per_model.items():
    if n_text >= 5:
        models.append({"model_key": k, "name": disp(k), "code_answers_with_text": n_text,
                       "unclosed": n_un, "share": r3(n_un / n_text)})
models.sort(key=lambda m: (-m["share"], m["name"], m["model_key"]))
cut = {
    "code_evaluations": code_evals,
    "code_answers": code_answers,
    "code_answers_empty": code_empty,
    "code_answers_with_text": code_answers - code_empty,
    "unclosed": code_unclosed,
    "unclosed_share_of_answers_with_text": r3(code_unclosed / (code_answers - code_empty)),
    "mean_of_answer_means": {
        "unclosed": r3(statistics.mean(unclosed_means)), "unclosed_n": len(unclosed_means),
        "other_with_text": r3(statistics.mean(other_means)), "other_n": len(other_means),
    },
    "models_min_5_code_answers_with_text": models,
    "example": cut_example,
}

shared = collections.defaultdict(set)
for k, c in names_by_key.items():
    for n in c:
        shared[n].add(k)
caveats = {
    "display_names_shared_by_more_than_one_key": {n: sorted(ks) for n, ks in sorted(shared.items()) if len(ks) > 1},
    "keys_with_more_than_one_display_name": {k: dict(c) for k, c in sorted(names_by_key.items()) if len(c) > 1},
    "matrix_example_missing_grid_cells": missing,
}

git = subprocess.run(["git", "-C", root, "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
provenance = {
    "dataset_git_commit": git,
    "dataset_repository": "https://github.com/themultivac/multivac-evaluation",
    "definitions": {
        "usable": "judgment with error null and weighted_score > 0",
        "zero": "judgment with error null and weighted_score missing or <= 0",
        "failed": "judgment with error set to any string other than self_judgment_excluded",
        "self": "judgment with error == self_judgment_excluded",
        "empty answer": "responses[].response is null or blank after strip()",
        "unclosed": "non-empty answer containing a code fence (3+ backticks or tildes) with no later closing fence of same char, >= length, no info string (recount_bpm.py has_unclosed_fence)",
        "answer mean": "mean of usable scores an answer received; answers with no usable score are left out of the unclosed vs other comparison",
        "display name": "model_name in that evaluation's responses (matrix example, empty example); otherwise most common name across the dataset for the key",
    },
    "rules": {
        "matrix_example": "category == 'code' and len(models_used) == 10; most answers that are unclosed; ties by earliest timestamp then evaluation_id",
        "empty_scored_example": "empty answer with the most usable scores; ties by highest mean score, then earliest timestamp, then evaluation_id",
        "cut_off_example": "answer in matrix_example that is unclosed with the largest character length; ties by model order",
        "per_model_table": "models with >= 5 code answers that have text; share = unclosed / answers with text; sorted by share desc then name",
    },
}

data = {"totals": totals, "matrix_example": matrix_example, "empty_scored": empty_scored,
        "cut_off_code": cut, "caveats": caveats, "provenance": provenance,
        "matrix_summary": matrix_summary}
with open(out_path, "w", encoding="utf-8") as f:
    json.dump(data, f, indent=1, ensure_ascii=False)
    f.write("\n")
