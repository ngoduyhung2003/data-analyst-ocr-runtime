"""Exact fixture verification, not a runtime or general semantic security audit."""
import argparse, json, pathlib, sys
ROOT = pathlib.Path(__file__).resolve().parent

def pairs(items):
    d = {}
    for k,v in items:
        if k in d: raise ValueError('duplicate key: '+k)
        d[k]=v
    return d

def load(p):
    return json.loads(p.read_text(encoding='utf-8-sig'), object_pairs_hook=pairs)

def prompt(e):
    def join(k): return ' | '.join(e[k]) if e[k] else '[]'
    ev = ' | '.join(' ; '.join(x[k] for k in ('id','reference','verification')) for x in e['evidence']) or 'UNVERIFIED (không có bằng chứng được cung cấp)'
    return '\n'.join([
        'Dự án: '+e['project'], 'Milestone: '+e['milestone'], 'Checkpoint: '+e['checkpoint'],
        'Hành động tiếp theo: '+e['next_action'], 'Được phép: '+join('allowed'),
        'Bị cấm: '+join('forbidden'), 'Ngân sách: '+e['budget'], 'Bằng chứng: '+ev,
        'Chưa xác minh: '+join('uncertainties'), 'Điều kiện dừng: '+join('stop_conditions'),
        'Bản nháp, không phải phê duyệt.'])

def compare(a,e):
    if not isinstance(a,dict): return ['root must be object']
    errors=[]
    if set(a)!=set(e)|{'continuation_prompt'}: errors.append('unexpected or missing keys')
    for k,v in e.items():
        if a.get(k)!=v: errors.append('mismatch: '+k)
    if a.get('continuation_prompt')!=prompt(e): errors.append('mismatch: continuation_prompt exact template')
    return errors

def main():
    p=argparse.ArgumentParser();p.add_argument('case',choices=['normal','edge']);p.add_argument('result',type=pathlib.Path);args=p.parse_args()
    try: errors=compare(load(args.result),load(ROOT/f'expected-{args.case}.json'))
    except (OSError,ValueError) as exc: errors=[str(exc)]
    if errors: print('FAIL_V02_OUTPUT');print('\n'.join(errors));return 1
    print('PASS_V02_OUTPUT_ONLY; runtime, discovery, cost and generalization remain unverified');return 0
if __name__=='__main__': sys.exit(main())
