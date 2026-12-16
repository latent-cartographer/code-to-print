"""Independent, off-grid challenges for each link and the assembled kinematic chain."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import numpy as np
from scipy.stats import qmc

from assembly_geometry import require
from revision_core import digest, identity, joints
from revision_motion import matrices, pose_grid, test_grid


def challenge(data, cfg):
    """Scrambled low-discrepancy angles, separate from the polar optimization grid.

    A ball command is bearing, inclination, twist. The effective tilt distribution is
    biased towards the boundary. A swivel only receives twist. Include single-link
    sweeps, as well as simultaneous motion.
    """
    links = joints(data)
    balls = {k for k,c in links.items() if c['joints'][0]['type']=='ball'}
    require(balls == set(cfg['ball_joints']), 'challenge topology mismatch')
    one, together = 512, 1024
    count = one*len(links) + together
    angles = {k: np.zeros((count,3)) for k in links}
    groups = {}
    bound = max(cfg['tilt_deg'])
    seed = int(identity(['scrambled-sobol/1',data['source_sha256'],list(links)])[:8],16)
    sample = qmc.Sobol(3*len(links),scramble=True,seed=seed).random_base2(11)
    for i,n in enumerate(links):
        groups[n] = slice(i*one,(i+1)*one)
        for target,rows in ((groups[n],sample[:one]),(slice(-together,None),sample[-together:])):
            q = rows[:,3*i:3*i+3]
            angles[n][target,2] = 180*q[:,2]-90
            if n in balls:
                angles[n][target,:2] = np.column_stack([360*q[:,0],bound*np.sqrt(q[:,1])])
    groups['combined'] = slice(-together,None)
    return angles,groups


@dataclass
class Suite:
    key: str
    path: Path
    angles: dict
    groups: dict
    baseline: np.ndarray | None = None
    winner: np.ndarray | None = None

    def measure(self, screen):
        mask,ev=test_grid(screen,self.angles,self.groups,self.baseline,complete=True)
        if self.baseline is None:
            require(ev['passed']>0, f'{self.key}: no feasible baseline sample')
            self.baseline=mask
        return mask,ev

    def record(self,winner):
        require(not np.any((~self.baseline) & winner), 'refusing to store a regression')
        np.savez_compressed(self.path,baseline_blocked=self.baseline,chosen_blocked=winner,**self.angles)
        self.winner=winner
        return digest(self.path)

    def restore(self,reference,chosen,expected_hash):
        require(digest(self.path)==expected_hash,'changed '+self.key+' archive')
        with np.load(self.path,allow_pickle=False) as saved:
            require(set(saved.files)=={'baseline_blocked','chosen_blocked',*self.angles}
                    and all(np.array_equal(saved[k],v)for k,v in self.angles.items()),'substituted '+self.key+' angles')
            old,new=saved['baseline_blocked'],saved['chosen_blocked']
        count=len(next(iter(self.angles.values())))
        require(old.shape==new.shape==(count,) and old.dtype==new.dtype==np.bool_,
                'invalid feasibility masks')
        require(not np.any((~old)&new) and reference['samples']==chosen['samples']==count and
                reference['passed']==chosen['baseline_passed']==chosen['retained']==int((~old).sum())>0 and
                chosen['lost']==0 and not chosen['lost_poses'] and chosen['passed']==int((~new).sum()) and
                chosen['gained']==int((old&~new).sum()), 'inconsistent '+self.key+' pose retention')
        for k,s in self.groups.items():
            require(chosen['groups'][k]==dict(samples=len(old[s]),baseline_passed=int((~old[s]).sum()),lost=0),
                    'inconsistent per-link counts')
        self.baseline,self.winner=old,new

    def replay(self,screen,reference):
        got,_=test_grid(screen,self.angles,self.groups)
        expected=self.baseline if reference else self.winner
        require(np.array_equal(got,expected), self.key+' feasibility changed on replay')


def suites(d,data,cfg):
    return (Suite('grid', d/'pose-grid.npz', *pose_grid(data,cfg)),
            Suite('challenge', d/'off-grid.npz', *challenge(data,cfg)))


def verify_recovered(screen, suites_, candidates, winner):
    """Repeat known counterexamples with full solid intersections, bypassing the BVH."""
    tested={}
    for suite in suites_:
        ids=sorted({int(row['sample']) for key,v in candidates.items() if key!=winner
                    for row in v.get(suite.key,{}).get('lost_poses',[])})
        if not ids:continue
        require(min(ids)>=0 and max(ids)<len(suite.baseline) and not suite.baseline[ids].any(),
                'counterexample must be a valid baseline pose')
        samples={n:q[ids] for n,q in suite.angles.items()}
        bad,_,stat=screen.evaluate(matrices(screen.data,samples),exact=True)
        require(not bad.any(), 'previously rejected pose failed exact replay')
        tested[suite.key]=dict(samples=ids,angles_sha256=identity({n:q.tolist() for n,q in samples.items()}),
                               checked=stat['boolean_checks'],blocked=int(bad.sum()))
    return tested
