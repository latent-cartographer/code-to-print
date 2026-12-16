#include <algorithm>
#include <array>
#include <cmath>
#include <thread>
#include <vector>
#include <atomic>
#include <cstdio>
#include <cstdint>
using namespace std;
struct V{
 double v[3]; V operator-(V b)const{return {v[0]-b.v[0],v[1]-b.v[1],v[2]-b.v[2]};}
 V operator+(V b)const{return {v[0]+b.v[0],v[1]+b.v[1],v[2]+b.v[2]};}
 V operator*(double t)const{return {v[0]*t,v[1]*t,v[2]*t};}
 V abs()const{return {fabs(v[0]),fabs(v[1]),fabs(v[2])};}
 double dot(V b)const{return v[0]*b.v[0]+v[1]*b.v[1]+v[2]*b.v[2];}
 V cross(V b)const{return {v[1]*b.v[2]-v[2]*b.v[1],v[2]*b.v[0]-v[0]*b.v[2],v[0]*b.v[1]-v[1]*b.v[0]};}
 double norm2()const{return dot(*this);}
};
struct M{
 V row[3]; V t;
 V rot(V a)const{return {row[0].dot(a),row[1].dot(a),row[2].dot(a)};}
 V trans(V a)const{return {row[0].v[0]*a.v[0]+row[1].v[0]*a.v[1]+row[2].v[0]*a.v[2],row[0].v[1]*a.v[0]+row[1].v[1]*a.v[1]+row[2].v[1]*a.v[2],row[0].v[2]*a.v[0]+row[1].v[2]*a.v[1]+row[2].v[2]*a.v[2]};}
 V apply(V a)const{return rot(a)+t;}
};
struct Tri{
 V a,b,c; V cen()const{return (a+b+c)*(1./3);}
 Tri transform(const M& m)const{return {m.apply(a),m.apply(b),m.apply(c)};}
};
struct Node{V mid,ext;int a,b,l,r;};
struct Mesh {
 vector<Tri> tris;vector<Node> tree;
 int build(int a,int b){
  int idx=tree.size();tree.emplace_back();
  V lo=tris[a].a,hi=lo;
  for(int i=a;i<b;++i){
   auto &t=tris[i];
   for(int j=0;j<3;++j){
    lo.v[j]=min({lo.v[j],t.a.v[j],t.b.v[j],t.c.v[j]});
    hi.v[j]=max({hi.v[j],t.a.v[j],t.b.v[j],t.c.v[j]});
   }
  }
  V ext=(hi-lo)*.5;
  tree[idx]={(hi+lo)*.5,ext,a,b,-1,-1};
  if(b-a>5){
   int axis=0;
   for(int j=1;j<3;++j)if(ext.v[j]>ext.v[axis])axis=j;
   int m=(a+b)/2;
   nth_element(tris.begin()+a,tris.begin()+m,tris.begin()+b,[axis](const Tri&x,const Tri&y){return x.cen().v[axis]<y.cen().v[axis];});
   int l=build(a,m),r=build(m,b);tree[idx].l=l;tree[idx].r=r;
  }
  return idx;
 }
};
static inline bool sep(V n,const Tri &p,const Tri&q){
 double a=n.dot(p.a),b=n.dot(p.b),c=n.dot(p.c);
 double d=n.dot(q.a),e=n.dot(q.b),f=n.dot(q.c);
 double h=max(min({a,b,c})-max({d,e,f}),min({d,e,f})-max({a,b,c}));
 return h>1e-11*sqrt(n.norm2());
}
static inline bool hit(const Tri &p,const Tri &q){
 V pe[]={p.b-p.a,p.c-p.b,p.a-p.c}, qe[]={q.b-q.a,q.c-q.b,q.a-q.c};
 V np=pe[0].cross(pe[1]),nq=qe[0].cross(qe[1]);
 if(sep(np,p,q)||sep(nq,p,q))return false;
 for(V a:pe)for(V b:qe)if(sep(a.cross(b),p,q))return false;
 if(np.cross(nq).norm2()<=1e-15*np.norm2()*nq.norm2()){
  for(V a:pe)if(sep(np.cross(a),p,q))return false;
  for(V b:qe)if(sep(nq.cross(b),p,q))return false;
 }
 return true;
}
struct Test{const Mesh &p,&q;const M &m;M ab;
 bool collide(int i,int j)const{
  const Node&x=p.tree[i];const Node&y=q.tree[j];
  V v=m.apply(y.mid)-x.mid;
  V sep1=v.abs()-(x.ext+ab.rot(y.ext));
  if(sep1.v[0]>1e-9||sep1.v[1]>1e-9||sep1.v[2]>1e-9)return false;
  V sep2=m.trans(v).abs()-(y.ext+ab.trans(x.ext));
  if(sep2.v[0]>1e-9||sep2.v[1]>1e-9||sep2.v[2]>1e-9)return false;
  if(x.l<0&&y.l<0){
   for(int yy=y.a;yy<y.b;++yy){
    auto t=q.tris[yy].transform(m);
    for(int xx=x.a;xx<x.b;++xx)if(hit(p.tris[xx],t))return true;
   }
   return false;
  }
  if(y.l<0||(x.l>=0&&x.ext.norm2()>y.ext.norm2()))return collide(x.l,j)||collide(x.r,j);
  return collide(i,y.l)||collide(i,y.r);
 }
};
extern "C" void* make_mesh(const Tri* tri,int count){
 auto ptr=new Mesh();ptr->tris.assign(tri,tri+count);ptr->tree.reserve(count);ptr->build(0,count);return ptr;
}
extern "C" void drop(Mesh* m){delete m;}
extern "C" void batch(const Mesh* a,const Mesh* b,const M* motion,int n,unsigned char* out,int nt){
 atomic<int> cur{0};vector<thread> pool;
 for(int k=0;k<nt;k++)pool.emplace_back([&](){
  while(true){
   int start=cur.fetch_add(8);if(start>=n)return;
   for(int i=start;i<min(start+8,n);++i){
    const M &m=motion[i];Test t{*a,*b,m,{m.row[0].abs(),m.row[1].abs(),m.row[2].abs(),{0.,0.,0.}}};out[i]=t.collide(0,0);
   }
  }
 });
 for(auto& th:pool)th.join();
}
