"""All oscillators, noise and IRs procedural. Score by scene, 30fps picture lock."""
import numpy as np, scipy.signal as ss
from scipy.io.wavfile import write
from pathlib import Path
R=48000; N=26*R; tau=np.pi*2
rng=np.random.default_rng(93874)
dest=Path(__file__).parent
grid=np.array([0,78,156,245,337,424,510,613,674,774])/30.
beats=np.array([0,4,8,12,16,20,24,29,32,36],float)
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
# G minor / Bb. Each 4 beat section corresponds to a real change of camera.
changes=[
 (0,4,31,[50,55,58,65,69],[55,62,69,70,74,69,62,65]),
 (4,4,39,[51,55,58,62,65],[55,58,62,65,70,67,62,58]),
 (8,4,34,[53,58,62,65,72],[58,65,70,74,77,74,72,65]),
 (12,4,29,[53,57,60,62,67],[53,60,65,69,72,69,67,60]),
 (16,4,31,[50,55,58,65,69],[55,62,69,70,74,69,62,65]),
 (20,4,39,[51,55,58,62,65],[55,58,62,65,70,67,62,58]),
 (24,3,36,[48,55,60,63,70],[55,60,63,67,70,74,67,63]),
 (27,2,39,[51,55,58,65,70],[55,62,65,70,75,70,67,65]),
 (29,1.5,38,[50,55,57,60,65],[50,57,62,67,72,69,67,62]),
 (30.5,1.5,38,[50,54,57,60,69],[54,57,60,66,69,72,78,81]),
 (32,3,31,[50,55,58,62,69],[55,62,69,70,74,69,62,65])]
for b,l,root,voicing,seq in changes:
 d=tm(b+l)-tm(b)
 for n in voicing:
  padvoice(b,n,d-.07,(.75 if b in [0,4,16,29] else 1.04),b==32)
 if b==32:
  bass(32,31,1.74,1.06)
  break
 for k in range(round(l*4)):
  if k%2==0 and b in [0,4,16,29,30.5] and k not in [0,6,8,14]:continue
  if b+k/4>=31.72:continue
  pluck(b+k/4,seq[k%8],(.8 if k%2==0 else .56)*(.86 if b>=8 else 1.12),-.42 if k%2==0 else .41)
 for k in range(round(l*2)):
  if k==0 or k%2==1 or b>=8 and k!=2:
   if k==0:note=root
   elif k%8==7:note=root+7
   elif k%8 in [3,6]:note=root+12
   else:note=root
   dur=.77 if k==0 or k==1 and l>1.5 else .40
   if k==0:dur=.46
   if b+k*.5>=31.4:continue
   bass(b+k*.5,note,tm(b+k*.5+dur)-tm(b+k*.5),(.85 if b<8 else .97)*(.95 if k%2==0 else .84))
# Bell and staccato sonic signature, then a high brass lead with two asymmetric answers.
for b,n,g in [(0,79,1.02),(.75,74,.83),(1.5,81,.66),(1.75,82,.57),(2.75,81,.61),(3,79,.69),(4,74,.92),(4.75,70,.62),(5.5,77,.7),(6,74,.48),(6.75,70,.66),(7.5,72,.64),(7.75,74,.55),
 (8,82,.53),(10.75,86,.36),(12,81,.42),(14.5,84,.36),
 (16,79,1.02),(16.75,74,.77),(17.5,81,.74),(17.75,82,.67),(18.75,86,.54),(19,84,.65),
 (20,82,.44),(22.75,79,.59),(24,84,.55),(26,86,.32),(27,87,.56),(28.5,86,.41),(29,81,.63),(29.75,74,.73),(30.5,78,.55),(31,81,.65),(32,79,.87),(32.75,74,.75),(33.5,81,.69),(33.75,82,.65),(34.5,86,.62),(35,91,.38)]:bell(b,n,g,(-1)**int(4*b)*.33)
