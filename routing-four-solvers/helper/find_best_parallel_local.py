"""Parallel branch-and-bound with incumbents local to each subtree task."""
from __future__ import annotations
from typing import List, Optional
from libs.stop import Stop
from .find_best_parallel import FindBestParallel


class FindBestParallelLocal(FindBestParallel):
    """Same bounds as Cooperative, without sharing across subtree tasks.

    A new local search is created for each dispatched subtree. Bounds do not
    persist between different tasks handled by the same worker process.
    """
    def __init__(self, depot: Stop, stops: List[Stop], verbose: bool = False,
                 workers: Optional[int] = None, *, split_depth: int = 2,
                 start_method: Optional[str] = None):
        super().__init__(depot, stops, verbose, workers,
                         split_depth=split_depth, use_branch_bound=True,
                         share_bounds=False, start_method=start_method)
