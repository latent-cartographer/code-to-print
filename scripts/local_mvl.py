"""Local inference for the pinned Hunyuan3D-2mv fp16 checkpoint on Apple Silicon.

Code-to-Print changes: Apple MLX implementation of the Tencent Hunyuan3D-2mv
inference architecture, local provenance and progressive surface sampling.
See references/third_party/Notice.txt and Hunyuan3D-2-LICENSE.txt.

Optional MLX dependency. No remote services, package downloads, Torch pickle files,
external scripts, model configuration evaluation, historical projects or per-subject controls.
See references/local.md for the architecture sources, license and limitations.
"""
from __future__ import annotations
import gc, json, time, hashlib, struct
from pathlib import Path
import numpy as np
from assembly_geometry import require
from slice_check import digest, read, save

SHA='d36f5881bcdc56726b73e517cd444c13c60732431622da7268145355c8d38e9c'
ENGINE='Tencent Hunyuan3D-2mv · fp16 · MLX'
STEPS=50
GUIDANCE=5.0
RES=384
SEED=0

def read_group(checkpoint,group):
    # Stream just the layer family in use to keep the encoder out of the sampler's working set.
    weights={}
    with checkpoint.open('rb') as f:
        size,=struct.unpack('<Q',f.read(8))
        require(0<size<1000000,'unexpected tensor index')
        index=json.loads(f.read(size))
        for k,entry in index.items():
            if not k.startswith(group+'.'):continue
            start,end=entry['data_offsets']
            require(entry['dtype']=='F16','unsupported checkpoint precision')
            f.seek(8+size+start)
            w=np.frombuffer(f.read(end-start),'<f2').reshape(entry['shape'])
            weights[k[len(group)+1:]]=mx.array(w)
    require(weights,'missing tensor family')
    return Ops(weights)

def tensor_images(paths):
    from PIL import Image
    from anatomy2d import mask_file
    batch=[]
    for p in paths:
        # Input feature tensor only. Do not write modified artwork.
        y,x=np.where(mask_file(p))
        with Image.open(p) as im:
            rgb=Image.new('RGB',im.size,'white')
            rgb.paste(im.convert('RGB'),mask=im.convert('RGBA').getchannel('A'))
            h,w=np.ptp(y)+1,np.ptp(x)+1
            side=max(h,w)/.85
            cx,cy=(x.min()+x.max()+1)/2,(y.min()+y.max()+1)/2
            a=rgb.transform((512,512),Image.Transform.EXTENT,(cx-side/2,cy-side/2,cx+side/2,cy+side/2),
                            resample=Image.Resampling.BICUBIC,fillcolor='white')
            batch.append(np.asarray(a.resize((518,518),Image.Resampling.BILINEAR),np.float32)/255)
    return ((np.stack(batch)-[.485,.456,.406])/[.229,.224,.225]).astype('f2')

def attn(q,k,v):
    # [batch, tokens, heads, channels]. MLX uses [batch, heads, tokens, channels].
    q,k,v=[x.swapaxes(1,2) for x in (q,k,v)]
    a=mx.fast.scaled_dot_product_attention(q,k,v,scale=1/8)
    return a.swapaxes(1,2).reshape(a.shape[0],a.shape[2],-1)

def affine(x,params):
    return mx.fast.layer_norm(x,None,None,1e-6)*(1+params[1])+params[0]

def heads(x):
    return x.reshape(*x.shape[:2],-1,64)

def mlp_gelu(x):
    # Approximate GeLU used by the diffusion transformer.
    return nn.gelu_approx(x)

