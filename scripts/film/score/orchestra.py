"""All oscillators, noise and IRs procedural. Score by scene, 30fps picture lock."""
import numpy as np, scipy.signal as ss
from scipy.io.wavfile import write
from pathlib import Path
R=48000; N=26*R; tau=np.pi*2
rng=np.random.default_rng(714650)
dest=Path(__file__).parent
grid=np.array([14,120,240,345,450,570,660,780])/30.
beats=np.array([0,5,11,16,21,27,31,37],float)
def tm(b):
 if b<0:return b*.65
 return np.interp(b,beats,grid)
def freq(n):return 440*2**((n-69)/12)
def sec(d):return np.arange(round(d*R))/R
def filt(w,lo=None,hi=None,order=2):
 if lo is not None and hi is not None:params=[lo,hi];how='bandpass'
 elif lo is not None:params=lo;how='highpass'
 else:params=hi;how='lowpass'
 return ss.sosfilt(ss.butter(order,params,how,fs=R,output='sos'),w)
def noise(t,lo=None,hi=None):
 x=filt(rng.standard_normal(len(t)),lo,hi)
 return x/np.sqrt(np.mean(x*x))
def fade(t,att):return 1-np.exp(-t/att)
def adsr(t,dur,atk,dcy,floor,rel):
 return fade(t,atk)*(floor+(1-floor)*np.exp(-t/dcy))*np.exp(-np.maximum(0,t-dur)/rel)
def db(k):return 10**(k/20)
def sin(p):return np.sin(p*tau)
def add(x,y,t,gain,p):
 k=int(round(t*R)); i=max(0,-k); j=min(N-k,len(y))
 if i>=j:return
 a=np.clip((p+1)*np.pi*.25,0,np.pi*.5)
 gain*=1.28
 x[0,k+i:k+j]+=gain*np.cos(a)*y[i:j]
 x[1,k+i:k+j]+=gain*np.sin(a)*y[i:j]
def bus():return np.zeros((2,N))
kick,sub,drum,air,pad,arp,lead,chime,fx=[bus() for _ in range(9)]
comp=np.ones(N)
# Resonant kick body, quick upper knock and a strongly damped resonant shell
def thump(b,g=1):
 t=sec(.82);time=tm(b);p=49*t+1.51*fade(t,.033)+.75*fade(t,.003)
 body=.95*sin(p)*np.exp(-t/.143)+.18*sin(2*p)*np.exp(-t/.081)
 body+=.075*noise(t,2500,9000)*np.exp(-t/.004)
 body=np.tanh(body*1.78)*fade(t,.00022)
 add(kick,body,time,.69*g,0)
 k=round(time*R); d=1-.33*g*fade(t,.001)*np.exp(-t/.128)
 comp[k:k+len(t)]=np.minimum(comp[k:k+len(t)],d)
def hit(b,g=1):
 t=sec(.68);a=tm(b)+.006
 x=sin(186*t+.8*fade(t,.021))*np.exp(-t/.073)
 x+=.32*sin(293*t+.6*fade(t,.031))*np.exp(-t/.047)
 x+=.55*noise(t,1130,7900)*np.exp(-t/.089)
 x+=.32*noise(t,830,2200)*np.exp(-t/.068)
 add(drum,x*fade(t,.0008),a,.264*g,-.05)
 for i in range(4):
  x=noise(t,1250,5300)*fade(t,.0015)*np.exp(-t/(.013 if i<3 else .124))
  add(drum,x,a-.009+i*.0101,.078*g,(-1)**i*.39)
def tom(b,n,g,p):
 t=sec(.77);f=freq(n);u=t*f+1.34*fade(t,.049)
 x=sin(u)*np.exp(-t/.136)+.36*sin(u*1.42)*np.exp(-t/.086)+.1*noise(t,620,3000)*np.exp(-t/.017)
 add(drum,np.tanh(1.42*x)*fade(t,.0009),tm(b),g*.315,p)
def hat(b,g=1,d=.034,p=.23):
 t=sec(d*6)
 w=noise(t,6750,15300)+.34*noise(t,3400,7200)
 x=w*np.exp(-t/d)+.57*sin(7371*t+1.5*sin(t*2291))*np.exp(-t/.014)
 add(air,x*fade(t,.00069),tm(b)+rng.uniform(-.001,.005),g*.082,p)
def wash(b,g=1,rev=False):
 t=sec(2.56)
 w=noise(t,4100,12950)*.6+.48*noise(t,920,4900)+.15*noise(t,4000,4270)
 x=w*fade(t,.0021)*np.exp(-t/(.35 if rev else .621))
 if rev:add(air,x[::-1],tm(b)-2.565,.102*g,-.48)
 else:add(air,x,tm(b),.098*g,.51)
def bass(b,n,d,g=1):
 f=freq(n);t=sec(d+.346)
 ph=f*t+.058*fade(t,.01)
 env=adsr(t,d,.006,.114,.77,.057)
 v=.84*sin(ph)+.575*sin(ph*2-.012)+.243*sin(3*ph)+.145*sin(4*ph)+.057*sin(6*ph)
 v+=.15*sin(ph*2.008+.1)
 add(sub,np.tanh(v*1.46)*env,tm(b),g*.42,0)
