#!/usr/bin/env python3
import argparse, csv, itertools, math, re, sys
from pathlib import Path

PAT = re.compile(r'(2028|2032)_(spring|summer)_C(\d+)_BAT([01])_MIT([01])(?:_S(\d+))?(?:\.m_powermodels_audit\.csv|\.csv)$', re.I)
CASE_PAT = re.compile(r'(2028|2032)_(spring|summer)_C(\d+)(?:_BAT([01]))?_MIT([01])(?:_S(\d+))?\.m$', re.I)
KEY = ['year','season','contingency','battery','mitigation','stage']
META = ['outage_element_ids','outage_comparison_status','convergence_status','islanding_status','disconnected_MW','redispatch_actions','pv_voltage_actions','transformer_tap_actions','num_redispatch_actions','num_pv_voltage_actions','num_transformer_tap_actions','matpower_file']
RESULT = ['min_voltage_pu','min_voltage_bus','max_voltage_pu','max_voltage_bus','max_branch_loading_pct','max_loading_branch','violation_count','limit_violations','previous_violation_new_values']
FIELDS = KEY + ['project_configuration','run_classification','audit_status','source_file'] + META + RESULT

def number(s):
    try:
        x = float(str(s).strip().rstrip('%'))
        return x if math.isfinite(x) else None
    except (ValueError, TypeError):
        return None

def read_csv(path):
    with path.open(newline='', encoding='utf-8-sig') as f:
        return list(csv.DictReader(f))

def format_violation(r):
    t, i = r['Type'].strip().upper(), r['ID']
    loc, dest = r['BusOrFrom'], r['To']
    v1, v2, limit = r['Value1'], r['Value2'], r['LoadingOrLimit']
    if t == 'BUS':
        return f'Bus {i} ({loc}): {v1} pu (limit {limit} pu)'
    if t == 'BRANCH':
        return f'Branch {i} ({loc}-{dest}): {limit.rstrip("%")} % loaded'
    if t == 'GEN':
        return f'Gen {i} (bus {loc}): {limit}; P={v1} MW, Q={v2} MVAr'
    return f'{t} {i}: {limit} (values {v1}, {v2})'

def reactive_group(r, case):
    if r['Type'].strip().upper() != 'GEN' or case is None:
        return None
    try:
        g = case['gen'][case['gen_audit_ids'][int(r['ID'])]-1]
        bus = int(r['BusOrFrom'])
        q = number(r['Value2'])
        if int(r['ID']) < 1 or g[0] != bus or g[7] <= 0 or q is None:
            return None
        # Use the actual Q bounds, not the wording of the audit flag.
        side = 'Qmax' if q > g[3]+0.005 else 'Qmin' if q < g[4]-0.005 else None
        return (bus, side) if side else None
    except (ValueError, IndexError, KeyError):
        return None


def summarize(path, case=None):
    rows = read_csv(path)
    required = {'Type','ID','BusOrFrom','To','Value1','Value2','LoadingOrLimit','Violation'}
    if not rows or not required.issubset(rows[0]):
        raise ValueError('Empty audit or unexpected columns')
    buses, branches, violations = [], [], []
    unknown_flags = False
    groups = {}
    flagged_count = 0
    for r in rows:
        t = r['Type'].strip().upper()
        if t == 'BUS':
            v = number(r['Value1'])
            if v is not None: buses.append((v, r['ID']))
        if t == 'BRANCH':
            v = number(r['LoadingOrLimit'])
            if v is not None: branches.append((v, r['ID']))
        flag = r['Violation'].strip().lower()
        if flag in ('true','1','yes'):
            flagged_count += 1
            group = reactive_group(r, case)
            if group:
                groups.setdefault(group, []).append(r)
                # Preserve any simultaneous active-power violation.
                g = case['gen'][case['gen_audit_ids'][int(r['ID'])]-1]
                pg = number(r['Value1'])
                if pg is not None and (pg > g[8]+0.005 or pg < g[9]-0.005):
                    violations.append(f"Gen {r['ID']} (bus {group[0]}): P={pg:g} MW (limit {g[9]:g}-{g[8]:g} MW)")
            else:
                violations.append(format_violation(r))
        elif flag not in ('false','0','no'):
            unknown_flags = True
    for (bus, side), flagged in sorted(groups.items()):
        # Sum all online generators at the bus, including nonviolating units.
        units = [(i,case['gen'][j-1]) for i,j in case['gen_audit_ids'].items() if case['gen'][j-1][0]==bus and case['gen'][j-1][7]>0]
        audit = {r['ID'].strip(): r for r in rows if r['Type'].strip().upper()=='GEN'}
        values = [number(audit.get(str(i), {}).get('Value2')) for i,g in units]
        if any(v is None for v in values) or any(audit[str(i)]['BusOrFrom'].strip()!=str(bus) for i,g in units):
            violations.extend(format_violation(r) for r in flagged)
            continue
        q = sum(values)
        limit = sum(g[3 if side=='Qmax' else 4] for i,g in units)
        violations.append(f'Bus #: {bus}: Q generated: {q:.8g} MVAr Q limit: {limit:.8g} MVAr ({side})')
    out = {'violation_count': '' if unknown_flags else flagged_count,
           'limit_violations': '; '.join(violations + (['Some flags unknown'] if unknown_flags else [])) if violations or unknown_flags else 'None'}
    if buses:
        for label, fn in [('min',min),('max',max)]:
            v = fn(x[0] for x in buses)
            out[label+'_voltage_pu'] = v
            out[label+'_voltage_bus'] = '; '.join(i for x,i in buses if x == v)
    if branches:
        v = max(x[0] for x in branches)
        out['max_branch_loading_pct'] = v
        out['max_loading_branch'] = '; '.join(i for x,i in branches if x == v)
    return out

