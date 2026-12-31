# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Compare new faces against a fixed snapshot of known people and avatars."""
from typing import NamedTuple

import numpy as np

from crustel.analysis.face_query import name_key

UNSORTED = {"未分類", "unclassified", "unsorted", "non classé", "nicht zugeordnet", "미분류", "未分类"}
MIN_SCORE = .85
MIN_GAP = .04


def unsorted(name):
    return name_key(name) in UNSORTED


class Example(NamedTuple):
    group: int
    vector: np.ndarray
    outfit: object = None
    trust: int = 0  # +1 manual correction, 0 existing, -1 automatic


class Candidate(NamedTuple):
    face_id: int
    target: int
    score: float
    gap: float
    automatic: bool


def rank(examples, queries):
    """Yield per-group head and outfit-adjusted scores in bounded batches."""
    examples = sorted(examples, key=lambda e: e.group)
    if not examples:
        return
    groups, offsets = np.unique([e.group for e in examples], return_index=True)
    vectors = np.stack([e.vector for e in examples]).astype(np.float32)
    vectors /= np.maximum(np.linalg.norm(vectors, axis=1, keepdims=True), 1e-8)
    bias = np.array([.01 if e.trust > 0 else -.06 if e.trust < 0 else 0 for e in examples], np.float32)
    clothed = [i for i, e in enumerate(examples) if e.outfit is not None]
    if clothed:
        outfits = np.stack([examples[i].outfit for i in clothed]).astype(np.float32)
    for start in range(0, len(queries), 64):
        batch = queries[start:start+64]
        heads = np.stack([e.vector for e in batch]).astype(np.float32)
        heads /= np.maximum(np.linalg.norm(heads, axis=1, keepdims=True), 1e-8)
        scores = np.clip(heads @ vectors.T + bias, -1, 1)
        person_scores = np.maximum.reduceat(scores, offsets, axis=1)
        if clothed:
            for i, query in enumerate(batch):
                if query.outfit is not None:
                    # Clothing can demote an inconsistent example, never rescue a weak face.
                    agreement = np.einsum("ij,j->i", outfits, query.outfit)
                    scores[i, clothed] -= .12 * np.clip(1 - agreement, 0, 1)
        for raw, adjusted in zip(person_scores, np.maximum.reduceat(scores, offsets, axis=1)):
            yield dict(zip(groups.tolist(), raw.tolist())), dict(zip(groups.tolist(), adjusted.tolist()))


def best(scores):
    winner = max(scores, key=scores.get)
    second = max((s for g, s in scores.items() if g != winner), default=0.)
    return winner, scores[winner], scores[winner] - max(0., second)


def identify(names, head, adjusted):
    people = {}
    for group, score in head.items():
        person = name_key(names[group])
        people[person] = max(people.get(person, 0.), score)
    person, score, gap = best(people)
    if score < .88 or gap < MIN_GAP:
        return None, None
    choices = {g: s for g, s in adjusted.items() if name_key(names[g]) == person}
    group, confidence, margin = best(choices)
    if len(choices) == 1 or (confidence >= MIN_SCORE and margin >= MIN_GAP):
        return person, group
    return person, None
