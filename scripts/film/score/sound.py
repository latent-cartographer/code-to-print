"""Belt-drive motion, cooling fan and near-field room, driven by the rendered camera timeline.
Run with numpy/scipy installed. By default uses timeline.csv and writes sound.wav beside this file.
"""
import argparse
from pathlib import Path
import numpy as np
from scipy import signal as s, ndimage
from scipy.io.wavfile import write as wav_write

HERE=Path(__file__).resolve().parent
ap=argparse.ArgumentParser()
ap.add_argument('--demo',action='store_true')
ap.add_argument('--fps',type=float,default=30.)
ap.add_argument('--timeline',type=Path,default=HERE/'timeline.csv')
ap.add_argument('--output',type=Path,default=HERE/'sound.wav')
opt=ap.parse_args()
rng=np.random.default_rng(257302)
sr=48000; cr=1200; hop=sr//cr
if opt.demo:
    ft=np.arange(780)/opt.fps
    ramp=lambda lo,hi: np.clip((ft-lo)/(hi-lo),0.,1.)
    mx=np.interp(ft,[0,.43,1,3.4,3.8,23,23.9,24.4],[258,258,150,150,130,135,4,4])+np.sin(ft*14)*17*ramp(.9,1.15)*(1-ramp(3.4,3.8))
    my=np.interp(ft,[0,.43,1,3.4,3.8,23,23.9,24.4],[200,200,132,132,120,138,238,238])+np.cos(ft*14)*17*ramp(.9,1.15)*(1-ramp(3.4,3.8))
    mx+=rng.normal(0,46,len(ft))*ramp(3.75,4)*(1-ramp(22.8,23.2))
    my+=rng.normal(0,20,len(ft))*ramp(3.75,4)*(1-ramp(22.8,23.2))
    mz=(1-ramp(.43,1))*6+ramp(1,23)*53+ramp(23.,24.3)*24
else:
    frames=np.loadtxt(opt.timeline,delimiter=',',usecols=(0,1,2,3),skiprows=1)
    assert np.isfinite(frames).all() and np.allclose(frames[:,0],np.arange(len(frames)))
    ft,mx,my,mz=frames.T
    ft=ft/opt.fps
    extra=np.loadtxt(opt.timeline,delimiter=',',usecols=(4,6),skiprows=1)
    end_count=extra[:,0].astype(int)
    frozen=np.where(np.isin(extra[:,1],[2,4]))[0]
    # Hidden print travel between successive parked snapshots is represented
    # by one actual extrusion from the middle of each frame's G-code range.
    if frozen.size>1 and np.max(np.ptp(frames[frozen,1:3],axis=0))<.1:
        source=HERE/'paths.bin'
        gpath=np.memmap(source,dtype='<f4',mode='r').reshape(-1,8)
        left=end_count[frozen-1]
        interval=end_count[frozen]-left
        anchor=left+np.floor(interval*rng.uniform(.18,.82,len(frozen))).astype(int)
        mx[frozen],my[frozen]=gpath[anchor,2:4].T
N=int(round(sr*len(ft)/opt.fps))
t=np.arange(N)/sr; u=np.arange(0,N,hop)/sr
tau=2*np.pi
st=np.zeros((2,N))
def smooth(a,d):
    return ndimage.gaussian_filter1d(a,cr*d,mode='nearest',truncate=3)
def up(a):
    return np.interp(t,u,a)
def ctrl(a):
    return np.interp(u,ft,a)
def noise():
    return rng.standard_normal(N)
def rms(x):
    return np.sqrt(np.mean(x*x)+1e-16)
def unit(x):
    return x/rms(x)
def filtered(x,lo,hi,order=2):
    return s.sosfilt(s.butter(order,[lo,hi],fs=sr,btype='bandpass',output='sos'),x)
def band(lo,hi):
    return unit(filtered(noise(),lo,hi))
def phase(cps):
    return np.cumsum(up(cps))*(tau/sr)
def spread(mono,pan,itd=True):
    # pan is nominal source azimuth normalized by 90 degrees
    for i,sign in enumerate((-1,1)):
        src=mono
        if itd:
            src=np.interp(t+sign*pan*.00024,t,mono)
        st[i]+=src*np.sqrt(.5+sign*pan*.5)