class Ops:
    def __init__(self,weights):
        self.w=weights

    def lin(self,x,k):
        w=self.w[k+'.weight'].T
        bias=self.w.get(k+'.bias')
        return x@w if bias is None else mx.addmm(bias,x,w)

    def norm(self,x,k,eps=1e-6):
        return mx.fast.layer_norm(x,self.w[k+'.weight'],self.w[k+'.bias'],eps)

    def dino(self,images):
        p='embeddings.patch_embeddings.projection'
        z=mx.conv2d(mx.array(images),self.w[p+'.weight'].transpose(0,2,3,1),stride=14)+self.w[p+'.bias']
        tokens=mx.broadcast_to(self.w['embeddings.cls_token'],(len(images),1,1536))
        x=mx.concatenate([tokens,z.reshape(len(images),-1,1536)],1)+self.w['embeddings.position_embeddings']
        for i in range(40):
            p=f'encoder.layer.{i}.'
            a=self.norm(x,p+'norm1')
            t=attn(*(heads(self.lin(a,p+'attention.attention.'+s)) for s in ('query','key','value')))
            x=x+self.lin(t,p+'attention.output.dense')*self.w[p+'layer_scale1.lambda1']
            l,r=mx.split(self.lin(self.norm(x,p+'norm2'),p+'mlp.weights_in'),2,axis=-1)
            x=x+self.lin(nn.silu(l)*r,p+'mlp.weights_out')*self.w[p+'layer_scale2.lambda1']
            if i%4==3:mx.eval(x)
        x=self.norm(x,'layernorm')
        view=np.arange(len(images))[:,None]*np.power(1e4,-np.arange(768)/768)[None,:]
        pos=mx.array(np.hstack([np.sin(view),np.cos(view)]).astype('f2'))
        return (x+pos[:,None,:]).reshape(1,-1,1536)

    def qkv(self,x,p):
        q,k,v=[heads(t) for t in mx.split(x,3,axis=-1)]
        q=mx.fast.rms_norm(q,self.w[p+'norm.query_norm.scale'],1e-6)
        k=mx.fast.rms_norm(k,self.w[p+'norm.key_norm.scale'],1e-6)
        return q,k,v

    def velocity(self,x,t,cond):
        omega=1000.*t*np.power(1000.,-np.arange(128)/128)
        pos=mx.array(np.r_[np.cos(omega),np.sin(omega)].astype('f2')).reshape(1,1,-1)
        vec=nn.silu(self.lin(nn.silu(self.lin(pos,'time_in.in_layer')),'time_in.out_layer'))
        x=self.lin(x,'latent_in')
        n=cond.shape[1]
        for i in range(16):
            b=f'double_blocks.{i}.'
            mods=[]; streams=[]
            for tkn,s in ((cond,'txt_'),(x,'img_')):
                p=b+s
                m=mx.split(self.lin(vec,p+'mod.lin'),6,axis=-1)
                mods.append((tkn,p,m))
                streams.append(self.qkv(self.lin(affine(tkn,m),p+'attn.qkv'),p+'attn.'))
            attended=attn(*(mx.concatenate(list(pair),axis=1) for pair in zip(*streams)))
            out=[]
            for (tkn,p,m),mix in zip(mods,(attended[:,:n],attended[:,n:])):
                h=tkn+m[2]*self.lin(mix,p+'attn.proj')
                f=self.lin(affine(h,m[3:]),p+'mlp.0')
                out.append(h+m[5]*self.lin(mlp_gelu(f),p+'mlp.2'))
            cond,x=out
            if i%4==3:mx.eval(x,cond)
        x=mx.concatenate([cond,x],1)
        for i in range(32):
            p=f'single_blocks.{i}.'
            m=mx.split(self.lin(vec,p+'modulation.lin'),3,axis=-1)
            h=self.lin(affine(x,m),p+'linear1')
            a=attn(*self.qkv(h[:,:,:3072],p))
            x=x+m[2]*self.lin(mx.concatenate([a,mlp_gelu(h[:,:,3072:])],-1),p+'linear2')
            if i%4==3:mx.eval(x)
        m=mx.split(self.lin(vec,'final_layer.adaLN_modulation.1'),2,axis=-1)
        return self.lin(affine(x[:,n:],m),'final_layer.linear')

    def sample(self,features):
        cond=self.lin(mx.concatenate([features,mx.zeros_like(features)],0),'cond_in')
        mx.eval(cond)
        state=mx.array(np.random.default_rng(SEED).standard_normal((1,3072,64)).astype('f2'))
        for i in range(STEPS-1):
            pair=mx.broadcast_to(state,(2,3072,64))
            v=self.velocity(pair,i/(STEPS-1),cond).astype(mx.float32)
            den=v[1:]+GUIDANCE*(v[:1]-v[1:])
            state=(state.astype(mx.float32)+den/(STEPS-1)).astype(mx.float16)
            mx.eval(state)
            require(bool(mx.isfinite(state).all().item()),'nonfinite diffusion state')
            log(f'diffusion {i+1}/{STEPS-1}, RMS {mx.sqrt(mx.mean(mx.square(state.astype(mx.float32)))).item():.5f}')
        return state

    def dec_base(self,latents):
        x=self.lin(latents/.9990943042622529,'post_kl')
        for i in range(16):
            p=f'transformer.resblocks.{i}.'
            t=self.lin(self.norm(x,p+'ln_1'),p+'attn.c_qkv')
            q,k,v=mx.split(t.reshape(1,-1,16,192),3,axis=-1)
            a=attn(self.norm(q,p+'attn.attention.q_norm'),self.norm(k,p+'attn.attention.k_norm'),v)
            x=x+self.lin(a,p+'attn.c_proj')
            x=x+self.lin(nn.gelu(self.lin(self.norm(x,p+'ln_2'),p+'mlp.c_fc')),p+'mlp.c_proj')
            if i%4==3:mx.eval(x)
        p='geo_decoder.cross_attn_decoder.'
        z=self.lin(self.norm(x,p+'ln_2'),p+'attn.c_kv')
        k,v=mx.split(z.reshape(1,-1,16,128),2,axis=-1)
        k=self.norm(k,p+'attn.attention.k_norm')
        mx.eval(k,v)
        return k,v

    def query(self,points,cache):
        p='geo_decoder.cross_attn_decoder.'
        x=mx.array(points.reshape(1,-1,3))
        z=(x[...,None]*mx.array([1,2,4,8,16,32,64,128],mx.float32)).reshape(1,-1,24)
        x=self.lin(mx.concatenate([x,mx.sin(z),mx.cos(z)],-1).astype(mx.float16),'geo_decoder.query_proj')
        q=heads(self.lin(self.norm(x,p+'ln_1'),p+'attn.c_q'))
        a=attn(self.norm(q,p+'attn.attention.q_norm'),*cache)
        x=x+self.lin(a,p+'attn.c_proj')
        x=x+self.lin(nn.gelu(self.lin(self.norm(x,p+'ln_3'),p+'mlp.c_fc')),p+'mlp.c_proj')
        out=self.lin(self.norm(x,'geo_decoder.ln_post',1e-5),'geo_decoder.output_proj')
        return np.asarray(out.astype(mx.float32)).ravel()

