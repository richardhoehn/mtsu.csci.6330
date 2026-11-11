#!/usr/bin/env python3
"""Collect benchmark CSV shards into one unchanged-schema results file."""
import argparse
import csv
import glob
from pathlib import Path
import subprocess
import sys

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('inputs',nargs='+',help='CSV paths or quoted glob patterns')
    p.add_argument('--output',required=True)
    p.add_argument('--require-full',action='store_true',help='Require the entire 32,000-cell study before publishing the merged CSV')
    a=p.parse_args()
    output=Path(a.output).resolve()
    temp=output.with_name(output.name+'.tmp')
    if output.exists()or temp.exists():p.error('Output or temporary output exists; choose a new name.')
    paths=set()
    for pattern in a.inputs:
        found=glob.glob(pattern)
        if not found:p.error(f'No files match {pattern}')
        paths.update(Path(x).resolve()for x in found)
    output.parent.mkdir(parents=True,exist_ok=True)
    fields=None;count=0;seen=set()
    try:
        with temp.open('x',newline='')as target:
            writer=None
            for path in sorted(paths):
                with path.open(newline='')as source:
                    reader=csv.DictReader(source)
                    if fields is None:
                        fields=reader.fieldnames
                        if not fields or not {'run_id','stops','seed','repetition','model','status'}.issubset(fields):
                            raise ValueError(f'Not a compatible results file: {path}')
                        writer=csv.DictWriter(target,fieldnames=fields);writer.writeheader()
                    elif reader.fieldnames!=fields:raise ValueError(f'CSV header differs: {path}')
                    for row in reader:
                        key=tuple(row[k]for k in ['run_id','stops','seed','repetition','model'])
                        if key in seen:raise ValueError(f'Duplicate execution: {key}')
                        seen.add(key);writer.writerow(row);count+=1
        if a.require_full:
            audit=Path(__file__).resolve().with_name('audit_full_coverage.py')
            checked=subprocess.run([sys.executable,str(audit),str(temp)],text=True,capture_output=True)
            print(checked.stdout,end='')
            if checked.returncode:raise ValueError('Full-coverage check failed; no merged output was published.')
        temp.replace(output)
    except Exception as exc:
        temp.unlink(missing_ok=True)
        print(str(exc),file=sys.stderr)
        return 1
    print(f'Saved {count} rows from {len(paths)} files to {output}')
    return 0

if __name__=='__main__':raise SystemExit(main())
