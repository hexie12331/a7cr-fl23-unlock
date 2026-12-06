/* A7CR /proc/mounts dump: READ-ONLY. Confirms /usr mount device/fs for the
 * sound-file writer. Writes only its own diagnostic result file. */
typedef unsigned long u64;typedef unsigned int u32;typedef long i64;typedef unsigned char u8;
static i64 sc(i64 no,i64 a,i64 b,i64 c,i64 d,i64 e,i64 f){
    register i64 x0 __asm__("x0")=a,x1 __asm__("x1")=b,x2 __asm__("x2")=c;
    register i64 x3 __asm__("x3")=d,x4 __asm__("x4")=e,x5 __asm__("x5")=f,x8 __asm__("x8")=no;
    __asm__ volatile("svc 0":"+r"(x0):"r"(x1),"r"(x2),"r"(x3),"r"(x4),"r"(x5),"r"(x8):"memory","cc");return x0;
}
static i64 op(const char*p,i64 flags){return sc(56,-100,(i64)p,flags,0644,0,0);}
static void cl(i64 fd){if(fd>=0)sc(57,fd,0,0,0,0,0);}
static u8 buf[32768];
static i64 read_all(const char*path,u8*out,u32 size){
    i64 fd=op(path,0);if(fd<0)return fd;u32 done=0,retries=0;
    while(done<size){i64 n=sc(63,fd,(i64)(out+done),size-done,0,0,0);
        if(n==-4&&retries++<3)continue;if(n<0){cl(fd);return n;}if(!n){cl(fd);return (i64)done;}
        if((u64)n>size-done){cl(fd);return -5;}done+=(u32)n;}
    cl(fd);return (i64)done;
}
static int write_all(i64 fd,const void*d,u32 n){u32 done=0;while(done<n){i64 r=sc(64,fd,(i64)((const u8*)d+done),n-done,0,0,0);
    if(r<=0||(u64)r>n-done)return -5;done+=(u32)r;}return 0;}

struct Report{u8 magic[8];u32 version;u32 len;i64 status;u8 mounts[32768];};
static struct Report out;
_Static_assert(sizeof(struct Report)==32792,"Mounts ABI");
__attribute__((visibility("default"))) void _init(void){
    const u8 tag[]="A7MNT001";for(u32 i=0;i<8;i++)out.magic[i]=tag[i];
    out.version=1;
    i64 n=read_all("/proc/mounts",out.mounts,32768);
    if(n<0){out.status=n;out.len=0;}else{out.len=(u32)n;out.status=0;}
    i64 fd=op("/tmp/jiritsu/shutter.mounts.result",0x241);
    if(fd>=0){write_all(fd,&out,sizeof(out));sc(82,fd,0,0,0,0,0);cl(fd);}
}