START=time.monotonic()
def log(msg):
    print(f'{time.monotonic()-START:7.1f}s  {msg}',flush=True)

def init():
    global mx,nn
    import mlx.core as mx
    import mlx.nn as nn
    mx.set_cache_limit(512*1024**2)
    require(mx.default_device().type==mx.gpu,'MLX GPU unavailable')
    log('Metal device initialized')

def inputs(intake,model):
    from intake import check
    info=check(intake)
    require(info['phase']=='mesh','first approve the reference sheet')
    views=intake/info['sheet']/'views'
    paths=[views/(s+'.png') for s in ('01_front','02_side_a','03_back','04_side_b')]
    require(model.is_file() and digest(model)==SHA,'require the pinned fp16 checkpoint')
    config=dict(source_sha256=info['source_sha256'],views={p.name:digest(p) for p in paths},
                weights=SHA,engine=ENGINE,steps=STEPS,guidance=GUIDANCE,seed=SEED,grid=RES)
    return paths,config

def infer(intake,model,work):
    paths,config=inputs(intake,model)
    work.mkdir(parents=True,exist_ok=False)
    init()
    save(work/'inference.json',config)
    log('Encoding 4 projections')
    dino=read_group(model,'conditioner.main_image_encoder.model')
    context=dino.dino(tensor_images(paths))
    mx.eval(context)
    require(mx.isfinite(context).all().item(),'unstable vision encoding')
    del dino
    gc.collect()
    mx.clear_cache()
    log('Initializing flow')
    flow=read_group(model,'model')
    latent=flow.sample(context)
    np.save(work/'latents.npy',np.asarray(latent))
    save(work/'sample.json',dict(sha256=digest(work/'latents.npy'),config=digest(work/'inference.json'),
        peak_bytes=mx.get_peak_memory()))
    log('Saved shape tokens')


