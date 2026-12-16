#import <Metal/Metal.h>
#import <Foundation/Foundation.h>
#import <AppKit/AppKit.h>
#import <simd/simd.h>
#include <cmath>
#include <vector>
#include <algorithm>
#include <fstream>
#include <string>
#include <sstream>
#include <iostream>
using std::vector;
using namespace simd;
struct View{float4 r,u,e,c;};
struct Params{View cam,sun;float4 aux;float4 move;};
struct State {int i;float x,y,z;int count;float frac;int shot;};
vector<State> shots;
View look(float az,float el,float x,float y,float z,float span,float dist,float ap,float target=0,float aspect=16.f/9){
 float a=az*M_PI/180.f,b=el*M_PI/180.f;
 return {{cosf(a),sinf(a),0,span},{-sinf(a)*sinf(b),cosf(a)*sinf(b),cosf(b),aspect},
 {sinf(a)*cosf(b),-cosf(a)*cosf(b),sinf(b),dist},{x,y,z,ap}};
}
float ease(float x){x=fminf(1.f,fmaxf(0.f,x));return x*x*(3-2*x);}
#include "views.h"
View camera(State a){
    // One static lens per take. The plate is stationary for both time-lapses.
    int slot=a.shot+(a.i>=245)+(a.i>=510);
    const auto &v=lens[slot];
    return look(v[0],v[1],v[2],v[3],v[4],v[5],v[6],v[7]);
}
id<MTLDevice> dev;
id<MTLLibrary> lib;
id<MTLCommandQueue> queue;
id<MTLDepthStencilState> ds;
id<MTLTexture> color,depth,shadowMap,rgb,lit,ink,motion;
id<MTLRenderPipelineState> rp[4];
id<MTLComputePipelineState> shade,post;
id<MTLBuffer> data[8];
int W,H,S;
int counts[8];
vector<unsigned char> buf;
void check(NSError* err){if(err){NSLog(@"%@",err);exit(6);}}
id<MTLTexture> tex(MTLPixelFormat f,int w,int h,int mode=0){
 auto t=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:f width:w height:h mipmapped:NO];
 t.usage=mode?(MTLTextureUsageShaderRead|MTLTextureUsageShaderWrite):(MTLTextureUsageShaderRead|MTLTextureUsageRenderTarget);
 t.storageMode=mode==1?MTLStorageModeShared:MTLStorageModePrivate;
 return [dev newTextureWithDescriptor:t];
}
void init(int width,int height) {
 dev=MTLCreateSystemDefaultDevice(); if(!dev){exit(3);}
 queue=[dev newCommandQueue];
 NSError* err=nil;
 NSString* txt=[NSString stringWithContentsOfFile:@"camera.metal" encoding:NSUTF8StringEncoding error:&err];check(err);
 lib=[dev newLibraryWithSource:txt options:nil error:&err];if(!lib)check(err);
 if(err){NSLog(@"%@",err);err=nil;}
 for(int i=0;i<4;i++){
   MTLRenderPipelineDescriptor* r=[MTLRenderPipelineDescriptor new];
   r.vertexFunction=[lib newFunctionWithName:(i%2?@"ribbon":@"mesh")];
   if(i<2){
     r.fragmentFunction=[lib newFunctionWithName:(i%2?@"path":@"body")];
     r.colorAttachments[0].pixelFormat=MTLPixelFormatRGBA16Float;
   }
   r.depthAttachmentPixelFormat=MTLPixelFormatDepth32Float;
   rp[i]=[dev newRenderPipelineStateWithDescriptor:r error:&err];check(err);
 }
 shade=[dev newComputePipelineStateWithFunction:[lib newFunctionWithName:@"shade"] error:&err];check(err);
 post=[dev newComputePipelineStateWithFunction:[lib newFunctionWithName:@"post"] error:&err];check(err);
 MTLDepthStencilDescriptor* d=[MTLDepthStencilDescriptor new];
 d.depthCompareFunction=MTLCompareFunctionLess;d.depthWriteEnabled=YES;
 ds=[dev newDepthStencilStateWithDescriptor:d];
 NSArray *files=@[@"room.bin",@"machine.bin",@"heater.bin",@"spring.bin",@"rail.bin",@"head.bin",@"paths.bin"];
 for(int i=0;i<7;i++){
  NSData* f=[NSData dataWithContentsOfFile:files[i]];
  if(!f){NSLog(@"missing %@",files[i]);continue;}
  counts[i]=(int)f.length/32;
  data[i]=[dev newBufferWithBytes:f.bytes length:f.length options:MTLResourceStorageModeShared];
 }
 data[7]=[dev newBufferWithLength:1024*1024 options:MTLResourceStorageModeShared];
 W=width;H=height;S=W>1300?3072:2048;
 color=tex(MTLPixelFormatRGBA16Float,W,H);depth=tex(MTLPixelFormatDepth32Float,W,H);
 lit=tex(MTLPixelFormatRGBA16Float,W,H,2);motion=tex(MTLPixelFormatRG16Float,W,H,2);
 shadowMap=tex(MTLPixelFormatDepth32Float,S,S);rgb=tex(MTLPixelFormatRGBA8Unorm,W,H,1);
 ink=tex(MTLPixelFormatR8Unorm,4096,4416,1);
 NSData* pixels=[NSData dataWithContentsOfFile:@"ink.gray"];
 [ink replaceRegion:MTLRegionMake2D(0,0,4096,4416) mipmapLevel:0 withBytes:pixels.bytes bytesPerRow:4096];
 buf.resize(W*H*4);
 std::ifstream stream("timeline.csv");std::string l;std::getline(stream,l);
 while(std::getline(stream,l)){State s;if(sscanf(l.c_str(),"%d,%f,%f,%f,%d,%f,%d",&s.i,&s.x,&s.y,&s.z,&s.count,&s.frac,&s.shot)!=7) exit(12);shots.push_back(s);}
 if(shots.size()!=780)exit(14);
}
void wires(State st){
 float4 *v=(float4*)[data[7] contents];
 int k=0;
 auto tube=[&](float3 a,float3 b,float3 c,float3 d,float r,float mat){
  float3 preA[12],preN[12],prv={0,1,0};
  for(int i=0;i<=48;i++){
   float s=i/48.f,t=1-s;float3 mid=t*t*t*a+3*t*t*s*b+3*t*s*s*c+s*s*s*d;
   float3 axis=normalize(t*t*(b-a)+2*t*s*(c-b)+s*s*(d-c));
   float3 up=normalize(cross(axis,prv));float3 right=normalize(cross(up,axis));prv=right;
   float3 A[12],N[12];
   for(int j=0;j<12;j++){
    float theta=j*M_PI/6.;N[j]=cosf(theta)*right+sinf(theta)*up;A[j]=mid+r*N[j];
   }
   auto add=[&](float3 p,float3 n){v[k++]=simd_make_float4(p,mat);v[k++]=simd_make_float4(n,0);};
   for(int j=0;i>0&&j<12;j++){int m=(j+1)%12;
    add(preA[j],preN[j]);add(preA[m],preN[m]);add(A[m],N[m]);
    add(A[m],N[m]);add(A[j],N[j]);add(preA[j],preN[j]);
   }
   memcpy(preA,A,sizeof A);memcpy(preN,N,sizeof N);
  }
 };
 float x=st.x,z=st.z;
 tube(float3{x,128,z+110},float3{x,128,z+207},float3{161,190,338},float3{70,290,496},2.2,2);
 float h=166+.21*x;
 tube(float3{x-11,148,z+95},float3{x-11,148,z+h+105},float3{349,158,z+h+95},float3{349,158,z+110},3.1,9);
 tube(float3{349,188,z+55},float3{365,205,z-85},float3{340,201,-78},float3{309,201,-73},3.3,9);
 counts[7]=k/2;
}
void geo(id<MTLCommandBuffer> cmd,View v,State a,bool shadowMaps){
 MTLRenderPassDescriptor* p=[MTLRenderPassDescriptor renderPassDescriptor];
 if(!shadowMaps){
  auto a=p.colorAttachments[0];a.texture=color;a.loadAction=MTLLoadActionClear;a.storeAction=MTLStoreActionStore;a.clearColor=MTLClearColorMake(0,0,0,0);
 }
 auto z=p.depthAttachment;
 z.texture=shadowMaps?shadowMap:depth;z.loadAction=MTLLoadActionClear;z.storeAction=MTLStoreActionStore;z.clearDepth=1.0;
 auto b=[cmd renderCommandEncoderWithDescriptor:p];
 [b setDepthStencilState:ds];[b setVertexBytes:&v length:sizeof v atIndex:1];
 if(!shadowMaps)[b setFragmentBytes:&v length:sizeof v atIndex:1];
 [b setRenderPipelineState:rp[shadowMaps?2:0]];
 for(int i:{0,1,2,3,4,5,7,6}){
  if(!counts[i]||(shadowMaps&&i==0))continue;
  if((a.shot==2||a.shot==4)&&(i==4||i==5||i==7))continue;
  float4 tr={0,0,0,0};if(i==2||i==3||i==6)tr.y=128-a.y;
  if(i==4)tr.z=a.z;
  if(i==5)tr={a.x,128,a.z,(float)(a.i-(a.i>=424?std::min(189,a.i-424):0)-(a.i>=674?a.i-674:0))*.09f+3.f};
  if(i==6){tr.w=a.frac;tr.x=(float)a.count;[b setRenderPipelineState:rp[shadowMaps?3:1]];}
  [b setVertexBuffer:data[i] offset:0 atIndex:0];[b setVertexBytes:&tr length:sizeof tr atIndex:2];
  if(i==6)[b drawPrimitives:MTLPrimitiveTypeTriangleStrip vertexStart:0 vertexCount:4 instanceCount:a.count];
  else [b drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:0 vertexCount:counts[i]];
 }
 [b endEncoding];
}
void render(State s){
 @autoreleasepool {
 View cam=camera(s);
 float jitter=(s.shot==2||s.shot==4)?0.f:((s.shot==6&&s.i>726)?.07f:1.f);
 cam.c.x+=cam.r.w*.00013f*jitter*sinf(s.i*2.31f);cam.c.z+=cam.r.w*.00012f*jitter*cosf(s.i*1.61f);
 Params p={cam,look(-47,52,128,127,28,416,0,0,0,1),{float(s.i),s.x,128-s.y,s.z},{0,0,0,0}};
 auto before=shots[std::max(0,s.i-1)],after=shots[std::min(779,s.i+1)];
 if(before.shot==after.shot){
   float a=s.shot==2?.063:s.shot==0?.172:s.shot==6?.21:.115;
   p.move=float4{a*(after.x-before.x),a*(before.y-after.y),a*(after.z-before.z),0};
 }
 if(s.shot==2||s.shot==4){
   p.aux.y=-10000.f;
   p.aux.w=250.f;
   p.move=float4{0,0,0,0};
 }else wires(s);
 auto cmd=[queue commandBuffer];geo(cmd,p.sun,s,true);geo(cmd,p.cam,s,false);
 auto e=[cmd computeCommandEncoder];
 [e setComputePipelineState:shade];
 [e setTexture:color atIndex:0];[e setTexture:depth atIndex:1];[e setTexture:shadowMap atIndex:2];[e setTexture:lit atIndex:3];[e setTexture:ink atIndex:4];[e setTexture:motion atIndex:5];
 [e setBytes:&p length:sizeof p atIndex:0];
 [e dispatchThreads:MTLSizeMake(W,H,1) threadsPerThreadgroup:MTLSizeMake(16,16,1)];[e endEncoding];
 auto q=[cmd computeCommandEncoder];
 [q setComputePipelineState:post];
 [q setTexture:lit atIndex:0];[q setTexture:rgb atIndex:1];[q setTexture:motion atIndex:2];[q setBytes:&p length:sizeof p atIndex:0];
 [q dispatchThreads:MTLSizeMake(W,H,1) threadsPerThreadgroup:MTLSizeMake(16,16,1)];[q endEncoding];
 [cmd commit];[cmd waitUntilCompleted];check(cmd.error);
 [rgb getBytes:buf.data() bytesPerRow:W*4 fromRegion:MTLRegionMake2D(0,0,W,H) mipmapLevel:0];
 }
}
void savepng(NSString* name){
 auto cs=CGColorSpaceCreateDeviceRGB();
 auto ctx=CGBitmapContextCreate(buf.data(),W,H,8,4*W,cs,kCGImageAlphaPremultipliedLast);
 CGImageRef img=CGBitmapContextCreateImage(ctx);
 auto rep=[[NSBitmapImageRep alloc] initWithCGImage:img];
 [[rep representationUsingType:NSBitmapImageFileTypePNG properties:@{}] writeToFile:name atomically:YES];
 CGImageRelease(img);CGContextRelease(ctx);CGColorSpaceRelease(cs);
}
int main(int argc,char**argv){
 @autoreleasepool{
  init(atoi(argv[1]),atoi(argv[2]));
  auto st=CFAbsoluteTimeGetCurrent();
  if(argc==3){
   for(auto s:shots){
    render(s);
    if(fwrite(buf.data(),buf.size(),1,stdout)!=1)return 4;
    if(s.i%30==29)fprintf(stderr,"%d   %.2fs\n",s.i+1,CFAbsoluteTimeGetCurrent()-st);
   }
  }else{
   for(int i=3;i<argc;i++){int j=atoi(argv[i]);render(shots[j]);savepng([NSString stringWithFormat:@"t%03d.png",j]);}
   fprintf(stderr,"took %.2fs\n",CFAbsoluteTimeGetCurrent()-st);
  }
 }
}
