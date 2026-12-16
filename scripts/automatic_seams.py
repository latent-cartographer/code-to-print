"""Select an uncalibrated, compatible reference and derive a revision from its own stock.

The planner never imports an example, an old plate, a trial, or a list of known bad poses.
"""
from __future__ import annotations
from copy import deepcopy

from assembly_geometry import require
from revision_core import digest, identity, joints, read, save, validate_spec

POLICY = 'stock-and-pose/1'


def planning_preferences(master, stance):
    """Offer a hardware-free upright option without overriding user constraints."""
    inferred = {}
    if 'profile' not in master and 'weights' not in master:
        inferred['profile'] = 'mobility'
    if 'allow_hardware' not in master:
        inferred['allow_hardware'] = any(t in ('magnet', 'hinge') for t in master.get('required', {}).values())
    if 'static_supports' not in master:
        inferred['static_supports'] = stance == 'biped'
    return inferred


def clearance(plan, prefs):
    """Uncalibrated outside seam, not the mechanical bore or a measured fit."""
    nozzle = float(plan['nozzle_mm'])
    layer = float(plan['process']['layer_height_mm'])
    from adaptive_scoring import settings
    radial = float(prefs.get('radial_clearance_mm', settings()['radial_clearance_mm']))
    gap = round(max(.75 * nozzle, 2 * layer, radial + layer), 5)
    require(.15 <= gap <= .80, 'automatic seam outside supported process range')
    return gap


def dry_contact(joint,plan,prefs):
    """Local bearing surfaces for uncalibrated PLA. Do not assume interference or torque.

    Bound the residual CAD gap by half the available play. A half-layer is
    a starting point for a printed witness, not a claim about printer accuracy.
    Respect explicit fit inputs and preserve any measured interface.
    """
    if (prefs.get('allow_hardware',True) or prefs.get('material')!='PLA'
            or any(k in prefs for k in ('radial_clearance_mm','holding_nmm','holding_evidence'))):
        return {}
    radial=joint['radial_clearance_mm']
    layer=plan['process']['layer_height_mm']
    gap=min(.5*radial, .5*layer)
    if gap<.025 or not 5<=joint['diameter_mm']<=10:return {}
    return dict(land_gap_mm=round(gap,5))


def reference_profile(task,cfg):
    # The baseline for a fresh design must not depend on the proposed contacts.
    # Explicit old-project studies instead rebuild their supplied interfaces.
    if task.get('seam_mode') not in ('auto','require'):return cfg
    ref=deepcopy(cfg)
    for row in ref['ball_joints'].values():row.pop('land_gap_mm',None)
    return ref


def profile(kit, raw_hash):
    from posture import DEFAULT
    a = read(kit/'assembly.json')
    plan = read(kit/'plan.json')
    prefs = read(kit/'preferences.json') if (kit/'preferences.json').exists() else {}
    fit_prefs=prefs.copy()
    if 'radial_clearance_mm' not in prefs:
        values=[j.get('options',{}).get('radial_clearance_mm') for c in plan['cuts']
                for j in c['joints'] if j['type']=='ball']
        if any(v is not None for v in values):
            prefs['radial_clearance_mm']=max(v for v in values if v is not None)
    mobile = joints(a)
    require(all(c['joints'][0]['type'] != 'hinge' for c in mobile.values()),
            'hinge hardware requires a separate clearance study')
    balls = {n: dict(region_mm=round(c['joints'][0]['diameter_mm'] * 2.5, 3),
                     **dry_contact(c['joints'][0],plan,fit_prefs))
             for n,c in mobile.items() if c['joints'][0]['type'] == 'ball'}
    require(balls, 'no ball joint in this reference')
    # Geometry bounds, not coordinates. Local optimizers can choose smaller moves.
    smallest = min(mobile[n]['joints'][0]['diameter_mm'] for n in balls)
    nozzle = plan['nozzle_mm']
    cfg = dict(schema=1, design=kit.name, source_sha256=raw_hash, ball_joints=balls,
               external_gap_mm=clearance(plan,prefs), depth_mm=.50,
               pitch_mm=round(max(.02, nozzle / 10), 4),
               views_deg=[-30,0,30], max_loss_pct=3., max_add_pct=.1,
               max_shift_mm=round(min(smallest*.4, nozzle*5, 5.), 4),
               tilt_deg=[4,8,12,*range(15,23)], bearing_step_deg=15, twist_step_deg=15,
               random_poses=2000, seed=int(a['source_sha256'][:8], 16), pose_test=deepcopy(DEFAULT))
    validate_spec(cfg)
    return cfg