def elements(path):
    out = {}
    for r in read_csv(path):
        key = (r['Type'].strip().upper(), r['ID'].strip())
        if key in out:
            raise ValueError(f'Duplicate element ID: {key}')
        out[key] = r
    return out

def read_case(path):
    text = path.read_text(encoding='utf-8-sig')
    # Restore full numeric commented rows only inside equipment matrices.
    # Keep a separate map from actual MATLAB row IDs to original row IDs.
    result = {}
    for name, width in [('bus',13), ('gen',21), ('branch',13)]:
        match = re.search(r'^\s*mpc\.' + name + r'\s*=\s*\[(.*?)^\s*\]\s*;', text, re.S | re.M)
        if not match:
            raise ValueError(f'Missing mpc.{name}')
        rows, audit_ids = [], {}
        pending = ''
        def append_row(raw, commented=False):
            vals = [float(x) for x in raw.replace(',', ' ').split()]
            if len(vals) < width or not all(math.isfinite(x) for x in vals):
                raise ValueError(f'Invalid mpc.{name} row')
            if commented:
                if name == 'bus':
                    vals[1] = 4
                else:
                    vals[7 if name == 'gen' else 10] = 0
            rows.append(vals)
            if not commented:
                audit_ids[len(audit_ids)+1] = len(rows)
        for line in match[1].splitlines():
            stripped = line.strip()
            if stripped.startswith('%'):
                if name in ('bus','gen','branch'):
                    raw = stripped.lstrip('%').split('%',1)[0].strip().rstrip(';').strip()
                    try:
                        vals = [float(x) for x in raw.replace(',', ' ').split()]
                    except ValueError:
                        continue
                    if len(vals) >= width:
                        if pending.strip():
                            raise ValueError(f'Commented row inside unfinished mpc.{name} row')
                        append_row(raw, True)
                continue
            raw = line.split('%',1)[0].strip()
            if not raw: continue
            pending += ' ' + raw
            while ';' in pending:
                part, pending = pending.split(';',1)
                if part.strip(): append_row(part)
        if pending.strip(): append_row(pending)
        if not rows: raise ValueError(f'Empty mpc.{name}')
        result[name] = rows
        result[name+'_audit_ids'] = audit_ids
    return result


def paired(old, new, name):
    # Verify stable row identities using equipment attributes unaffected by mitigation.
    cols = (0,4,3,6,8,9) if name == 'gen' else (0,1,2,3,4,5,6,7)
    a,b = old[name],new[name]
    if len(a) != len(b) or any(tuple(x[i] for i in cols) != tuple(y[i] for i in cols) for x,y in zip(a,b)):
        raise ValueError(f'{name} row identities differ; cannot safely compare')
    return enumerate(zip(a,b),1)


def change(label, x, y, unit):
    return f'{label}: {x:g} -> {y:g} {unit} ({y-x:+.8g} {unit})'


def compare_cases(old,new,mw_tol,tap_tol):
    pg,taps = [],[]
    for i,(x,y) in paired(old,new,'gen'):
        if x[7] > 0 and y[7] > 0 and abs(y[1]-x[1]) > mw_tol:
            pg.append(change(f'GEN {i} (bus {x[0]:g})',x[1],y[1],'MW'))
    for i,(x,y) in paired(old,new,'branch'):
        t,u = x[8] or 1.0,y[8] or 1.0
        if x[10] > 0 and y[10] > 0 and abs(u-t) > tap_tol:
            taps.append(change(f'BRANCH {i} ({x[0]:g}-{x[1]:g})',t,u,'ratio'))
    return dict(redispatch_actions='; '.join(pg),transformer_tap_actions='; '.join(taps),num_redispatch_actions=len(pg),num_transformer_tap_actions=len(taps))


