"""Bounded, per-interface retries. Recut the stock, never translate a finished part."""
from __future__ import annotations
from collections import Counter
from copy import deepcopy
import math
import numpy as np

from revision_core import identity, joints, local_frame, to_solid
from revision_geometry import _patch


def different_links(data,left,right):
    """Moving the common ancestor cannot change a collision within a subtree."""
    parents={c['child']:c['parent'] for c in data['cuts']}
    for c in data['cuts']:
        for j in c['joints']:
            if 'pin' in j:parents[j['pin']]=c['parent']
    balls={n for n,c in joints(data).items() if c['joints'][0]['type']=='ball'}
    def chain(n):
        found=set()
        while n in parents and n not in found:
            found.add(n)
            n=parents[n]
        return found
    return sorted((chain(left)^chain(right)) & balls)


def outer_contact(ev,child):
    hits=list(ev.get('path_intersections',[]))
    for key in ('grid','challenge'):
        for row in ev.get(key,{}).get('lost_poses',[]):
            hits.extend(row['intersections'])
    return max((h['outer_contact_mm'] for h in hits
                if 'outer_contact_mm' in h and h['pair'][1]==child),default=0.)


def describe_failure(ev,old):
    counts=Counter()
    for tag in ('grid','challenge'):
        for event in ev.get(tag,{}).get('lost_poses',[]):
            for pair in event['intersections']:
                counts.update(different_links(old,*pair['pair']))
    for m in ev.get('path_intersections',[]):
        counts.update(different_links(old,*m['pair']))
    if counts:
        return 'motion',sorted(counts,key=lambda n:(-counts[n],n))
    if ev.get('failed_cut'):
        n=ev['failed_cut']
        if n in ev['profile']:return 'geometry',[n]
    if ev.get('violations'):
        hit=[n for n in ev['visible']['regions'] if any(s.startswith(n+' ') for s in ev['violations'])]
        if hit:return 'projection',sorted(hit)
    return 'checks',sorted(ev['profile'])


def profile_token(profile):
    # Normalise integral floats and suppress self retries.
    return identity({n:[round(float(p['outer_mm']),6),*(round(float(x),6) for x in p['shift_mm'])]
                     for n,p in profile.items()})


class Retry:
    def __init__(self, master, old, cfg, options):
        self.master,self.old,self.cfg=master,old,cfg
        self.options={k:o for k,o in options.items() if k not in ('trial','flat')}
        self.seen={profile_token(o) for o in options.values()}
        self.limit=min(24,6+4*len(cfg['ball_joints']))
        self.local={}

    def section(self,n,shift):
        c=joints(self.old)[n]
        if n not in self.local:
            self.local[n]=to_solid(self.master).transform(np.linalg.inv(local_frame(c))[:3])
        h=c['joints'][0]['center_offset_mm']
        delta=np.asarray(shift,float)
        pts,_=_patch(self.local[n],delta[2]-h)
        r=math.hypot(float(np.linalg.norm(pts-delta[:2],axis=1).max()),h)
        return dict(shift_mm=delta.tolist(),outer_mm=round(r+.12,3))

    def edits(self,n,seed,cause,contact):
        # Recenter a changed pivot first for external collisions. An unchanged
        # pivot might still benefit from a different ownership boundary.
        order=('spherical','inset','contour') if cause=='motion' else ('inset','spherical','contour')
        for key in order:
            row=self.options.get(key,{}).get(n)
            if row:yield key,row
        move=np.asarray(seed['shift_mm'],float)
        if np.linalg.norm(move)>1.e-6:
            for portion in (0.,.5,.25,.75):
                try:
                    yield 'recenter',self.section(n,move*portion)
                except ValueError:
                    continue
        # The observed contact bounds the sweep only for this pivot. Move
        # the ownership boundary beyond those samples by one design clearance.
        # If the stock cannot support that, try a closer boundary. The same
        # post-export margin test applies to either result.
        if contact:
            for size in (contact+self.cfg['external_gap_mm'],contact):
                if size>seed['outer_mm']:
                    yield 'swept_radius',dict(seed,outer_mm=math.ceil(1000*size)/1000)
        # A small change to the transfer radius may avoid a disconnected shell.
        # Outer clearance, socket, wall, motion limits and contact rules stay fixed.
        delta=min(self.cfg['external_gap_mm']*.5,seed['outer_mm']*.025)
        for step in (1,-1,2,-2):
            yield 'rim',dict(seed,outer_mm=round(seed['outer_mm']+step*delta,4))

    def candidates(self,report):
        ranked=[]
        for key,ev in list(report.items()):
            if key=='flat' or ev.get('status')!='rejected':continue
            cause,links=describe_failure(ev,self.old)
            ev['failure_scope']=dict(cause=cause,links=links)
            ranked.append((['motion','projection','geometry','checks'].index(cause),key,cause,links))
        for _,k,cause,links in sorted(ranked):
            base=report[k]['profile']
            for n in links:
                seed=base.get(n) or self.options.get('spherical',{}).get(n)
                if not seed:continue
                contact=outer_contact(report[k],n)
                for method,opt in self.edits(n,seed,cause,contact):
                    if not 0<opt['outer_mm']<=self.cfg['ball_joints'][n]['region_mm']:continue
                    if np.linalg.norm(opt['shift_mm'])>self.cfg['max_shift_mm']+1e-8:continue
                    candidate={**deepcopy(base),n:opt}
                    signature=profile_token(candidate)
                    if signature in self.seen:continue
                    trace=dict(parent=k,cause=cause,changed=n,method=method,links=links)
                    if method=='swept_radius':trace['contact_mm']=contact
                    yield candidate,trace

    def next(self,report):
        # Interleave failed links before spending the budget on radius changes.
        # Recompute after every failure, since several interfaces can fail independently.
        queue={}
        for candidate,trace in self.candidates(report):
            signature=profile_token(candidate)
            cost={'swept_radius':1,'recenter':2,'rim':3}.get(trace['method'],0)
            priority=(trace['cause']!='motion',cost,-len(candidate))
            if signature not in queue or priority<queue[signature][0]:
                queue[signature]=(priority,candidate,trace)
        if not queue:return None
        signature=min(queue,key=lambda x:queue[x][0])
        self.seen.add(signature)
        return queue[signature][1:]


def local_frontier(report,old):
    """Take the best measured outline on each unaffected link as a proposal only.

    A rejected assembly cannot win. Even a combination of individually good
    sections is rebuilt and inspected on the complete, re-imported model.
    """
    options={}
    for key,ev in report.items():
        if key=='flat' or not ev.get('visible') or ev.get('violations'):continue
        excluded=set()
        if ev.get('status')=='rejected':
            why,links=describe_failure(ev,old)
            if why!='motion':continue
            excluded.update(links)
        for n,row in ev['profile'].items():
            if n in excluded:continue
            score=ev['visible']['regions'][n]['percent']
            options.setdefault(n,[]).append((score['retreated']+score['added'],
                                                float(np.linalg.norm(row['shift_mm'])),key,row))
    choice={n:min(items,key=lambda t:t[:3]) for n,items in options.items()}
    source={n:item[2] for n,item in choice.items()}
    if len(set(source.values()))<2:return None
    result={n:deepcopy(item[3]) for n,item in choice.items()}
    return result,dict(method='per_link',sources=source)
