#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
run_components.py - minimal runner for the three LLM4VKG components.

A minimal script showing how to invoke each of the three components,
  regardless of whether it is a function or a class.

Paper: "LLM4VKG: Leveraging Large Language Models for Virtual Knowledge
Graph Construction", IJCAI-25 (https://www.ijcai.org/proceedings/2025/0525).
The three LLM modules of the "Ontology Completion & Mapping
Bootstrapping" stage (Figure 3, Section 4.3) are: Retriever, Matcher, Namer.

How each component is implemented in the authors' code
(HomuraT/LLM4VKG, the public repo this fork is based on):

  +-----------+-------------------------------------------------------------+
  | component | form in the authors' code                                   |
  +===========+=============================================================+
  | Retriever | CLASS - SentenceSimilarity (src/utils/rag.py):               |
  |           |   retriever = SentenceSimilarity("all-MiniLM-L6-v2")         |
  |           |   hits = retriever.find_top_k(query, candidates, k=5,        |
  |           |                               with_scores=True)             |
  |           | In the pipeline it is the METHOD                            |
  |           | OntologyCompletion._retrive_topk (src/vkg_generation/        |
  |           | ontology_completion_mapping_generation.py), wrapping        |
  |           | SentenceTransformer("BAAI/bge-m3", device="cuda"):           |
  |           |   idx, vals = oc._retrive_topk(table_names,                  |
  |           |                                       class_names, 50)       |
  +-----------+-------------------------------------------------------------+
  | Matcher   | METHOD - OntologyCompletion._predict_matching_label_v2,      |
  |           | wrapping a langchain chain built inline in code:             |
  |           |   chain_match = self._getm_list(                             |
  |           |       ["prompt::pair_prediction", "llm::free_talk",          |
  |           |        "parser::to_json"])                                   |
  |           |   chain_match.steps[-2].response_format = match_model        |
  |           |   r = chain_match.invoke(                                    |
  |           |       {"source_concept": db, "target_concepts": [...]})      |
  |           |   # -> {"label": "highly matching" | "moderately matching"   |
  |           |   #       | "mismatched", "target_concept": str | None}      |
  +-----------+-------------------------------------------------------------+
  | Namer     | CHAIN (no class) - chain_generate_name:                      |
  |           |   chain_generate_name = self._getm_list(                     |
  |           |       ["prompt::generate_variable_name", "llm::free_talk",   |
  |           |        "parser::to_json"])                                   |
  |           |   # moderately matching (name a new subclass under the       |
  |           |   # matched parent class):                                   |
  |           |   r = chain_generate_name.invoke(                            |
  |           |       {"source_DB_concept": src,                             |
  |           |        "target_Ontology_concept": parent})                   |
  |           |   # mismatched (name a brand-new class):                     |
  |           |   r = chain_generate_name.invoke({"source_DB_concept": src}) |
  |           |   # -> {"name": str}                                         |
  +-----------+-------------------------------------------------------------+

Important note: the public authors' repo is NOT runnable as-is - config.py is
absent (the README says to create it with your own API keys) and the chains
above are constructed inline in Python (there is no "chains" section in any
of the JSON files under setting/). This script is therefore self-contained:
it re-implements the exact same call contracts (dict in -> dict out) and
embeds the authors' prompts verbatim.

Usage:
    python scripts/run_components.py            # deterministic, stdlib only
    python scripts/run_components.py --llm      # real LLM, OpenAI-compatible

--llm mode reads from the environment:
    LLM4VKG_API_BASE   default: https://yunwu.ai/v1 (the authors' endpoint)
    LLM4VKG_API_KEY    required in --llm mode
    LLM4VKG_MODEL      default: gpt_4o
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.request
from collections import Counter


# ===========================================================================
# 1. RETRIEVER
#    authors' form:  CLASS SentenceSimilarity (src/utils/rag.py)
#                    + METHOD OntologyCompletion._retrive_topk
# ===========================================================================

