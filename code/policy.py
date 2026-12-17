"""Finite-horizon language-directed tool policy. Standard library only."""

import math
import re
from collections import Counter

# One document per action or goal, written independently of case and ad IDs.
GOALS = {
    "benchmark": "past report stronger benchmark peer target engagement extract usable comparison click reference",
    "creative": "creative artwork placement image phone cue video actual sign-off caption which version match gallery ad copy shot",
    "comparison": "completed comparison changed test language isolate improvement claim credit randomized finding roster treatment lift",
    "forecast": "signed block contribution price whole project options reserved projected counts forecast combined rollout incentive",
    "design": "propose controlled future design comparison specify switch test next edit feasibility separate slot setup media experiment sample",
    "limits": "which approved allocations cap deadline commit budget balance room additional spend left available how much",
    "funnel": "why funnel outcome difference starts form submissions deck clicks installs qualified result disagree actual credit",
    "quality": "audit secondary percent limit check pending worst case tolerate protect cohort risk review floor failure cancellation",
    "breakdown": "breakdown market audience where efficient platform region assignment delivery differences device",
}
ACTIONS = {
    "brief": "brief goals success event campaign client",
    "retrieve": "retrieve dated records evidence cutoff reports assignment deliveries",
    "measure": "metrics costs secondary check outcomes count price audit qualifying",
    "inspect": "inspect creative visual ad copy language artwork opening footage signed clearance timestamp",
    "compare": "comparison audit experiment arms claim isolation test changed lift",
    "benchmark": "benchmark reference peer compare engagement window archive extract",
    "allocate": "forecast economics optimize allocation objective caps budget decide placement",
    "propose": "propose future experiment control idea creative test design price review dates",
    "validate": "finish validate decision reconcile citations balance",
}


def tokens(text):
    return re.findall(r"[^\W_]+", text.casefold())


class Ranker:
    """TF-IDF cosine nearest prototype. The vocabulary and IDFs are fitted at startup."""

    def __init__(self, documents):
        df = Counter(
            k for text in documents.values() for k in sorted(set(tokens(text)))
        )
        self.idf = {
            k: 1 + math.log((1 + len(documents)) / (1 + v)) for k, v in df.items()
        }
        self.vectors = {k: self.vector(tokens(t)) for k, t in documents.items()}

    def vector(self, words):
        v = {
            k: self.idf[k] * (1 + math.log(n))
            for k, n in Counter(words).items()
            if k in self.idf
        }
        norm = math.sqrt(sum(a * a for a in v.values())) or 1
        return {k: a / norm for k, a in v.items()}

    def predict(self, text, allowed=None):
        v = self.vector(tokens(text))
        scores = {
            k: round(sum(w * vec.get(t, 0) for t, w in v.items()), 6)
            for k, vec in self.vectors.items()
            if allowed is None or k in allowed
        }
        return max(scores, key=scores.get), scores


INTENT = Ranker(GOALS)
TOOLS = Ranker(ACTIONS)


class Local:
    model = "local-tfidf-policy-v1"

    def __init__(self):
        self.calls = []

    def infer(self, ranker, text, choices=None):
        action, scores = ranker.predict(text, choices)
        self.calls.append(
            dict(
                model=self.model,
                kind="tool"
                if ranker is TOOLS
                else "focus"
                if ranker is INTENT
                else "treatment",
                word_features=len(tokens(text)),
                tied=list(scores.values()).count(scores[action]) > 1,
                scores=scores,
                selected=action,
            )
        )
        return action

    def select(self, allowed, question, observation):
        return self.infer(TOOLS, question + " " + observation, allowed), {}
