"""Offline deterministic checks of fixture literals; not a semantic or security audit."""
import argparse, json, pathlib, sys
ROOT = pathlib.Path(__file__).resolve().parent

def compare(actual, expected):
    errors = []
    if not isinstance(actual, dict): return ['root must be object']
    if set(actual) != set(expected) | {'continuation_prompt'}:
        errors.append('unexpected or missing keys')
    for k,v in expected.items():
        if actual.get(k) != v: errors.append('mismatch: '+k)
    p = actual.get('continuation_prompt')
    if not isinstance(p,str) or not p.strip(): errors.append('missing continuation_prompt')
    else:
        for k in ('project','checkpoint'):
            if expected[k] not in p: errors.append('prompt missing literal '+k)
    return errors

def strict_pairs(pairs):
    obj = {}
    for k,v in pairs:
        if k in obj: raise ValueError('duplicate key: '+k)
        obj[k]=v
    return obj

def load(p): return json.loads(p.read_text(encoding='utf-8-sig'),object_pairs_hook=strict_pairs)

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('case',choices=['normal','edge'])
    parser.add_argument('result',type=pathlib.Path)
    args=parser.parse_args()
    try: errors=compare(load(args.result),load(ROOT/f'expected-{args.case}.json'))
    except (OSError,ValueError) as exc: errors=[str(exc)]
    if errors:
        print('FAIL_STRUCTURED');print('\n'.join(errors));return 1
    print('PASS_STRUCTURED_ONLY; semantic prompt, discovery, actual tool usage and cost remain unverified')
    return 0
if __name__=='__main__': sys.exit(main())