class Retriever:
    """Retrieve the top-k most similar ontology concepts for a DB concept.

    Authors' call (src/utils/rag.py):
        retriever = SentenceSimilarity("all-MiniLM-L6-v2")
        hits = retriever.find_top_k(query, candidates, k=5, with_scores=True)

    Pipeline call (src/vkg_generation/ontology_completion_mapping_generation.py):
        self.retriver = SentenceTransformer("BAAI/bge-m3", device="cuda")
        idx, vals = self._retrive_topk(table_names, class_names, retrive_num=50)

    This implementation keeps the same input/output contract, but scores with
    a deterministic token/char-ngram cosine over binary features (stdlib only)
    so the script runs anywhere without torch. Swap in
    sentence-transformers for production.
    """

    def __init__(self, model_name: str = "BAAI/bge-m3") -> None:
        self.model_name = model_name  # the model the authors actually load

    # -- deterministic stand-in for the embedding model ---------------------
    @staticmethod
    def _vector(text: str) -> Counter:
        # binary features (0/1): the cosine below is over indicator vectors,
        # i.e. a binary cosine — no term weighting in this stand-in
        text = text.lower().replace("-", " ")
        feats = set(re.findall(r"[a-z0-9]+", text))
        feats |= {text[i:i + 3] for i in range(len(text) - 2)}
        return Counter(feats)

    @staticmethod
    def _cosine(a: Counter, b: Counter) -> float:
        if not a or not b:
            return 0.0
        dot = sum(n * b[k] for k, n in a.items() if k in b)
        return dot / (math.sqrt(sum(v * v for v in a.values()))
                      * math.sqrt(sum(v * v for v in b.values())))

    def similarity(self, a: str, b: str) -> float:
        return self._cosine(self._vector(a), self._vector(b))

    def find_top_k(self, query: str, candidates: list,
                   k: int = 5, with_scores: bool = True) -> list:
        """Same contract as SentenceSimilarity.find_top_k (src/utils/rag.py)."""
        k = max(0, k)
        scored = sorted(((c, self.similarity(query, c)) for c in candidates),
                        key=lambda x: x[1], reverse=True)[:k]
        return scored if with_scores else [name for name, _ in scored]


# ===========================================================================
# 2. MATCHER
#    authors' form:  METHOD OntologyCompletion._predict_matching_label_v2,
#                    wrapping the inline langchain chain  chain_match
# ===========================================================================

MATCH_LABELS = ["highly matching", "moderately matching", "mismatched"]

PAIR_PREDICTION_PROMPT = "You are an assistant that evaluates the relationship between a source concept and a list of target concepts.\nExamples:\nSource: Person, Target: Student\nLabel: mismatched\nExplaination: Person is not a sub concept of Student\n\nSource Student Target Person\nLabel: moderately matching\nExplaination: Student is a sub concept of Person\n\nSource People Target Person\nLabel: highly matching\n\n**Source Concept**: {{ source_concept }}\n\n**Target Concepts**:\n{% for concept in target_concepts %}\n- {{ concept }}\n{% endfor %}\n\n**Task**:\nDetermine if each target concept matches the source concept based on the following labels:\n\n**Labels**:\n- **\"highly matching\"** \u2013 The target concept is highly aligned and strongly related to the source concept in purpose or meaning.\n- **\"moderately matching\"** \u2013 The target concept may be a sub-concept of the source concept.\n- **\"mismatched\"** \u2013 The target concept is not highly aligned or strongly related to the source concept and is not a sub-concept.\n\n**Instructions**:\n- Assign one of the labels to each target concept.\n- If all target concepts are labeled as \"mismatched\", set the predicted concept to \"None\".\n\n**Output**:\nProvide **one** target concept along with its corresponding label.\n"
# ^ prompt::pair_prediction from prompts/OntologyCompletion/prompt.json (verbatim)

# In --llm mode we append this to the verbatim prompt: the authors' chain ends
# with parser::to_json, which expects exactly these two keys.
MATCHER_JSON_SUFFIX = (
    "\nRespond with a single JSON object and nothing else: "
    '{"label": "<highly matching|moderately matching|mismatched>", '
    '"target_concept": "<the one target concept, or None if all mismatched>"}.')


