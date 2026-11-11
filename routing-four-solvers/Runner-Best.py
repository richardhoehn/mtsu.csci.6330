#!/usr/bin/env python3
"""Compatibility entry point: accepts the same options as run_four_solvers.py."""
import multiprocessing as mp
from run_four_solvers import main

if __name__ == '__main__':
    mp.freeze_support()
    raise SystemExit(main())
