"""Code-to-Print 4.6. Route explicit tasks and seal a checked, experimental delivery."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
from importlib.util import find_spec
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import tomllib
import zipfile

from slice_check import read,save,digest,ROOT
from assembly_geometry import require
from compare_kits import master_files,candidates,plates,slice_all,summarize

VERSION='4.6.0'
GOALS=('appearance','fixed','motion','video')
SCRIPTS=ROOT/'scripts'
COMMANDS={'local':'local_mvl.py','intake':'intake.py','master':'master_for_print.py','split':'split_for_print.py','views':'prep_and_split.py',
          'orient':'orientation_variants.py','slice':'slice_check.py','cleanup':'cleanup_log.py',
          'video-qa':'verify_video.py','manifest':'kit_manifest.py','posture':'posture.py'}


def doctor():
    versions=[tomllib.loads((ROOT/'pyproject.toml').read_text())['project']['version'],
              read(ROOT/'package.json')['version'],read(ROOT/'package-lock.json')['version']]
    require(versions==[VERSION]*len(versions),f'version mismatch {versions}')
    def git(*args):
        try:return subprocess.check_output(['git','-C',ROOT,*args],stderr=subprocess.DEVNULL,text=True).strip()
        except (OSError,subprocess.SubprocessError):return ''
    commit=git('rev-parse','HEAD') if (ROOT/'.git').exists() else ''
    required=['numpy','scipy','PIL','matplotlib','trimesh','manifold3d','skimage','networkx','lxml']
    missing=[n for n in required if find_spec(n) is None]
    require(not missing,f'missing dependencies {missing}')
    for name in [*COMMANDS.values(),'feature_contract.py','anatomy2d.py','route44.py','ground.py',
                 'standing46.py','report46.py','motion46.py','compat46.py','branches.py','native44.py','delivery45.py','guard45.py','path45.py','path45_scan.py','fit45.py','fit45_tab.py','branch_repair.py','fidelity.py','morphology.py','adaptive_planner.py','physical_review.py','compare_kits.py','plate_audit.py',
                 'render_model_showcase.mjs','synth_showcase_audio.mjs','release_report.py']:
        require((SCRIPTS/name).is_file(),f'missing module {name}')
    for file in ['tools/reprint.py','tools/spring_sample.py','scripts/native/depth.cpp','scripts/native/overlap.cpp','scripts/film/print/camera.mm',
                 'scripts/film/product/camera.mm','assets/a1-room.zip','templates/revision_example.json',
                 'scripts/automatic_seams.py','scripts/seam_repair.py','scripts/pose_challenge.py','scripts/seam_preview.py','scripts/clearance_relief.py',
                 'scripts/revision_audit.py','scripts/revision_study.py','scripts/revision_print.py',
                 'scripts/revision_report.py','scripts/visible_screen.py','scripts/visible_surface.py',
                 'scripts/revision_motion.py','scripts/revision_geometry.py','scripts/camera_plan.py']:
        require((ROOT/file).is_file(),f'missing 4.6 workflow asset {file}')
    source=hashlib.sha256()
    for p in sorted([ROOT/'ctp',*(ROOT/'tools').glob('*.py'),*(p for p in SCRIPTS.rglob('*') if p.is_file()
            and p.suffix in ('.py','.mjs','.cpp','.h','.mm','.metal')),*(ROOT/'templates').glob('*.json'),
            ROOT/'assets/a1-room.zip',ROOT/'uv.lock',ROOT/'package-lock.json']):
        source.update(p.relative_to(ROOT).as_posix().encode()+b'\0'+bytes.fromhex(digest(p)))
    video=all(shutil.which(n) for n in ('ffmpeg','ffprobe','node')) and (ROOT/'node_modules/three/package.json').exists()
    chrome=Path(os.getenv('CHROME_PATH','/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'))
    return dict(version=VERSION,root=str(ROOT),commit=commit or 'source archive',
                dirty=bool(commit and git('status','--porcelain')),code_sha256=source.hexdigest(),
                python=sys.version.split()[0],capabilities=dict(master=True,adaptive=True,local_fit=True,
                surface_compare=bool(shutil.which('clang++') or shutil.which('g++')),
                image_intake=True,shape_routing=True,feature_review=True,local_mlx=find_spec('mlx') is not None,
                pose_retention=True,mixed_plate=True,posture=True,revision_identity=True,
                automatic_seams=bool(shutil.which('clang++') or shutil.which('g++')),
                adaptive_retention=True,local_support_masks=True,extrusion_regression=True,delivered_assembly=True,
                standing_review=True,delivery_posture=True,trajectory_sampling=True,
                joint_local_retry=True,off_grid_test=True,clearance_relief=True,
                camera_metal=bool(sys.platform=='darwin' and shutil.which('clang++') and shutil.which('ffmpeg')
                                  and shutil.which('ffprobe')),
                slice_adapter='Bambu Studio A1 CLI via --studio',showcase=bool(video and chrome.is_file())))


def task_list(source,goals,**kw):
    require(goals and set(goals)<=set(GOALS),'invalid goals')
    return dict(goals=list(goals),input=source.name,source_sha256=digest(source),route='existing_mesh',
                stages=dict(master=True,uncut=bool(set(goals)&{'appearance','motion'}),
                fixed='fixed' in goals,adaptive='motion' in goals,showcase='video' in goals,
                four_view_reconstruction='skipped_existing_mesh'),**kw)


def render(root):
    from verify_video import verify_video,_expected
    master=root/'master'
    spec=read(master/'effective_spec.json')
    cfg=spec.get('showcase_video',{})
    expected=_expected(spec)
    audio=root/'video/audio'
    common=['--duration',str(expected['duration_sec']),'--fps',str(expected['fps'])]
    subprocess.run(['node',SCRIPTS/'synth_showcase_audio.mjs','--out',audio,*common],check=True)
    args=['node',SCRIPTS/'render_model_showcase.mjs','--figure',master/'video_figure.glb',
          '--meta-json',master/'video_meta.json','--audio',audio/'soundtrack.wav',
          '--audio-timeline',audio/'audio_timeline.json','--out-dir',root/'video/out',
          '--aspect','both' if len(expected['aspects'])==2 else expected['aspects'][0],*common]
    if (master/'video_base.glb').exists(): args+=['--base',master/'video_base.glb']
    for key in ('title','subtitle'):
        if cfg.get(key): args+=['--'+key,cfg[key]]
    for mode in ('--preview','--full'):subprocess.run([*args,mode],check=True)
    verify_video(root/'video',spec)


def seal(root,strict=False):
    from cleanup_log import write_log
    from kit_manifest import build,verify
    from plate_audit import audit_kit
    from release_report import report
    from verify_video import verify_video
    require(not (root/'manifest.json').exists(),'sealed package: verify or use a new directory')
    task=read(root/'task.json')
    if task.get('inspection_required'):
        require((root/'final/result.json').is_file(),'run ctp accept after reviewing final evidence')
    strict=bool(strict or task.get('slicing_requested'))
    info=read(root/'master/dfm_report.json')
    require(task['source_sha256']==info['source_sha256'],'input differs from master')
    master_files(root)
    require(info['geometry_status'] in ('checked','review_foot_contact') and info['watertight']
            and info['is_volume'] and all(a['fits'] for a in info['artifacts'].values()),
            'master geometry incomplete')
    if info.get('socket_path'):
        require(info['socket_path']['readback']['hits']==0,'socket path obstructed')
    if info.get('preset_template'):
        preset=root/'master/slicer_presets'/info['preset_template']
        require(digest(preset)==info['process']['profile_sha256'],'preset changed')
    require({x.name for x in (root/'master').glob('*.3mf')}==
            {n for n in info['artifacts'] if n.endswith('.3mf')},'inconsistent master plate inventory')
    data=summarize(root,strict)
    kits=data['designs']
    stages=task['stages']
    for role,label in (('uncut','U'),('fixed','F')):
        require(not stages[role] or label in kits,f'missing {label}')
    if stages['adaptive']:
        require(any((root/'kits'/k/'motion_report.json').exists() for k in kits),'missing adaptive designs')
        if (root/'search.json').exists():
            search=read(root/'search.json')
            require(set(search['completed'])==set(kits)-{'U','F'},'mismatched candidate inventory')
    audits={k:audit_kit(root/'kits'/k) for k in kits}
    if stages['showcase']:
        verify_video(root/'video',read(root/'master/effective_spec.json'))
    write_log(root,data)
    count=sum(len(v) for v in data['plates'].values())
    done=sum(row['status']=='sliced' for v in data['plates'].values() for row in v)
    require(count>0,'no plates found')
    release=dict(status='experimental',production_ready=False,geometry=info['geometry_status'],
                 slicing='sliced' if done==count else 'pending',plates=count,sliced=done,
                 video='decoded' if stages['showcase'] else 'not_requested',physical_fit='pending',
                 toolpath_review='pending',kit_readback=audits,version=VERSION)
    from posture import prepare
    prepare(root)
    if task.get('revision'):
        from revision_audit import audit
        from revision_report import guides
        release['revision']=audit(root,seal=True)
        native=len(release['revision'].get('plates',{}))
        release['plates']+=native
        release['sliced']+=native
        data['revision']=release['revision']
        save(root/'comparison.json',data)
        guides(root)
    if task.get('seam_mode') in ('auto','require'):
        from automatic_seams import verify_automatic
        release['automatic']=verify_automatic(root)
        if task.get('revision') and strict and not task['revision_sliced']:
            release['slicing']='pending_revision'
    if (root/'visible-screen.json').exists():
        from visible_screen import verify_candidates
        release['surface_review']=verify_candidates(root)
    elif stages['adaptive']:
        release['surface_screen']='not_performed'
    if 'goal_status' in task:
        from route44 import validated
        release['workflow']=validated(root)
        if any(row['state'] in ('blocked','review') for row in task['goal_status'].values()):
            release['status']='partial'
        if (root/'native/plates.json').exists():
            from native44 import verify_native
            release['native']=verify_native(root)
            release['plates']+=len(release['native'])
            release['sliced']+=len(release['native'])
    if task.get('delivery_requested') and (task.get('requested')==['auto'] or task.get('revision')):
        from delivery45 import verify_delivery
        checked=verify_delivery(root)
        release['delivery']=checked
        release['plates']+=len(checked['plates'])
        release['sliced']+=len(checked['plates'])
        if checked['status']!='digitally_checked':release['status']='partial'
    verify_verdict(root,task,release)
    save(root/'release.json',release)
    report(root,data,release)
    build(root)
    verify(root)
    return release


def verify_verdict(root,task,release):
    """Compare the public release with its underlying gates even after re-indexing."""
    workflow=task.get('workflow')
    recorded=(task.get('version',''),release.get('version',''))
    summary=root/'delivery/summary.json'
    if workflow or summary.exists() or any(v.startswith(('4.4.','4.5.','4.6.')) for v in recorded):
        require(workflow in ('4.4','4.5','4.6') and recorded[0]==recorded[1]
                and recorded[0].startswith(workflow+'.'),'release workflow version differs')
    if summary.exists():
        require(read(summary).get('schema')=={'4.5':1,'4.6':2}.get(workflow)
                and workflow in ('4.5','4.6') and task.get('delivery_requested')
                and 'delivery' in release,'inconsistent delivery schema or route')
    if workflow!='4.6':
        return
    expected=bool(task.get('delivery_requested') and (task.get('requested')==['auto'] or task.get('revision')))
    require(expected==('delivery' in release)==(root/'delivery/summary.json').is_file(),
            'inconsistent delivery inventory')
    if task.get('requested')==['auto']:
        require(expected and (root/'routing.json').is_file(),'missing automatic delivery or route')
    partial=any(r['state'] in ('blocked','review') for r in task.get('goal_status',{}).values())
    if expected:
        partial |= release['delivery']['status']!='digitally_checked'
    require(release['status']==('partial' if partial else 'experimental') and
            release.get('production_ready') is False and release.get('physical_fit')=='pending' and
            release.get('toolpath_review')=='pending' and task.get('printed') is False,
            'release does not match review or physical evidence')


def archive(root,path):
    from kit_manifest import verify
    require(not path.exists() and not path.is_relative_to(root),'choose a new ZIP outside the kit')
    data=verify(root)
    path.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as stage:
        temp=Path(stage)/'bundle.zip'
        names=sorted([*data['files'],'manifest.json'])
        with zipfile.ZipFile(temp,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=2) as z:
            for f in names:z.write(root/f,f)
        with zipfile.ZipFile(temp) as z:
            require(len(z.namelist())==len(names) and set(z.namelist())==set(names) and not z.testzip(),
                    'ZIP file list or CRC mismatch')
            for f in names:
                wanted=data['files'][f]['sha256'] if f!='manifest.json' else digest(root/f)
                require(hashlib.sha256(z.read(f)).hexdigest()==wanted,f'ZIP contents changed: {f}')
        temp.rename(path)
    return digest(path)


@contextmanager
def stage_workspace(dest,keep):
    if not keep:
        with tempfile.TemporaryDirectory(dir=dest.parent,prefix='.ctp-')as work:
            yield Path(work)
    else:
        path=dest.with_name(dest.name+'.partial')
        path.mkdir()
        print('Staging in',path,flush=True)
        yield path


def execute(a):
    from intake import begin,IMAGES,approved_mesh,check,validate_goals
    from route44 import attach,plan,independent,final_assets
    validate_goals(a.goals)
    auto=a.goals==['auto']
    intake=a.source.resolve() if a.source.is_dir() else None
    if auto or a.source.suffix.lower() in IMAGES:
        require(not any([a.spec,a.preferences,a.recipe,a.pose,a.revision,a.prior_project,a.prior_reprint,
                         a.view_sheet,a.seams,a.stance is not None,a.step_deg is not None]),
                'auto and image intake have no manual geometry, stance, recipe or previous-project inputs')
    if not intake and a.source.suffix.lower() in IMAGES:
        return begin(a.source,a.out_dir,a.goals)
    if intake:
        a.source=approved_mesh(intake)
        require(check(intake,True)['goals']==a.goals,'the requested goals changed after intake')
        require(not a.out_dir.resolve().is_relative_to(intake),'keep outputs outside image evidence')
    if auto:a.goals=['appearance','fixed','motion']
    if a.stance is None:a.stance='biped'
    if a.step_deg is None:a.step_deg=1
    from master_spec import read_object,resolve
    from master_for_print import DEFAULT_SPEC,TEMPLATES_DIR
    for file in (a.source,a.spec,a.preferences,a.recipe,a.pose,a.studio,a.revision,a.prior_project,a.prior_reprint,a.view_sheet):
        if file:require(file.is_file(),f'file not found: {file}')
    require(not (a.recipe or a.pose) or 'motion' in a.goals,'recipe/pose require motion')
    status=doctor()
    require(not a.prior_project or a.revision,'--prior-project requires --revision')
    require(not a.prior_reprint or (a.prior_project and a.studio),'--prior-reprint requires a baseline and --studio')
    revision=read_object(a.revision) if a.revision else None
    require(not (a.revision and a.seams),'--seams and --revision are different design modes')
    require(not a.seams or 'motion' in a.goals,'--seams requires motion')
    mode='explicit' if revision is not None else (a.seams or 'auto') if 'motion' in a.goals else 'none'
    if mode in ('auto','require') and not status['capabilities']['surface_compare']:
        require(mode!='require','automatic surface checks require C++17')
        mode='unavailable'
    auto_motion=mode in ('auto','require')
    snapshots=[f.name for f in (a.source,a.spec,a.recipe,a.revision,a.preferences,a.pose) if f]
    require(len(snapshots)==len(set(snapshots)), 'input file names collide in the evidence directory')
    if a.revision:
        from revision_core import validate_spec
        validate_spec(revision)
        require('motion' in a.goals and status['capabilities']['surface_compare'],'revision requires motion and C++17')
        require(not revision.get('prior_project_sha256') or (a.prior_project and digest(a.prior_project)==revision['prior_project_sha256']),
                'expected the actual previous print project')
        require(not revision.get('source_sha256') or digest(a.source)==revision['source_sha256'],'wrong input for revision profile')
        if a.studio and 'video' in a.goals:
            require(status['capabilities']['camera_metal'],'A1 camera requires macOS Metal, clang++ and FFmpeg')
    require('video' not in a.goals or status['capabilities']['showcase'],'missing Node, three, Chrome or FFmpeg')
    _,_,template=resolve(DEFAULT_SPEC,TEMPLATES_DIR,a.spec,a.preferences)
    if a.studio:require(template is not None,'no compatible slicer template')
    recipe=read_object(a.recipe) if a.recipe else None
    pose=read_object(a.pose) if a.pose else None
    dest=a.out_dir.resolve()
    require(not dest.exists(),f'choose new --out-dir, {dest} already exists')
    dest.parent.mkdir(exist_ok=True,parents=True)
    with stage_workspace(dest,a.keep_work) as root:
        save(root/'task.json',task_list(a.source,a.goals,stance=a.stance,step_deg=a.step_deg,recipe=recipe,
                                       pose=pose,version=VERSION,code_sha256=status['code_sha256'],commit=status['commit'],
                                       source_dirty=status['dirty'],revision=revision,seam_mode=mode,
                                       input_names=snapshots,
                                       prior_sha256=digest(a.prior_project) if a.prior_project else None,
                                       prior_reprint_sha256=digest(a.prior_reprint) if a.prior_reprint else None,
                                       revision_sliced=bool(revision and a.studio),
                                       revision_film=bool(revision and a.studio and 'video' in a.goals),
                                       historical_views_sha256=digest(a.view_sheet) if a.view_sheet else None,
                                       external_reconstruction=False,printed=False))
        inputs=root/'inputs'
        inputs.mkdir(exist_ok=True)
        for f in (a.source,a.spec,a.recipe,a.revision,a.preferences,a.pose):
            if f:shutil.copyfile(f,inputs/f.name)
        task=read(root/'task.json')
        observed=attach(root,intake,task) if intake else None
        task['slicing_requested']=bool(a.studio)
        task['workflow']='4.6'
        task['delivery_requested']=bool(auto or revision or (auto_motion and a.studio))
        if intake or a.name:task['title']=a.name or intake.name
        save(root/'task.json',task)
        if a.view_sheet:
            sheet=inputs/('reference_sheet'+a.view_sheet.suffix)
            shutil.copyfile(a.view_sheet,sheet)
            subprocess.run([sys.executable,'-B',SCRIPTS/'prep_and_split.py','split',sheet,'-o',root/'views'],check=True)
            subprocess.run([sys.executable,'-B',SCRIPTS/'prep_and_split.py','anatomy-qa',root/'views/01_front.png',
                            '-o',root/'views/anatomy_qa_grid.png'],check=True)
        args=[sys.executable,'-B',SCRIPTS/'master_for_print.py',a.source,'--out-dir',root/'master']
        for key,val in [('spec',a.spec),('preferences',a.preferences),('name',a.name)]:
            if val:args+=['--'+key,val]
        if auto:
            result=subprocess.run(args,capture_output=True,text=True)
            print(result.stdout,flush=True)
            if result.returncode:
                detail=result.stderr.strip().splitlines()[-1] if result.stderr.strip() else 'master stage interrupted'
                require(result.returncode==2 and not (root/'master').exists() and
                        any(k in detail.lower() for k in ('deck','base','socket','merged','arrangement','contact zone')),
                        detail)
                print('[base] blocked:',detail,flush=True)
                task['goal_status']={'base':dict(state='blocked',reason=detail)}
                subprocess.run([*args,'--base-style','none'],check=True)
        else:subprocess.run(args,check=True)
        route=plan(root,task,observed,auto)
        independent(root,task,route,auto)
        auto_motion=task['seam_mode'] in ('auto','require')
        if task['stages']['adaptive'] and status['capabilities']['surface_compare']:
            from visible_screen import compare_candidates
            compare_candidates(root)
        with tempfile.TemporaryDirectory(prefix='ctp46-stage-') as tmp:
            work=Path(tmp).resolve()
            if auto_motion:
                from automatic_seams import automatic
                revision=automatic(root,work,studio=bool(a.studio),film='video' in a.goals)
                if not revision:
                    task=read(root/'task.json')
                    task['goal_status']['seams']=dict(state='review',reason=read(root/'automatic.json')['reason'])
                    task['goal_status']['motion']=dict(state='review',reason='initial candidate only, recut not approved')
                    save(root/'task.json',task)
            elif revision:
                from revision_study import study
                study(root,revision,a.prior_project,work)
            if a.studio:slice_all(root,a.studio.resolve())
            if revision and read(root/'task.json')['revision_sliced']:
                from revision_print import generate
                generate(root,a.studio.resolve(),a.prior_project,work,previous_reprint=a.prior_reprint)
                if 'video' in a.goals:
                    require(status['capabilities']['camera_metal'],'A1 camera requires macOS Metal, clang++ and FFmpeg')
                    from revision_video import render_revision
                    render_revision(root,work)
            if auto and a.studio and not revision:
                from native44 import generate_native
                generate_native(root,a.studio.resolve(),work)
            if task['delivery_requested'] and (auto or revision):
                from delivery45 import generate as deliver
                batch=work/'delivery'
                batch.mkdir()
                deliver(root,batch,a.studio.resolve() if a.studio and (auto or read(root/'task.json')['revision_sliced']) else None)
        if 'video' in a.goals:render(root)
        if auto or intake:final_assets(root)
        if not intake:seal(root,bool(a.studio))
        require(not dest.exists(),'output path changed during run')
        root.rename(dest)
    if intake:
        print('Awaiting final inspection. Review',dest/'final/check.json','then ctp accept DIR observation.json')
    else:print(dest/'index.html')


def cli():
    status=doctor()
    print(f"[Code-to-Print {VERSION}] {ROOT}  {status['commit'][:12]}  {','.join(k for k,v in status['capabilities'].items() if v)}",file=sys.stderr)
    if len(sys.argv)>1 and sys.argv[1] in COMMANDS:
        os.execv(sys.executable,[sys.executable,'-B',str(SCRIPTS/COMMANDS[sys.argv[1]]),*sys.argv[2:]])
    p=argparse.ArgumentParser(description=__doc__,epilog='Direct commands: '+', '.join(COMMANDS))
    sub=p.add_subparsers(dest='action',required=True)
    sub.add_parser('doctor')
    r=sub.add_parser('run')
    r.add_argument('source',type=Path)
    for name in ['spec','recipe','preferences','studio','pose','out-dir']:
        r.add_argument('--'+name,type=Path,required=name=='out-dir')
    r.add_argument('--name')
    r.add_argument('--view-sheet',type=Path,help='Recheck the historical four-view sheet separately')
    r.add_argument('--seams',choices=('auto','require','screen'),
                   help='motion defaults to auto. require stops without a verified recut. screen keeps the comparison kits only.')
    r.add_argument('--revision',type=Path,help='Search from the master, verify movement, and prepare mixed A1 plates')
    r.add_argument('--prior-project',type=Path,help='Actual previous, unsliced Bambu project for minimum reprint')
    r.add_argument('--prior-reprint',type=Path,help='Check a previous patch plate for already printed replacements')
    r.add_argument('--keep-work',action='store_true',help='Retain .partial evidence on failure, never mark it as complete')
    r.add_argument('--goals',choices=(*GOALS,'auto'),nargs='+',required=True)
    r.add_argument('--stance',choices=('biped','quadruped','stand','handheld'),default=None)
    r.add_argument('--step-deg',type=float,default=None)
    accept=sub.add_parser('accept',help='Validate the final images and seal an image-origin package')
    accept.add_argument('root',type=Path)
    accept.add_argument('observation',type=Path)
    for name in ('seal','verify','zip','compare','slice-all','render'):
        c=sub.add_parser(name)
        c.add_argument('root',type=Path)
        if name=='verify':c.add_argument('--deep',action='store_true',help='re-decode every frame and validate revision inputs')
        if name=='seal':c.add_argument('--require-slices',action='store_true')
        if name=='zip':c.add_argument('file',type=Path)
        if name=='slice-all':c.add_argument('--studio',required=True,type=Path)
    a=p.parse_args()
    if a.action=='doctor':
        print(json.dumps(status,indent=2,ensure_ascii=False))
    elif a.action=='run':execute(a)
    else:
        from kit_manifest import verify
        root=a.root.resolve()
        if a.action not in ('zip','verify'):
            require(not (root/'manifest.json').exists(),'this package is sealed')
        if a.action=='verify':
            from release_report import validate_index
            inventory=verify(root)
            validate_index(root)
            task=read(root/'task.json')
            release=read(root/'release.json') if (root/'release.json').is_file() else {}
            verify_verdict(root,task,release)
            if task.get('workflow') in ('4.4','4.5','4.6'):
                from route44 import validated
                require(release['workflow']==validated(root,deep=a.deep),'workflow evidence changed')
                if 'native' in release:
                    from native44 import verify_native
                    require(release['native']==verify_native(root),'native slice evidence changed')
            if task.get('workflow')=='4.6':
                from posture import verify_templates
                verify_templates(root)
            if task.get('workflow') in ('4.5','4.6') and task.get('delivery_requested') and (task.get('requested')==['auto'] or task.get('revision')):
                from delivery45 import verify_delivery
                require(verify_delivery(root,deep=a.deep)==release.get('delivery'),'missing or different manufacturing evidence')
            if (root/'visible-screen.json').is_file():
                from visible_screen import verify_candidates
                require(verify_candidates(root)==read(root/'release.json')['surface_review'],'surface report changed')
            if (root/'task.json').is_file() and read(root/'task.json').get('seam_mode') in ('auto','require'):
                from automatic_seams import verify_automatic
                require(verify_automatic(root)==read(root/'release.json')['automatic'],'automatic report changed')
            if (root/'revision').is_dir():
                from revision_audit import audit
                require(audit(root,deep=a.deep)==read(root/'release.json')['revision'],'release differs from revision audit')
            print('verified',inventory['file_count'],'files')
        elif a.action=='accept':
            from route44 import validated
            validated(root,observation=a.observation,deep=True)
            print(seal(root,read(root/'task.json')['slicing_requested'])['status'],root/'index.html')
        elif a.action=='zip':print(archive(root,a.file.resolve()))
        elif a.action=='seal':print(seal(root,a.require_slices)['status'])
        elif a.action=='compare':summarize(root)
        elif a.action=='slice-all':slice_all(root,a.studio)
        elif a.action=='render':render(root)


if __name__=='__main__':
    try:cli()
    except (ValueError,KeyError,OSError,RuntimeError,subprocess.CalledProcessError) as exc:
        sys.exit(f'Code-to-Print: {exc}')