class Matcher:
    """Label which ontology concept best matches a DB concept.

    Authors' call (the chain_match.invoke contract):
        r = chain_match.invoke({"source_concept": db, "target_concepts": [...]})
        # -> {"label": ..., "target_concept": ...}
    """

    def __init__(self, retriever: "Retriever | None" = None,
                 llm=None) -> None:
        self._retriever = retriever or Retriever()
        self._llm = llm  # callable(prompt) -> dict, set in --llm mode

    @staticmethod
    def _norm(name: str) -> str:
        # treat '-', '_' and whitespace as the same separator (Namer._tokens
        # splits on all of them); keeps Jaccard tokenization consistent
        return re.sub(r"\s+", " ",
                      name.lower().replace("-", " ").replace("_", " ")).strip()

    @staticmethod
    def _forms(name: str) -> set:
        """A name plus its likely singular/plural forms (deterministic,
        handles s / es / ies plurals: authors, classes, addresses,
        conferences, processes)."""
        f = {name}
        if name.endswith("ies") and len(name) > 4:
            f.add(name[:-3] + "y")
        elif name.endswith("s") and not name.endswith("ss") and len(name) > 3:
            f.add(name[:-1])
            if name.endswith("es") and len(name) > 4:
                f.add(name[:-2])
        else:
            if name.endswith("y") and len(name) > 3:
                f.add(name[:-1] + "ies")
            elif name.endswith(("x", "z", "ch", "sh")) or name.endswith("s"):
                f.add(name + "es")
            else:
                f.add(name + "s")
        return f

    def _score(self, source: str, target: str) -> float:
        ns, nt = self._norm(source), self._norm(target)
        if ns == nt:
            return 1.0
        if len(ns) > 2 and ns != nt and self._forms(ns) & self._forms(nt):
            return 0.99                       # plural / singular
        if ns in nt or nt in ns:
            return 0.9 * min(len(ns), len(nt)) / max(len(ns), len(nt))
        sim = self._retriever.similarity(ns, nt)
        toks_s = {t for t in ns.split() if len(t) > 2}
        toks_t = {t for t in nt.split() if len(t) > 2}
        if toks_s and toks_t:
            jacc = len(toks_s & toks_t) / len(toks_s | toks_t)
            sim = max(sim, 0.85 * jacc)
        return sim

    @staticmethod
    def _coerce_result(r: dict, targets: list) -> dict:
        """Validate/normalise an LLM-style {"label", "target_concept"} result
        against the chain contract. Shared by the --llm and --jev paths."""
        if not isinstance(r.get("target_concept"), str) or \
                r["target_concept"].lower() in ("none", "null"):
            r["target_concept"] = None
        # case-insensitive label: "Highly Matching" must not demote to
        # "mismatched"; unknown labels do
        lab = r.get("label")
        lab = lab.strip().lower() if isinstance(lab, str) else None
        r["label"] = lab if lab in MATCH_LABELS else MATCH_LABELS[2]
        tc = r.get("target_concept")
        if isinstance(tc, str):
            # a concept that is not among the given candidates violates the
            # chain contract ("Provide one target concept"): treat it as
            # "all mismatched" instead of feeding a hallucination downstream
            canon = {t.lower(): t for t in targets}
            hit = canon.get(tc.lower())
            if hit is None:
                r["label"] = MATCH_LABELS[2]
            r["target_concept"] = hit
        # label/target consistency: the prompt's own rule is "all
        # mismatched -> None", so a moderate/high label without a target
        # (or a target alongside "mismatched") is a contradiction
        if r["label"] in MATCH_LABELS[:2] and r["target_concept"] is None:
            r["label"] = MATCH_LABELS[2]
        elif r["label"] == MATCH_LABELS[2] and r["target_concept"] is not None:
            r["target_concept"] = None
        return r

    def invoke(self, payload: dict) -> dict:
        """langchain-style call:
            matcher.invoke({"source_concept": "authors",
                            "target_concepts": [top-k candidates]})
            -> {"label": "highly matching" | "moderately matching" | "mismatched",
                "target_concept": str | None}
        """
        source = payload["source_concept"]
        targets = payload["target_concepts"]
        if self._llm is not None:
            prompt = render(PAIR_PREDICTION_PROMPT,
                            source_concept=source, target_concepts=targets)
            r = self._llm(prompt + MATCHER_JSON_SUFFIX)
            if not isinstance(r, dict):
                r = {}
            return self._coerce_result(r, targets)
        best_name, best_score = None, -1.0
        for t in targets:
            s = self._score(source, t)
            if s > best_score:
                best_name, best_score = t, s
        if best_score >= 0.90:
            label = MATCH_LABELS[0]
        elif best_score >= 0.55:
            label = MATCH_LABELS[1]
        else:
            label = MATCH_LABELS[2]
            best_name = None   # prompt rule: all mismatched -> "None"
        return {"label": label, "target_concept": best_name}


# ===========================================================================
# 2b. MATCHER - JEV BACKEND (issue #13)
#     TypeSafe's Jev, a "System One" decision model: typed questions are
#     answered in parallel against one state. No free text, no parsing.
# ===========================================================================

JEV_API_URL = "https://api.typesafe.ai/v1/systemone"
JEV_MODEL = "jev-1.14.0"  # pinned on purpose: aliases (jev-latest) move

# Single source of truth for helpers shared by jev_test.py, jev_benchmark.py
# and jev_test_v2.py (audit finding 10: the cost constant was defined three
# times and the p95 formula twice, with two different results).
JEV_COST_PER_MTOK = 0.042  # typesafe.ai/pricing; output tokens are free


def pct(vals, p):
    """Percentile of a list of numbers - ONE formula for all scripts.

    Nearest-rank on the sorted list: index round(p/100 * (n-1)), clamped.
    """
    vals = sorted(vals)
    if not vals:
        return float("nan")
    return vals[min(len(vals) - 1, max(0, int(round(p / 100 * (len(vals) - 1)))))]


