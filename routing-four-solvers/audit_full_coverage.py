#!/usr/bin/env python3
"""Check the intended stops 5–20 x seeds 0–99 x repeats 0–4 x 4 methods grid."""
import argparse
import csv
from collections import defaultdict
import glob
from pathlib import Path

METHODS=['Sequential','Parallel','ParallelLocalBB','Cooperative']

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('inputs',nargs='+')
    a=p.parse_args()
    paths=set()
    for pattern in a.inputs:
        found=glob.glob(pattern)
        if not found:p.error(f'No files match {pattern}')
        paths.update(Path(x).resolve()for x in found)
    cells=defaultdict(list)
    failed=[]
    experiments=set()
    for path in sorted(paths):
        with path.open(newline='')as f:
            for row in csv.DictReader(f):
                key=(int(row['stops']),int(row['seed']),int(row['repetition']),row['model'])
                if row['status']=='ok':
                    cells[key].append(row)
                    experiments.add(row['experiment_key'])
                else:failed.append(key)
    expected={(n,s,r,m)for n in range(5,21)for s in range(100)for r in range(5)for m in METHODS}
    missing=expected-set(cells)
    extra=set(cells)-expected
    duplicates={k:len(v)for k,v in cells.items()if len(v)>1}
    conflicts=[]
    for n in range(5,21):
        for seed in range(100):
            solutions={(row['route'],float(row['reward_max']))
                       for r in range(5)for m in METHODS
                       for row in cells.get((n,seed,r,m),[])}
            if len(solutions)>1:conflicts.append((n,seed))
    print('Expected cells:',len(expected))
    print('Present successful cells:',len(expected & set(cells)))
    print('Missing cells:',len(missing))
    print('Duplicate cells:',len(duplicates))
    print('Unexpected cells:',len(extra))
    print('Failed/mismatched records:',len(failed))
    print('Route/profit conflicts across methods/repeats:',len(conflicts))
    print('Distinct experiment configurations:',len(experiments))
    for label,items in [('Missing',sorted(missing)),('Duplicated',sorted(duplicates)),('Unexpected',sorted(extra)),('Failed',failed),('Conflicting scenarios',conflicts)]:
        if items:print(label,'first 20:',items[:20])
    complete=not(missing or duplicates or extra or failed or conflicts)and len(experiments)==1
    print('Full study complete:',complete)
    return 0 if complete else 1

if __name__=='__main__':raise SystemExit(main())
