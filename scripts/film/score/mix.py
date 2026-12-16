from pathlib import Path
from scipy.io.wavfile import read, write
from scipy import signal as s,ndimage as ndi
import numpy as np, subprocess as sp,sys,re
root=Path(__file__).parent
machine=sys.argv[1] if len(sys.argv)>1 else root/'sound.wav'
out=Path(sys.argv[2]) if len(sys.argv)>2 else root/'mix.wav'
def db(k): return 10**(k/20)
def src(file):
 r,w=read(file)
 assert w.shape==(48000*26,2) and r==48000
 if w.dtype.kind=='i':w=w.astype(float)/2**(w.dtype.itemsize*8-1)
 return w.astype(float)
def meter(w):
 r=sp.run(['ffmpeg','-hide_banner','-f','f32le','-ar','48000','-ac','2','-i','-','-af','ebur128=peak=true','-f','null','-'],input=w.astype('f').tobytes(),stderr=sp.PIPE)
 x=r.stderr.decode().split('Summary:')[-1]
 return float(re.search(r'I:\s+([-0-9.]+) LUFS',x)[1]),float(re.search(r'Peak:\s+([-0-9.]+) dBFS',x)[1])
def master(file,w,lufs=-16):
 level,peak=meter(w)
 w*=db(lufs-level)
 hot=np.maximum(1.,ndi.maximum_filter1d(abs(w).max(axis=1),size=580)/db(-1.65))
 w/=ndi.gaussian_filter1d(hot,sigma=94)[:,None]
 q=meter(w)
 print(file,q,abs(w).max())
 assert abs(w).max()<.97
 write(file,48000,np.int16(w*32767))
us=src(root/'premaster.wav')
us*=db(-16.85-meter(us)[0])
master(root/'score.wav',us.copy())
mech=src(machine)
mech*=db(-25.1-meter(mech)[0])
t=np.arange(len(mech))/48000
from scipy.special import expit
def smooth(lo,hi):return expit((t-lo)/.067)*expit((hi-t)/.067)
close=smooth(2.6,5.2)+smooth(11.23,14.12)+smooth(20.43,22.4)
wide=smooth(5.2,11.23)+smooth(14.13,20.43)
mix=us*db(-1.0*close[:,None])+mech*db((2.45*close-2.05*wide)[:,None])
master(out,mix)