def choices(root):
    """Respect explicit recipes, and never reuse a different interface's pose grid."""
    task = read(root/'task.json')
    search = read(root/'search.json')
    options = []
    for name in search['completed']:
        kit = root/'kits'/name
        a = read(kit/'assembly.json')
        current = joints(a)
        row = dict(design=name,plan_sha256=digest(kit/'plan.json'),
                   assembly_sha256=digest(kit/'assembly.json'),
                   moving={n:c['joints'][0]['type'] for n,c in current.items()})
        try:
            cfg = profile(kit,task['source_sha256'])
            row.update(profile_sha256=identity(cfg),supported=True)
        except ValueError as exc:
            row.update(supported=False,reason=str(exc))
        options.append(row)
    return options


def decide(root):
    """Keep the first compatible, coherent design. No dropping requested links on failure."""
    routes=choices(root)
    chosen=next((r for r in routes if r['supported']),None)
    return dict(policy=POLICY,references=routes,
                design=chosen['design'] if chosen else None)


def raw_only(task):
    return (task.get('input_names')==[task['input']] and task.get('recipe') is None
            and task.get('pose') is None and not task.get('prior_sha256')
            and not task.get('historical_views_sha256'))


def automatic(root,work,*,studio=False,film=False):
    from revision_study import NoCandidate, study
    task = read(root/'task.json')
    require(task.get('seam_mode') in ('auto','require') and task.get('revision') is None and
            not task.get('prior_sha256') and not (root/'revision').exists(),
            'cannot mix a previous study with automatic design')
    evidence=root/'automatic.json'
    record=decide(root)
    def stop(reason):
        save(evidence,dict(record,status='review',reason=reason))
        if task['seam_mode']=='require':
            raise NoCandidate(reason)
        print('[auto] manual review required:',reason,flush=True)
        return None
    if not record['design']:
        return stop('no supported ball joint without a hardware hinge')
    from compare_kits import master_files
    _,bed,prefs=master_files(root)
    kit=root/'kits'/record['design']
    cfg=profile(kit,task['source_sha256'])
    print('[auto] deriving from',kit.name,'links',list(cfg['ball_joints']),
          'outside gap',cfg['external_gap_mm'],'mm',flush=True)
    # Fail closed on invalid input or an unexpected implementation failure.
    try:
        study(root,cfg,None,work)
    except NoCandidate as exc:
        # No print path is published for failed geometry. Keep the search outcome.
        (root/'revision').rename(root/'seam-review')
        return stop(str(exc))
    native=bool(studio and list(bed)==[256]*3 and prefs['nozzle_mm']==.4 and prefs['material']=='PLA')
    if studio and not native and task['seam_mode']=='require':
        raise NoCandidate('selected geometry requires another native print adapter')
    task.update(revision=cfg,revision_sliced=native,revision_film=bool(native and film))
    save(root/'task.json',task)
    scr=read(root/'revision/search.json')
    selected=read(root/'revision/candidates.json')[scr['winner']]
    save(evidence,dict(record,status='geometry_checked',winner=scr['winner'],
             profile_sha256=identity(cfg),native_requested=bool(studio),native_selected=native,
             manual_dimensions=False,physical_verified=False,
             raw_only=raw_only(task),
             proposal=selected['profile'],skipped=read(kit/'selection.json').get('skipped',[])
                 if (kit/'selection.json').exists() else []))
    return cfg


def verify_automatic(root):
    task=read(root/'task.json')
    require(task['seam_mode'] in ('auto','require') and not task.get('prior_sha256')
            and not task.get('prior_reprint_sha256'), 'unexpected previous input in automatic run')
    info=read(root/'automatic.json')
    decision=decide(root)
    require(all(info.get(k)==v for k,v in decision.items()),'automatic route changed')
    if info['status']=='review':
        require(not (root/'revision').exists() and not task.get('revision') and
                task['seam_mode']=='auto' and info.get('reason'),'invalid automatic fallback')
        return dict(status='review',reason=info['reason'])
    design=decision['design']
    require(design is not None and info['status']=='geometry_checked','unknown automatic result')
    cfg=profile(root/'kits'/design,task['source_sha256'])
    d=root/'revision'
    search=read(d/'search.json')
    require(task['revision']==cfg==read(d/'profile.json') and info['profile_sha256']==identity(cfg)
            and info['winner']==search['winner'] and info['proposal']==read(d/'parts/assembly.json')['revision']['seams']
            and info['native_selected']==task['revision_sliced'] and info['manual_dimensions'] is False
            and info['raw_only']==raw_only(task)
            and not info['physical_verified'] and not search['on_prior_project'], 'automatic inputs do not reproduce')
    return dict(status=info['status'],design=design,winner=search['winner'],
                policy=POLICY,record_sha256=digest(root/'automatic.json'))
