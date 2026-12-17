"""Rebuild an A1 film from the actual slice, then bind the timeline and rig to the release."""
from __future__ import annotations

import csv
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zipfile

import numpy as np
import trimesh as tm

from assembly_geometry import require
from camera_plan import CAMERA_CUTS, prepare_camera
from path_evidence import arrays
from revision_core import (ROOT,digest,identity,joints,local_shas,read,read_scene,
                           save,transforms)
from revision_motion import required_path,matrices

FILM=ROOT/'scripts/film'
ASSET=ROOT/'assets/a1-room.zip'
PRODUCT_CUTS=(0,120,225,330,450,540,660)


def binding(d):
    a=read(d/'parts/assembly.json')
    hashes=local_shas(d/'parts',a)
    require(hashes==read(d/'changes.json')['after'],'film found a stale STL')
    pose=read(d/'pose.json')
    motions=matrices(a,required_path(a,pose['angles_deg'],1.),euler=True)
    for n,p in a['parts'].items():
        require(np.allclose(motions[n][-1],pose['transforms'][n],atol=1.e-7,rtol=0),f'{n}: wrong pivot/pose')
        require(p['sha256']==hashes[n],'mesh fingerprint changed')
    plates=read(d/'plates.json')
    return dict(parts=hashes,rig=transforms(a),pose_sha256=digest(d/'pose.json'),
                source=a['source_sha256'],plates={k:dict(project=x['sha256'],gcode=x['toolpath_sha256'],
                placement=identity(x['parts']),labels=x['name_labels']) for k,x in plates.items()})


def buffers(d,work):
    """Reconstruct the assembly and its real filament lines using matching print transforms."""
    a=read(d/'parts/assembly.json')
    scene=read_scene(d/'parts',a)
    pose=read(d/'pose.json')
    plate=read(d/'plates.json')['full']
    proof=read(d/'slicing/full/deposition.json')
    folder=work/'show'
    folder.mkdir()
    paths,labels=arrays(work/'full')
    require(proof['paths_sha256']==digest(work/'full/paths.bin') and
            proof['labels_sha256']==digest(work/'full/labels.bin'),'wrong extrusion map')
    total=0
    order=list(scene)
    require(0<len(order)<=50,'unsupported number of parts for Metal')
    with (folder/'shell.bin').open('wb') as tris,(folder/'threads.bin').open('wb') as threads:
        for i,n in enumerate(order):
            m=scene[n]
            smooth=m.vertex_normals[m.faces]
            normals=m.face_normals[:,None,:]
            vertex=np.zeros((len(m.faces),3,8),dtype='<f4')
            vertex[:,:,:3]=m.triangles
            vertex[:,:,3]=30+i
            vertex[:,:,4:7]=np.where(np.sum(smooth*normals,axis=2)[:,:,None]>.82,smooth,normals)
            vertex.tofile(tris)
            f=paths[(labels==plate['name_labels'][n])&(paths[:,7]==0)].astype(float)
            off=plate['parts'][n]['stl_to_plate_mm']
            f[:,:4]-=np.tile(off[:2],2)
            f[:,4]-=off[2]
            f[:,7]=i
            require(len(f)==proof['layers'][n]['segments']>0,'deposition range changed')
            f.astype('<f4').tofile(threads)
            total+=len(f)
    bounds=np.asarray([m.bounds for m in scene.values()])
    lo,hi=bounds[:,0].min(axis=0),bounds[:,1].max(axis=0)
    cfg=read(d/'profile.json')
    aim=np.asarray(cfg.get('camera_center_xy_mm',((lo+hi)/2)[:2]),float)
    require((aim>=lo[:2]).all() and (aim<=hi[:2]).all(),'camera centre outside assembly')
    height=float(hi[2]-lo[2])
    # The lens sequence was composed against a 180 mm figure. Change lenses, never scale geometry.
    lens_scale=round(height/180.,5)
    span=max(lens_scale, float(np.linalg.norm((hi-lo)[:2])/265.))
    (folder/'framing.h').write_text(f'constexpr float lensScale={lens_scale:.7f}f, fullScale={span:.7f}f;\n')
    frames=[]
    tr=tm.transformations
    endpoints={n:np.array(p) for n,p in pose['transforms'].items()}
    # The sample is grounded as one rigid object. No part is translated to improve a seam.
    minima=[]
    for index,angle in enumerate((0,0,0,170,-52,-52)):
        local={n:(endpoints[n] if index>=4 else np.eye(4))for n in order}
        floor=min(float(np.min(np.einsum('ij,j->i',m.vertices,local[n][2,:3])+local[n][2,3]))for n,m in scene.items())
        minima.append(floor)
        stage=tr.translation_matrix([128,-192,-88])@tr.rotation_matrix(np.radians(angle),[0,0,1])@tr.translation_matrix([-aim[0],-aim[1],-floor])
        frame=[]
        for n in order:
            model=stage@local[n]
            film=model@np.linalg.inv(a['parts'][n]['model_to_stl'])
            frame.append(np.vstack([model[:3],film[:3]]))
        frames.append(frame)
    transforms32=np.asarray(frames,dtype='<f4')
    transforms32.tofile(folder/'matrices.bin')
    # Check float32 transforms that the GPU actually consumes, for all six shots.
    max_error=0.
    for n,c in joints(a).items():
        center=np.r_[c['joints'][0]['center_mm'],1.]
        left,right=[order.index(k)for k in [c['parent'],n]]
        delta=np.einsum('ijk,k->ij',transforms32[:,left,:3].astype(float)-transforms32[:,right,:3],center)
        max_error=max(max_error,float(np.linalg.norm(delta,axis=1).max()))
    require(max_error<.0001,'film pivot mismatch')
    shell=np.memmap(folder/'shell.bin',dtype='<f4',mode='r').reshape(-1,3,8)
    for i,n in enumerate(order):
        require(np.array_equal(shell[shell[:,0,3]==30+i,:,:3],scene[n].triangles.astype('<f4')),
                'film contains geometry from another revision')
    return dict(part_order=order,triangles=len(shell),lines=total,grounding_mm=minima,
                stage_center_xy_mm=aim.tolist(),subject_height_mm=height,
                max_pivot_error_mm=max_error,matrices=transforms32.tolist(),
                inputs={f:digest(folder/f) for f in ('matrices.bin','threads.bin','shell.bin')})