def wander(hz):
    n=max(8,round(u[-1]*hz))
    return np.interp(u,np.linspace(0,u[-1],n),rng.standard_normal(n))
x=ctrl(mx);y=ctrl(my);z=ctrl(mz)
stationary_lapse=np.zeros_like(ft)
if not opt.demo and len(frozen)>1:stationary_lapse[frozen]=1.
lapse=smooth(ctrl(stationary_lapse),.048)
wide=up(lapse)
# Limit the apparent motor rates in time-compressed passages, keeping direction,
# pauses, short traversals, acceleration peaks and carriage location.
def motion(a,peak):
    v=cr*np.gradient(a)
    v=peak*np.tanh(v/peak)
    return smooth(v,.017),smooth(abs(v),.040)
vx,sx=motion(x,245);vy,sy=motion(-y,193)
vzz,sz=motion(z,32)
xpan=up(.42*np.tanh((smooth(x,.088)-139)/105))
# Near-field HVAC with a quieter diffuse floor and soft 50 Hz mains components.
ambient=band(52,230)*.012+band(200,950)*.007+band(700,3500)*.003
ambient+=.003*np.sin(tau*50*t)+.0038*np.sin(tau*100*t+.1)
spread(ambient,-.14,False)
for i in range(2):
    st[i]+=.0075*band(90,850)+.0038*band(370,3650)
# A slowly building flow, plus weaker rotor harmonics under the broad turbulent noise.
spin=np.clip((z-.12)/2.3,0,1)
spin=smooth(spin,.43)
if z[0]>1: # initial approach from a parked height
    spin=smooth(np.clip(np.maximum.accumulate(np.minimum(z,np.arange(len(z))*.0008))/.8,0,1),.68)
end=np.flatnonzero((sx+sy)>5)
if len(end):
    spin*=np.exp(-np.maximum(0,u-u[end[-1]]-.07)*1.95)
fan_pan=xpan*.54
rate=60.+20*spin+.46*wander(2.2)+.24*wander(13)
rotor=phase(rate)
fan=.020*band(145,540)+.017*band(590,1510)+.0099*band(1600,4100)+.0031*band(4000,8200)
fan*=1+.047*np.sin(rotor)+.022*np.sin(7*rotor)
fan+=.0082*np.sin(rotor)+.0101*np.sin(2*rotor+.5)+.0065*np.sin(7*rotor)+.0018*np.sin(14*rotor+.9)
fan*=up((.59+.47*spin)*(1+.023*wander(2.6)+.012*wander(18)))
spread(fan,fan_pan)
del ambient,fan,rotor
# Belt and toolhead sign, velocity and timbre. Separate carriage and heavier bed.
for axis,(v,env,peak,pan) in enumerate(((vx,sx,245,xpan),(vy,sy,193,-.12))):
    heavy=bool(axis)
    speed=smooth(.41*abs(v)+.59*env,.009)
    mag=np.clip(speed/peak,0,1)
    dr=np.tanh(v/45)
    moving=up((1-np.exp(-speed/32))*(.58+.52*mag))
    glint=up(.52+.48*dr)
    # Step rate with local microstep jitter. Keep the highest harmonics understated.
    cps=speed*(1+.006*wander(42)+.003*wander(119))
    ph=phase(cps)
    driver=.20*np.sin(1.25*ph+.1)+.21*np.sin(2.5*ph-.7)
    driver+=(.24+.136*glint)*np.sin(5*ph+.33)
    driver+=.23*np.sin(10*ph)+.117*np.sin(15*ph+.8)+.083*np.sin(20*ph+.35)
    driver=filtered(driver,130,2890)
    driver*=1+.14*up(wander(47))
    # Guide rollers and belts excite several ranges of the carriage spectrum.
    m=band(92 if heavy else 190,390 if heavy else 590)*(.022 if heavy else .016)
    m+=band(315,940)*.019+band(770,2300)*.013+band(1770,4900)*.007
    m*=1+.14*np.sin(.5*ph)+.08*np.sin(1.25*ph)+.08*glint
    m+=driver*(.051 if heavy else .067)
    m+=.009*np.sin(2.5*ph+.35)*band(533,672)
    m+=.006*np.sin(5*ph+.25)*band(830,941)
    m*=moving*(1-.13*moving)
    # Mechanically coupled changes of direction, occasionally a light stop on the rail.
    da=np.abs(np.gradient(v)*cr)/peak
    acc=smooth(da,.009)
    apex,_=s.find_peaks(acc,distance=int(.058*cr),height=5,prominence=2.4)
    events=np.zeros(N)
    for q in apex:
        gain=min(1.25,acc[q]/24)**1.28*rng.uniform(.45,1.15)
        events[q*hop]=gain*(1-.50*lapse[q])
    exc=s.lfilter([1],[1,-np.exp(-1/(sr*.0037))],events)
    m+=exc*(band(225,1320)*.084+band(960,4520)*.034)
    for hz,k,decay in [(164 if heavy else 242,.035,.020),(313 if heavy else 504,.024,.015),(981,.016,.008)]:
        impulse_t=np.arange(int(sr*.125))/sr
        ir=k*np.exp(-impulse_t/decay)*np.sin(tau*hz*impulse_t)
        m+=s.oaconvolve(events,ir,mode='full')[:N]
    spread(m*(1-.245*wide),pan)
    del glint,driver,ph,m,moving