def sample_grid(decoder,cache):
    """Evaluate a uniform coarse grid then refine a band around every zero crossing."""
    from scipy import ndimage as nd
    field=None
    for n in (RES//4, RES//2,RES):
        if field is None:
            field=np.empty((n+1,)*3,'f')
            active=np.arange(field.size,dtype=np.int32)
        else:
            # Interpolate signs only outside the refinement band. Interior and exterior remain disjoint.
            pos=field>0
            boundary=nd.maximum_filter(pos,3)!=nd.minimum_filter(pos,3)
            require(bool(boundary.any()),'empty surface')
            near=nd.maximum_filter(boundary,3)
            grid=np.arange(n+1)//2
            region=near[np.ix_(grid,grid,grid)]
            active=np.flatnonzero(region.ravel()).astype(np.int32)
            del near,pos,region,boundary
            field=field[np.ix_(grid,grid,grid)]
        log(f'grid {n}, {len(active)} samples')
        for i in range(0,len(active),12288):
            indices=active[i:i+12288]
            points=np.column_stack(np.unravel_index(indices,field.shape)).astype('f')*(2.02/n)-1.01
            field.flat[indices]=decoder.query(points,cache)
            if i and not i%(12288*50):log(f'{i}/{len(active)}')
        require(np.isfinite(field).all(),'invalid field')
        log(f'field range {field.min():.4f} .. {field.max():.4f}')
    return field

def extract(field):
    from skimage.measure import marching_cubes
    import trimesh as tm
    require(np.all([np.max(np.take(field,[0,-1],axis=i))<=0 for i in range(3)]),'surface runs off grid')
    v,f,_,_=marching_cubes(field,level=0,allow_degenerate=False)
    mesh=tm.Trimesh(v*(2.02/(len(field)-1))-1.01,f[:,::-1],process=True)
    parts=sorted(mesh.split(only_watertight=False),key=lambda m:m.area,reverse=True)
    require(parts and parts[0].is_volume,'reconstruction did not enclose the figure')
    return mesh,parts

def decode(intake,model,work):
    paths,config=inputs(intake,model)
    record=read(work/'sample.json')
    require(config==read(work/'inference.json') and digest(work/'inference.json')==record['config']
            and digest(work/'latents.npy')==record['sha256'],'stale or modified local tokens')
    require(not (work/'model.glb').exists(),'local model exists')
    init()
    x=mx.array(np.load(work/'latents.npy',allow_pickle=False))
    require(x.shape==(1,3072,64),'bad shape tokens')
    vae=read_group(model,'vae')
    cache=vae.dec_base(x)
    field=sample_grid(vae,cache)
    mesh,parts=extract(field)
    # Keep the original raw scene even when it contains small floating islands.
    mesh.export(work/'model.glb')
    save(work/'reconstruction.json',dict(input=config,latents=record['sha256'],config_sha256=record['config'],
         sha256=digest(work/'model.glb'),components=len(parts),faces=len(mesh.faces),peak_bytes=mx.get_peak_memory(),
         component_areas=[float(m.area) for m in parts[:32]],trained_on_input=False))
    log(f'Exported {len(mesh.faces)} faces, {len(parts)} components')

def main():
    import argparse
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('intake',type=Path)
    p.add_argument('--checkpoint',type=Path,required=True)
    p.add_argument('--work',type=Path,required=True)
    p.add_argument('--resume-decode',action='store_true')
    a=p.parse_args()
    if not a.resume_decode:
        infer(a.intake,a.checkpoint,a.work)
        gc.collect()
        mx.clear_cache()
    decode(a.intake,a.checkpoint,a.work)

if __name__=='__main__':
    main()