def followup_violations(before, after, old=None, new=None):
    a, b = elements(before), elements(after)
    results, groups = [], set()
    def mapped(t, i):
        if t not in ('GEN','BRANCH') or old is None or new is None:
            return i
        name = t.lower()
        original = old[name+'_audit_ids'].get(int(i))
        return next((str(k) for k,v in new[name+'_audit_ids'].items() if v == original), None)
    for (t,i), r in a.items():
        if r['Violation'].strip().lower() not in ('true','1','yes'):
            continue
        group = reactive_group(r, old)
        if group:
            groups.add(group)
            g = old['gen'][old['gen_audit_ids'][int(i)]-1]
            pg = number(r['Value1'])
            if pg is None or g[9]-0.005 <= pg <= g[8]+0.005:
                continue
        j = mapped(t,i)
        q = b.get((t,j))
        label = f'{t.title()} {i}'
        if not q or (r['BusOrFrom'],r['To']) != (q['BusOrFrom'],q['To']):
            results.append(label+': unavailable')
            continue
        if t == 'BUS':
            results.append(f"Bus {i}: {q['Value1']} pu (limit {r['LoadingOrLimit']} pu)")
        elif t == 'BRANCH':
            results.append(f"Branch {i} ({r['BusOrFrom']}-{r['To']}): {q['LoadingOrLimit'].rstrip('%')}% loaded")
        elif t == 'GEN' and group:
            results.append(f"Gen {i}: P={q['Value1']} MW (original limit {g[9]:g}-{g[8]:g} MW)")
        else:
            results.append(format_violation(q))
    for bus, side in sorted(groups):
        if new is None:
            results.append(f'Bus #: {bus}: Q generated: unavailable Q limit: unavailable ({side})')
            continue
        units = [(i,new['gen'][j-1]) for i,j in new['gen_audit_ids'].items() if new['gen'][j-1][0]==bus and new['gen'][j-1][7]>0]
        values = [number(b.get(('GEN',str(i)),{}).get('Value2')) for i,g in units]
        valid = bool(units) and all(v is not None for v in values) and all(number(b[('GEN',str(i))]['BusOrFrom'])==bus for i,g in units)
        total = f'{sum(values):.8g} MVAr' if valid else 'unavailable'
        limit = sum(g[3 if side=='Qmax' else 4] for i,g in units)
        results.append(f'Bus #: {bus}: Q generated: {total} Q limit: {limit:.8g} MVAr ({side})')
    return '; '.join(results) or 'None'


def compare_pv(before,after,old,new,tol):
    pv = {int(r[0]) for r in old['bus'] if r[1]==2} & {int(r[0]) for r in new['bus'] if r[1]==2}
    a,b = elements(before),elements(after)
    changes=[]
    for i in sorted(pv):
        key=('BUS',str(i))
        x,y = number(a[key]['Value1']),number(b[key]['Value1'])
        if x is None or y is None: raise ValueError(f'Missing voltage for PV bus {i}')
        if abs(y-x)>tol: changes.append(change(f'BUS {i}',x,y,'pu'))
    return dict(pv_voltage_actions='; '.join(changes),num_pv_voltage_actions=len(changes))


