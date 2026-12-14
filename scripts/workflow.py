"""Code-to-Print 4.1. Route explicit tasks and seal a checked, experimental delivery."""
from __future__ import annotations

import argparse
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

VERSION='4.1.0'
GOALS=('appearance','fixed','motion','video')
SCRIPTS=ROOT/'scripts'
COMMANDS={'master':'master_for_print.py','split':'split_for_print.py','views':'prep_and_split.py',
          'orient':'orientation_variants.py','slice':'slice_check.py','cleanup':'cleanup_log.py',
          'video-qa':'verify_video.py','manifest':'kit_manifest.py'}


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
    for name in [*COMMANDS.values(),'adaptive_planner.py','physical_review.py','compare_kits.py','plate_audit.py',
                 'render_model_showcase.mjs','synth_showcase_audio.mjs','release_report.py']:
        require((SCRIPTS/name).is_file(),f'missing module {name}')
    source=hashlib.sha256()
    for p in sorted([ROOT/'ctp',*SCRIPTS.glob('*.py'),*SCRIPTS.glob('*.mjs'),*(ROOT/'templates').glob('*.json')]):
        source.update(p.relative_to(ROOT).as_posix().encode()+b'\0'+bytes.fromhex(digest(p)))
    video=all(shutil.which(n) for n in ('ffmpeg','ffprobe','node')) and (ROOT/'node_modules/three/package.json').exists()
    chrome=Path(os.getenv('CHROME_PATH','/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'))
    return dict(version=VERSION,root=str(ROOT),commit=commit or 'source archive',
                dirty=bool(commit and git('status','--porcelain')),code_sha256=source.hexdigest(),
                python=sys.version.split()[0],capabilities=dict(master=True,adaptive=True,local_fit=True,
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
    save(root/'release.json',release)
    report(root,data,release)
    build(root)
    verify(root)
    return release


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


def execute(a):
    from master_spec import read_object,resolve
    from master_for_print import DEFAULT_SPEC,TEMPLATES_DIR
    for file in (a.source,a.spec,a.preferences,a.recipe,a.pose,a.studio):
        if file:require(file.is_file(),f'file not found: {file}')
    require(not (a.recipe or a.pose) or 'motion' in a.goals,'recipe/pose require motion')
    status=doctor()
    require('video' not in a.goals or status['capabilities']['showcase'],'missing Node, three, Chrome or FFmpeg')
    _,_,template=resolve(DEFAULT_SPEC,TEMPLATES_DIR,a.spec,a.preferences)
    if a.studio:require(template is not None,'no compatible slicer template')
    recipe=read_object(a.recipe) if a.recipe else None
    pose=read_object(a.pose) if a.pose else None
    dest=a.out_dir.resolve()
    require(not dest.exists(),f'choose new --out-dir, {dest} already exists')
    dest.parent.mkdir(exist_ok=True,parents=True)
    with tempfile.TemporaryDirectory(dir=dest.parent,prefix='.ctp-') as wd:
        root=Path(wd)
        save(root/'task.json',task_list(a.source,a.goals,stance=a.stance,step_deg=a.step_deg,recipe=recipe,
                                       pose=pose,version=VERSION,code_sha256=status['code_sha256']))
        args=[sys.executable,'-B',SCRIPTS/'master_for_print.py',a.source,'--out-dir',root/'master']
        for key,val in [('spec',a.spec),('preferences',a.preferences),('name',a.name)]:
            if val:args+=['--'+key,val]
        subprocess.run(args,check=True)
        candidates(root,a.goals,recipe,a.step_deg,a.stance,pose)
        if a.studio:slice_all(root,a.studio)
        if 'video' in a.goals:render(root)
        seal(root,bool(a.studio))
        require(not dest.exists(),'output path changed during run')
        root.rename(dest)
    print(dest/'index.html')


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
    r.add_argument('--goals',choices=GOALS,nargs='+',required=True)
    r.add_argument('--stance',choices=('biped','stand','handheld'),default='biped')
    r.add_argument('--step-deg',type=float,default=1)
    for name in ('seal','verify','zip','compare','slice-all','render'):
        c=sub.add_parser(name)
        c.add_argument('root',type=Path)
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
            print('verified',inventory['file_count'],'files')
        elif a.action=='zip':print(archive(root,a.file.resolve()))
        elif a.action=='seal':print(seal(root,a.require_slices)['status'])
        elif a.action=='compare':summarize(root)
        elif a.action=='slice-all':slice_all(root,a.studio)
        elif a.action=='render':render(root)


if __name__=='__main__':
    try:cli()
    except (ValueError,KeyError,OSError,RuntimeError,subprocess.CalledProcessError) as exc:
        sys.exit(f'Code-to-Print: {exc}')