def padvoice(b,n,d,g=1,final=False):
 t=sec(d+1.48);f=freq(n);a=.18 if b>0 else .049
 env=adsr(t,d,a,1.1,.71,.31)
 if final:env*=np.exp(-.34*t)
 for q,ratio in enumerate([.993,1.003,1.009]):
  p=f*t*ratio+rng.random()+.133*sin(t*rng.uniform(1.2,2.8)+rng.random())
  x=sin(p)+.45*sin(2*p+.01)+.335*sin(3*p+.013)+.221*sin(4*p+.028)+.148*sin(5*p+.06)+.089*sin(6*p)
  add(pad,x*env,tm(b)-.028+rng.uniform(0,.034),g*.041,[-.68,.14,.72][q])
def pluck(b,n,g,p,slow=1):
 t=sec(1.28*slow);f=freq(n)
 env=fade(t,.0017)*np.exp(-t/(.118*slow))
 q=f*t+.014*fade(t,.022)
 x=sin(q+.083*sin(2*q)*np.exp(-t/.064))+.35*sin(q*2.001)+.13*sin(q*3.005)*np.exp(-t/.08)
 x+=.053*noise(t,1260,4900)*np.exp(-t/.014)
 add(arp,x*env,tm(b)+rng.uniform(-.004,.005),g*.192,p)
def bell(b,n,g=1,p=.16):
 t=sec(2.88);f=freq(n)
 ph=t*f+.009*fade(t,.004)
 x=sin(ph)+.45*sin(ph*1.002)+.336*sin(ph*2.006)*np.exp(-t/.368)+.116*sin(ph*4.08)*np.exp(-t/.212)
 x+=.094*sin(6.789*ph)*np.exp(-t/.055)
 add(chime,x*fade(t,.002)*np.exp(-t/.416),tm(b),.146*g,p)
def brass(b,n,l,g=1,lag=.0,multi=1):
 f=freq(n); d=tm(b+l)-tm(b);t=sec(d+.76)
 v=adsr(t,d,.016,.172,.75,.109);v*=1+.016*sin(t*5.9)
 wob=.022*fade(t,.28)*sin(t*4.86)
 phase=-.158*fade(t,.019)+wob
 for q,(det,vol,p) in enumerate([(1.0,.79,.03),(.996,.36,-.56),(1.005,.41,.56)]):
  ph=t*f*det+phase+q*.21
  x=sin(ph)+.49*sin(ph*2-.054)+.261*sin(ph*3-.12)+.151*sin(ph*4-.21)+.092*sin(ph*5-.26)
  x+=(.106*sin(ph*6-.26)+.079*sin(ph*7-.34)+.075*sin(ph*8-.39)+.055*sin(ph*9-.42))*(.4+np.exp(-t/.183))
  x=np.tanh(x*1.22)
  add(lead,x*v,tm(b)+lag+q*.004,g*.252*vol,p)
 if multi:
  high=(sin(2*phase+2.001*t*f)+.32*sin(4*phase+4.012*t*f)+.17*sin(6*phase+6.018*t*f))*fade(t,.014)
  add(lead,high*v,tm(b)+lag+.007,g*.062,-.11)
  low=sin(.5*t*f+phase*.5)+.3*sin(1.5*t*f)
  add(lead,low*v,tm(b)+lag+.013,g*.083,-.09)
# tonal sweeps with a low arcing impact
def arc(b,g=1):
 t=sec(1.6)
 w=noise(t,420,5100)*.255 +noise(t,153,724)*.59
 ph=68*t+215*(1.-np.exp(-1.5*t))
 x=sin(ph)*.155+.55*w
 add(fx,(x*np.exp(-t/.269)*fade(t,.018))[::-1],tm(b)-1.594,g*.166,-.29)
 t=sec(1.8);x=sin(41*t+2.52*fade(t,.117))*.67+noise(t,167,657)*.104
 add(fx,x*np.exp(-t/.47)*fade(t,.018),tm(b),g*.303,.11)
# short stereo space and long upper tail from generated impulse responses
def verb(x,d,predelay):
 t=sec(d*1.65);out=bus()
 for i in range(2):
  h=noise(t,220,5900)*np.exp(-6*t/d)*fade(t,.012)
  for tt,gg in [(0,.31),(.024,.29),(.047,.24),(.088,.2)]:h[round(R*(tt+.011*i))]+=gg*28
  h/=np.sqrt(np.sum(h*h))
  k=round(predelay*R)
  out[i,k:]=ss.oaconvolve(x[i]*.75+x[1-i]*.25,h)[:N-k]
 return out
def delay(x):
 out=bus()
 for b,l in zip(beats[:-1],beats[1:]):
  i,j=round(tm(b)*R),round(tm(l)*R)
  d=round(.75*(j-i)/(l-b))
  for q in range(1,4):
   p=min(N-d*q,j)
   out[:,i+q*d:p+q*d]+=x[::-1 if q%2 else 1,i:p]*.31**q
 return out