def outages(old,new):
    result=[]
    old_buses = {int(r[0]): r[1] for r in old['bus']}
    new_buses = {int(r[0]): r[1] for r in new['bus']}
    for i, kind in sorted(old_buses.items()):
        if kind != 4 and (i not in new_buses or new_buses[i] == 4):
            result.append(f'BUS {i}')
    for name,col in [('gen',7),('branch',10)]:
        for i,(x,y) in paired(old,new,name):
            if x[col]>0 and y[col]<=0: result.append(f'{name.upper()} {i}')
    return '; '.join(result)

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('folder', type=Path)
    p.add_argument('--n', type=int, required=True, help='Number of contingencies, numbered 1 through N')
    p.add_argument('--include-p0', action='store_true')
    p.add_argument('--mw-tol', type=float, default=1e-6)
    p.add_argument('--voltage-tol', type=float, default=1e-5)
    p.add_argument('--output', type=Path, default=Path('contingency_summary.csv'))
    p.add_argument('--tap-tol', type=float, default=1e-6)
    a = p.parse_args()
    if a.n < 0 or not a.folder.is_dir(): p.error('Supply a valid folder and nonnegative N')
    ids = range(0 if a.include_p0 else 1, a.n+1)
    files, cases = {}, {}
    stages = {c:set() for c in ids}
    for path in sorted(a.folder.iterdir()):
        m = CASE_PAT.fullmatch(path.name)
        if m:
            y,s,c,b,mit,stage = m.groups()
            battery = int(b) if b is not None else None
            target = cases
        else:
            m = PAT.fullmatch(path.name)
            if not m: continue
            y,s,c,b,mit,stage = m.groups()
            battery = int(b)
            target = files
        key = (int(y),s.lower(),int(c),battery,int(mit),int(stage) if stage else None)
        if key[2] not in stages: raise ValueError(f'Contingency outside requested range: {path}')
        if key in target: raise ValueError(f'Duplicate file key: {path}')
        target[key] = path
        stages[key[2]].add(key[-1])
    def select_case(y,s,c,b,mit,stage):
        specific = (y,s,c,b,mit,stage)
        shared = (y,s,c,None,mit,stage)
        return specific if specific in cases else shared

    count = missing = errors = 0
    with a.output.open('w',newline='',encoding='utf-8') as f:
        w = csv.DictWriter(f,fieldnames=FIELDS)
        w.writeheader()
        for c,y,s in itertools.product(ids,(2028,2032),('spring','summer')):
            for stage in sorted(stages[c] or {None},key=lambda x: -1 if x is None else x):
                for b,mit in itertools.product((0,1),repeat=2):
                    key = (y,s,c,b,mit,stage)
                    row = dict(zip(KEY,key))
                    row.update(project_configuration='With battery' if b else 'Without battery',run_classification=('As-requested' if b else 'Pre-project')+(', mitigated' if mit else ''),audit_status='Missing')
                    if key in files:
                        row['source_file']=files[key].name
                        try:
                            audit_case = cases.get(select_case(y,s,c,b,mit,stage))
                            model = None
                            if audit_case:
                                try:
                                    model = read_case(audit_case)
                                except (ValueError,OSError) as e:
                                    print(f'Warning: {key}: Q limits unavailable: {e}', file=sys.stderr)
                            row.update(summarize(files[key], model))
                            row['audit_status']='Available'
                            row.update(convergence_status='Converged', islanding_status='No', disconnected_MW=0)
                            intact = files.get((y,s,0,b,0,None))
                            if c == 0:
                                row['outage_comparison_status']='Intact'
                            elif intact and (not mit or (y,s,c,b,0,stage) in files):
                                try:
                                    summarize(intact)
                                    reference = files[(y,s,c,b,0,stage)]
                                    summarize(reference)
                                    removed = elements(intact).keys() - elements(reference).keys()
                                    row['outage_element_ids'] = '; '.join(f'{t} {i}' for t,i in sorted(removed))
                                    row['outage_comparison_status']='Missing records inferred from intact audit'
                                except (ValueError,OSError,KeyError,AttributeError) as e:
                                    row['outage_comparison_status']='Comparison error: '+str(e)
                        except (ValueError, OSError, KeyError, AttributeError) as e:
                            row['audit_status']='Read error: '+str(e)
                            errors += 1
                    else: missing += 1
                    case_key = select_case(y,s,c,b,mit,stage)
                    if case_key in cases:
                        row['matpower_file'] = cases[case_key].name
                    base = (y,s,c,b,0,stage)
                    case_base = select_case(y,s,c,b,0,stage)
                    intact_key = select_case(y,s,0,b,0,None)
                    if c and case_base in cases and intact_key in cases and (case_key in cases or key in files):
                        try:
                            row['outage_element_ids'] = outages(read_case(cases[intact_key]),read_case(cases[case_base]))
                            row['outage_comparison_status'] = 'Compared MATPOWER statuses'
                        except (ValueError,OSError) as e:
                            row['outage_comparison_status'] = str(e)
                    if mit and row['audit_status'] == 'Available':
                        if case_base in cases and case_key in cases:
                            try:
                                old,new = read_case(cases[case_base]),read_case(cases[case_key])
                                row.update(compare_cases(old,new,a.mw_tol,a.tap_tol))
                            except (ValueError,OSError) as e:
                                print(f'Warning: {key}: MATPOWER comparison: {e}', file=sys.stderr)
                            if base in files and key in files:
                                try:
                                    row.update(compare_pv(files[base],files[key],read_case(cases[case_base]),read_case(cases[case_key]),a.voltage_tol))
                                except (ValueError,OSError,KeyError) as e:
                                    print(f'Warning: {key}: PV comparison: {e}', file=sys.stderr)
                    if mit and row['audit_status'] == 'Available' and base in files:
                        try:
                            old_model = read_case(cases[case_base]) if case_base in cases else None
                            new_model = read_case(cases[case_key]) if case_key in cases else None
                            if old_model is not None and new_model is not None:
                                for name in ('gen','branch'):
                                    list(paired(old_model,new_model,name))
                            row['previous_violation_new_values'] = followup_violations(files[base],files[key],old_model,new_model)
                        except (ValueError,OSError,KeyError,AttributeError) as e:
                            print(f'Warning: {key}: violation follow-up: {e}', file=sys.stderr)
                    w.writerow(row)
                    count += 1
    print(f'Wrote {count} rows to {a.output}; {missing} missing audits, {errors} read errors.')

if __name__ == '__main__': main()