mel=[
 (6.5,62,.39,.71),(7,65,.35,.81),(7.5,67,.37,.91),
 (8,70,.99,1.05),(9.25,69,.19,.79),(9.5,67,.26,.83),(10,65,.64,.98),(10.75,62,.96,.93),
 (12,60,.64,.97),(12.75,65,1.04,1.),(14,67,.39,.92),(14.5,69,.8,1.05),(15.5,65,.32,.95),
 (16,67,1.34,.91),(19,62,.32,.73),(19.5,65,.28,.86),
 (20,67,.56,.95),(20.75,70,.5,.89),(21.5,74,1.16,.93),(22.75,72,.31,.92),(23.25,70,.58,.97),
 (24,72,.92,.99),(25.25,70,.21,.82),(25.5,67,.29,.86),(26,63,.61,.88),(26.75,67,.22,.82),
 (27,70,.62,.97),(27.75,74,.41,.85),(28.5,75,.3,.82),
 (29,74,.82,.9),(30,69,.34,.74),(30.5,66,.34,.82),(31,69,.43,.85),
 (32,67,1.88,1.02)]
for a in mel:brass(*a)
for b in [8,12,20,24,27,32]:
 for n in {8:[53,58],12:[48,53],20:[51,58],24:[48,55],27:[51,58],32:[55,62]}[b]:
  brass(b,n,1.88 if b==32 else .57,.53 if b==32 else .396,.018,0)
# Impact drums and transitions
for b in [0,2.5,4,5.75,6.5,7.5,8,8.75,9.5,10,10.75,11.5,12,13.5,14,14.75,15.5,16,18.5,19.5,20,20.75,21.5,22,22.75,23.5,24,24.75,25.5,26,26.75,27,28.5,29,30.5,31,32]:
 thump(b,(1.02 if b%2==0 else .79)*(.84 if b<8 or 16<b<19.5 else 1))
for b in [3,5,7,9,11,13,15,17,19,21,23,25,27.75,29.75,31]:
 hit(b,.48 if b<7 or b in (17,19) else .96)
for b in [6.75,10.5,15.75,19.75,22.5,26.5,28.75,30.75]:hit(b,.28)
for k in range(4,125):
 b=k/4
 if (b<6 or 16<=b<19) and k%2!=0:continue
 g=[.64,.41,.98,.44][k%4]*rng.uniform(.8,1.1)
 hat(b,g*(.5 if b<8 or 16<=b<19 else 1),.096 if k%4==2 and b>=7 else .027,-.27 if k%2==1 else .32)
for b,n,g,p in [(0,43,1,-.23),(3.5,50,.68,.38),(3.75,43,.79,-.34),(4,39,1,-.21),(6,50,.68,.2),(7.25,50,.76,-.31),(7.5,46,.84,.31),(7.75,43,1,.23),(11.5,46,.75,.4),(11.75,41,.89,-.34),(15.25,48,.72,.21),(15.5,46,.88,-.21),(15.75,41,.96,.21),(16,43,.92,-.16),(19.25,50,.63,-.21),(19.5,46,.83,.33),(19.75,43,.96,.05),(23.5,46,.67,.32),(23.75,43,.8,-.39),(27,39,.84,.23),(28.25,48,.87,.3),(28.5,46,.96,-.23),(29,38,1,-.14),(30,50,.93,-.31),(30.25,45,.73,.26),(30.5,45,.81,-.32),(31,38,1,.12),(32,43,1.12,-.21)]:tom(b,n,g,p)
for b,g in [(0,.69),(4,.43),(8,1.12),(12,.49),(16,.68),(20,.93),(24,.87),(27,.51),(29,.68),(32,1.18)]:
 wash(b,g)
 if b:wash(b,.92*g,True)
 if b in [4,8,16,20,29,32]:arc(b,g)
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
pad=filt(pad,132,4200);arp=filt(arp,180,7390);lead=filt(lead,113,5150)
dry=pad*.84+lead+chime+arp
wet=verb(dry,2.35,.039)*.28+verb(drum+.3*air,.8,.015)*.28+delay(chime+arp*.54+lead*.41)
base=(dry+sub+wet)*comp+kick+drum+air+fx
base=filt(base,29,18100)
t=sec(26)
base*=np.minimum(1,t/.004)*np.sin(np.clip((26-t)/.72,0,1)*np.pi*.5)
print('Music peak',abs(base).max(),'rms',np.mean(base*base)**.5)
write(dest/'premaster.wav',R,base.T.astype(np.float32))
