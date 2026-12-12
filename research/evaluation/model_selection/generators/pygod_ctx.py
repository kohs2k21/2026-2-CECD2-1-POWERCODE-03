"""Contextual outliers of PyGOD (`gen_contextual_outlier`, after Ding et al. 2019, DOMINANT), for sub-type 4-b.

Source: GitHub pygod-team/pygod, commit 8d05a181ca2f4ac61049893351d2b86e86dd67c6, file
`pygod/generator/outlier_generator.py` (5,063 bytes, sha256
5d68585454ddb1a84987055c80328d14c1266b01a25b375e21f0d5ebc8760855), function `gen_contextual_outlier(data, n, k, seed)`:
pick n nodes; for each, draw k candidate nodes (`torch.randperm(num_nodes)[:k]`), take the candidate whose attributes
are farthest from the node's (Euclidean, `torch.cdist` + `argmax`) and substitute the node's attributes by the
candidate's, in place and in order (a later node may draw an already substituted one). Each substituted value is a
real value of the data; what breaks is its fit to the node's context (its place in the graph).

Here (4-b): a node = an eligible row of one key (an S row that is a later row of a multi-row transaction, the FM row
set), its attribute = elapsed (ms), its context = its place in the transaction (the transaction-start offset of the FM
pair, untouched). The nodes = the rows of the event interval; the candidates come from every eligible row of the key
in the placing segment (the upstream graph = the key's rows). k is upstream's own parameter (no default upstream);
the points are set by a rule written before the tuning run, from a training-segment simulation (protocol cell
`pointChoice`).

Licence (upstream, BSD 2-Clause):

    BSD 2-Clause License

    Copyright (c) 2023, pygod-team
    All rights reserved.

    Redistribution and use in source and binary forms, with or without modification, are permitted provided that the
    following conditions are met:

    1. Redistributions of source code must retain the above copyright notice, this list of conditions and the
       following disclaimer.

    2. Redistributions in binary form must reproduce the above copyright notice, this list of conditions and the
       following disclaimer in the documentation and/or other materials provided with the distribution.

    THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES,
    INCLUDING, BUT NOT LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE
    DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL,
    SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR
    SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY,
    WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE
    USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.

Random draws: upstream uses torch's generator; here numpy draws the same structure (a permutation per node, its first
k); the substitution rule itself is the upstream one (`substitute`, compared with the upstream function in
tests/test_pygod_ctx.py when PYGOD_UPSTREAM_FILE is given).
"""
from __future__ import annotations

import numpy as np

# candidates per outlier node (upstream k): points from the rule in protocol cell pointChoice (both cells: the
# (elapsed, result) cell's training simulation gave the same k by the same rule, written before it)
K_POINTS = {"hard": 3, "medium": 4, "easy": 6}
RESULT_TYPE = "feature_mismatch_contextual_result"
TYPES = frozenset({"feature_mismatch_contextual", RESULT_TYPE})
# the (elapsed, result) cell: the node's attribute vector is (elapsed, failed 0/1); the farthest candidate's whole
# vector is copied, so with elapsed the row takes the candidate's result block (status and its count columns)
RESULT_COLUMNS = ("status", "successCount", "errorCount", "totalCount")


def substitute(x: np.ndarray, outlier_idx, candidate_idx) -> np.ndarray:
    """The upstream loop of `gen_contextual_outlier` with the draws given: for every outlier node i (in order) and its
    candidate list, x[i] = x[j] with j the candidate farthest from x[i] (Euclidean over the attribute columns; the
    first one on ties, as argmax). In place on a copy; `x` is (nodes,) or (nodes, attributes)."""
    out = np.array(x, dtype="float64", copy=True)
    two_d = out.ndim == 2
    for i, candidates in zip(outlier_idx, candidate_idx):
        candidates = np.asarray(candidates, dtype=int)
        diff = out[candidates] - out[i]
        dist = np.sqrt((diff ** 2).sum(axis=1)) if two_d else np.abs(diff)
        out[i] = out[candidates[int(np.argmax(dist))]]
    return out


def substitute_source(x: np.ndarray, outlier_idx, candidate_idx) -> np.ndarray:
    """The same loop as `substitute`, returning for every node the ORIGINAL node its vector comes from (a node not
    drawn keeps itself; a later outlier that picks an already substituted node gets that node's source), so that
    `x[substitute_source(...)] == substitute(...)` and columns outside the distance can be copied along."""
    out = np.array(x, dtype="float64", copy=True)
    source = np.arange(len(out))
    two_d = out.ndim == 2
    for i, candidates in zip(outlier_idx, candidate_idx):
        candidates = np.asarray(candidates, dtype=int)
        diff = out[candidates] - out[i]
        dist = np.sqrt((diff ** 2).sum(axis=1)) if two_d else np.abs(diff)
        j = candidates[int(np.argmax(dist))]
        out[i] = out[j]
        source[i] = source[j]
    return source


def standardize(attributes: np.ndarray) -> np.ndarray:
    """Columns as z-scores over the given nodes (a constant column -> 0), so elapsed (ms) and failed (0/1) weigh alike
    in the Euclidean distance. Upstream takes the attributes as given; this scaling is ours (protocol cell note)."""
    a = np.asarray(attributes, dtype="float64")
    sd = a.std(axis=0)
    return np.where(sd > 0, (a - a.mean(axis=0)) / np.where(sd > 0, sd, 1.0), 0.0)


def draw_candidates(rng: np.random.Generator, nodes: int, outliers: int, k: int) -> list[np.ndarray]:
    """Per outlier node the first k of a fresh permutation of all nodes (upstream `torch.randperm(num_nodes)[:k]`)."""
    return [rng.permutation(nodes)[:k] for _ in range(outliers)]


def strength_rule(level: str, event_type: str = "feature_mismatch_contextual") -> str:
    if event_type == RESULT_TYPE:
        return (f"PyGOD gen_contextual_outlier on (elapsed, failed), k = {K_POINTS[level]} candidates per row "
                "(farthest vector substituted, result block copied)")
    return f"PyGOD gen_contextual_outlier, k = {K_POINTS[level]} candidates per row (farthest elapsed substituted)"
