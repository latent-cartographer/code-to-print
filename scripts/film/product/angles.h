#include "framing.h"
int phase(int i){return (i<120)?0:(i<225)?1:(i<330)?2:(i<450)?3:(i<540)?4:5;}
float interp(float x,float y,float s){return x+(y-x)*s;}
View camera(State a){
 float s=a.i;
 int init[]={0,120,225,330,450,540,660};
 float u=(s-init[a.shot])/float(init[a.shot+1]-init[a.shot]-1);
 float q=.32*u+.68*ease(u),k=ease(u);
 auto frame=[&](float az,float el,float x,float y,float z,float span,float distance,float aperture,float focus){
   float scale=(a.shot==0 || a.shot==5)?fullScale:lensScale;
   distance*=scale;
   focus*=scale;
   auto v=look(az,el,128+x*lensScale,-192+y*lensScale,-88+z*lensScale,span*scale,distance,aperture);
   // keep camera origin fixed when focus pulls
   v.c.x+=focus*v.e.x;v.c.y+=focus*v.e.y;v.c.z+=focus*v.e.z;
   v.r.w*=((distance-focus)/distance);v.e.w-=focus;
   return v;
 };
 switch(a.shot){
  case 0:return frame(interp(28,5,q),interp(16,4,q),-1,0,88,interp(419,369,q),interp(575,512,q),8.,2.);
  case 1:return frame(interp(-32,14,q),interp(6,-4,q),.4,3,interp(161,158.5,q),interp(94,88,q),interp(264,235,q),2.38,9+4*q);
  case 2:return frame(interp(20,-8,q),interp(11,0,q),interp(-19,-7,q),interp(-21,-9,q),interp(132,127,q),interp(85,106,q),interp(255,312,q),3.72,interp(14,2,ease((u-.16)/.72)));
  case 3:return frame(interp(-43,16,q),interp(9,2,q),2,0,interp(114,130,q),interp(271,207,q),interp(472,385,q),5.0,5.);
  case 4:return frame(interp(-40,-11,q),interp(6,-1,q),interp(-15,-12,q),0,interp(138,146,q),interp(194,160,q),interp(388,349,q),3.0,11.);
  default:{q=ease(u/.91);return frame(interp(-42,-17,q),interp(10,2.,q),-6,2,85,interp(432,386,q),interp(581,526,q),7.7,5.);}
 }
}
