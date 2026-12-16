#include <cmath>
#include <algorithm>
using namespace std;
// Orthographic camera. Last coordinate increases toward the camera.
extern "C" void rasterize(const float *tri,int nt,float *d,int w){
 for(int i=0;i<nt;i++){
  const float *a=tri+i*9, *b=a+3,*c=b+3;
  double ax=a[0],ay=a[1],bx=b[0]-ax,by=b[1]-ay,cx=c[0]-ax,cy=c[1]-ay;
  double f=bx*cy-by*cx;
  if(abs(f)<1e-8)continue;
  int l=max(0,(int)ceil(min({a[0],b[0],c[0]}))),r=min(w-1,(int)floor(max({a[0],b[0],c[0]})));
  int bottom=max(0,(int)ceil(min({a[1],b[1],c[1]}))),top=min(w-1,(int)floor(max({a[1],b[1],c[1]})));
  for(int y=bottom;y<=top;++y)for(int x=l;x<=r;++x){
   double u=((x-ax)*cy-(y-ay)*cx)/f,v=(bx*(y-ay)-by*(x-ax))/f;
   if(u<-1e-8||v<-1e-8||u+v>1+1e-8)continue;
   float z=a[2]+u*(b[2]-a[2])+v*(c[2]-a[2]);
   if(z>d[y*w+x])d[y*w+x]=z;
  }
 }
}