def camera_setup(work,kind,parts):
    with zipfile.ZipFile(ASSET) as z:
        for f in ('extended.bin' if kind=='product' else 'room.bin','machine.bin','rail.bin','spring.bin',
                  'head.bin','heater.bin','ink.gray'):
            (work/f).write_bytes(z.read(f))
    for f in (FILM/kind).iterdir():
        if f.suffix in ('.mm','.metal','.h'):shutil.copyfile(f,work/f.name)
    command=['clang++','-O3','-std=c++17','-fobjc-arc','-framework','Metal','-framework','AppKit',
             '-framework','Foundation','-DCTP_PARTS='+str(parts),'-o','camera','camera.mm']
    subprocess.run(command,cwd=work,check=True)
    return {f.name:digest(f)for f in work.iterdir()if f.suffix in ('.mm','.metal','.h')}


def keyframes(work,kind,out):
    from PIL import Image
    ids=[4,72,94,149,180,287,379,456,546,645,708,779]if kind=='print' else [1,77,122,201,238,307,356,404,456,519,577,651]
    subprocess.run([work/'camera','960','540',*map(str,ids)],cwd=work,check=True)
    sheet=Image.new('RGB',(1156,870),'#172128')
    for k,n in enumerate(ids):
        with Image.open(work/f't{n:03}.png') as img:
            require(img.size==(960,540) and np.array(img.convert('L')).std()>10,'empty Metal preview')
            sheet.paste(img.resize((384,216),Image.Resampling.LANCZOS),(386*(k%3),218*(k//3)))
    sheet.save(out,quality=92)


def setup(d,work):
    signature=binding(d)
    plate=read(d/'plates.json')
    movie=d/'film'
    movie.mkdir()
    proof=dict(binding=signature,asset_sha256=digest(ASSET),jobs={})
    for k in ('full','reprint'):
        if k not in plate:continue
        folder=movie/k
        folder.mkdir()
        job=work/k
        record=prepare_camera(job,folder,plate[k],read(d/'slicing'/k/'deposition.json'))
        shutil.copyfile(folder/'timeline.csv',job/'timeline.csv')
        record['renderer']=camera_setup(job,'print',len(signature['parts']))
        keyframes(job,'print',folder/'preview.jpg')
        proof['jobs'][k]=record
    proof['model']=buffers(d,work)
    proof['model']['renderer']=camera_setup(work/'show','product',len(signature['parts']))
    keyframes(work/'show','product',movie/'show-preview.jpg')
    save(movie/'sources.json',proof)
    return proof


def _ffmpeg(*args,**opts):
    return subprocess.run(['ffmpeg','-nostdin','-hide_banner','-loglevel','error','-xerror',*args],
                          check=True,timeout=1800,**opts)


def encode(job,out,parts=False):
    cuts=PRODUCT_CUTS if parts else CAMERA_CUTS
    width,height=3840,2160
    spec=['-f','rawvideo','-pixel_format','rgba','-video_size',f'{width}x{height}','-framerate','30','-i','pipe:0',
          '-vf','scale=1920:1080:flags=lanczos+accurate_rnd:out_color_matrix=bt709:out_range=tv,format=yuv420p',
          '-colorspace','bt709','-color_primaries','bt709','-color_trc','bt709','-c:v','libx264',
          '-preset','fast','-crf','14','-threads','5','-g','60','-pix_fmt','yuv420p','-force_key_frames',
          ','.join(str(n/30)for n in cuts[1:-1]),'-an',out]
    with (job/'render.log').open('wb')as log:
        with subprocess.Popen([job/'camera',str(width),str(height)],cwd=job,stdout=subprocess.PIPE,stderr=log)as gpu:
            try:_ffmpeg(*spec,stdin=gpu.stdout)
            finally:
                gpu.stdout.close()
                if gpu.poll() is None:
                    try:gpu.wait(timeout=60)
                    except subprocess.TimeoutExpired:gpu.kill()
            require(gpu.wait()==0,'Metal rendering failed')


def score(job,shared):
    # The music is procedural. Motor sound is re-synthesised for each native slice.
    for f in (FILM/'score').glob('*.py'):shutil.copyfile(f,job/f.name)
    if shared is not None:
        for f in ('premaster.wav','reprise.wav'):shutil.copyfile(shared/f,job/f)
    with (job/'sound.log').open('wb')as log:
        for script in ([]if shared else ['compose','reprise'])+['sound','mix','master']:
            subprocess.run([sys.executable,'-B',job/(script+'.py')],cwd=job,check=True,stdout=log,stderr=log,timeout=240)


def frame_signatures(path):
    data=_ffmpeg('-i',path,'-map','0:v:0','-c:v','rawvideo','-pix_fmt','yuv420p','-f','framemd5','-',
                stdout=subprocess.PIPE).stdout.decode().splitlines()
    return [line.rsplit(',',1)[-1].strip()for line in data if not line.startswith('#')]


def qa(path,count,signatures,cutpoints):
    info=json.loads(subprocess.check_output(['ffprobe','-v','error','-show_streams','-print_format','json',path]))
    require(len(info['streams'])==2,'unexpected stream count')
    video,audio=info['streams']
    require((video['codec_name'],video['width'],video['height'],video['r_frame_rate'],video['pix_fmt'],
             video['color_space'],audio['codec_name'],audio['channels'],audio['sample_rate'])==
            ('h264',1920,1080,'30/1','yuv420p','bt709','aac',2,'48000'),'bad media profile')
    require(int(video['nb_frames'])==count and all(abs(float(s['duration'])-count/30)<.025 for s in (audio,video)),
            'bad media duration')
    pts=json.loads(subprocess.check_output(['ffprobe','-v','error','-select_streams','v:0','-show_frames',
        '-show_entries','frame=best_effort_timestamp_time,key_frame','-of','json',path]))['frames']
    require(len(pts)==count and all(abs(float(f['best_effort_timestamp_time'])-i/30)<1e-5 for i,f in enumerate(pts)),
            'missing or off-grid video frame')
    require(all(pts[i]['key_frame'] for i in cutpoints),'missing keyframe at camera cut')
    decoded=frame_signatures(path)
    require(len(decoded)==count and signatures==decoded,'decoded movie does not match the render')
    pcm=_ffmpeg('-i',path,'-map','0:a:0','-f','f32le','-ar','48000','-ac','2','-',
                stdout=subprocess.PIPE).stdout
    a=np.frombuffer(pcm,'<f4').reshape(-1,2)
    require(abs(len(a)-count*1600)<1025 and np.max(abs(a))<1.,'clipped/truncated audio')
    rms=np.sqrt(np.mean(a[:count*1600].reshape(-1,1600,2)**2,axis=(1,2)))
    require(rms[4:-6].min()>1.e-5,'audio dropout')
    gray=_ffmpeg('-i',path,'-map','0:v:0','-vf','scale=128:72','-pix_fmt','gray','-f','rawvideo','-',
                 stdout=subprocess.PIPE).stdout
    frames=np.frombuffer(gray,'u1').reshape(count,-1).astype(float)
    diff=np.abs(np.diff(frames,axis=0)).mean(axis=1)
    jumps=[i for i in range(1,count) if i not in cutpoints]
    require(frames.std(axis=1).min()>8 and np.min(frames.mean(axis=1))>15 and
            np.max(diff[np.array(jumps)-1])<38,'blank shot or unexpected discontinuity')
    thumb=path.with_suffix('.jpg')
    ids=[1,73,122,176,287,353,435,523,637,652] if count==660 else [12,100,196,287,378,491,560,645,775,781,948,1060,1177,1265,1438]
    _ffmpeg('-i',path,'-vf',"select='"+'+'.join(f'eq(n,{i})' for i in ids)+"',scale=384:216:flags=lanczos,tile=3x5:padding=2" if count!=660 else
            "select='"+'+'.join(f'eq(n,{i})' for i in ids)+"',scale=384:216:flags=lanczos,tile=2x5:padding=2",
            '-frames:v','1','-q:v','2','-update','1',thumb)
    return dict(file=path.name,sha256=digest(path),sample_sheet_sha256=digest(thumb),decoded_frames=count,
                size=[1920,1080],fps=30,seconds=count/30,all_pts_valid=True,render_match=True,
                decoded_sha256=identity(decoded),cut_frames=list(cutpoints),
                cut_deltas=[round(float(diff[i-1]),3)for i in cutpoints if i],
                max_within_shot_delta=round(float(np.max(diff[np.array(jumps)-1])),4),
                min_contrast=round(float(frames.std(axis=1).min()),3),
                stereo_48k_samples=len(a),audio_peak=float(abs(a).max()),min_inner_rms=float(rms[4:-6].min()),
                transition_rms=rms[777:783].tolist() if count>780 else [])


def finish(d,work):
    movie=d/'film'
    proof=read(movie/'sources.json')
    require(binding(d)==proof['binding'],'geometry or job changed after preview')
    encode(work/'show',work/'product.mp4',True)
    tail=frame_signatures(work/'product.mp4')
    require(len(tail)==660,'showcase incomplete')
    media={}
    def mux(src,music,path,meta,cwd):
        _ffmpeg(*src,'-i',music,'-map','0:v','-map','1:a','-ac','2','-c:v','copy','-c:a','aac',
                '-b:a','256k','-ar','48000','-movflags','+faststart','-metadata','title='+meta,
                '-metadata','comment=CG previsualisation from verified local 3MF / not physical footage',
                path,cwd=cwd)
    for key in proof['jobs']:
        print('[film] rendering and checking',key,flush=True)
        job=work/key
        encode(job,job/'print.mp4')
        score(job,None if key=='full' else work/'full')
        if key=='full':
            f=movie/'A1-v4.5-showcase.mp4'
            mux(['-i',work/'product.mp4'],job/'showcase.wav',f,'Code-to-Print 4.5 · 可动装配展示',work)
            media['showcase']=qa(f,660,tail,PRODUCT_CUTS[:-1])
        title='完整打印' if key=='full' else '补打'
        target=movie/f'A1-v4.5-{key}.mp4'
        listing=work/(key+'.txt')
        listing.write_text(f"file '{key}/print.mp4'\nfile 'product.mp4'\n")
        mux(['-f','concat','-safe','0','-i',listing],job/'combined.wav',target,
            f'Code-to-Print 4.5 · A1 {title}预演及成品展示',work)
        sig=frame_signatures(job/'print.mp4')
        require(len(sig)==780,'plate render incomplete')
        media[key]=qa(target,1440,sig+tail,[*CAMERA_CUTS[:-1],*[780+x for x in PRODUCT_CUTS[:-1]]])
    save(movie/'qa.json',dict(sources_sha256=digest(movie/'sources.json'),media=media))
    return media


def render_revision(root,work):
    d=root/'revision'
    setup(d,work)
    return finish(d,work)