# Short extruder/roller sounds for major carriage transitions and settle at park.
tic=np.zeros(N)
transfers,_=s.find_peaks(sx+sy,height=165,prominence=94,distance=int(.33*cr))
transfers=list(transfers)
if len(end):transfers.append(end[-1])
for index,j in enumerate(transfers):
    k=min(j*hop+round(.11*sr),N-1)
    tic[k]=rng.uniform(.42,.61)
    k+=round(sr*rng.uniform(.029,.052))
    if k<N:tic[k]=rng.uniform(.15,.25)
ticenv=s.lfilter([1],[1,-np.exp(-1/(sr*.0023))],tic)
contact=ticenv*(.09*band(410,1300)+.072*band(1730,4840))
tt=np.arange(int(.12*sr))/sr
for freq,amp,fall in [(276,.061,.016),(596,.04,.009),(1948,.026,.0029)]:
    ir=amp*np.exp(-tt/fall)*np.sin(tau*tt*freq)
    contact+=s.oaconvolve(tic,ir,mode='full')[:N]
spread(contact*(1-.28*wide),xpan)
# The lead screws are quiet until a distinct lift, chiefly at park.
e=up(np.clip((sz-4)/18,0,1))
ps=phase(12*smooth(3.25*np.sqrt(cr*np.abs(np.gradient(z))),.031)+wander(46)*2.35)
spread(e*(.017*band(110,620)+.011*np.sin(ps)+.005*np.sin(ps*2)),.1,False)
# Short early reflections, then a low-key diffuse room response.
for i in range(2):
    ir=np.zeros(round(sr*.29))
    rt=np.arange(len(ir))/sr
    for j,(sec,k) in enumerate(((.0038,.16),(.0087,.115),(.0128,.10),(.0213,.059),(.035,.048))):
        ir[round(sr*(sec+rng.uniform(-.0006,.0006)))]=k
    ir+=rng.normal(0,1,len(ir))*.006*np.exp(-rt*22)*(rt>.012)
    st[i]+=s.oaconvolve(filtered(st[i],95,4150),ir,mode='full')[:N]
    st[i]=filtered(st[i],57,12100)
st*=np.minimum(1,t/.12)
st*=np.minimum(1,(t[-1]-t)/.41)
st*=.058/rms(st)
st=.78*np.tanh(st/.78)
print(f'Duration {N/sr:.3f}, peak {20*np.log10(abs(st).max()):.1f} dB, rms {20*np.log10(rms(st)):.1f} dB, stereo correlation {np.corrcoef(st)[0,1]:.3f}, last movement {u[end[-1]] if len(end) else 0:.2f}s')
wav_write(opt.output,sr,np.rint(st.T*32767).astype('<i2'))
