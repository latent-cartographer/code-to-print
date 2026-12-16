from pathlib import Path
from scipy.io.wavfile import read, write
from scipy import signal as s,ndimage as ndi
import numpy as np, subprocess as sp,sys,re
root=Path(__file__).parent
original=Path(sys.argv[1]) if len(sys.argv)>1 else root/'mix.wav'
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
def master(file,w):
 hot=np.maximum(1.,ndi.maximum_filter1d(abs(w).max(axis=1),size=580)/db(-1.85))
 w/=np.maximum(1.,ndi.gaussian_filter1d(hot-1,sigma=94)+1.)[:,None]
 q=meter(w)
 print(file,q,abs(w).max())
 assert abs(w).max()<.97
 write(file,48000,np.int16(w*32768))
R=48000
prev=src(original)
score=src(root/'reprise.wav')
score*=db(-15.9-meter(score[4*R:])[0])
conductor=np.zeros((48*R,2));conductor[:26*R]=prev;conductor[22*R:]+=score
master(root/'combined.wav',conductor)
show=score[4*R:].copy()
show[:108]*=np.sin(np.linspace(0,np.pi*.5,108))[:,None]**2
master(root/'showcase.wav',show)
assert np.array_equal(prev[:1078300],conductor[:1078300])
print('Seam',np.max(np.abs(conductor[R*26]-conductor[R*26-1])),np.max(np.abs(conductor[-20:])),np.max(abs(show[0])))
print('Sections', np.round(20*np.log10(np.mean(conductor.reshape(48,-1)**2,axis=1)**.5),1))
