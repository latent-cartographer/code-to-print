#include <metal_stdlib>
using namespace metal;
struct View{float4 r,u,e,c;};
struct Params{View cam,sun;float4 aux;float4 move;};
struct V{float4 p [[position]];float3 n;float m [[flat]];};
struct B{float3 plane [[flat]];float4 p [[position]];float3 q;float4 tangent [[flat]];float4 attr [[flat]];float3 start [[flat]];};
struct D{half4 color [[color(0)]];float depth [[depth(any)]];};
float4 project(float3 p,constant View &v){
 float3 q=p-v.c.xyz;
 float z=dot(q,v.e.xyz);
 float2 xy=2.*float2(dot(q,v.r.xyz),dot(q,v.u.xyz)*v.u.w)/v.r.w;
 if(v.e.w<.01)return float4(xy,.5-z/1200.,1);
 float t=v.e.w-z;
 return float4(xy*v.e.w,t-18.,t);
}
float3 rotate3(device const float4* M,float3 p,float w){
 float4 q=float4(p,w);return float3(dot(M[0],q),dot(M[1],q),dot(M[2],q));
}
vertex V mesh(uint vid [[vertex_id]],device const float4* data [[buffer(0)]],constant View &v [[buffer(1)]],constant float4 &tr [[buffer(2)]],device const float4 *maps [[buffer(3)]]){
 V o;float4 P=data[vid*2];float3 n=data[vid*2+1].xyz;
 if(P.w>=30.){
  device const float4* M=maps+6*(int(P.w+.1)-30);
  o.p=project(rotate3(M,P.xyz,1.),v);o.n=rotate3(M,n,0.);o.m=P.w;return o;
 }
 if(tr.w>0.&&P.w==12.&&P.z>30.){
  float a=tr.w;float2x2 m=float2x2(float2(cos(a),sin(a)),float2(-sin(a),cos(a)));
  P.xz=m*(P.xz-float2(4,54.55))+float2(4,54.55);n.xz=m*n.xz;
 }
 o.p=project(P.xyz+tr.xyz,v);o.n=n;o.m=P.w+((tr.w>0.)?100.:(abs(tr.y)>.001&&tr.z==0.)?200.:tr.z>.0?300.:0.);return o;
}
fragment half4 body(V in [[stage_in]]){
 return half4(half3(normalize(in.n)),half(in.m));
}
vertex B ribbon(uint vid [[vertex_id]],uint iid [[instance_id]],device const float4* buf [[buffer(0)]],constant View &v [[buffer(1)]],constant float4 &tr [[buffer(2)]],device const float4 *maps [[buffer(3)]]){
 float4 xy=buf[iid*2],s=buf[iid*2+1];
 device const float4* M=maps+6*int(s.w+.1)+3;
 float3 p0=rotate3(M,float3(xy.x,xy.y,s.x-.5*s.y),1.);
 float3 plane=float3(M[0].z,M[1].z,M[2].z);
 float2 delta=xy.zw-xy.xy;
 if(iid+1==uint(tr.x))delta*=tr.w;
 float len=max(1.e-6f,length(delta));
 float3 axis=rotate3(M,float3(delta/len,0.),0.);
 float3 dir=v.e.w<.1?v.e.xyz:normalize(v.c.xyz+v.e.xyz*v.e.w-p0);
 float3 ortho=normalize(cross(dir,axis));
 float3 along=cross(ortho,dir);
 float rr=max(.5f*s.z,.5f*s.y)*1.05f;
 float3 frag=p0+((vid&1)?axis*len+along*rr:-along*rr)+ortho*((vid&2)?rr:-rr);
 B o;o.plane=plane;o.p=project(frag,v);o.q=frag-p0;
 o.start=p0;o.tangent=float4(axis,len);o.attr=float4(.502*s.z,s.z/s.y,30.+s.w,0.);return o;
}
fragment D path(B in [[stage_in]],constant View &v [[buffer(1)]]){
 float3 plane=in.plane;
 float radius=in.attr.x;
 float3 eye=normalize(v.c.xyz+v.e.xyz*v.e.w-in.start-in.q);
 float3 ro=in.q+plane*(in.attr.y-1.)*dot(plane,in.q),ray=eye+plane*(in.attr.y-1.)*dot(plane,eye);
 float il=rsqrt(dot(ray,ray));
 float3 rd=ray*il,axis=in.tangent.xyz;
 float u=dot(ro,axis),k=dot(rd,axis);
 float3 R=ro-u*axis,Q=rd-k*axis;
 float a=max(dot(Q,Q),1.e-9f),b=dot(R,Q),c=dot(R,R)-radius*radius;
 float disc=b*b-a*c;
 if(disc<0) discard_fragment();
 float t=(-b+sqrt(disc))/a;
 float s=u+t*k;
 if(s<0||s>in.tangent.w){
  s=clamp(s,0.f,in.tangent.w);
  float3 d=ro-axis*s;
  float3 crossp=cross(d,rd);
  float h=radius*radius-dot(crossp,crossp);
  if(h<0)discard_fragment();
  t=-dot(d,rd)+sqrt(h);
 }
 float3 dnorm=ro+rd*t-axis*s;float3 n=normalize(dnorm-plane*dot(plane,dnorm)*.22);
 float3 pt=in.start+in.q+eye*(t*il);
 D o;o.color=half4(half3(n),half(in.attr.z));o.depth=1.-18./(v.e.w-dot(pt-v.c.xyz,v.e.xyz));return o;
}
constexpr sampler sm(coord::normalized,filter::nearest,address::clamp_to_edge);
constexpr sampler linearS(coord::normalized,filter::linear,address::clamp_to_edge);
float3 world(float2 uv,float dep,constant View &v) {
 float d=18./max(1.-dep,1.e-4f);
 float2 q=(uv-.5)*float2(1.,-1./v.u.w)*v.r.w*d/v.e.w;
 return v.c.xyz+v.r.xyz*q.x+v.u.xyz*q.y+v.e.xyz*(v.e.w-d);
}
float hash(float2 p){
 float3 q=fract(float3(p.x,p.y,p.x)*float3(.1031,.103,.0973));
 q+=dot(q,q.yzx+33.33);
 return fract((q.x+q.y)*q.z);
}
float noise(float2 p){
 float2 i=floor(p),f=fract(p);f=f*f*(3.-2.*f);
 return mix(mix(hash(i),hash(i+float2(1,0)),f.x),mix(hash(i+float2(0,1)),hash(i+1.),f.x),f.y);
}
float2 turn(float2 d){return float2(-.73737*d.x-.67549*d.y,.67549*d.x-.73737*d.y);}
float3 material(int m){
 switch(m){
 case 1:return float3(.72,.745,.76);
 case 2:return float3(.4,.436,.47);
 case 3:return float3(.052,.062,.073);
 case 4:return float3(.009,.011,.014);
 case 5:return float3(.38,.416,.46);
 case 6:return float3(.223,.235,.25);
 case 7:return float3(.53,.274,.067);
 case 8:return float3(.026,.51,.32);
 case 9:return float3(.013,.015,.02);
 case 10:return float3(.15,.072,.018);
 case 11:return float3(1.);
 case 12:return float3(.85,.423,.013);
 case 13:return float3(.036,.058,.071);
 case 14:return float3(.174,.19,.21);
 case 15:return float3(.006,.012,.024);
 case 16:return float3(.01,.68,.4);
 case 20:return float3(.555,.323,.128);
 case 21:return float3(.305,.153,.078);
 case 22:return float3(.121,.173,.175);
 case 23:return float3(.945,.65,.27);
 case 25:return float3(.29,.55,.56);
 case 26:return float3(.07,.092,.126);
 case 27:return float3(.625,.641,.63);
 case 28:return float3(.75,.22,.045);
 default:return float3(.48,.502,.51);
 }
}
float3 fresnel(float f,float3 f0){return f0+(1.-f0)*pow(1.-saturate(f),5.);}
float3 env(float3 r,float rough){
 float3 res=float3(.081,.093,.125)*(.6+.4*r.z);
 float key=pow(saturate(dot(r,normalize(float3(-.68,-.43,.88)))),18.*(1.-rough)+1.);
 float rim=pow(saturate(dot(r,normalize(float3(.65,.73,.3)))),36.*(1.-rough)+2.);
 float strip=exp(-pow(abs((r.z-.35)/(.035+rough*.21)),2.))*saturate(-r.y);
 float window=exp(-pow(abs((r.x-.82)/(.048+rough*.26)),2.))*saturate(r.z+.42);
 return res+key*float3(1.72,1.71,1.62)+rim*float3(2.11,2.5,2.96)+strip*float3(.73,.79,.78)+window*float3(.85,.87,.93);
}
kernel void shade(texture2d<half,access::read> normals [[texture(0)]],depth2d<float,access::sample> zbuf [[texture(1)]],depth2d<float,access::sample> shadow [[texture(2)]],texture2d<half,access::write> lit [[texture(3)]],texture2d<float,access::sample> ink [[texture(4)]], texture2d<half,access::write> motion [[texture(5)]],texture2d<half,access::read> detail [[texture(6)]],depth2d<float,access::sample> ddepth [[texture(7)]],constant Params &p [[buffer(0)]],uint2 gid [[thread_position_in_grid]]){
 float2 dims=float2(lit.get_width(),lit.get_height()),uv=(float2(gid)+.5)/dims;
 float dd=zbuf.sample(sm,uv);
 if(dd>=.9999){lit.write(half4(.016,.021,.028,28.),gid);motion.write(half4(0.),gid);return;}
 float4 g=float4(normals.read(gid));int tag=int(g.w+.1);int m=tag%100;
 float3 pt=world(uv,dd,p.cam),N=g.xyz;
 float3 toCam=p.cam.c.xyz+p.cam.e.xyz*p.cam.e.w-pt,eye=normalize(toCam);
 float depth=dot(toCam,p.cam.e.xyz);
 float px=p.cam.r.w*depth/(p.cam.e.w*dims.x);
 float r=hash(float2(gid));float2 dir=float2(cos(r*6.283),sin(r*6.283));
 float3 light=p.sun.e.xyz;
 float4 sc=project(pt,p.sun);
 float2 tc=float2(sc.x*.5+.5,.5-sc.y*.5);
 float vis=1.f;
 if(all(tc>0)&&all(tc<1)){
   float accum=0,block=0;float bias=.167+px*.81;
   float2 rot=dir;
   for(int t=0;t<10;t++){
    float v=shadow.sample(sm,tc+rot*(.14+.37*t)/p.sun.r.w);
    float dz=(sc.z-v)*1200.;
    if(dz>bias+.13*t){accum+=dz;block+=1.;}
    rot=turn(rot);
   }
   float blur=clamp((block>0.?accum/max(block,1.f):10.f)*.225,.32,18.);
   float pen=0;
   for(int t=0;t<25;t++){
    float rad=blur*sqrt((float(t)+.25)/25.);
    float z=shadow.sample(sm,tc+rot*rad/p.sun.r.w);
    pen+=smoothstep(bias+.38*rad,bias+1.27*rad+.13,(sc.z-z)*1200.);
    rot=turn(rot);
   }
   vis=1.-pen/25.;
 }
 float occ=0;float3 avg=0;float weight=0.;
 for(int i=0;i<30;i++){
   float f=(float(i)+r)/30.;
   float rad=.076+min(28.,13.+px*57.)*f*f;
   float2 suv=uv+dir*rad/(dims*px);
   dir=turn(dir);
   float d=zbuf.sample(sm,suv);
   float3 q=world(suv,d,p.cam);
   float3 delta=q-pt;
   float len=length(delta);
   if(len>.022)occ+=max(0.,dot(N,delta)/len-.092)/(1.+.016*len*len);
   if(i<8&&m>=30&&len<.84){
    float4 norm=float4(normals.read(uint2(clamp(suv,0.f,.99999f)*dims)));
    if(norm.w>29.&&norm.w<90.){avg+=norm.xyz;weight+=1.;}
   }
 }
 occ=saturate(occ/30.);
 float3 base=material(m);
 float rough=.5;float metal=0.;float3 refl=float3(.048);
 if(m>=30){
  if(weight>1&&length(avg)>1.)N=normalize(mix(N,normalize(avg),.17+.21*smoothstep(.04,.16,px)));
  if(p.move.w>.5){
    float4 det=float4(detail.read(gid));
    float zd=18./max(1.-ddepth.sample(sm,uv),.0001);
    float layerFade=1.-smoothstep(.029,.072,px);
    float aligned=smoothstep(-.3,.47,dot(det.xyz,N));
    if(abs(det.w-g.w)<.05&&abs(depth-zd)<.28){
     N=normalize(mix(N,det.xyz,(.12+.19*layerFade)*aligned));
     base*=1.-(.018+.043*layerFade)*(1.-saturate(dot(det.xyz,N)));
    }
  }
  rough=.39;
  float layer=0.;
  base*=.98+.01*layer+.014*noise(pt.xy*18.+pt.z);
  refl=.042;
 }else if(m==20){
   float2 xy=pt.xy-float2(0,p.aux.z);
   float grain=noise(xy*8.94),lumps=noise(xy*3.4);
   float stamp=ink.sample(linearS,float2(xy.x/256.,(264.-xy.y)/276.)).r;
   base*=.655+.42*grain+.23*lumps+.043*noise(xy*.12);
   base=mix(base,float3(.91,.91,.867),stamp*.92);
   N=normalize(N+float3(grain-.5,noise(xy*10.3)-.5,0.)*.38);
   metal=.32-.24*stamp;rough=.62;
 }else if(m==21){
  float2 xy=pt.xy*float2(.03,.381);xy.y+=.75*noise(xy*.15);
  base*=.62+.47*noise(xy)+.09*noise(xy*5.2)+.18*noise(xy*.13);
 }else if(m==22){
  float2 holes=(fract(pt.xz/17.)-.5)*17.;base*=.2+.8*smoothstep(1.5,2.2,length(holes));
 }else if(m==5||m==6||m==7||m==10||m==14){metal=m==14?.45:.83;rough=m==5?.38:m==14?.55:.21;}
 else if(m==9)rough=.8;
 else if(m==15)rough=.14;
 else if(m<10){base*=.988+.024*hash(floor((pt.xy+pt.z)*24.));}
 float ao=clamp(exp(-3.63*occ),.17,1.);
 float nv=saturate(dot(N,eye));float3 R=reflect(-eye,N);
 float3 reflectivity=mix(refl,base,metal);
 float3 fill=normalize(float3(.57,.81,.49));
 float3 envspec=env(R,rough)*fresnel(nv,reflectivity)*(.89-.54*rough)*(.39+.61*vis);
 float nd=saturate(dot(N,light));
 float bounce=saturate(.52-.44*N.z);
 float3 amb=float3(.134,.158,.199)*(.83+.39*N.z)+float3(.078,.049,.025)*bounce;
 amb+=float3(.059,.064,.075)*saturate(dot(N,normalize(float3(.7,-.7,.2))));
 float3 key=float3(.775,.716,.667)*nd*(.08+.92*vis);
 float3 back=float3(.34,.405,.54)*saturate(dot(N,fill));
 float3 glow=float3(.055,.038,.022)*saturate(-N.z);
 float3 L=float3(p.aux.y,116,p.aux.w+9.)-pt;
 float tick=.19/(1.+dot(L,L)/240.);
 float3 headlamp=float3(.73,.88,1.)*max(.18,dot(N,normalize(L)))*tick;
 float3 diff=base*(amb+key+back+glow+headlamp)*(1.-.6*metal);
 float3 col=(diff+envspec*(m==21?.28:1.))*ao;
 if(m==11||m==16||m==23)col+=base*(m==23?3.:.49);
 if(m==20){
  float2 off=pt.xy-float2(p.aux.y,128.);
  float lamp=pow(saturate(dot(normalize(float3(-.26,.68,.54)),R)),13.);
  col+=float3(.135,.088,.044)*lamp*vis;
  col*=.935-.40*exp(-.0015*dot(off,off)-.043*p.aux.w);
  col*=.916+.105*noise(pt.xy*.0039); col*=float3(1.,.95,.947);
 }
 if(m==7){
   float glint=pow(saturate(dot(N,normalize(float3(-.487,-.72,-.48)))),42.);
   float glint2=pow(saturate(dot(N,normalize(float3(.322,-.86,-.4)))),14.);
   col+=float3(.38,.221,.09)*(.18+.93*glint+.43*glint2);
 }
 if(m==21){
  float3 cen=float3(128,-192,-88);
  float dl=length((pt-cen).xy);
  col*=(.64+.31*exp(-dl*.007))*(1.-.47*smoothstep(105.,375.,dl));
  col*=1.-.43*exp(-dot((pt-cen).xy,float2(.0,0.))-.00027*dl*dl);
 }
 if(pt.y>-45.&&m!=21){
  col*=.12+.017*max(0.,pt.z/110.)+saturate((10.-pt.y)/65.)*.16;
 }
 if(pt.y>299.){
    float shelf=exp(-abs(pt.z+7.)*.014);
    col*=.39+.20*shelf;
    col+=float3(.117,.07,.03)*shelf*.41;
 }
 col*=1.-.13*smoothstep(140.,278.,length(pt.xy-128.));

 if(m==22)col*=.48;
 if(m>=30){
   col*=1.245;
   float fres=pow(saturate(dot(normalize(float3(.56,.79,.52)),reflect(-eye,N))),10.);
   col+=float3(.21,.32,.42)*fres*ao;
   col+=float3(.16,.105,.057)*saturate(dot(N,normalize(float3(-.65,.63,.54))))*ao;
   col+=float3(.021,.020,.018)*saturate(dot(N,eye))*ao;
   float edge=pow(1.-saturate(dot(N,eye)),2.35);
   col+=float3(.12,.175,.185)*edge*saturate(dot(N,normalize(float3(.74,.51,.43)))+.2)*ao;
   col+=float3(.008,.009,.012)*ao;
 }

 float coc=min(dims.x*.027,p.cam.c.w*abs(1.-p.cam.e.w/depth)*dims.x/p.cam.r.w);
 lit.write(half4(half3(max(col,float3(0.))),half(coc)),gid);
 float3 move=tag>=300?float3(0,0,p.move.z):tag>=200||m>=30?float3(0,p.move.y,0):tag>=100?float3(p.move.x,0,p.move.z):float3(0.);
 float4 endpoint=project(pt+move,p.cam);
 float2 velocity=(endpoint.xy/endpoint.w*float2(.5,-.5)+.5-uv)*dims;
 velocity*=min(1.,(dims.x*.018)/max(1.,length(velocity)));
 motion.write(half4(half2(velocity),0,0),gid);
}
kernel void post(texture2d<half,access::sample> lit [[texture(0)]],texture2d<float,access::write> out [[texture(1)]],texture2d<half,access::sample> motion [[texture(2)]],constant Params &p [[buffer(0)]],uint2 gid [[thread_position_in_grid]]){
 float2 dims=float2(out.get_width(),out.get_height());
 float2 uv=(float2(gid)+.5)/dims;float2 d=uv-.5;float rad=dot(d*float2(1,.68),d*float2(1,.68));
 float2 u=.5+d*(.977+.06*rad);
 float4 s=float4(lit.sample(linearS,u));float3 c=s.rgb;
 float noise=hash(float2(gid)+p.aux.x*.251);
 float2 j=float2(cos(noise*6.283),sin(noise*6.283));
 float blur=max(.54,s.w);
 float2 mv=float2(motion.sample(sm,u).xy);float lengthPx=length(mv);
 if(lengthPx>1.)blur=max(blur,.72);
 if(blur>.63){
   float w=1.;int k=blur>7.?62:18;
   for(int i=0;i<k;i++){
    float r=sqrt((i+.6)/float(k));
    float4 samp=float4(lit.sample(linearS,u+(j*r*blur+mv*((i+.5)/k-.5))/dims));
    float weight=(1.-.38*r)*(.034+.966*smoothstep(.05,.95,(samp.w+.18)/blur));
    c+=samp.rgb*weight;w+=weight;j=turn(j);
   }
   c/=w;
 }
 float3 color=c*(1.065-1.03*rad);
 color=max(float3(.0009),color-.0032);
 color=(color*(2.51*color+.03))/(color*(2.43*color+.59)+.14);
 color=pow(saturate(color),float3(.48));
 color=.009+.987*color; color+=.0132*(noise+hash(float2(gid.yx)+39.7)-1.);
 out.write(float4(saturate(color),1),gid);
}