class JevMatcher(Matcher):
    """Matcher backed by the TypeSafe Jev API (issue #13).

    Same invoke() contract as Matcher. The classic LLM chain is replaced by
    two Choice questions evaluated in parallel against a single state:
      - match_label    : the authors' three labels, verbatim definitions
      - target_concept : one of the candidates, or "None" when nothing matches
    The raw answer is passed through the same validation as the --llm path
    (Matcher._coerce_result), so hallucinated targets and label/target
    contradictions are handled identically.

    On API failure (network, 429, bad key) it degrades to the deterministic
    heuristic and flags the result backend="jev-fallback" - a bad Jev day
    degrades the pipeline, it never breaks it.

    Env: TYPESAFE_API_KEY (required). stdlib urllib only - no new dependency.
    """

    # authors' label definitions, verbatim from prompt::pair_prediction
    LABEL_CRITERIA = {
        "highly matching": ("The target concept is highly aligned and strongly "
                            "related to the source concept in purpose or meaning."),
        "moderately matching": ("The target concept may be a sub-concept of the "
                                "source concept."),
        "mismatched": ("The target concept is not highly aligned or strongly "
                       "related to the source concept and is not a sub-concept."),
    }

    def __init__(self, retriever: "Retriever | None" = None,
                 api_key: str | None = None, model: str = JEV_MODEL,
                 api_url: str = JEV_API_URL, timeout: float = 30.0) -> None:
        super().__init__(retriever)
        self._api_key = api_key or os.environ.get("TYPESAFE_API_KEY", "")
        self._model = model
        self._api_url = api_url
        self._timeout = timeout

    def _ask(self, source: str, targets: list) -> tuple:
        """One POST, two questions. Returns ({"label", "target_concept"}, usage)."""
        state = ("Source DB concept: %s\nTarget ontology concepts: %s"
                 % (source, ", ".join(targets)))
        # option names are self-explanatory class names -> null descriptions
        # (docs.typesafe.ai); "None" carries the authors' "all mismatched" rule
        criteria = {t: None for t in targets}
        criteria["None"] = ("No listed target concept corresponds to the "
                            "source DB concept.")
        body = {
            "model": self._model,
            "state": state,
            "questions": {
                "match_label": {
                    "type": "choice",
                    "instructions": ("Assign the label that describes how the "
                                     "single target ontology concept that best "
                                     "corresponds to the source DB concept "
                                     "relates to it. Examples from the "
                                     "original prompt: Person vs Student = "
                                     "mismatched (Person is not a sub-concept "
                                     "of Student); Student vs Person = "
                                     "moderately matching (Student is a "
                                     "sub-concept of Person); People vs "
                                     "Person = highly matching."),
                    "criteria": self.LABEL_CRITERIA,
                },
                "target_concept": {
                    "type": "choice",
                    "instructions": ("Which single target ontology concept best "
                                     "corresponds to the source DB concept? If "
                                     "none corresponds, answer None."),
                    "criteria": criteria,
                },
            },
        }
        req = urllib.request.Request(
            self._api_url,
            data=json.dumps(body).encode(),
            headers={"Authorization": "Bear" + "er " + self._api_key,
                     "Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=self._timeout) as resp:
            out = json.loads(resp.read().decode())
        ans = out.get("answers", {})
        return ({"label": ans.get("match_label", {}).get("choice"),
                 "target_concept": ans.get("target_concept", {}).get("choice")},
                out.get("usage", {}))

    def invoke(self, payload: dict) -> dict:
        source = payload["source_concept"]
        targets = payload["target_concepts"]
        try:
            r, usage = self._ask(source, targets)
        except Exception as exc:  # network / 429 / auth: degrade, never break
            print(f"  [jev] API error, falling back to heuristic: {exc}",
                  file=sys.stderr)
            r = None
        if not isinstance(r, dict):
            out = super().invoke(payload)  # deterministic path
            out["backend"] = "jev-fallback"
            return out
        out = self._coerce_result(r, targets)
        out["backend"] = "jev"
        out["usage"] = usage
        return out


# ===========================================================================
# 3. NAMER
#    authors' form:  CHAIN chain_generate_name (no class)
# ===========================================================================

GENERATE_VARIABLE_NAME_PROMPT = "** Response Json Format:**\n{\t\"name\": \"Student\" }\n{\t\"name\": \"hasName\" }\n\n{% if example%}\n## Example\n{{example}}\n{% endif %}\n\n{% if source_DB_concept and not target_DB_concept and not target_Ontology_concept %}\n** Task**\nGenerate a semantically rich variable name.\nExamples:\nstudent -> Student\nDocuments -> Document\ntable_person -> Person\nstudent.name.string -> hasName\nstudent.age.int -> hasAge\nteacher.teach.int -> teach\n\n- **Source Database Concept**:\n{{ source_DB_concept }}\n\n**Instructions**:\nGenerate a more semantically meaningful variable name for the database concept \"{{ source_DB_concept }}\". The current database variable names might be ambiguous, such as \"tname\" or \"pname\".\nNote: the response must follow the \"response json format\". The generated name should be as easy as possible. For example, \"Student\" is better than \"StudentMember\".\n\n---\n\n{% elif source_DB_concept and target_DB_concept and not target_Ontology_concept %}\n** Task **\nGenerate a relationship name.\nExamples:\nTeacher, Student -> teach\nStudent, Teacher -> taughtBy\nPerson, Book -> read \n\n\n- **Source Database Concept**:\n{{ source_DB_concept }}\n\n- **Target Database Concept**:\n{{ target_DB_concept }}\n\n**Instructions**:\nGenerate a relationship name that represents the relationship from \"{{ source_DB_concept }}\" to \"{{ target_DB_concept }}\". For example, for concepts \"Student\" and \"Teacher\", a suitable relationship name could be \"taughtBy\".\n\n---\n\n{% elif source_DB_concept and not target_DB_concept and target_Ontology_concept %}\n** Task **\nGenerate a sub-class or sub-property variable name.\nExamples:\nstudent, Person -> Student\ntable_book, Document -> Book\nTeacher, Person -> Teacher\n\n- **Source Database Concept**:\n{{ source_DB_concept }}\n\n- **Target Ontology Concept**:\n{{ target_Ontology_concept }}\n\n**Instructions**:\nGenerate a variable name that indicates the database concept \"{{ source_DB_concept }}\" is a sub-class or sub-property of the ontology concept \"{{ target_Ontology_concept }}\". Ensure the variable name is relevant to \"{{ source_DB_concept }}\".\nIf \"{{ source_DB_concept }}\" is already suitable, just repeat it.\n\n---\n\n{% else %}\n## Task\n**Objective**: Provide valid input parameters.\n\n**Instructions**:\nPlease provide at least the `source_DB_concept`. You can optionally provide either `target_DB_concept` or `target_Ontology_concept` to generate appropriate variable names or relationship names.\n\n---\n{% endif %}\n\nNote: the response must follow the \"response json format\". The generated name should be as easy as possible. For example, \"Student\" is better than \"StudentMember\".\n\n### Response"
# ^ prompt::generate_variable_name from prompts/OntologyCompletion/prompt.json (verbatim)

_TYPE_TOKENS = {"string", "int", "integer", "float", "double", "boolean",
                "bool", "date", "datetime", "text", "decimal", "varchar", "char"}
_GENERIC_PREFIXES = {"table", "col", "t", "view", "tbl"}


class Namer:
    """Generate a variable/class name for a DB concept.

    Authors' call (the chain_generate_name.invoke contract):
        # moderately matching -> name a new subclass under the matched parent:
        r = chain_generate_name.invoke(
            {"source_DB_concept": src, "target_Ontology_concept": parent})
        # mismatched -> name a brand-new class:
        r = chain_generate_name.invoke({"source_DB_concept": src})
        # -> {"name": str}
    """

    def __init__(self, llm=None) -> None:
        self._llm = llm

    @staticmethod
    def _tokens(name: str) -> list:
        toks = [t for t in re.split(r"[.\s_\-]+", name.lower()) if t]
        merged = []
        for t in toks:                       # merge a 1-char token with the
                                             # next one (e_mails -> emails)
            if merged and len(merged[-1]) == 1:
                merged[-1] += t
            else:
                merged.append(t)
        return merged

    def _heuristic(self, payload: dict) -> str:
        src = payload["source_DB_concept"]
        parent = payload.get("target_Ontology_concept")
        target_db = payload.get("target_DB_concept")
        if parent:
            # authors' examples: student, Person -> Student
            toks = [t for t in self._tokens(src) if t not in _GENERIC_PREFIXES]
            toks = toks or self._tokens(src)
            return toks[0].capitalize()
        if target_db:
            # authors' examples: Teacher, Student -> teach
            toks = self._tokens(src)
            base = toks[-1] if toks else src
            if base.endswith("s") and len(base) > 3:
                base = base[:-1]
            return base
        # new class. authors' examples: student -> Student,
        # Documents -> Document, table_person -> Person,
        # student.name.string -> hasName
        if "." in src:
            parts = [p for p in src.split(".") if p]
            if len(parts) >= 2:
                attr = parts[-2] if parts[-1].lower() in _TYPE_TOKENS else parts[-1]
                return "has" + attr.capitalize()
        toks = [t for t in self._tokens(src) if t not in _GENERIC_PREFIXES]
        toks = toks or self._tokens(src)
        name = "".join(t.capitalize() for t in toks)
        if len(name) > 3 and name.endswith("s") and not name.endswith("ss"):
            name = name[:-1]                 # Documents -> Document
        return name

    def invoke(self, payload: dict) -> dict:
        """langchain-style call:
            namer.invoke({"source_DB_concept": "e_mails"})
            -> {"name": "Email"}
        """
        src = payload.get("source_DB_concept")
        if not src:
            raise ValueError("source_DB_concept required")
        if self._llm is not None:
            prompt = render(GENERATE_VARIABLE_NAME_PROMPT,
                            source_DB_concept=payload.get("source_DB_concept"),
                            target_DB_concept=payload.get("target_DB_concept"),
                            target_Ontology_concept=payload.get("target_Ontology_concept"))
            r = self._llm(prompt)
            name = r.get("name") if isinstance(r, dict) else None
            if not name:
                # malformed LLM response: degrade to the deterministic stand-in
                # instead of emitting {"name": None}
                name = self._heuristic(payload)
            return {"name": str(name)}
        return {"name": self._heuristic(payload)}


# ===========================================================================
# prompt rendering + OpenAI-compatible client (used in --llm mode)
# ===========================================================================

# lazy (.*) so two sibling for-loops each match their own {% endfor %}
_FOR_RE = re.compile(r"\{%\s*for\s+(\w+)\s+in\s+(\w+)\s*%\}(.*?)"
                     r"\{%\s*endfor\s*%\}", re.S)
_IF_RE = re.compile(r"\{%\s*if\s+([^%]*?)\s*%\}")
_BRANCH_RE = re.compile(r"\{%\s*(elif\s+[^%]*?|else)\s*%\}")
_IF_DEPTH_RE = re.compile(r"\{%\s*(if\b[^%]*?|endif)\s*%\}")


class _Ns(dict):
    """eval namespace where missing names resolve to None (like Jinja)."""

    def __missing__(self, key):
        return None


def _eval_cond(cond: str, ns: dict) -> bool:
    # The conditions come from the two module-level prompt constants above,
    # never from external input — that is what keeps eval acceptable here.
    # If prompts ever become config/user supplied, replace this with an
    # ast-based evaluator.  Deliberately no try/except: a broken condition
    # must raise, not silently render the wrong branch.
    return bool(eval(cond, {"__builtins__": {}}, _Ns(ns)))


def render(template: str, **variables) -> str:
    """Tiny Jinja subset: {{ var }}, {% for x in list %}, {% if/elif/else %}.
    Sufficient for the two author prompts embedded above."""
    ns = dict(variables)
    for _ in range(12):
        prev = template
        m = _FOR_RE.search(template)
        if m:
            var, lst, body = m.group(1), m.group(2), m.group(3)
            chunk = "".join(render(body, **{**ns, var: it})
                            for it in (ns.get(lst) or []))
            template = template[:m.start()] + chunk + template[m.end():]
            continue
        m = _IF_RE.search(template)
        if m:
            rest_start = m.end()
            rest = template[rest_start:]
            depth, end_abs, end_after = 1, None, None
            for tok in _IF_DEPTH_RE.finditer(rest):
                depth += 1 if tok.group(1).startswith("if") else -1
                if depth == 0:
                    end_abs = rest_start + tok.start()   # where {% endif %} begins
                    end_after = rest_start + tok.end()   # where it ends
                    break
            if end_abs is None:
                raise ValueError("unbalanced {% if %} in prompt")
            # Slice by the matched token's span (not a hardcoded tag length) so
            # that {%endif%} / {%  endif  %} behave exactly like {% endif %}.
            block = template[rest_start:end_abs]
            # Top-level branch markers only: a nested {% if %} branch belongs to
            # its own if and is processed in a later pass.
            markers, depth, pos = [], 0, 0
            for mk in _BRANCH_RE.finditer(block):
                for tok in _IF_DEPTH_RE.finditer(block, pos, mk.start()):
                    depth += 1 if tok.group(1).startswith("if") else -1
                pos = mk.end()
                if depth == 0:
                    markers.append(mk)
            chosen = None
            if _eval_cond(m.group(1).strip(), ns):
                chosen = block[:markers[0].start()] if markers else block
            else:
                for i, mk in enumerate(markers):
                    end = markers[i + 1].start() if i + 1 < len(markers) else len(block)
                    kind = mk.group(1)
                    if kind == "else" or _eval_cond(kind[5:].strip(), ns):
                        chosen = block[mk.end():end]
                        break
            template = template[:m.start()] + (chosen or "") + template[end_after:]
            continue
        template = re.sub(r"\{\{\s*([\w.]+)\s*\}\}",
                          lambda mm: str(ns.get(mm.group(1), "")), template)
        if template == prev:
            break
    else:
        print("warning: render() hit its 12-pass cap; output may be "
              "partially unrendered", file=sys.stderr)
    return template


class _LLMResponseError(RuntimeError):
    """A 200 response without usable JSON (empty content / not JSON)."""


def _llm_json(text: str) -> dict:
    """Parse the model's reply: strip code fences, JSON, then the first
    {...} block as a last resort. Raises _LLMResponseError."""
    if not text:
        raise _LLMResponseError("LLM returned empty content")
    if text.startswith("```"):
        text = re.sub(r"^```[a-z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        r = json.loads(text)
        return r if isinstance(r, dict) else {}
    except json.JSONDecodeError:
        pass
    # non-greedy: prose with several JSON objects (e.g. two {...} blocks)
    # used to make \{.*\} span the whole text and crash
    m = re.search(r"\{.*?\}", text, re.S)
    if m:
        try:
            r = json.loads(m.group(0))
            return r if isinstance(r, dict) else {}
        except json.JSONDecodeError:
            pass
    raise _LLMResponseError(f"LLM response is not JSON: {text[:200]!r}")


def make_llm(api_base: str, api_key: str, model: str, usage_out=None):
    """OpenAI-compatible chat completions -> JSON dict (urllib only).

    usage_out: optional list; every parsed response's "usage" dict is
    appended for token accounting (used by scripts/jev_benchmark.py).
    """

    def llm(prompt: str) -> dict:
        last_err = None
        # attempt 0: request strict JSON (response_format=json_object).
        # attempt 1: plain request, once, with backoff — covers servers that
        # reject/ignore response_format (4xx), transient failures (5xx,
        # timeout, connection errors) and a 200 with an unusable body.
        for attempt in range(2):
            payload = {
                "model": model,
                "temperature": 0,
                "messages": [{"role": "user", "content": prompt}],
            }
            if attempt == 0:
                payload["response_format"] = {"type": "json_object"}
            if attempt > 0:
                time.sleep(2.0 * attempt)
            req = urllib.request.Request(
                api_base.rstrip("/") + "/chat/completions",
                data=json.dumps(payload).encode(),
                headers={"Content-Type": "application/json",
                         "Authorization": f"Bearer {api_key}"})
            try:
                with urllib.request.urlopen(req, timeout=120) as resp:
                    data = json.loads(resp.read().decode())
                if usage_out is not None:
                    usage_out.append(data.get("usage") or {})
                content = data["choices"][0]["message"].get("content")
                return _llm_json((content or "").strip())
            except urllib.error.HTTPError as e:
                # read the body: "HTTP 401: invalid api key" beats "HTTP 401"
                body = e.read().decode("utf-8", errors="replace")[:200]
                last_err = RuntimeError(f"HTTP {e.code}: {body}")
            except urllib.error.URLError as e:
                last_err = RuntimeError(f"connection error: {e.reason}")
            except _LLMResponseError as e:
                last_err = e
            except (KeyError, TypeError, IndexError,
                    json.JSONDecodeError) as e:
                last_err = RuntimeError(f"unexpected response shape: {e!r}")
        raise RuntimeError(f"LLM call failed after 2 attempts: {last_err}") \
            from last_err
    return llm


# ===========================================================================
# demo data: datasets/rodi/sigkdd_renamed (real RODI subset)
#   tables from dump.sql, classes from ontology.ttl
# ===========================================================================

ONTOLOGY_CLASSES = [
    "ACM_SIGKDD", "Abstract", "Author", "Author_of_paper",
    "Author_of_paper_student", "Award", "Best_Applications_Paper_Award",
    "Best_Paper_Awards_Committee", "Best_Research_Paper_Award",
    "Best_Student_Paper_Award", "Best_Student_Paper_Supporter",
    "Bronze_Supporter", "Committee", "Conference", "Conference_hall",
    "Deadline", "Deadline_Abstract_Submission",
    "Deadline_Author_notification", "Deadline_Paper_Submission", "Document",
    "Exhibitor", "Fee", "General_Chair", "Gold_Supporter", "Hotel",
    "Invited_Speaker", "Listener", "Main_office", "Organizator",
    "Organizing_Committee", "Organizing_Committee_member", "Paper", "Person",
    "Place", "Platinum_Supporter", "Program_Chair", "Program_Committee",
    "Program_Committee_member", "Registration_Non-Member",
    "Registration_SIGKDD_Member", "Registration_SIGMOD_Member",
    "Registration_Student", "Registration_fee", "Review", "Silver_Supporter",
    "Speaker", "Sponzor", "Sponzor_fee", "Webmaster",
]

TABLES = [
    "authors", "conferences", "papers", "hotels", "committees",
    "author_papers", "best_paper_awards_committs", "deadline_abstract_submiss",
    "sponzor_fees", "registration_sigkdd_members", "e_mails",
    "speaker_document",
]


def build(jev: bool, llm=None):
    """The real retriever -> (matcher, namer) composition used by main().

    Extracted so scripts/jev_test.py and tests/test_run_components.py test
    the ACTUAL wiring instead of re-building objects by hand (audit finding
    7: the old wiring test could not fail when main()'s wiring broke).
    """
    retriever = Retriever()
    matcher = JevMatcher(retriever=retriever) if jev \
        else Matcher(retriever=retriever, llm=llm)
    namer = Namer(llm=llm)
    return retriever, matcher, namer


def main() -> None:
    ap = argparse.ArgumentParser(
        description="Minimal runner for the LLM4VKG components "
                    "(retriever, matcher, namer) - issue #7.")
    ap.add_argument("--llm", action="store_true",
                    help="call a real LLM (OpenAI-compatible) with the "
                         "authors' verbatim prompts; needs LLM4VKG_API_KEY")
    ap.add_argument("--jev", action="store_true",
                    help="back the matcher with the TypeSafe Jev (System One) "
                         "API instead of the classic LLM chain; needs "
                         "TYPESAFE_API_KEY (issue #13). The namer still uses "
                         "--llm when both flags are given.")
    args = ap.parse_args()

    llm = None
    if args.llm:
        api_base = os.environ.get("LLM4VKG_API_BASE", "https://yunwu.ai/v1")
        api_key = os.environ.get("LLM4VKG_API_KEY", "")
        model = os.environ.get("LLM4VKG_MODEL", "gpt_4o")
        if not api_key:
            sys.exit("LLM4VKG_API_KEY is required in --llm mode")
        llm = make_llm(api_base, api_key, model)

    if args.jev and not os.environ.get("TYPESAFE_API_KEY"):
        sys.exit("TYPESAFE_API_KEY is required in --jev mode")

    retriever, matcher, namer = build(args.jev, llm)
    mode = ("Jev System One (issue #13)" if args.jev
            else "LLM" if llm else "deterministic (stdlib only)")

    line = "=" * 70
    thin = "-" * 70
    print(line)
    print(" LLM4VKG component runner (issue #7)")
    print(f" data: datasets/rodi/sigkdd_renamed | mode: {mode}")
    print(line)
    print()
    print("ANSWER - form of each component in the authors' code:")
    print("  1. Retriever : CLASS   (SentenceSimilarity; pipeline: method _retrive_topk)")
    print("  2. Matcher   : METHOD  (OntologyCompletion._predict_matching_label_v2)")
    print("                  dict in / dict out, wraps a langchain chain")
    print("  3. Namer     : CHAIN   (chain_generate_name) .invoke(dict) -> {'name': ...}")
    print()

    # ------------------------------------------------------------------ [1/3]
    print(thin)
    print("[1/3] RETRIEVER - class")
    print(thin)
    print("  call:")
    print('    retriever = Retriever()   # authors: SentenceSimilarity("all-MiniLM-L6-v2")')
    print('    top = retriever.find_top_k("authors", ONTOLOGY_CLASSES, k=5)')
    top = retriever.find_top_k("authors", ONTOLOGY_CLASSES, k=5)
    print("  result:")
    print(f"    authors -> {[(n, round(s, 3)) for n, s in top]}")
    print()

    # ------------------------------------------------------------------ [2/3]
    print(thin)
    print("[2/3] MATCHER - class method wrapping a langchain chain")
    print(thin)
    print("  call (authors' chain_match.invoke contract):")
    print('    matcher = Matcher()')
    print('    r = matcher.invoke({"source_concept": "authors",')
    print('                        "target_concepts": [top-5 candidates]})')
    r = matcher.invoke({"source_concept": "authors",
                        "target_concepts": [n for n, _ in top]})
    print("  result:")
    print(f"    authors -> {json.dumps(r)}")
    print()

    # ------------------------------------------------------------------ [3/3]
    print(thin)
    print("[3/3] NAMER - langchain chain")
    print(thin)
    print("  call (authors' chain_generate_name.invoke contract):")
    print("    namer = Namer()")
    print("    # moderately matching: name a new subclass under the matched parent")
    print('    namer.invoke({"source_DB_concept": "author_papers",')
    print('                  "target_Ontology_concept": "Author_of_paper"})')
    r1 = namer.invoke({"source_DB_concept": "author_papers",
                       "target_Ontology_concept": "Author_of_paper"})
    print(f"    -> {json.dumps(r1)}")
    print("    # mismatched: name a brand-new class")
    print('    namer.invoke({"source_DB_concept": "e_mails"})')
    r2 = namer.invoke({"source_DB_concept": "e_mails"})
    print(f"    -> {json.dumps(r2)}")
    print()

    # ------------------------------------------------------------- pipeline
    print(thin)
    print("PIPELINE (retriever -> matcher -> namer), as in run_ontology_completion():")
    print(thin)
    hdr = f"  {'table':<28} {'label':<20} {'target concept':<28} {'namer output'}"
    print(hdr)
    print(f"  {'-' * 28} {'-' * 20} {'-' * 28} {'-' * 12}")
    for table in TABLES:
        top = retriever.find_top_k(table, ONTOLOGY_CLASSES, k=5)
        m = matcher.invoke({"source_concept": table,
                            "target_concepts": [n for n, _ in top]})
        if m["label"] == "moderately matching":
            n = namer.invoke({"source_DB_concept": table,
                              "target_Ontology_concept": m["target_concept"]})["name"]
        elif m["label"] == "mismatched":
            n = namer.invoke({"source_DB_concept": table})["name"]
        else:
            n = "-"
        print(f"  {table:<28} {m['label']:<20} "
              f"{str(m['target_concept']):<28} {n}")
    print()
    print("Done. Add --llm (with LLM4VKG_API_KEY) to use a real LLM with the")
    print("authors' verbatim prompts instead of the deterministic stand-ins.")


if __name__ == "__main__":
    main()
