"""2D coordinates for the memory map.

PCA via a thin SVD in numpy. UMAP (McInnes et al.), t-SNE, and PaCMAP
(Wang et al., JMLR 2021) keep local neighborhoods that PCA can smear, but
umap-learn and pacmap pull numba, and TensorBoard / WizMap / Nomic Atlas /
Embedding Atlas are separate viewers aimed at millions of points. This
store is one user's memories (capped at a few thousand rows) and numpy is
already installed, so PCA is the local projector: deterministic once each
component's sign is anchored, no extra process.
"""
from __future__ import annotations

import numpy as np


def project_pca(matrix: np.ndarray) -> np.ndarray:
    """
    Return (n, 2) coordinates in [-1, 1].

    The sign of each principal axis is flipped so its largest-magnitude
    loading is positive. That removes the arbitrary SVD sign flip, which
    would otherwise jump the map between requests.
    """
    data = np.asarray(matrix, dtype=np.float64)
    if data.ndim != 2 or data.shape[0] == 0:
        return np.zeros((0, 2), dtype=np.float64)
    n, dim = int(data.shape[0]), int(data.shape[1])
    if n == 1 or dim == 0:
        return np.zeros((n, 2), dtype=np.float64)
    centered = data - data.mean(axis=0, keepdims=True)
    # Economy SVD. Rows are samples. vt rows are principal axes.
    _u, _s, vt = np.linalg.svd(centered, full_matrices=False)
    rank = int(vt.shape[0])
    axes = 2 if rank >= 2 else 1
    comps = np.array(vt[:axes], dtype=np.float64, copy=True)
    for row in range(comps.shape[0]):
        pivot = int(np.argmax(np.abs(comps[row])))
        if comps[row, pivot] < 0.0:
            comps[row] *= -1.0
    coords = centered @ comps.T
    if coords.shape[1] == 1:
        coords = np.concatenate([coords, np.zeros((n, 1), dtype=np.float64)], axis=1)
    peak = float(np.max(np.abs(coords))) if coords.size else 0.0
    if peak > 0.0:
        coords = coords / peak
    return coords
